"""Evidence validation for Pool_V responses."""

from __future__ import annotations

import re

from app_backend.streaming_pipeline.models import Evidence

_VALID_OCR_TYPES: frozenset[str] = frozenset(
    {
        "dialogue",
        "narration",
        "system",
        "inner_thought",
        "sound_effect",
        "irrelevant",
    }
)

# Strip raw Han / Hangul / Kana from narrative fields. Even when the
# system prompt tells Pool_V to use latinized display_name only, the
# Copilot model occasionally falls back to copying foreign script
# straight off the panel. We normalise here so the Writer never sees
# raw 姜泰恒 / 姫野 / 김철수 and can stay on Vietnamese narration.
_FOREIGN_SCRIPT_RANGES: list[tuple[int, int]] = [
    (0x3040, 0x30FF),   # Hiragana + Katakana
    (0x3400, 0x4DBF),   # CJK Extension A
    (0x4E00, 0x9FFF),   # CJK Unified Ideographs
    (0xAC00, 0xD7AF),   # Hangul Syllables
    (0xF900, 0xFAFF),   # CJK Compatibility Ideographs
]


def _has_foreign_script(value: str) -> bool:
    if not isinstance(value, str):
        return False
    for ch in value:
        cp = ord(ch)
        for low, high in _FOREIGN_SCRIPT_RANGES:
            if low <= cp <= high:
                return True
    return False


def _scrub_foreign_script(value: str) -> str:
    """Replace runs of foreign script with a neutral pronoun.

    Used for narrative fields (visual_event / scene). Keeps the rest of
    the Vietnamese sentence intact and just plugs ``"hắn"`` over the
    foreign-script fragment so Writer prompts read cleanly.
    """
    if not isinstance(value, str):
        return value
    pattern = re.compile(
        "[" + "".join(f"\\u{lo:04x}-\\u{hi:04x}" for lo, hi in _FOREIGN_SCRIPT_RANGES) + "]+"
    )
    cleaned = pattern.sub("hắn", value)
    # Collapse double spaces left by the substitution.
    return re.sub(r"\s+", " ", cleaned).strip()


def _coerce_ocr_typed(raw: object) -> list[dict]:
    """Best-effort sanitiser for the optional ``ocr_typed`` field.

    Drops malformed entries silently so a partial answer still reaches the
    Writer with whatever good entries the model produced. Unknown types
    fall back to ``"irrelevant"`` so the Writer treats them as decoration
    rather than guessing.
    """
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        text = entry.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        kind = entry.get("type")
        kind_str = kind if isinstance(kind, str) else ""
        if kind_str not in _VALID_OCR_TYPES:
            kind_str = "irrelevant"
        speaker = entry.get("speaker_id")
        speaker_str = speaker if isinstance(speaker, str) else ""
        out.append(
            {
                "text": text.strip(),
                "type": kind_str,
                "speaker_id": speaker_str.strip(),
            }
        )
    return out


def validate_evidence(response: dict) -> Evidence | None:
    """Validate a raw dict from Pool_V and return an Evidence instance if valid.

    Required fields and types:
        - frame_index: int
        - visual_event: str
        - ocr_blocks: list
        - characters_visible: list
        - scene: str

    Optional:
        - ocr_typed: list of {text, type, speaker_id} (Pool_V classifies OCR
          blocks; missing/invalid entries are dropped silently).

    Returns:
        Evidence instance if all required fields are present with correct types,
        None otherwise.
    """
    required_fields: dict[str, type] = {
        "frame_index": int,
        "visual_event": str,
        "ocr_blocks": list,
        "characters_visible": list,
        "scene": str,
    }

    for field_name, expected_type in required_fields.items():
        if field_name not in response:
            return None
        value = response[field_name]
        if not isinstance(value, expected_type):
            return None
        # ``bool`` is a subclass of ``int``, so ``isinstance(True, int)`` is
        # True. Reject booleans for numeric fields explicitly so a stray
        # ``"frame_index": true`` from the model never gets accepted as 1.
        if expected_type is int and isinstance(value, bool):
            return None

    visual_event_raw = response["visual_event"]
    scene_raw = response["scene"]
    visual_event = (
        _scrub_foreign_script(visual_event_raw)
        if _has_foreign_script(visual_event_raw)
        else visual_event_raw
    )
    scene = (
        _scrub_foreign_script(scene_raw)
        if _has_foreign_script(scene_raw)
        else scene_raw
    )

    return Evidence(
        frame_index=response["frame_index"],
        visual_event=visual_event,
        ocr_blocks=response["ocr_blocks"],
        characters_visible=response["characters_visible"],
        scene=scene,
        ocr_typed=_coerce_ocr_typed(response.get("ocr_typed")),
    )
