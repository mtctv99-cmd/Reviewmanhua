"""Anti-repeat guards for generated narration text."""

from __future__ import annotations

import re

from app_backend.streaming_pipeline.postproc.text_normalization import similarity_score

_WHITELIST_OPENINGS = (
    "lúc này",
    "đúng lúc ấy",
    "sau lời ấy",
    "vừa nghe tới đây",
)


def _normalize_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _levenshtein(a: str, b: str) -> int:
    """Plain Levenshtein distance — used by find_closest_known_name."""
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    if not b:
        return len(a)

    prev_row: list[int] = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        cur_row: list[int] = [i + 1]
        for j, cb in enumerate(b):
            cost = 0 if ca == cb else 1
            cur_row.append(
                min(
                    cur_row[j] + 1,
                    prev_row[j + 1] + 1,
                    prev_row[j] + cost,
                )
            )
        prev_row = cur_row
    return prev_row[-1]


def collapse_adjacent_repeated_phrases(text: str) -> str:
    words = _normalize_spaces(text).split()
    if not words:
        return ""
    out: list[str] = []
    i = 0
    while i < len(words):
        repeated = False
        max_span = min(6, (len(words) - i) // 2)
        for span in range(max_span, 0, -1):
            left = [w.lower() for w in words[i : i + span]]
            right = [w.lower() for w in words[i + span : i + span * 2]]
            if left == right:
                out.extend(words[i : i + span])
                i += span * 2
                repeated = True
                break
        if not repeated:
            out.append(words[i])
            i += 1
    return _normalize_spaces(" ".join(out))


def collapse_repeated_tail_phrase(text: str) -> str:
    words = _normalize_spaces(text).split()
    for span in range(min(8, len(words) // 2), 1, -1):
        if [w.lower() for w in words[-span:]] == [w.lower() for w in words[-span * 2 : -span]]:
            return _normalize_spaces(" ".join(words[:-span]))
    return _normalize_spaces(text)


def dedupe_repeated_clauses(text: str) -> str:
    clauses = [c.strip() for c in re.split(r"([,;.!?])", text)]
    rebuilt: list[str] = []
    seen: set[str] = set()
    pending = ""
    for part in clauses:
        if part in {",", ";", ".", "!", "?"}:
            pending += part
            key = re.sub(r"\W+", " ", pending.lower()).strip()
            if key and not any(key.startswith(old) or old.startswith(key) for old in seen):
                rebuilt.append(pending.strip())
                seen.add(key)
            pending = ""
        else:
            pending = part.strip()
    if pending:
        key = re.sub(r"\W+", " ", pending.lower()).strip()
        if key and not any(key.startswith(old) or old.startswith(key) for old in seen):
            rebuilt.append(pending)
    if not rebuilt:
        return _normalize_spaces(text)
    return _normalize_spaces(", ".join(s.strip(" ,") for s in rebuilt if s.strip(" ,")))


def _opening_key(text: str) -> str:
    first = text.split(",", 1)[0].strip().lower()
    return _normalize_spaces(first)


def remove_repeated_opening(current: str, previous_narrations: list[str] | None = None) -> str:
    current = _normalize_spaces(current)
    if not current or not previous_narrations or "," not in current:
        return current
    key = _opening_key(current)
    if any(key.startswith(item) for item in _WHITELIST_OPENINGS):
        return current
    for prev in previous_narrations:
        if _opening_key(str(prev)) == key:
            return _normalize_spaces(current.split(",", 1)[1])
    return current


def trim_quoted_or_trailing_ocr(narration: str, ocr_text: str | None = None) -> str:
    text = _normalize_spaces(narration)
    ocr = _normalize_spaces(str(ocr_text or "")).strip(' "“”')
    if not text or not ocr:
        return text
    text = re.sub(rf'[:：]\s*["“]?{re.escape(ocr)}["”]?\s*$', "", text, flags=re.IGNORECASE).strip()
    text = re.sub(rf'["“]{re.escape(ocr)}["”]\s*$', "", text, flags=re.IGNORECASE).strip()
    if text.lower().endswith(ocr.lower()):
        text = text[: -len(ocr)].rstrip(' :：,"“”')
    return _normalize_spaces(text)


def should_reduce_lead_to_minimal(
    narration: str,
    ocr_text: str | None = None,
    *,
    overlap_threshold: float = 0.58,
    max_unique_tokens: int = 2,
) -> bool:
    """True when the lead clause overlaps too much with the OCR quote.

    The lead is the part before the first comma. If it shares more than
    ``overlap_threshold`` of its tokens with the OCR text and adds at most
    ``max_unique_tokens`` unique words, the lead is paraphrasing the OCR
    and should be replaced with a minimal speech lead.
    """
    if not narration or not ocr_text or "," not in narration:
        return False
    lead = narration.split(",", 1)[0].strip()
    if not lead:
        return False
    lead_tokens = set(lead.lower().split())
    ocr_tokens = set(str(ocr_text).lower().split())
    if not lead_tokens:
        return False
    overlap = len(lead_tokens & ocr_tokens) / len(lead_tokens)
    unique = len(lead_tokens - ocr_tokens)
    return overlap >= overlap_threshold and unique <= max_unique_tokens


def compress_review_lead_against_ocr(
    narration: str,
    ocr_text: str | None = None,
    *,
    overlap_threshold: float = 0.58,
    max_unique_tokens: int = 2,
) -> str:
    """Drop the lead clause when it merely paraphrases the OCR text."""
    if not should_reduce_lead_to_minimal(
        narration,
        ocr_text,
        overlap_threshold=overlap_threshold,
        max_unique_tokens=max_unique_tokens,
    ):
        return narration
    rest = narration.split(",", 1)[1].strip()
    return _normalize_spaces(rest) if rest else narration


def find_closest_known_name(
    raw_name: str,
    known_names: list[str],
    *,
    max_levenshtein: int = 2,
    min_similarity: float = 0.6,
) -> str | None:
    """Return the closest known name within Levenshtein + similarity bounds.

    Lowered ``min_similarity`` (0.6) is intentional — Vietnamese full names
    in OCR drift by 1-2 characters and per-token overlap stays low because
    most tokens are 3-4 characters. The Levenshtein cap keeps false positives
    in check.
    """
    if not raw_name or not known_names:
        return None

    raw = raw_name.lower().strip()
    if not raw:
        return None

    for known in known_names:
        candidate = (known or "").strip()
        if not candidate:
            continue
        if _levenshtein(raw, candidate.lower()) <= max_levenshtein:
            if similarity_score(raw, candidate.lower()) >= min_similarity:
                return candidate
    return None


def repair_text_with_known_names(text: str, known_names: list[str]) -> str:
    """Replace fuzzy name matches in ``text`` with the closest known name.

    Tries multi-token windows (up to 4 words) so multi-word names like
    "Trưởng lão Hắc" can survive OCR drift. Falls back to single-token
    fuzzy matching for simpler drifts ("Lâm Phon" → "Lâm Phong").
    """
    if not text or not known_names:
        return text

    tokens = text.split()
    if not tokens:
        return text

    max_known_words = max(len(name.split()) for name in known_names if name) or 1
    max_window = min(max(max_known_words, 2), 4)

    repaired_tokens: list[str | None] = list(tokens)
    consumed = [False] * len(tokens)

    # Match longest windows first so "Trưởng lão Hắc" wins over "Hắc".
    for window in range(min(max_window, len(tokens)), 0, -1):
        for start in range(0, len(tokens) - window + 1):
            if any(consumed[start : start + window]):
                continue
            candidate = " ".join(tokens[start : start + window])
            stripped = re.sub(r"^[^\wÀ-ỹ]+|[^\wÀ-ỹ]+$", "", candidate)
            if not stripped:
                continue
            closest = find_closest_known_name(stripped, known_names)
            if closest and closest.lower() != stripped.lower():
                repaired_tokens[start] = candidate.replace(stripped, closest)
                for offset in range(start + 1, start + window):
                    repaired_tokens[offset] = None
                for offset in range(start, start + window):
                    consumed[offset] = True

    return " ".join(t for t in repaired_tokens if t is not None)


def enforce_name_memory(
    narration: str,
    manual_identity_corrections: dict[str, str] | None = None,
    known_names: list[str] | None = None,
) -> str:
    """Apply user-locked name corrections and OCR name fuzzy repair."""
    if not narration:
        return ""

    text = narration
    if manual_identity_corrections:
        for old, new in manual_identity_corrections.items():
            if not old or not new:
                continue
            text = re.sub(re.escape(old), new, text, flags=re.IGNORECASE)

    if known_names:
        text = repair_text_with_known_names(text, known_names)

    return text


def apply_anti_repeat_guard(
    narration: str,
    *,
    previous_narrations: list[str] | None = None,
    ocr_text: str | None = None,
    max_words: int = 32,
    manual_identity_corrections: dict[str, str] | None = None,
    known_names: list[str] | None = None,
) -> str:
    text = _normalize_spaces(narration)
    if not text:
        return ""

    text = enforce_name_memory(text, manual_identity_corrections, known_names)
    text = compress_review_lead_against_ocr(text, ocr_text)
    text = trim_quoted_or_trailing_ocr(text, ocr_text)
    text = remove_repeated_opening(text, previous_narrations)
    text = collapse_adjacent_repeated_phrases(text)
    text = collapse_repeated_tail_phrase(text)
    text = dedupe_repeated_clauses(text)

    words = text.split()
    if max_words > 0 and len(words) > max_words:
        text = " ".join(words[:max_words]).rstrip(" ,.;:!")
    return _normalize_spaces(text)
