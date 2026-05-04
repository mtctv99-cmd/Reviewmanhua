"""
_text_utils.py — Pure helper functions cho text processing.

Không có dependency vào AI client hay project manager.
Tất cả functions đều stateless và có thể test độc lập.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _ascii_fold(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _safe_confidence(value: Any) -> float:
    if isinstance(value, (int, float)):
        number = float(value)
        return number / 100.0 if number > 1 else max(0.0, min(1.0, number))
    raw = _safe_text(value).replace(",", ".")
    if not raw:
        return 0.0
    if raw.endswith("%"):
        raw = raw[:-1].strip()
        try:
            return max(0.0, min(1.0, float(raw) / 100.0))
        except ValueError:
            return 0.0
    match = re.search(r"-?\d+(?:\.\d+)?", raw)
    if not match:
        return 0.0
    try:
        number = float(match.group(0))
    except ValueError:
        return 0.0
    return number / 100.0 if number > 1 else max(0.0, min(1.0, number))


def _safe_weight(value: Any, default: int = 1) -> int:
    try:
        number = int(float(str(value).replace(",", ".")))
    except (TypeError, ValueError):
        number = int(default)
    return max(1, min(5, number))


def _normalize_emotional_tone(value: Any) -> str:
    tone = _safe_text(value).lower()
    aliases = {
        "shock": "shocked",
        "rage": "angry",
        "fear": "fear",
        "scared": "fear",
        "calm": "neutral",
    }
    tone = aliases.get(tone, tone)
    if tone not in {"neutral", "tense", "angry", "shocked", "sad", "fear"}:
        return "neutral"
    return tone


def _proper_name_translation_policy() -> dict[str, Any]:
    return {
        "summary": (
            "Tên tiếng Anh/Latin giữ nguyên dạng gốc. Tên không phải tiếng Anh "
            "(Trung/Hàn/Nhật/CJK...) chuyển sang Hán Việt sát nghĩa/âm Hán Việt khi có thể. "
            "Không phiên âm kiểu Việt hóa âm đọc."
        ),
        "rules": [
            "Tên tiếng Anh/Latin giữ nguyên: Griffin, Arthur, Kang Han-soo.",
            "Không viết phiên âm âm đọc kiểu Gờ-rip-phin, A-thơ, Khang Han-su nếu tên gốc là tiếng Anh/Latin.",
            "Tên Trung/Hán tự chuyển sang Hán Việt chuẩn và giữ ổn định giữa các frame.",
            "Tên Hàn/Nhật nếu có dạng Hán tự/Sino reading thì dùng Hán Việt; nếu chỉ có Latin chính thức thì giữ Latin.",
            "Nếu project context/character registry đã khai báo tên Việt/Hán Việt thì ưu tiên đúng khai báo đó.",
            "Không tự chế tên riêng mới khi ảnh/OCR/context chưa xác nhận.",
        ],
        "examples": {
            "keep_english": ["Griffin", "Arthur", "Kang Han-soo"],
            "avoid_phonetic_vietnamese": ["Gờ-rip-phin", "A-thơ", "Khang Han-su"],
            "han_viet_style": ["Giang Thái Hằng", "Tử Linh Thuật", "Bất Tử Vương"],
        },
    }


# JSON helpers


def _json_loads_safe(text: str, default: Any) -> Any:
    raw = (text or "").strip()
    if not raw:
        return default

    # Strip <think>...</think> blocks from reasoning models
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()

    def _escape_string_controls(value: str) -> str:
        fixed: list[str] = []
        in_string = False
        escaped = False
        for ch in value:
            if escaped:
                fixed.append(ch)
                escaped = False
                continue
            if ch == "\\":
                fixed.append(ch)
                escaped = in_string
                continue
            if ch == '"':
                fixed.append(ch)
                in_string = not in_string
                continue
            if in_string and ch in "\r\n\t":
                fixed.append({"\r": "\\r", "\n": "\\n", "\t": "\\t"}[ch])
                continue
            fixed.append(ch)
        return "".join(fixed)

    def _decode_first_json(value: str) -> Any:
        chunk = (value or "").strip()
        if not chunk:
            raise ValueError("empty json")
        decoder = json.JSONDecoder()
        try:
            return json.loads(chunk)
        except Exception:
            obj, _end = decoder.raw_decode(chunk.lstrip())
            return obj

    candidates = [raw]
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw, re.IGNORECASE)
    if fence:
        candidates.append(fence.group(1).strip())
    for opener in ("{", "["):
        start = raw.find(opener)
        if start >= 0:
            candidates.append(raw[start:].lstrip())
    for candidate in candidates:
        for variant in (candidate, _escape_string_controls(candidate)):
            try:
                return _decode_first_json(variant)
            except Exception:
                continue
    return default


def _json_text_looks_truncated(text: str, finish_reason: str = "") -> bool:
    raw = (text or "").strip()
    reason = _safe_text(finish_reason).lower()
    if reason in {"length", "max_tokens", "token_limit"}:
        return True
    if not raw:
        return False
    if raw.startswith("```") and "```" not in raw[3:]:
        return True
    if raw.startswith("{") and not raw.endswith("}"):
        return True
    if raw.startswith("[") and not raw.endswith("]"):
        return True
    first_object = raw.find("{")
    if first_object >= 0 and not raw[first_object:].rstrip().endswith("}"):
        return True
    return False


def _decode_jsonish_string(encoded: str) -> str:
    candidate = (encoded or "").replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
    candidate = re.sub(r"\\u[0-9a-fA-F]{0,3}$", "", candidate)
    candidate = re.sub(r"\\[xuU]?$", "", candidate)
    try:
        return _safe_text(json.loads(f'"{candidate}"'))
    except Exception:
        return _safe_text(
            encoded.replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\r", "\r")
            .replace("\\t", "\t")
            .rstrip("\\")
        )


def _extract_json_string_field(text: str, field: str) -> str:
    raw = _safe_text(text)
    if not raw or not field:
        return ""
    match = re.search(rf'"{re.escape(field)}"\s*:\s*"', raw)
    if not match:
        return ""
    index = match.end()
    chunks: list[str] = []
    escaped = False
    while index < len(raw):
        char = raw[index]
        if escaped:
            chunks.append("\\" + char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"':
            return _decode_jsonish_string("".join(chunks))
        else:
            chunks.append(char)
        index += 1
    return _decode_jsonish_string("".join(chunks))


def _salvage_partial_json_object(text: str) -> dict[str, Any] | None:
    raw = _safe_text(text)
    if not raw:
        return None

    narration_text = _extract_json_string_field(raw, "narration_text")
    if narration_text:
        return {
            "narration_text": narration_text,
            "composition_mode": _extract_json_string_field(raw, "composition_mode")
            or "narration_only",
            "chapter_line": _extract_json_string_field(raw, "chapter_line") or narration_text,
            "episodic_fact": _extract_json_string_field(raw, "episodic_fact") or narration_text,
            "recap_intent": _extract_json_string_field(raw, "recap_intent"),
            "rhythm_actual": _extract_json_string_field(raw, "rhythm_actual") or "short_impact",
            "selected_text_extracts": [],
            "character_reference_policy": "partial_json_salvage",
            "char_names_used": [],
            "tts_risk_flags": ["partial_json_salvage"],
            "style_notes": "partial_json_salvage",
            "_partial_json_salvage": True,
        }

    visual_reading = _extract_json_string_field(raw, "visual_reading")
    if visual_reading:
        return {
            "visual_reading": visual_reading,
            "panel_walkthrough": [],
            "visual_entities": [],
            "story_interpretation": {
                "what_is_happening": _extract_json_string_field(raw, "what_is_happening"),
                "focus": _extract_json_string_field(raw, "focus"),
                "main_visible": False,
                "main_confidence": 0.0,
                "confidence": 0.35,
                "do_not_assume": ["partial_json_salvage"],
            },
            "_partial_json_salvage": True,
        }

    visual_summary = _extract_json_string_field(raw, "visual_summary")
    if visual_summary:
        scene = _extract_json_string_field(raw, "scene")
        key_event = _extract_json_string_field(raw, "key_event") or visual_summary
        return {
            "visual_summary": visual_summary,
            "scene": scene,
            "key_event": key_event,
            "focus_entity": {
                "label": _extract_json_string_field(raw, "focus") or scene or "khung hinh hien tai",
                "entity_type": "unknown",
                "is_human_character": False,
                "is_main_candidate": False,
            },
            "characters_present": [],
            "visual_entities": [],
            "frame_weight": "normal",
            "confidence": 0.66,
            "do_not_assume": ["partial_json_salvage"],
            "uncertainty_notes": ["partial_json_salvage"],
            "_partial_json_salvage": True,
        }

    tts_text = _extract_json_string_field(raw, "text")
    if tts_text:
        return {
            "text": tts_text,
            "notes": "partial_json_salvage",
            "_partial_json_salvage": True,
        }

    return None


def _assistant_content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, dict):
        for key in ("text", "output_text", "content"):
            if key in content:
                nested = _assistant_content_to_text(content.get(key))
                if nested:
                    return nested
        try:
            return json.dumps(content, ensure_ascii=False)
        except Exception:
            return str(content or "").strip()
    if isinstance(content, list):
        chunks: list[str] = []
        for item in content:
            chunk = _assistant_content_to_text(item)
            if chunk:
                chunks.append(chunk)
        return "\n".join(chunks).strip()
    return str(content or "").strip()


# ── Character / text normalization ───────────────────────────────────────────


def _canonical_character_key(value: str) -> str:
    folded = _ascii_fold(_safe_text(value)).lower()
    return re.sub(r"[^a-z0-9]+", " ", folded).strip()


def _replace_case_insensitive(text: str, target: str, replacement: str) -> str:
    if not text or not target:
        return text
    pattern = re.compile(re.escape(target), re.IGNORECASE)
    return pattern.sub(replacement, text)


def _strip_story_text_labels(text: Any) -> str:
    value = _safe_text(text)
    if not value:
        return ""
    label_patterns = [
        r"^(?:text|story text|text truyện|nội dung truyện|chữ trong truyện|dòng chữ|"
        r"khung thoại(?: [^:]+)?|lời thoại|thoại)"
        r"(?:\s*\((?:dịch|đã dịch|dịch sang tiếng việt|tiếng việt)\))?\s*:\s*",
        r"^(?:phần chữ|phần thoại|phần dẫn truyện)\s*:\s*",
    ]
    changed = True
    while changed:
        changed = False
        for pattern in label_patterns:
            next_value = re.sub(pattern, "", value, flags=re.IGNORECASE).strip()
            if next_value != value:
                value = next_value
                changed = True
    value = value.strip(" -:;,.")
    value = re.sub(r"^['\"" "'']+|['\"" "'']+$", "", value).strip()
    return value


def _replace_meta_protagonist_reference(text: Any) -> str:
    value = _safe_text(text)
    if not value:
        return ""

    def replacement(match: re.Match[str]) -> str:
        raw = match.group(0)
        return "Main nhà ta" if raw[:1].isupper() else "main nhà ta"

    return re.sub(
        r"\b(?:nhân vật chính|nam chính|nữ chính|protagonist)\b",
        replacement,
        value,
        flags=re.IGNORECASE,
    )


def _naturalize_character_reference(text: Any) -> str:
    value = _safe_text(text)
    if not value:
        return ""
    replacements = [
        (r"\bngười đàn ông\s+trung niên\b", "người đàn ông"),
        (r"\bngười phụ nữ\s+trung niên\b", "người phụ nữ"),
        (r"\bnam\s+trung niên\b", "người đàn ông"),
        (r"\bnữ\s+trung niên\b", "người phụ nữ"),
        (r"\bngười\s+trung niên\b", "người đàn ông"),
        (r"\btrung niên\b", "người đàn ông"),
    ]
    for pattern, replacement in replacements:
        value = re.sub(
            pattern,
            lambda match, repl=replacement: (
                repl[:1].upper() + repl[1:] if match.group(0)[:1].isupper() else repl
            ),
            value,
            flags=re.IGNORECASE,
        )
    return re.sub(r"\s{2,}", " ", value).strip()


def _cleanup_final_vietnamese(text: str) -> str:
    value = _safe_text(text)
    value = re.sub(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+", "", value)
    value = _replace_meta_protagonist_reference(value)
    value = _naturalize_character_reference(value)
    value = re.sub(r"\s{2,}", " ", value).strip(" ,.;")
    if value and value[-1] not in ".!?":
        value = f"{value}."
    return value


def _prefer_thanh_nien_reference(text: Any) -> str:
    value = _safe_text(text)
    if not value:
        return ""
    specific_patterns = [
        (r"\bnhân vật nữ\b", "cô ta"),
        (r"\bnhân vật nam\b", "hắn ta"),
        (r"\bnhân vật già\b", "ông lão"),
        (r"\bnhân vật lớn tuổi\b", "ông lão"),
    ]
    for pattern, replacement in specific_patterns:
        value = re.sub(
            pattern,
            lambda match, repl=replacement: (
                repl[:1].upper() + repl[1:] if match.group(0)[:1].isupper() else repl
            ),
            value,
            flags=re.IGNORECASE,
        )
    patterns = [
        r"\bchàng trai\b",
        r"\bcậu trai\b",
        r"\bthiếu niên\b",
        r"\bnhân vật\b",
    ]
    for pattern in patterns:
        value = re.sub(
            pattern,
            lambda match: "Thanh niên" if match.group(0)[:1].isupper() else "thanh niên",
            value,
            flags=re.IGNORECASE,
        )
    return value


def _clean_story_text_value(text: Any) -> str:
    return _strip_story_text_labels(_cleanup_final_vietnamese(text))


def _clean_narration_text(text: Any) -> str:
    value = _prefer_thanh_nien_reference(_cleanup_final_vietnamese(text))
    if not value:
        return ""
    banned_patterns = [
        r"\b(?:text|story text|text truyện|nội dung truyện|chữ trong truyện|"
        r"khung thoại(?: [^:]+)?|lời thoại|thoại)"
        r"(?:\s*\((?:dịch|đã dịch|dịch sang tiếng việt|tiếng việt)\))?\s*:\s*",
        r"\b(?:khung thoại gợi|khung thoại nhắc|dòng chữ nhắc|dòng chữ hiện lên)\b",
        r"\b(?:chữ trong truyện|nội dung truyện|text truyện)\b",
    ]
    for pattern in banned_patterns:
        value = re.sub(pattern, "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s{2,}", " ", value).strip(" ,.;")
    if value and value[-1] not in ".!?":
        value = f"{value}."
    return value


def _detect_character_color(descriptor: str) -> str:
    folded = _canonical_character_key(descriptor)
    color_map = {
        "toc vang": "tóc vàng",
        "vang": "tóc vàng",
        "toc do": "tóc đỏ",
        "do": "tóc đỏ",
        "toc cam": "tóc cam",
        "cam": "tóc cam",
        "toc den": "tóc đen",
        "den": "tóc đen",
        "toc trang": "tóc trắng",
        "trang": "tóc trắng",
        "toc bac": "tóc bạc",
        "bac": "tóc bạc",
        "toc xanh": "tóc xanh",
        "xanh": "tóc xanh",
        "toc nau": "tóc nâu",
        "nau": "tóc nâu",
        "toc tim": "tóc tím",
        "tim": "tóc tím",
        "toc hong": "tóc hồng",
        "hong": "tóc hồng",
    }
    for key, label in color_map.items():
        if key in folded:
            return label
    return ""


def _humanize_character_alias(descriptor: str) -> str:
    raw = _safe_text(descriptor)
    if not raw:
        return ""
    folded = _canonical_character_key(raw)
    color = _detect_character_color(raw)
    if any(
        t in folded for t in ["ac quy", "quy vat", "quai vat", "monster", "demon", "beast", "evil"]
    ):
        return f"quỷ {color}" if color else "quỷ vật"
    if any(t in folded for t in ["co gai", "nu chien binh", "nu nhan", "girl", "woman", "female"]):
        return f"cô gái {color}" if color else "cô gái"
    if any(
        t in folded
        for t in [
            "chien binh",
            "kiem si",
            "chang trai",
            "thieu nien",
            "nam nhan",
            "nguoi dan ong",
            "boy",
            "man",
            "warrior",
            "swordsman",
            "male",
        ]
    ):
        return f"thanh niên {color}" if color else "thanh niên"
    if color:
        return f"thanh niên {color}"
    return raw


__all__ = [
    "_assistant_content_to_text",
    "_ascii_fold",
    "_canonical_character_key",
    "_clean_narration_text",
    "_clean_story_text_value",
    "_cleanup_final_vietnamese",
    "_decode_jsonish_string",
    "_detect_character_color",
    "_extract_json_string_field",
    "_humanize_character_alias",
    "_json_loads_safe",
    "_json_text_looks_truncated",
    "_naturalize_character_reference",
    "_normalize_emotional_tone",
    "_prefer_thanh_nien_reference",
    "_proper_name_translation_policy",
    "_replace_case_insensitive",
    "_replace_meta_protagonist_reference",
    "_safe_confidence",
    "_safe_text",
    "_safe_weight",
    "_salvage_partial_json_object",
    "_strip_story_text_labels",
    "_utc_now",
]
