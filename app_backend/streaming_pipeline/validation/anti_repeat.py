"""Anti-repeat guards for generated narration text."""

from __future__ import annotations

import re

_WHITELIST_OPENINGS = (
    "lúc này",
    "đúng lúc ấy",
    "sau lời ấy",
    "vừa nghe tới đây",
)


def _normalize_spaces(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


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


def apply_anti_repeat_guard(
    narration: str,
    *,
    previous_narrations: list[str] | None = None,
    ocr_text: str | None = None,
    max_words: int = 32,
) -> str:
    text = _normalize_spaces(narration)
    if not text:
        return ""
    text = trim_quoted_or_trailing_ocr(text, ocr_text)
    text = remove_repeated_opening(text, previous_narrations)
    text = collapse_adjacent_repeated_phrases(text)
    text = collapse_repeated_tail_phrase(text)
    text = dedupe_repeated_clauses(text)
    words = text.split()
    if max_words > 0 and len(words) > max_words:
        text = " ".join(words[:max_words]).rstrip(" ,.;:!")
    return _normalize_spaces(text)
