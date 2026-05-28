"""Text normalization helpers for OCR cleanup and similarity scoring.

Ported from the legacy narration-pipeline.js so post-processing in the
streaming pipeline matches the proven heuristics from app cũ.
"""

from __future__ import annotations

import re

# Common OCR noise tokens that should be replaced by their meaning. Matched
# case-insensitively so transcripts like "khụ khụ" or "Khụ Khụ" both map.
NOISE_TOKEN_MAP: dict[str, str] = {
    "khụ khụ": "ho sặc",
    "hộc hộc": "thở dốc",
    "hộc": "thở dốc",
    "haha": "cười lớn",
    "ha ha": "cười lớn",
    "hihi": "cười khẽ",
    "hi hi": "cười khẽ",
    "hehe": "cười khẽ",
    "he he": "cười khẽ",
}


def normalize_ocr_text(text: str) -> str:
    """Clean up OCR noise tokens, stutters and repeated whitespace.

    Returns an empty string when input is empty or non-string.
    """
    if not isinstance(text, str) or not text.strip():
        return ""

    cleaned = text.strip()
    for noise, replacement in NOISE_TOKEN_MAP.items():
        cleaned = re.compile(re.escape(noise), re.IGNORECASE).sub(replacement, cleaned)

    # Collapse single-character stutter like "t-t-t" → "t".
    cleaned = re.sub(r"\b(\w)(?:[-\s]\1){2,}\b", r"\1", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def similarity_score(text_a: str, text_b: str) -> float:
    """Hybrid similarity score: 0.72 × token-overlap + 0.28 × char bigram.

    Returns 0.0 for empty / missing inputs. Bounded to [0, 1].
    """
    if not text_a or not text_b:
        return 0.0

    a = text_a.lower()
    b = text_b.lower()

    tokens_a = set(a.split())
    tokens_b = set(b.split())
    if tokens_a and tokens_b:
        overlap = len(tokens_a & tokens_b) / max(len(tokens_a), len(tokens_b))
    else:
        overlap = 0.0

    bigrams_a = {a[i : i + 2] for i in range(max(0, len(a) - 1))}
    bigrams_b = {b[i : i + 2] for i in range(max(0, len(b) - 1))}
    if bigrams_a and bigrams_b:
        union = bigrams_a | bigrams_b
        char_sim = len(bigrams_a & bigrams_b) / len(union) if union else 0.0
    else:
        char_sim = 0.0

    return overlap * 0.72 + char_sim * 0.28


def remove_duplicate_segments(text: str, threshold: float = 0.86) -> str:
    """Drop adjacent sentence segments whose similarity ≥ threshold."""
    if not isinstance(text, str) or not text.strip():
        return ""

    segments = re.split(r"(?<=[.!?…])\s+", text.strip())
    if len(segments) <= 1:
        return text.strip()

    kept: list[str] = [segments[0].strip()]
    for raw in segments[1:]:
        seg = raw.strip()
        if not seg:
            continue
        if similarity_score(kept[-1], seg) >= threshold:
            continue
        kept.append(seg)
    return " ".join(kept)


_OCR_TYPE_PATTERNS: dict[str, str] = {
    "sound_effect": r"\b(?:ầm|đùng|rầm|xoẹt|vèo|uỳnh|đoàng|rắc|soàn soạt|rẹt|bùm|bang)\b",
    "thought": r"\b(?:nghĩ|thầm nghĩ|tự nghĩ|tự hỏi|trong đầu|trong lòng)\b",
    "reaction": r"\b(?:nhìn|thấy|nghe|cảm thấy|nhận ra|chợt|sững)\b",
    "dialogue": r"\b(?:nói|bảo|hỏi|kêu|thét|gào|thì thầm|đáp|lẩm bẩm|gằn giọng)\b",
}


def classify_ocr_type(text: str, visual_event_hint: str = "") -> str:
    """Heuristic OCR classifier — returns one of dialogue/thought/reaction/silence/sound_effect."""
    if not isinstance(text, str) or not text.strip():
        return "silence"

    lowered = text.lower()
    for kind, pattern in _OCR_TYPE_PATTERNS.items():
        if re.search(pattern, lowered):
            return kind

    # All-caps short string is most likely an onomatopoeia / SFX.
    stripped = text.strip()
    if stripped == stripped.upper() and len(stripped) <= 12:
        return "sound_effect"

    return "dialogue"
