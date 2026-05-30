"""Foreign-script scrubbing + JSON extraction helpers for the narration engine.

Standalone copy of the proven streaming_pipeline helpers so the agent
engine carries no dependency on the old V->S->W package (which is deleted
at Stage 6). Vision/Writer/Critic all narrate in Vietnamese, so any raw
Han / Hangul / Kana / Cyrillic in model output is a leak to scrub.
"""

from __future__ import annotations

import json
import re
from typing import Any

# Han / Hangul / Kana / Cyrillic / CJK extension ranges.
_FOREIGN_SCRIPT_RANGES: list[tuple[int, int]] = [
    (0x0400, 0x04FF),   # Cyrillic
    (0x3040, 0x30FF),   # Hiragana + Katakana
    (0x3400, 0x4DBF),   # CJK Extension A
    (0x4E00, 0x9FFF),   # CJK Unified Ideographs
    (0xAC00, 0xD7AF),   # Hangul Syllables
    (0xF900, 0xFAFF),   # CJK Compatibility Ideographs
]

_CHAR_CLASS = "[" + "".join(
    f"\\u{lo:04x}-\\u{hi:04x}" for lo, hi in _FOREIGN_SCRIPT_RANGES
) + "]"

FOREIGN_SCRIPT_RE = re.compile(_CHAR_CLASS)
_FOREIGN_RUN_RE = re.compile(_CHAR_CLASS + "+")

# Strip a leading ``JSON`` / ``Output:`` style label some models prepend.
_JSON_PREFIX_RE = re.compile(
    r"^\s*(?:JSON|json|Output|Response|Result)\s*:?\s*\n", re.IGNORECASE
)


def has_foreign_script(value: object) -> bool:
    """Return True if ``value`` is a string containing any foreign-script char."""
    if not isinstance(value, str):
        return False
    return bool(FOREIGN_SCRIPT_RE.search(value))


def scrub_foreign_script(value: object, replacement: str = "hắn") -> str:
    """Replace runs of foreign script with ``replacement`` and squeeze spaces.

    Default ``"hắn"`` suits narrative fields needing a neutral pronoun. For
    identifier-like fields pass ``""`` and fall back to a default if empty.
    """
    if not isinstance(value, str):
        return ""
    cleaned = _FOREIGN_RUN_RE.sub(replacement, value)
    return re.sub(r"\s+", " ", cleaned).strip()


def parse_json_object(text: str) -> dict[str, Any]:
    """Best-effort parse of a model reply into a dict.

    Tries plain ``json.loads``, then strips a leading label / markdown
    fences, then extracts the first balanced ``{...}`` block. Returns an
    empty dict when nothing parseable is found.
    """
    t = (text or "").strip()
    if not t:
        return {}

    # Fast path.
    try:
        obj = json.loads(t)
        return obj if isinstance(obj, dict) else {}
    except (json.JSONDecodeError, ValueError):
        pass

    cleaned = t
    prefix = _JSON_PREFIX_RE.match(cleaned)
    if prefix:
        cleaned = cleaned[prefix.end():]
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        lines = lines[1:-1] if lines and lines[-1].strip() == "```" else lines[1:]
        cleaned = "\n".join(lines)

    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else {}
    except (json.JSONDecodeError, ValueError):
        pass

    # Last resort: first balanced {...} block.
    start = cleaned.find("{")
    if start < 0:
        return {}
    depth = 0
    in_string = False
    escape = False
    for idx in range(start, len(cleaned)):
        ch = cleaned[idx]
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    obj = json.loads(cleaned[start: idx + 1])
                    return obj if isinstance(obj, dict) else {}
                except (json.JSONDecodeError, ValueError):
                    return {}
    return {}
