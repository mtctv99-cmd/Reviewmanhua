from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class VisionInput:
    image_b64: str | None = None
    image_url: str | None = None
    mime_type: str = "image/jpeg"
    hint_text: str = ""


@dataclass(slots=True)
class TextBlock:
    block_id: str
    block_type: str
    raw_text: str = ""
    translated_text: str = ""
    source_lang: str = ""
    is_story_text: bool = False
    confidence: float = 0.0
    name_candidates: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CharacterEvidence:
    local_ref: str
    gender_guess: str = ""
    age_band: str = ""
    appearance: list[str] = field(default_factory=list)
    role_hint: str = ""
    position: str = ""
    confidence: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class EvidencePacket:
    panel_id: str
    image_source: str = ""
    visual_facts: dict[str, Any] = field(default_factory=dict)
    characters_visible: list[CharacterEvidence] = field(default_factory=list)
    text_blocks: list[TextBlock] = field(default_factory=list)
    hard_flags: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ResolvedEntity:
    local_ref: str
    entity_id: str
    reference_level: str
    preferred_ref: str
    confidence: float = 0.0
    why: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ContextPacket:
    panel_id: str
    resolved_entities: list[ResolvedEntity] = field(default_factory=list)
    continuity_state: dict[str, Any] = field(default_factory=dict)
    allowed_carry_over: list[str] = field(default_factory=list)
    blocked_assumptions: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CaptionPacket:
    panel_id: str
    caption: str
    description_part: str = ""
    quoted_part: str = ""
    references_used: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class JudgePacket:
    panel_id: str
    decision: str
    score: float = 0.0
    hard_fail: list[str] = field(default_factory=list)
    soft_fail: list[str] = field(default_factory=list)
    rewrite_targets: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class VisionOutput:
    characters: list[str]
    actions: list[str]
    scene: str
    ocr_text: str
    emotion: str
    objects: list[str]
    confidence: float
    uncertainty_notes: str
    speech_and_narration: str = ""
    detailed_scene_events: str = ""
    caption: str = ""
    reasoning_short: str = ""
    needs_human_review: bool = False
    evidence_packet: EvidencePacket | None = None


@dataclass(slots=True)
class SummaryInput:
    vision: VisionOutput
    session_window: list[str]
    chapter_rolling_summary: str
    retrieved_docs: list[Any]
    evidence_packet: EvidencePacket | None = None
    context_packet: ContextPacket | None = None


@dataclass(slots=True)
class SummaryOutput:
    caption: str
    reasoning_short: str
    needs_human_review: bool
    caption_packet: CaptionPacket | None = None
