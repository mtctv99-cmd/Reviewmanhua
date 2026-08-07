"""Text/character/evidence parsing from AI model output."""

from __future__ import annotations

from typing import Any

from app_backend.core.ports.ai_models import (
    CharacterEvidence,
    EvidencePacket,
    TextBlock,
    VisionInput,
)

from ._utils import (
    _normalize_spaces,
    _safe_block_type,
    _text_lang_hint,
)

VISION_SCHEMA_HINT = {
    "characters": ["..."],
    "characters_visible": [
        {
            "local_ref": "char_a",
            "gender_guess": "male/female/unknown",
            "age_band": "child/teen/adult/elder/unknown",
            "appearance": ["ao_den", "toc_trang"],
            "role_hint": "...",
            "position": "left/right/center",
            "confidence": 0.0,
        }
    ],
    "actions": ["..."],
    "scene": "...",
    "ocr_text": "...",
    "speech_and_narration": "...",
    "text_blocks": [
        {
            "block_id": "t1",
            "block_type": "speech_bubble",
            "raw_text": "...",
            "translated_text": "...",
            "source_lang": "zh/vi/ja/ko/unknown",
            "is_story_text": True,
            "confidence": 0.0,
            "name_candidates": ["..."],
        }
    ],
    "detailed_scene_events": "...",
    "caption": "<mô tả tùy chọn>. <văn bản trích xuất> — có thể chỉ trích khi thoại/hộp kể đã đủ",
    "reasoning_short": "...",
    "needs_human_review": False,
    "emotion": "...",
    "objects": ["..."],
    "confidence": 0.0,
    "uncertainty_notes": "...",
}

SUMMARY_SCHEMA_HINT = {
    "speaker_anchor": "...",
    "continuity_line": "...",
    "core_message_vi": "...",
    "speech_type": "quote/thought/reaction/silence",
    "carry_name_next": "...",
    "tone_hint": "...",
    "emotion": "...",
    "caption": "...",
    "reasoning_short": "...",
    "needs_human_review": False,
}


def _text_blocks_have_usable_story_text(blocks: list[TextBlock]) -> bool:
    story_types = {"speech_bubble", "narration_box"}
    for block in blocks:
        if block.block_type not in story_types:
            continue
        if not block.is_story_text:
            continue
        merged = _normalize_spaces(str(block.translated_text or block.raw_text or "").strip())
        if merged:
            return True
    return False


def _parse_text_blocks(data: dict[str, Any]) -> list[TextBlock]:
    blocks = data.get("text_blocks") or []
    parsed: list[TextBlock] = []
    if isinstance(blocks, list):
        for idx, block in enumerate(blocks, start=1):
            if not isinstance(block, dict):
                continue
            raw_text = str(block.get("raw_text") or "").strip()
            translated_text = str(block.get("translated_text") or "").strip()
            source_lang = str(block.get("source_lang") or "").strip().lower()
            if not source_lang:
                source_lang = _text_lang_hint(raw_text or translated_text)
            block_type = _safe_block_type(str(block.get("block_type") or ""))
            default_story = block_type in ("speech_bubble", "narration_box")
            if "is_story_text" in block:
                is_story_text = bool(block.get("is_story_text"))
            else:
                is_story_text = default_story
            parsed.append(
                TextBlock(
                    block_id=str(block.get("block_id") or f"t{idx}"),
                    block_type=block_type,
                    raw_text=raw_text,
                    translated_text=translated_text or raw_text,
                    source_lang=source_lang,
                    is_story_text=is_story_text,
                    confidence=float(block.get("confidence") or 0.0),
                    name_candidates=[
                        str(x).strip()
                        for x in (block.get("name_candidates") or [])
                        if str(x).strip()
                    ],
                    metadata={
                        k: v
                        for k, v in block.items()
                        if k
                        not in {
                            "block_id",
                            "block_type",
                            "raw_text",
                            "translated_text",
                            "source_lang",
                            "is_story_text",
                            "confidence",
                            "name_candidates",
                        }
                    },
                )
            )
    if parsed:
        if _text_blocks_have_usable_story_text(parsed):
            return parsed
        extracted = str(data.get("speech_and_narration") or data.get("ocr_text") or "").strip()
        if extracted:
            parsed.append(
                TextBlock(
                    block_id="t_fallback",
                    block_type="speech_bubble",
                    raw_text=extracted,
                    translated_text=extracted,
                    source_lang=_text_lang_hint(extracted),
                    is_story_text=True,
                    confidence=float(data.get("confidence") or 0.0),
                )
            )
        return parsed
    extracted = str(data.get("speech_and_narration") or data.get("ocr_text") or "").strip()
    if not extracted:
        return []
    return [
        TextBlock(
            block_id="t1",
            block_type="speech_bubble",
            raw_text=extracted,
            translated_text=extracted,
            source_lang=_text_lang_hint(extracted),
            is_story_text=True,
            confidence=float(data.get("confidence") or 0.0),
        )
    ]


def _parse_characters(data: dict[str, Any]) -> list[CharacterEvidence]:
    visible = data.get("characters_visible") or []
    parsed: list[CharacterEvidence] = []
    if isinstance(visible, list):
        for idx, item in enumerate(visible, start=1):
            if not isinstance(item, dict):
                continue
            parsed.append(
                CharacterEvidence(
                    local_ref=str(item.get("local_ref") or f"char_{idx}"),
                    gender_guess=str(item.get("gender_guess") or ""),
                    age_band=str(item.get("age_band") or ""),
                    appearance=[
                        str(x).strip() for x in (item.get("appearance") or []) if str(x).strip()
                    ],
                    role_hint=str(item.get("role_hint") or ""),
                    position=str(item.get("position") or ""),
                    confidence=float(item.get("confidence") or data.get("confidence") or 0.0),
                    metadata={
                        k: v
                        for k, v in item.items()
                        if k
                        not in {
                            "local_ref",
                            "gender_guess",
                            "age_band",
                            "appearance",
                            "role_hint",
                            "position",
                            "confidence",
                        }
                    },
                )
            )
    if parsed:
        return parsed
    return [
        CharacterEvidence(
            local_ref=f"char_{idx}",
            role_hint=str(name or "").strip(),
            confidence=float(data.get("confidence") or 0.0),
        )
        for idx, name in enumerate((data.get("characters") or []), start=1)
        if str(name or "").strip()
    ]


def _build_evidence_packet(
    data: dict[str, Any], payload: VisionInput, panel_id: str
) -> EvidencePacket:
    return EvidencePacket(
        panel_id=panel_id,
        image_source=str(payload.image_url or ""),
        visual_facts={
            "actions": [str(x) for x in (data.get("actions") or [])],
            "scene": str(data.get("scene") or ""),
            "emotion": str(data.get("emotion") or ""),
            "objects": [str(x) for x in (data.get("objects") or [])],
            "detailed_scene_events": str(data.get("detailed_scene_events") or ""),
        },
        characters_visible=_parse_characters(data),
        text_blocks=_parse_text_blocks(data),
        hard_flags={
            "ocr_uncertain": "ocr" in str(data.get("uncertainty_notes") or "").lower(),
            "identity_uncertain": "identity" in str(data.get("uncertainty_notes") or "").lower(),
        },
        metadata={
            "caption_candidate": str(data.get("caption") or ""),
            "reasoning_short": str(data.get("reasoning_short") or ""),
            "confidence": float(data.get("confidence") or 0.0),
            "uncertainty_notes": str(data.get("uncertainty_notes") or ""),
            "needs_human_review": bool(data.get("needs_human_review", False)),
        },
    )
