"""Foreign-script scrubbing + JSON extraction helpers + image/data-URL utilities for the narration engine.

Standalone copy of the proven streaming_pipeline helpers so the agent
engine carries no dependency on the old V->S->W package (which is deleted
at Stage 6). Vision/Writer/Critic all narrate in Vietnamese, so any raw
Han / Hangul / Kana / Cyrillic in model output is a leak to scrub.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger("MKStudio.Narration.TextUtils")

# Han / Hangul / Kana / Cyrillic / CJK extension ranges.
_FOREIGN_SCRIPT_RANGES: list[tuple[int, int]] = [
    (0x0400, 0x04FF),  # Cyrillic
    (0x3040, 0x30FF),  # Hiragana + Katakana
    (0x3400, 0x4DBF),  # CJK Extension A
    (0x4E00, 0x9FFF),  # CJK Unified Ideographs
    (0xAC00, 0xD7AF),  # Hangul Syllables
    (0xF900, 0xFAFF),  # CJK Compatibility Ideographs
]

_CHAR_CLASS = "[" + "".join(f"\\u{lo:04x}-\\u{hi:04x}" for lo, hi in _FOREIGN_SCRIPT_RANGES) + "]"

FOREIGN_SCRIPT_RE = re.compile(_CHAR_CLASS)
_FOREIGN_RUN_RE = re.compile(_CHAR_CLASS + "+")

# Strip a leading ``JSON`` / ``Output:`` style label some models prepend.
_JSON_PREFIX_RE = re.compile(r"^\s*(?:JSON|json|Output|Response|Result)\s*:?\s*\n", re.IGNORECASE)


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
    fences, then extracts the first balanced ``{...}`` block, then runs a
    lenient repair that escapes unescaped inner quotes inside string values
    (a common Vision/Writer failure when the source text itself contains
    Vietnamese quotation marks). Returns an empty dict when nothing
    parseable is found.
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
        cleaned = cleaned[prefix.end() :]
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        lines = lines[1:-1] if lines and lines[-1].strip() == "```" else lines[1:]
        cleaned = "\n".join(lines)

    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else {}
    except (json.JSONDecodeError, ValueError):
        pass

    # Try to extract the first balanced ``{...}`` block. We intentionally
    # treat any ``"`` inside a string region as terminating only when the
    # next non-whitespace char looks like a JSON delimiter; otherwise we
    # escape it. This handles model outputs that quote Vietnamese phrases
    # like "Bất Tử Vương" inside a "text" field without escaping.
    start = cleaned.find("{")
    if start < 0:
        return {}
    repaired = _extract_balanced_object_with_repair(cleaned, start)
    if repaired is None:
        return {}
    try:
        obj = json.loads(repaired)
        return obj if isinstance(obj, dict) else {}
    except (json.JSONDecodeError, ValueError):
        # Drop-stray-quote can leave double commas / trailing commas; smooth
        # them out and try one more time before giving up.
        smoothed = _smooth_json_commas(repaired)
        try:
            obj = json.loads(smoothed)
            return obj if isinstance(obj, dict) else {}
        except (json.JSONDecodeError, ValueError):
            return {}


def _smooth_json_commas(text: str) -> str:
    """Collapse ``,,`` runs into ``,`` and remove trailing commas before ``]``
    or ``}``. Runs only on JSON that already failed strict parsing — safe to
    apply because our extractor never produces these constructs deliberately.
    """
    # ``,,`` -> ``,`` (with possible whitespace between).
    smoothed = re.sub(r",(\s*,)+", ",", text)
    # Trailing commas before a closing bracket/brace.
    smoothed = re.sub(r",(\s*[\]}])", r"\1", smoothed)
    return smoothed


def _extract_balanced_object_with_repair(src: str, start: int) -> str | None:
    """Walk a JSON-ish string and emit the first balanced ``{...}`` block,
    repairing two common Vision/Writer JSON failures:

    1. Unescaped ``"`` *inside* a string value (e.g. ``"text": "...\"abc\""``
       written as ``"text": "..."abc""``). Detected by peeking past the
       quote — if the next non-whitespace char is not a JSON delimiter
       (``,``, ``}``, ``]``, ``:``), we escape the quote and keep going.
    2. Stray ``"`` *outside* a string that points straight at a closing
       ``]``/``}`` (e.g. ``"...","\n      ]``). The quote is dropped
       because admitting it would open a fresh string spanning a newline,
       producing an "Invalid control character" once we hand the result
       back to ``json.loads``.
    """
    out: list[str] = []
    i = start
    n = len(src)
    if start >= n or src[start] != "{":
        return None
    depth = 0
    in_string = False
    escape = False
    while i < n:
        ch = src[i]
        if in_string:
            out.append(ch)
            if escape:
                escape = False
                i += 1
                continue
            if ch == "\\":
                escape = True
                i += 1
                continue
            if ch == '"':
                # Decide: is this really the end of the string?
                j = i + 1
                while j < n and src[j] in " \t\r\n":
                    j += 1
                next_char = src[j] if j < n else ""
                if next_char in {",", "}", "]", ":"}:
                    in_string = False
                else:
                    # Stray inner quote — escape it.
                    out[-1] = '\\"'
            i += 1
            continue
        # Outside strings.
        if ch == '"':
            # Lookahead — does the quote really open a new string, or is it
            # a stray quote left dangling between a value and the closer?
            j = i + 1
            while j < n and src[j] in " \t\r\n":
                j += 1
            next_char = src[j] if j < n else ""
            if next_char in {"]", "}", ","}:
                # Stray quote leading nowhere — drop it.
                i += 1
                continue
            in_string = True
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return "".join(out)
        i += 1
    return None


def vi_num_to_words(n: int) -> str:
    if n == 0:
        return "không"

    units = ["", "nghìn", "triệu", "tỷ"]
    digits = ["không", "một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín"]

    def read_three_digits(num: int, show_hundred: bool) -> str:
        h = num // 100
        t = (num % 100) // 10
        u = num % 10

        parts = []
        if h > 0 or show_hundred:
            parts.append(digits[h] + " trăm")

        if t > 0:
            if t == 1:
                parts.append("mười")
            else:
                parts.append(digits[t] + " mươi")
        elif (h > 0 or show_hundred) and u > 0:
            parts.append("lẻ")

        if u > 0:
            if u == 1 and t > 1:
                parts.append("mốt")
            elif u == 5 and t > 0:
                parts.append("lăm")
            else:
                parts.append(digits[u])

        return " ".join(parts)

    groups = []
    temp = n
    while temp > 0:
        groups.append(temp % 1000)
        temp //= 1000

    result_parts = []
    for idx, val in enumerate(groups):
        if val == 0:
            if idx == 0 and len(groups) == 1:
                return "không"
            continue
        show_hundred = idx < len(groups) - 1
        group_str = read_three_digits(val, show_hundred)

        unit_idx = idx % 4
        unit = units[unit_idx]

        multi_ty = idx // 4
        if multi_ty > 0:
            unit = (unit + " " if unit else "") + " ".join(["tỷ"] * multi_ty)

        if group_str:
            result_parts.append(group_str + (f" {unit}" if unit else ""))

    result_parts.reverse()
    return " ".join(result_parts).strip()


def replace_numbers_in_text(text: str) -> str:
    def repl(match: re.Match) -> str:
        num_str = match.group(0)
        normalized = num_str
        if re.match(r"^\d{1,3}(?:[\.,]\d{3})+$", num_str):
            normalized = num_str.replace(".", "").replace(",", "")

        if "." in normalized or "," in normalized:
            parts = re.split(r"[\.,]", normalized, 1)
            if len(parts) == 2:
                try:
                    left = int(parts[0])
                    right = int(parts[1])
                    left_words = vi_num_to_words(left)
                    right_words = vi_num_to_words(right)
                    return f"{left_words} phẩy {right_words}"
                except ValueError:
                    pass

        try:
            val = int(normalized)
            return vi_num_to_words(val)
        except ValueError:
            return num_str

    return re.sub(r"\b\d+(?:[\.,]\d+)*\b", repl, text)


def pre_process_glossary(ocr_text: str, glossary: dict[str, str]) -> str:
    if not ocr_text or not glossary:
        return ocr_text

    # Cac dai tu nhan xung thong dung va tu ngan trong tieng Viet de bi trung lap va gay gan sai nhan vat
    forbidden_words = {
        "y",
        "ta",
        "han",
        "nó",
        "ai",
        "gi",
        "anh",
        "co",
        "ong",
        "ba",
        "me",
        "cha",
        "con",
        "chi",
        "em",
        "chu",
        "bac",
        "thim",
        "mo",
        "cau",
        "to",
        "minh",
        "chung",
        "toi",
        "tao",
        "may",
        "ho",
        "do",
        "day",
        "nao",
        "sao",
        "the",
        "nay",
        "kia",
        "ay",
        "hắn",
        "cô",
        "gì",
        "chị",
        "bố",
        "mẹ",
    }

    sorted_keys = sorted(glossary.keys(), key=len, reverse=True)
    processed = ocr_text
    for key in sorted_keys:
        k_clean = key.strip()
        val = glossary[key]
        if not k_clean or not val.strip():
            continue

        # Bo qua cac alias qua ngan hoac nam trong danh sach cam dai tu tieng Viet
        if len(k_clean) < 2 or k_clean.lower() in forbidden_words:
            continue

        # Neu key co chu viet hoa (thuong la ten rieng), ta khop case-sensitive de tranh doi nham cac danh tu chung viet thuong
        has_upper = any(c.isupper() for c in k_clean)
        flags = 0 if has_upper else re.IGNORECASE

        # Khop nguyen tu bang cach dung ranh gioi tu ho tro Unicode tieng Viet (?<!\w) va (?!\w)
        pattern = re.compile(rf"(?<!\w){re.escape(k_clean)}(?!\w)", flags)
        processed = pattern.sub(val, processed)
    return processed


def build_image_data_url(frame_path: str, max_dim: int = 1600, quality: int = 92) -> str | None:
    """Read image file, compress to WebP max_dim/quality, return base64 data URI.

    Used by V4 detector agent to inline frame images into LLM calls.
    Compression keeps vision text/OCR readable while reducing payload size.
    """
    if not frame_path:
        return None
    path = Path(frame_path)
    if not (path.exists() and path.is_file()):
        return frame_path
    try:
        from PIL import Image

        img = Image.open(path)
        # Resize if larger than max_dim (maintain aspect ratio)
        if max(img.size) > max_dim:
            ratio = max_dim / max(img.size)
            new_size = (int(img.width * ratio), int(img.height * ratio))
            img = img.resize(new_size, Image.LANCZOS)
        # Save as WebP to bytes
        buf = io.BytesIO()
        img.save(buf, format="WEBP", quality=quality, optimize=True)
        data = buf.getvalue()
    except ImportError:
        # PIL not available — fallback to raw bytes
        data = path.read_bytes()
    except Exception as exc:
        logger.warning("build_image_data_url.compress_failed path=%s err=%s", frame_path, exc)
        try:
            data = path.read_bytes()
        except OSError as exc2:
            logger.warning("build_image_data_url.read_failed path=%s err=%s", frame_path, exc2)
            return None
    mime = "image/webp"
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"
