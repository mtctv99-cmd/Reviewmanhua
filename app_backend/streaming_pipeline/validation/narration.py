"""Narration validation for Pool_W responses."""

from __future__ import annotations

import re

FORBIDDEN_TOKENS: list[str] = [
    "nhân vật chính",
    "nam chính",
    "nữ chính",
    "OCR",
    "Frame",
    "khung hình",
    "trong ảnh",
]

MAX_NARRATION_LENGTH: int = 400

# Same script ranges as the Evidence-side scrub (Han / Hangul / Kana /
# CJK extensions). Writer occasionally echoes raw character names from
# the panel even though Evidence already scrubbed them out — reject
# those so the retry path can ask for a Vietnamese rewrite.
_FOREIGN_SCRIPT_RANGES: list[tuple[int, int]] = [
    (0x3040, 0x30FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xAC00, 0xD7AF),
    (0xF900, 0xFAFF),
]
_FOREIGN_SCRIPT_RE = re.compile(
    "[" + "".join(f"\\u{lo:04x}-\\u{hi:04x}" for lo, hi in _FOREIGN_SCRIPT_RANGES) + "]"
)


def validate_narration(text: str) -> bool:
    """Validate a narration string from Pool_W.

    A narration is valid if and only if:
        - It is non-empty after stripping whitespace.
        - It does not exceed MAX_NARRATION_LENGTH (200) characters.
        - It does not contain any of the FORBIDDEN_TOKENS (case-insensitive).
        - It does not contain raw Han / Hangul / Kana characters.

    Args:
        text: The narration text to validate.

    Returns:
        True if the narration passes all checks, False otherwise.
    """
    if not text or not text.strip():
        return False

    if len(text) > MAX_NARRATION_LENGTH:
        return False

    text_lower = text.lower()
    for token in FORBIDDEN_TOKENS:
        if token.lower() in text_lower:
            return False

    if _FOREIGN_SCRIPT_RE.search(text):
        return False

    return True
