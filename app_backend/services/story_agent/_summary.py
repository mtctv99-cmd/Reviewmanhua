"""Deterministic summary payload builder for the story narration pipeline."""

from __future__ import annotations

from typing import Any

from app_backend.core.domain.ai_pipeline_models import SummaryPayload
from app_backend.services.story_agent._text_utils import _safe_text

LOW_CONFIDENCE_THRESHOLD = 0.5
QUOTE_TYPES = {"dialogue", "speech", "quote", "speech_bubble"}
THOUGHT_TYPES = {"thought", "inner", "monologue", "thought_bubble", "inner_voice"}
NARRATION_TYPES = {"narration", "narration_box", "caption", "narrator", "narrator_box"}
SYSTEM_TYPES = {"system", "ui", "status", "panel", "quest", "skill", "skill_name", "sign_ui"}
NOISE_TYPES = {"noise", "sfx", "sound", "sound_effect"}
IMPORTANCE_RANK = {"critical": 4, "high": 3, "medium": 2, "normal": 2, "low": 1}


def build_summary_payload(
    evidence_packet: dict[str, Any],
    working_state: dict[str, Any] | None = None,
    recent_narrations: list[str] | None = None,
) -> dict[str, Any]:
    """Build a deterministic SummaryPayload from evidence without AI calls."""

    del recent_narrations  # Reserved for future deterministic continuity hints.

    evidence_packet = evidence_packet or {}
    working_state = working_state or {}
    flags = _collect_flags(evidence_packet)
    ocr_blocks = evidence_packet.get("ocr_blocks") or []
    usable_blocks = [
        block
        for block in ocr_blocks
        if isinstance(block, dict)
        and _block_text(block)
        and _block_confidence(block) >= LOW_CONFIDENCE_THRESHOLD
        and _block_type(block) not in NOISE_TYPES
    ]

    selected = _select_ocr_block(usable_blocks)
    if selected:
        speech_type = _speech_type_for_block(selected)
        text = _block_text(selected)
        source_quotes = [text] if speech_type in {"quote", "thought"} else []
        payload = SummaryPayload(
            speaker=_speaker_for_block(selected),
            speech_type=speech_type,
            emotion=_safe_text(selected.get("tone") or selected.get("emotion")),
            continuity_line=_continuity_line(working_state),
            core_message_vi=text,
            tone_hint=_safe_text(selected.get("tone") or selected.get("emotion")),
            character_refs=_character_refs(evidence_packet, selected),
            source_ocr_quotes=source_quotes,
            confidence=_block_confidence(selected),
            flags=flags,
        )
        return _dump_payload(payload)

    low_confidences = [
        _block_confidence(block)
        for block in ocr_blocks
        if isinstance(block, dict) and _block_text(block) and _block_type(block) not in NOISE_TYPES
    ]
    confidence = min(low_confidences) if low_confidences else _packet_confidence(evidence_packet)
    visual_message = _visual_message(evidence_packet)
    payload = SummaryPayload(
        speech_type=_visual_speech_type(evidence_packet),
        continuity_line=_continuity_line(working_state),
        core_message_vi=visual_message,
        character_refs=_character_refs(evidence_packet),
        confidence=confidence,
        flags=flags,
    )
    return _dump_payload(payload)


def _dump_payload(payload: SummaryPayload) -> dict[str, Any]:
    if hasattr(payload, "model_dump"):
        return payload.model_dump()
    return payload.dict()


def _block_type(block: dict[str, Any]) -> str:
    return _safe_text(
        block.get("type") or block.get("story_role") or block.get("block_type")
    ).lower()


def _block_text(block: dict[str, Any]) -> str:
    return _safe_text(
        block.get("translated_text")
        or block.get("content")
        or block.get("translated")
        or block.get("raw_text")
        or block.get("raw")
    )


def _block_confidence(block: dict[str, Any]) -> float:
    try:
        return float(block.get("confidence", 0.0))
    except (TypeError, ValueError):
        return 0.0


def _importance_rank(block: dict[str, Any]) -> int:
    return IMPORTANCE_RANK.get(_safe_text(block.get("importance")).lower(), 0)


def _select_ocr_block(blocks: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not blocks:
        return None
    return sorted(
        blocks,
        key=lambda block: (
            _importance_rank(block),
            1 if _block_type(block) in QUOTE_TYPES else 0,
            1 if _block_type(block) in THOUGHT_TYPES else 0,
            _block_confidence(block),
            -int(block.get("order") or 0),
        ),
        reverse=True,
    )[0]


def classify_text_role(block: dict[str, Any]) -> str:
    block_type = _block_type(block)
    text = _block_text(block).lower()
    if block_type in QUOTE_TYPES:
        return "dialogue"
    if block_type in THOUGHT_TYPES:
        return "thought"
    if block_type in NARRATION_TYPES:
        return "narration"
    if block_type in SYSTEM_TYPES:
        return "system"
    if block_type in NOISE_TYPES:
        return "sfx"
    if any(token in text for token in ("nhiệm vụ", "cấp", "kỹ năng", "hệ thống", "đạt được")):
        return "system"
    if any(token in text for token in ("ầm", "rầm", "vút", "xoẹt", "bùm", "keng")):
        return "sfx"
    if text.startswith(("ta ", "ngươi ", "con ", "huynh ", "đệ ")) or text.endswith(("?", "!")):
        return "dialogue"
    return "unknown"


def rewrite_policy_for_text_role(text_role: str) -> str:
    if text_role == "dialogue":
        return "quote_with_action"
    if text_role == "thought":
        return "paraphrase_as_inner_voice"
    if text_role == "narration":
        return "rewrite_or_lightly_extend"
    if text_role == "system":
        return "compress_as_story_info"
    if text_role == "sfx":
        return "use_only_as_rhythm"
    if text_role == "title_label":
        return "use_as_context_only"
    return "use_as_context_only"


def _speech_type_for_block(block: dict[str, Any]) -> str:
    text_role = classify_text_role(block)
    if text_role == "dialogue":
        return "quote"
    if text_role == "thought":
        return "thought"
    if text_role == "narration":
        return "narration"
    if text_role == "system":
        return "system"
    return "action"


def _speaker_for_block(block: dict[str, Any]) -> str:
    return _safe_text(
        block.get("speaker_hint")
        or block.get("speaker_visual_id")
        or block.get("speaker")
        or block.get("speaker_character_id")
    )


def _character_refs(
    evidence_packet: dict[str, Any], selected_block: dict[str, Any] | None = None
) -> list[str]:
    refs: list[str] = []
    selected_speaker = _speaker_for_block(selected_block or {})
    for char in evidence_packet.get("characters_visible") or []:
        if not isinstance(char, dict):
            continue
        visual_id = _safe_text(char.get("visual_id") or char.get("entity_id"))
        display_hint = _safe_text(char.get("display_hint") or char.get("label"))
        matched_id = _safe_text(char.get("matched_character_id") or char.get("char_id"))
        if selected_speaker and selected_speaker not in {visual_id, display_hint, matched_id}:
            continue
        if matched_id and matched_id not in refs:
            refs.append(matched_id)
    return refs


def _collect_flags(evidence_packet: dict[str, Any]) -> list[str]:
    flags: list[str] = []
    for source in (evidence_packet.get("flags"), evidence_packet.get("uncertainties")):
        for flag in source or []:
            clean = _safe_text(flag)
            if clean and clean not in flags:
                flags.append(clean)
    ocr_blocks = evidence_packet.get("ocr_blocks") or []
    if any(
        isinstance(block, dict)
        and _block_text(block)
        and _block_confidence(block) < LOW_CONFIDENCE_THRESHOLD
        for block in ocr_blocks
    ):
        if "OCR_LOW_CONF" not in flags:
            flags.append("OCR_LOW_CONF")
    return flags


def _packet_confidence(evidence_packet: dict[str, Any]) -> float:
    try:
        confidence = float(evidence_packet.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    if confidence <= 0 and _visual_message(evidence_packet):
        return 0.75
    return confidence


def _visual_message(evidence_packet: dict[str, Any]) -> str:
    return _safe_text(
        evidence_packet.get("visual_event")
        or evidence_packet.get("key_event")
        or evidence_packet.get("visual_summary")
    )


def _visual_speech_type(evidence_packet: dict[str, Any]) -> str:
    visual_message = _visual_message(evidence_packet).lower()
    if any(token in visual_message for token in ("ngạc nhiên", "sững", "giật mình", "hoảng")):
        return "reaction"
    return "action"


def _continuity_line(working_state: dict[str, Any]) -> str:
    return _safe_text(
        working_state.get("continuity_line")
        or working_state.get("last_event")
        or working_state.get("current_event")
    )
