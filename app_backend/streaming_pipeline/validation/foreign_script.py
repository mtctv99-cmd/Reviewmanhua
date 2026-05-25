"""Shared foreign-script (Han / Hangul / Kana) scrubbing helpers.

Pool_V output, Pool_S registry, and Pool_W narration validation all
need to reject or sanitise raw CJK characters that occasionally leak
from the panel into model responses. Centralising the ranges + helpers
here keeps every pool aligned.
"""

from __future__ import annotations

import re

# Han / Hangul / Kana / Cyrillic / CJK extension ranges. The Writer
# pipeline is Vietnamese-only, so any of these characters in narrative
# output is a leak we want to scrub.
FOREIGN_SCRIPT_RANGES: list[tuple[int, int]] = [
    (0x0400, 0x04FF),   # Cyrillic (e.g. взгляд leaking from Russian source)
    (0x3040, 0x30FF),   # Hiragana + Katakana
    (0x3400, 0x4DBF),   # CJK Extension A
    (0x4E00, 0x9FFF),   # CJK Unified Ideographs
    (0xAC00, 0xD7AF),   # Hangul Syllables
    (0xF900, 0xFAFF),   # CJK Compatibility Ideographs
]

_CHAR_CLASS = "[" + "".join(
    f"\\u{lo:04x}-\\u{hi:04x}" for lo, hi in FOREIGN_SCRIPT_RANGES
) + "]"

FOREIGN_SCRIPT_RE = re.compile(_CHAR_CLASS)
_FOREIGN_RUN_RE = re.compile(_CHAR_CLASS + "+")


def has_foreign_script(value: object) -> bool:
    """Return True if ``value`` is a string containing any CJK character."""
    if not isinstance(value, str):
        return False
    return bool(FOREIGN_SCRIPT_RE.search(value))


def scrub_foreign_script(value: object, replacement: str = "hắn") -> str:
    """Replace runs of foreign script with ``replacement``.

    Default replacement ``"hắn"`` works for narrative fields where the
    Writer needs a neutral pronoun. For identifier-like fields (display
    names, descriptors) callers should pass an empty string and then
    fall back to a default value if the result is empty.
    """
    if not isinstance(value, str):
        return ""
    cleaned = _FOREIGN_RUN_RE.sub(replacement, value)
    return re.sub(r"\s+", " ", cleaned).strip()
