"""Evidence validation for Pool_V responses."""

from __future__ import annotations

import logging

from app_backend.streaming_pipeline.models import Evidence
from app_backend.streaming_pipeline.validation.foreign_script import (
    has_foreign_script,
    scrub_foreign_script,
)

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


def _coerce_ocr_typed(raw: object) -> list[dict]:
    """Best-effort sanitiser for the optional ``ocr_typed`` field.

    Drops malformed entries silently so a partial answer still reaches the
    Writer with whatever good entries the model produced. Unknown types
    fall back to ``"irrelevant"`` so the Writer treats them as decoration
    rather than guessing.

    Han / Hangul / Kana characters are scrubbed from ``text`` for
    non-sound-effect entries (Writer prompts in Vietnamese, so raw foreign
    script in dialogue/narration leaks into narration output). For
    ``sound_effect`` entries, foreign script is also scrubbed because the
    Writer model echoes them verbatim into narration which fails Vietnamese
    validation downstream.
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

        cleaned_text = text.strip()
        if has_foreign_script(cleaned_text):
            # Sound effects can become empty after scrubbing (e.g. raw
            # 啪啪 → ""); drop the entry instead of leaving an empty
            # slot for the Writer.
            scrubbed = scrub_foreign_script(cleaned_text, replacement="")
            if not scrubbed:
                continue
            cleaned_text = scrubbed

        out.append(
            {
                "text": cleaned_text,
                "type": kind_str,
                "speaker_id": speaker_str.strip(),
            }
        )
    return out


def _coerce_unmatched_candidates(raw: object) -> list[dict]:
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for idx, entry in enumerate(raw[:8], start=1):
        if not isinstance(entry, dict):
            continue
        local_ref = str(entry.get("local_ref") or f"unknown_{idx}").strip()
        descriptors_raw = entry.get("visual_descriptors") or []
        if not isinstance(descriptors_raw, list):
            descriptors_raw = [str(descriptors_raw)] if descriptors_raw else []
        descriptors = [str(d).strip() for d in descriptors_raw if str(d).strip()][:5]
        role_hint = str(entry.get("role_hint") or "unknown").strip()
        if not descriptors:
            descriptors = [role_hint if role_hint != "unknown" else local_ref]
        try:
            confidence = float(entry.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        out.append(
            {
                "local_ref": local_ref,
                "visual_descriptors": descriptors,
                "role_hint": role_hint,
                "confidence": max(0.0, min(1.0, confidence)),
            }
        )
    return out


def _scrub_ocr_blocks(raw: object) -> list[str]:
    """Scrub Han / Hangul / Kana from each ocr_blocks entry.

    Drops entries that become empty after scrubbing. Pool_V's prompt
    sometimes preserves raw foreign script in this list (it's the
    unclassified mirror of ocr_typed) and the Writer model copies them
    verbatim into narration if they leak through.
    """
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for entry in raw:
        if not isinstance(entry, str):
            continue
        text = entry.strip()
        if not text:
            continue
        if has_foreign_script(text):
            text = scrub_foreign_script(text, replacement="")
            if not text:
                continue
        out.append(text)
    return out


def validate_evidence(response: dict) -> Evidence | None:
    """Validate a raw dict from Pool_V and return an Evidence instance if valid.

    Required fields:
        - frame_index: int
        - visual_event: str
        - ocr_blocks: list

    Optional (defaulted if missing):
        - characters_visible: list (default [])
        - scene: str (default "")
        - ocr_typed: list of {text, type, speaker_id} (Pool_V classifies OCR
          blocks; missing/invalid entries are dropped silently).

    Pool_V responses occasionally drop ``characters_visible`` or ``scene`` —
    we'd rather pass an Evidence with safe defaults than reject the frame
    and force a retry that often yields the same shape.

    Returns:
        Evidence instance on success, None if required fields are missing
        or have wrong types.
    """
    _log = logging.getLogger(__name__)

    required_fields: dict[str, type] = {
        "frame_index": int,
        "visual_event": str,
        "ocr_blocks": list,
    }

    for field_name, expected_type in required_fields.items():
        if field_name not in response:
            _log.warning(
                "evidence.validate.missing_field field=%s available_keys=%s",
                field_name,
                list(response.keys()),
            )
            return None
        value = response[field_name]
        if not isinstance(value, expected_type):
            _log.warning(
                "evidence.validate.wrong_type field=%s expected=%s actual=%s value_preview=%s",
                field_name,
                expected_type.__name__,
                type(value).__name__,
                repr(value)[:200],
            )
            return None
        # ``bool`` is a subclass of ``int``, so ``isinstance(True, int)`` is
        # True. Reject booleans for numeric fields explicitly so a stray
        # ``"frame_index": true`` from the model never gets accepted as 1.
        if expected_type is int and isinstance(value, bool):
            _log.warning("evidence.validate.bool_for_int field=%s", field_name)
            return None

    # Optional fields with safe defaults.
    characters_visible_raw = response.get("characters_visible", [])
    if not isinstance(characters_visible_raw, list):
        characters_visible_raw = []

    scene_raw = response.get("scene", "")
    if not isinstance(scene_raw, str):
        scene_raw = ""

    visual_event_raw = response["visual_event"]
    visual_event = (
        scrub_foreign_script(visual_event_raw)
        if has_foreign_script(visual_event_raw)
        else visual_event_raw
    )
    scene = (
        scrub_foreign_script(scene_raw)
        if has_foreign_script(scene_raw)
        else scene_raw
    )

    # Phase 6: importance_score (0..1). Missing/non-numeric → 0.5
    # so legacy responses stay neutral rather than penalised.
    score_raw = response.get("importance_score", 0.5)
    try:
        score = float(score_raw)
    except (TypeError, ValueError):
        score = 0.5
    score = max(0.0, min(1.0, score))

    # Phase 4 (final-text-narration-flow-spec): Pool_V continuity/emotion hints.
    # All optional — empty string means "Pool_V didn't emit a hint".
    emotion_raw = response.get("emotion", "")
    emotion = str(emotion_raw).strip() if isinstance(emotion_raw, str) else ""

    continuity_type_raw = response.get("continuity_type", "")
    continuity_type = (
        str(continuity_type_raw).strip()
        if isinstance(continuity_type_raw, str)
        else ""
    )
    _VALID_CONTINUITY = {
        "none",
        "direct_reaction",
        "speaker_switch",
        "focus_switch",
        "consequence",
        "atmosphere_shift",
        "thought_followup",
        "",
    }
    if continuity_type not in _VALID_CONTINUITY:
        continuity_type = ""

    continuity_line_raw = response.get("continuity_line", "")
    continuity_line_text = (
        str(continuity_line_raw).strip()
        if isinstance(continuity_line_raw, str)
        else ""
    )
    if has_foreign_script(continuity_line_text):
        continuity_line_text = scrub_foreign_script(continuity_line_text, replacement="")
    # Cap continuity_line to a short cue so it doesn't snowball into a full sentence.
    if len(continuity_line_text) > 80:
        continuity_line_text = continuity_line_text[:80].rstrip()

    return Evidence(
        frame_index=response["frame_index"],
        visual_event=visual_event,
        ocr_blocks=_scrub_ocr_blocks(response["ocr_blocks"]),
        characters_visible=characters_visible_raw,
        scene=scene,
        unmatched_candidates=_coerce_unmatched_candidates(response.get("unmatched_candidates")),
        ocr_typed=_coerce_ocr_typed(response.get("ocr_typed")),
        importance_score=score,
        emotion=emotion,
        continuity_type=continuity_type,
        continuity_line=continuity_line_text,
    )
