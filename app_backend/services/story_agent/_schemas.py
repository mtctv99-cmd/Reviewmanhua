"""
_schemas.py — Packet schemas và serializers cho Narrative Context Engine.

Định nghĩa các dataclass cho:
- EvidencePacket (và sub-types: SceneContext, CharacterEvidence, OcrBlock)
- ContextPacket (và sub-types: ResolvedCharacter, CharacterRefLock,
                  TargetTextShape, ContinuityStateUpdate)
- WriterPacket
- FinalCheckResult

Mỗi class có:
- to_dict() → dict JSON-compatible
- from_dict(data) classmethod với graceful fallback cho invalid/missing fields

Round-trip: from_dict(packet.to_dict()) == packet cho tất cả types.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Allowed sets và defaults
# ---------------------------------------------------------------------------

_FRAME_ROLE_ALLOWED = frozenset(
    {"action", "dialogue", "reaction", "reveal", "bridge", "silence", "system", "transition"}
)
_FRAME_ROLE_DEFAULT = "bridge"

_TEMPO_ALLOWED = frozenset({"short", "medium", "emphasis"})
_TEMPO_DEFAULT = "short"

_USAGE_RULE_ALLOWED = frozenset({"can_name", "neutral_ref", "describe_only"})
_USAGE_RULE_DEFAULT = "describe_only"

_FRAME_WEIGHT_ALLOWED = frozenset({"critical", "normal", "bridge", "skip"})
_FRAME_WEIGHT_DEFAULT = "normal"

_INFERENCE_LEVEL_ALLOWED = frozenset({"none", "weak", "moderate"})
_INFERENCE_LEVEL_DEFAULT = "none"

_COMPOSITION_MODE_ALLOWED = frozenset(
    {
        "narration_only",
        "narration_plus_quote",
        "dialogue",
        "bridge",
        "reveal",
    }
)
_COMPOSITION_MODE_DEFAULT = "narration_only"

_WRITER_CONFIDENCE_ALLOWED = frozenset({"high", "medium", "low"})
_WRITER_CONFIDENCE_DEFAULT = "medium"

_NARRATIVE_PRESSURE_ALLOWED = frozenset({"low", "medium", "high", "peak"})
_NARRATIVE_PRESSURE_DEFAULT = "low"

_ENERGY_TARGET_ALLOWED = frozenset({"spike", "rise", "hold", "fall", "release"})
_ENERGY_TARGET_DEFAULT = "hold"

_QUOTE_POLICY_ALLOWED = frozenset({"include_high_importance_dialogue", "no_quote", "optional"})
_QUOTE_POLICY_DEFAULT = "optional"

_OCR_BLOCK_TYPE_ALLOWED = frozenset(
    {
        "dialogue",
        "thought",
        "narration_box",
        "system",
        "sfx",
        "skill_name",
        "sign_ui",
        "other",
    }
)
_OCR_BLOCK_TYPE_DEFAULT = "other"

_OCR_IMPORTANCE_ALLOWED = frozenset({"high", "medium", "low"})
_OCR_IMPORTANCE_DEFAULT = "medium"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _str(value: Any, default: str = "") -> str:
    """Coerce to str, fallback to default."""
    if value is None:
        return default
    return str(value)


def _float(value: Any, default: float = 0.0) -> float:
    """Coerce to float, fallback to default."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    """Coerce to int, fallback to default."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _bool(value: Any, default: bool = False) -> bool:
    """Coerce to bool, fallback to default."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return bool(value)
    if isinstance(value, str):
        return value.lower() in ("true", "1", "yes")
    return default


def _list(value: Any) -> list[Any]:
    """Coerce to list, fallback to []."""
    if isinstance(value, list):
        return value
    return []


def _dict(value: Any) -> dict[str, Any]:
    """Coerce to dict, fallback to {}."""
    if isinstance(value, dict):
        return value
    return {}


def _enum(value: Any, allowed: frozenset[str], default: str) -> str:
    """Validate enum value; replace with default if not in allowed set."""
    raw = _str(value)
    if raw in allowed:
        return raw
    if raw:
        logger.warning("Invalid enum value %r, using default %r", raw, default)
    return default


# ---------------------------------------------------------------------------
# EvidencePacket sub-types
# ---------------------------------------------------------------------------


@dataclass
class SceneContext:
    """Mô tả bối cảnh cảnh trong frame."""

    setting: str = ""
    mood: str = ""
    camera_focus: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "setting": self.setting,
            "mood": self.mood,
            "camera_focus": self.camera_focus,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "SceneContext":
        d = _dict(data)
        return cls(
            setting=_str(d.get("setting")),
            mood=_str(d.get("mood")),
            camera_focus=_str(d.get("camera_focus")),
        )


@dataclass
class CharacterEvidence:
    """Bằng chứng về nhân vật nhìn thấy trong frame."""

    visual_id: str = ""
    matched_character_id: str = ""
    display_hint: str = ""
    appearance: str = ""
    action: str = ""
    emotion: str = ""
    match_confidence: float = 0.0
    evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "visual_id": self.visual_id,
            "matched_character_id": self.matched_character_id,
            "display_hint": self.display_hint,
            "appearance": self.appearance,
            "action": self.action,
            "emotion": self.emotion,
            "match_confidence": self.match_confidence,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "CharacterEvidence":
        d = _dict(data)
        return cls(
            visual_id=_str(d.get("visual_id")),
            matched_character_id=_str(d.get("matched_character_id")),
            display_hint=_str(d.get("display_hint")),
            appearance=_str(d.get("appearance")),
            action=_str(d.get("action")),
            emotion=_str(d.get("emotion")),
            match_confidence=_float(d.get("match_confidence")),
            evidence=_str(d.get("evidence")),
        )


@dataclass
class OcrBlock:
    """Một block OCR text từ frame."""

    block_id: str = ""
    raw_text: str = ""
    translated_text: str = ""
    type: str = _OCR_BLOCK_TYPE_DEFAULT
    speaker_visual_id: str = ""
    speaker_character_id: str = ""
    tone: str = ""
    importance: str = _OCR_IMPORTANCE_DEFAULT
    confidence: float = 0.0
    order: int = 0
    salience_score: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "raw_text": self.raw_text,
            "translated_text": self.translated_text,
            "type": self.type,
            "speaker_visual_id": self.speaker_visual_id,
            "speaker_character_id": self.speaker_character_id,
            "tone": self.tone,
            "importance": self.importance,
            "confidence": self.confidence,
            "order": self.order,
            "salience_score": self.salience_score,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "OcrBlock":
        d = _dict(data)
        return cls(
            block_id=_str(d.get("block_id")),
            raw_text=_str(d.get("raw_text")),
            translated_text=_str(d.get("translated_text")),
            type=_enum(d.get("type"), _OCR_BLOCK_TYPE_ALLOWED, _OCR_BLOCK_TYPE_DEFAULT),
            speaker_visual_id=_str(d.get("speaker_visual_id")),
            speaker_character_id=_str(d.get("speaker_character_id")),
            tone=_str(d.get("tone")),
            importance=_enum(d.get("importance"), _OCR_IMPORTANCE_ALLOWED, _OCR_IMPORTANCE_DEFAULT),
            confidence=_float(d.get("confidence")),
            order=_int(d.get("order")),
            salience_score=_int(d.get("salience_score")),
        )


# ---------------------------------------------------------------------------
# EvidencePacket
# ---------------------------------------------------------------------------


@dataclass
class EvidencePacket:
    """Output của Vision/OCR Agent sau khi normalize qua EvidenceMixin."""

    schema_version: str = "1.0"
    target_key: str = ""
    frame_index: int = 0
    image_signature: str = ""
    visual_event: str = ""
    scene: SceneContext = field(default_factory=SceneContext)
    characters_visible: list[CharacterEvidence] = field(default_factory=list)
    ocr_blocks: list[OcrBlock] = field(default_factory=list)
    visual_only_actions: list[str] = field(default_factory=list)
    uncertainties: list[str] = field(default_factory=list)
    do_not_assume: list[str] = field(default_factory=list)
    confidence: float = 0.0
    flags: list[str] = field(default_factory=list)
    salience_scores: dict[str, int] = field(default_factory=dict)
    frame_weight: str = _FRAME_WEIGHT_DEFAULT
    inference_level: str = _INFERENCE_LEVEL_DEFAULT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "target_key": self.target_key,
            "frame_index": self.frame_index,
            "image_signature": self.image_signature,
            "visual_event": self.visual_event,
            "scene": self.scene.to_dict(),
            "characters_visible": [c.to_dict() for c in self.characters_visible],
            "ocr_blocks": [b.to_dict() for b in self.ocr_blocks],
            "visual_only_actions": list(self.visual_only_actions),
            "uncertainties": list(self.uncertainties),
            "do_not_assume": list(self.do_not_assume),
            "confidence": self.confidence,
            "flags": list(self.flags),
            "salience_scores": dict(self.salience_scores),
            "frame_weight": self.frame_weight,
            "inference_level": self.inference_level,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "EvidencePacket":
        d = _dict(data)
        return cls(
            schema_version=_str(d.get("schema_version"), "1.0"),
            target_key=_str(d.get("target_key")),
            frame_index=_int(d.get("frame_index")),
            image_signature=_str(d.get("image_signature")),
            visual_event=_str(d.get("visual_event")),
            scene=SceneContext.from_dict(d.get("scene")),
            characters_visible=[
                CharacterEvidence.from_dict(c) for c in _list(d.get("characters_visible"))
            ],
            ocr_blocks=[OcrBlock.from_dict(b) for b in _list(d.get("ocr_blocks"))],
            visual_only_actions=[_str(v) for v in _list(d.get("visual_only_actions"))],
            uncertainties=[_str(v) for v in _list(d.get("uncertainties"))],
            do_not_assume=[_str(v) for v in _list(d.get("do_not_assume"))],
            confidence=_float(d.get("confidence")),
            flags=[_str(v) for v in _list(d.get("flags"))],
            salience_scores={_str(k): _int(v) for k, v in _dict(d.get("salience_scores")).items()},
            frame_weight=_enum(d.get("frame_weight"), _FRAME_WEIGHT_ALLOWED, _FRAME_WEIGHT_DEFAULT),
            inference_level=_enum(
                d.get("inference_level"), _INFERENCE_LEVEL_ALLOWED, _INFERENCE_LEVEL_DEFAULT
            ),
        )


# ---------------------------------------------------------------------------
# ContextPacket sub-types
# ---------------------------------------------------------------------------


@dataclass
class ResolvedCharacter:
    """Nhân vật đã được resolve với usage_rule."""

    visual_id: str = ""
    character_id: str = ""
    display_name: str = ""
    narrator_ref: str = ""
    pronoun: str = ""
    confidence: float = 0.0
    usage_rule: str = _USAGE_RULE_DEFAULT
    first_label: str = ""
    short_label: str = ""
    forbidden_refs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "visual_id": self.visual_id,
            "character_id": self.character_id,
            "display_name": self.display_name,
            "narrator_ref": self.narrator_ref,
            "pronoun": self.pronoun,
            "confidence": self.confidence,
            "usage_rule": self.usage_rule,
            "first_label": self.first_label,
            "short_label": self.short_label,
            "forbidden_refs": list(self.forbidden_refs),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ResolvedCharacter":
        d = _dict(data)
        return cls(
            visual_id=_str(d.get("visual_id")),
            character_id=_str(d.get("character_id")),
            display_name=_str(d.get("display_name")),
            narrator_ref=_str(d.get("narrator_ref")),
            pronoun=_str(d.get("pronoun")),
            confidence=_float(d.get("confidence")),
            usage_rule=_enum(d.get("usage_rule"), _USAGE_RULE_ALLOWED, _USAGE_RULE_DEFAULT),
            first_label=_str(d.get("first_label")),
            short_label=_str(d.get("short_label")),
            forbidden_refs=[_str(v) for v in _list(d.get("forbidden_refs"))],
        )


@dataclass
class CharacterRefLock:
    """Khóa cách gọi nhân vật theo char_id."""

    display_name: str = ""
    narrator_ref: str = ""
    pronoun: str = ""
    confidence: float = 0.0
    usage_rule: str = _USAGE_RULE_DEFAULT
    first_label: str = ""
    short_label: str = ""
    forbidden_refs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "display_name": self.display_name,
            "narrator_ref": self.narrator_ref,
            "pronoun": self.pronoun,
            "confidence": self.confidence,
            "usage_rule": self.usage_rule,
            "first_label": self.first_label,
            "short_label": self.short_label,
            "forbidden_refs": list(self.forbidden_refs),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "CharacterRefLock":
        d = _dict(data)
        return cls(
            display_name=_str(d.get("display_name")),
            narrator_ref=_str(d.get("narrator_ref")),
            pronoun=_str(d.get("pronoun")),
            confidence=_float(d.get("confidence")),
            usage_rule=_enum(d.get("usage_rule"), _USAGE_RULE_ALLOWED, _USAGE_RULE_DEFAULT),
            first_label=_str(d.get("first_label")),
            short_label=_str(d.get("short_label")),
            forbidden_refs=[_str(v) for v in _list(d.get("forbidden_refs"))],
        )


@dataclass
class TargetTextShape:
    """Hình dạng mục tiêu của text output."""

    sentences: str = "1"
    max_chars_soft: int = 90
    max_chars_hard: int = 240
    quote_policy: str = _QUOTE_POLICY_DEFAULT

    def to_dict(self) -> dict[str, Any]:
        return {
            "sentences": self.sentences,
            "max_chars_soft": self.max_chars_soft,
            "max_chars_hard": self.max_chars_hard,
            "quote_policy": self.quote_policy,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "TargetTextShape":
        d = _dict(data)
        return cls(
            sentences=_str(d.get("sentences"), "1"),
            max_chars_soft=_int(d.get("max_chars_soft"), 90),
            max_chars_hard=_int(d.get("max_chars_hard"), 240),
            quote_policy=_enum(d.get("quote_policy"), _QUOTE_POLICY_ALLOWED, _QUOTE_POLICY_DEFAULT),
        )


@dataclass
class ContinuityStateUpdate:
    """Cập nhật trạng thái continuity sau frame."""

    last_event: str = ""
    active_characters: list[str] = field(default_factory=list)
    open_threads: list[str] = field(default_factory=list)
    current_scene: str = ""
    tension_level: int = 4
    tension_delta: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "last_event": self.last_event,
            "active_characters": list(self.active_characters),
            "open_threads": list(self.open_threads),
            "current_scene": self.current_scene,
            "tension_level": self.tension_level,
            "tension_delta": self.tension_delta,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ContinuityStateUpdate":
        d = _dict(data)
        return cls(
            last_event=_str(d.get("last_event")),
            active_characters=[_str(v) for v in _list(d.get("active_characters"))],
            open_threads=[_str(v) for v in _list(d.get("open_threads"))],
            current_scene=_str(d.get("current_scene")),
            tension_level=_int(d.get("tension_level"), 4),
            tension_delta=_int(d.get("tension_delta")),
        )


# ---------------------------------------------------------------------------
# ContextPacket
# ---------------------------------------------------------------------------


@dataclass
class ContextPacket:
    """Output của NarrativeContextEngine."""

    schema_version: str = "1.0"
    frame_index: int = 0
    target_key: str = ""
    # Frame classification
    frame_role: str = _FRAME_ROLE_DEFAULT
    tempo: str = _TEMPO_DEFAULT
    story_beat: str = ""
    main_event: str = ""
    # Continuity
    continuity_line: str = ""
    # Character resolution
    resolved_characters: list[ResolvedCharacter] = field(default_factory=list)
    character_reference_lock: dict[str, CharacterRefLock] = field(default_factory=dict)
    # Constraints
    must_include: list[str] = field(default_factory=list)
    may_include: list[str] = field(default_factory=list)
    must_avoid: list[str] = field(default_factory=list)
    # Composition
    composition_mode: str = _COMPOSITION_MODE_DEFAULT
    target_text_shape: TargetTextShape = field(default_factory=TargetTextShape)
    # Narrative guidance
    narrative_pressure: str = _NARRATIVE_PRESSURE_DEFAULT
    focus_subject: str = ""
    reveal_priority: bool = False
    avoid_absolute_claims: bool = False
    energy_target: str = _ENERGY_TARGET_DEFAULT
    # State update
    continuity_state_update: ContinuityStateUpdate = field(default_factory=ContinuityStateUpdate)
    open_threads: list[str] = field(default_factory=list)
    tension_level: int = 4
    # Debug
    risk_flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "frame_index": self.frame_index,
            "target_key": self.target_key,
            "frame_role": self.frame_role,
            "tempo": self.tempo,
            "story_beat": self.story_beat,
            "main_event": self.main_event,
            "continuity_line": self.continuity_line,
            "resolved_characters": [c.to_dict() for c in self.resolved_characters],
            "character_reference_lock": {
                k: v.to_dict() for k, v in self.character_reference_lock.items()
            },
            "must_include": list(self.must_include),
            "may_include": list(self.may_include),
            "must_avoid": list(self.must_avoid),
            "composition_mode": self.composition_mode,
            "target_text_shape": self.target_text_shape.to_dict(),
            "narrative_pressure": self.narrative_pressure,
            "focus_subject": self.focus_subject,
            "reveal_priority": self.reveal_priority,
            "avoid_absolute_claims": self.avoid_absolute_claims,
            "energy_target": self.energy_target,
            "continuity_state_update": self.continuity_state_update.to_dict(),
            "open_threads": list(self.open_threads),
            "tension_level": self.tension_level,
            "risk_flags": list(self.risk_flags),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "ContextPacket":
        d = _dict(data)
        char_ref_lock_raw = _dict(d.get("character_reference_lock"))
        char_ref_lock = {
            _str(k): CharacterRefLock.from_dict(v) for k, v in char_ref_lock_raw.items()
        }
        return cls(
            schema_version=_str(d.get("schema_version"), "1.0"),
            frame_index=_int(d.get("frame_index")),
            target_key=_str(d.get("target_key")),
            frame_role=_enum(d.get("frame_role"), _FRAME_ROLE_ALLOWED, _FRAME_ROLE_DEFAULT),
            tempo=_enum(d.get("tempo"), _TEMPO_ALLOWED, _TEMPO_DEFAULT),
            story_beat=_str(d.get("story_beat")),
            main_event=_str(d.get("main_event")),
            continuity_line=_str(d.get("continuity_line")),
            resolved_characters=[
                ResolvedCharacter.from_dict(c) for c in _list(d.get("resolved_characters"))
            ],
            character_reference_lock=char_ref_lock,
            must_include=[_str(v) for v in _list(d.get("must_include"))],
            may_include=[_str(v) for v in _list(d.get("may_include"))],
            must_avoid=[_str(v) for v in _list(d.get("must_avoid"))],
            composition_mode=_enum(
                d.get("composition_mode"),
                _COMPOSITION_MODE_ALLOWED,
                _COMPOSITION_MODE_DEFAULT,
            ),
            target_text_shape=TargetTextShape.from_dict(d.get("target_text_shape")),
            narrative_pressure=_enum(
                d.get("narrative_pressure"),
                _NARRATIVE_PRESSURE_ALLOWED,
                _NARRATIVE_PRESSURE_DEFAULT,
            ),
            focus_subject=_str(d.get("focus_subject")),
            reveal_priority=_bool(d.get("reveal_priority")),
            avoid_absolute_claims=_bool(d.get("avoid_absolute_claims")),
            energy_target=_enum(
                d.get("energy_target"), _ENERGY_TARGET_ALLOWED, _ENERGY_TARGET_DEFAULT
            ),
            continuity_state_update=ContinuityStateUpdate.from_dict(
                d.get("continuity_state_update")
            ),
            open_threads=[_str(v) for v in _list(d.get("open_threads"))],
            tension_level=_int(d.get("tension_level"), 4),
            risk_flags=[_str(v) for v in _list(d.get("risk_flags"))],
        )


# ---------------------------------------------------------------------------
# WriterPacket
# ---------------------------------------------------------------------------


@dataclass
class WriterPacket:
    """Output của Writer Agent."""

    text_tts: str = ""
    used_evidence: list[str] = field(default_factory=list)
    used_character_refs: dict[str, str] = field(default_factory=dict)
    composition_mode: str = _COMPOSITION_MODE_DEFAULT
    writer_confidence: str = _WRITER_CONFIDENCE_DEFAULT
    reasoning_short: str = ""
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text_tts": self.text_tts,
            "used_evidence": list(self.used_evidence),
            "used_character_refs": dict(self.used_character_refs),
            "composition_mode": self.composition_mode,
            "writer_confidence": self.writer_confidence,
            "reasoning_short": self.reasoning_short,
            "flags": list(self.flags),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "WriterPacket":
        d = _dict(data)
        return cls(
            text_tts=_str(d.get("text_tts")),
            used_evidence=[_str(v) for v in _list(d.get("used_evidence"))],
            used_character_refs={
                _str(k): _str(v) for k, v in _dict(d.get("used_character_refs")).items()
            },
            composition_mode=_enum(
                d.get("composition_mode"),
                _COMPOSITION_MODE_ALLOWED,
                _COMPOSITION_MODE_DEFAULT,
            ),
            writer_confidence=_enum(
                d.get("writer_confidence"),
                _WRITER_CONFIDENCE_ALLOWED,
                _WRITER_CONFIDENCE_DEFAULT,
            ),
            reasoning_short=_str(d.get("reasoning_short")),
            flags=[_str(v) for v in _list(d.get("flags"))],
        )


# ---------------------------------------------------------------------------
# FinalCheckResult
# ---------------------------------------------------------------------------


@dataclass
class FinalCheckResult:
    """Output của FinalCheck validator."""

    schema_version: str = "1.0"
    valid: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    repairable: bool = False
    quality_score: float = 0.0
    needs_human_review: bool = False
    checks_passed: list[str] = field(default_factory=list)
    checks_failed: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "valid": self.valid,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "repairable": self.repairable,
            "quality_score": self.quality_score,
            "needs_human_review": self.needs_human_review,
            "checks_passed": list(self.checks_passed),
            "checks_failed": list(self.checks_failed),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "FinalCheckResult":
        d = _dict(data)
        return cls(
            schema_version=_str(d.get("schema_version"), "1.0"),
            valid=_bool(d.get("valid")),
            errors=[_str(v) for v in _list(d.get("errors"))],
            warnings=[_str(v) for v in _list(d.get("warnings"))],
            repairable=_bool(d.get("repairable")),
            quality_score=_float(d.get("quality_score")),
            needs_human_review=_bool(d.get("needs_human_review")),
            checks_passed=[_str(v) for v in _list(d.get("checks_passed"))],
            checks_failed=[_str(v) for v in _list(d.get("checks_failed"))],
        )


# ---------------------------------------------------------------------------
# Memory Model schemas (4 tiers)
# ---------------------------------------------------------------------------


@dataclass
class MemorySource:
    """Nguồn của một memory fact."""

    kind: str = ""  # "vision" | "writer" | "user" | "inference"
    frame_index: int = 0
    project_uid: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "frame_index": self.frame_index,
            "project_uid": self.project_uid,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "MemorySource":
        d = _dict(data)
        return cls(
            kind=_str(d.get("kind")),
            frame_index=_int(d.get("frame_index")),
            project_uid=_str(d.get("project_uid")),
        )


@dataclass
class HardMemoryFact:
    """Hard Memory — fact đã xác nhận (confidence >= 0.75)."""

    type: str = "hard_fact"
    fact_id: str = ""
    story_id: str = ""
    content: str = ""
    entities: list[str] = field(default_factory=list)
    source: MemorySource = field(default_factory=MemorySource)
    confidence: float = 0.0
    status: str = "confirmed"
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "fact_id": self.fact_id,
            "story_id": self.story_id,
            "content": self.content,
            "entities": list(self.entities),
            "source": self.source.to_dict(),
            "confidence": self.confidence,
            "status": self.status,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "HardMemoryFact":
        d = _dict(data)
        return cls(
            type=_str(d.get("type"), "hard_fact"),
            fact_id=_str(d.get("fact_id")),
            story_id=_str(d.get("story_id")),
            content=_str(d.get("content")),
            entities=[_str(v) for v in _list(d.get("entities"))],
            source=MemorySource.from_dict(d.get("source")),
            confidence=_float(d.get("confidence")),
            status=_str(d.get("status"), "confirmed"),
            updated_at=_str(d.get("updated_at")),
        )


@dataclass
class UncertainMemoryFact:
    """Uncertain Memory — giả thuyết chưa chắc (confidence < 0.75)."""

    type: str = "uncertain_fact"
    content: str = ""
    entities: list[str] = field(default_factory=list)
    confidence: float = 0.0
    status: str = "hypothesis"
    allowed_usage: str = "do_not_state_as_fact"
    source_frames: list[int] = field(default_factory=list)
    confirmation_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "content": self.content,
            "entities": list(self.entities),
            "confidence": self.confidence,
            "status": self.status,
            "allowed_usage": self.allowed_usage,
            "source_frames": list(self.source_frames),
            "confirmation_count": self.confirmation_count,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "UncertainMemoryFact":
        d = _dict(data)
        return cls(
            type=_str(d.get("type"), "uncertain_fact"),
            content=_str(d.get("content")),
            entities=[_str(v) for v in _list(d.get("entities"))],
            confidence=_float(d.get("confidence")),
            status=_str(d.get("status"), "hypothesis"),
            allowed_usage=_str(d.get("allowed_usage"), "do_not_state_as_fact"),
            source_frames=[_int(v) for v in _list(d.get("source_frames"))],
            confirmation_count=_int(d.get("confirmation_count")),
        )


@dataclass
class StyleMemory:
    """Style Memory — cấu hình văn phong."""

    narration_style: str = "review_youtube_fast"
    sentence_target: str = "1-2 câu"
    max_chars_soft: int = 120
    tone: str = "gọn, căng, tự nhiên"
    allowed_refs: list[str] = field(default_factory=list)
    forbidden_openers: list[str] = field(default_factory=list)
    avoid_repetition_window: int = 8
    tts_notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "narration_style": self.narration_style,
            "sentence_target": self.sentence_target,
            "max_chars_soft": self.max_chars_soft,
            "tone": self.tone,
            "allowed_refs": list(self.allowed_refs),
            "forbidden_openers": list(self.forbidden_openers),
            "avoid_repetition_window": self.avoid_repetition_window,
            "tts_notes": self.tts_notes,
        }

    @classmethod
    def from_dict(cls, data: Any) -> "StyleMemory":
        d = _dict(data)
        return cls(
            narration_style=_str(d.get("narration_style"), "review_youtube_fast"),
            sentence_target=_str(d.get("sentence_target"), "1-2 câu"),
            max_chars_soft=_int(d.get("max_chars_soft"), 120),
            tone=_str(d.get("tone"), "gọn, căng, tự nhiên"),
            allowed_refs=[_str(v) for v in _list(d.get("allowed_refs"))],
            forbidden_openers=[_str(v) for v in _list(d.get("forbidden_openers"))],
            avoid_repetition_window=_int(d.get("avoid_repetition_window"), 8),
            tts_notes=_str(d.get("tts_notes")),
        )


# ---------------------------------------------------------------------------
# Public exports
# ---------------------------------------------------------------------------

__all__ = [
    # EvidencePacket và sub-types
    "SceneContext",
    "CharacterEvidence",
    "OcrBlock",
    "EvidencePacket",
    # ContextPacket và sub-types
    "ResolvedCharacter",
    "CharacterRefLock",
    "TargetTextShape",
    "ContinuityStateUpdate",
    "ContextPacket",
    # WriterPacket
    "WriterPacket",
    # FinalCheckResult
    "FinalCheckResult",
    # Memory Model
    "MemorySource",
    "HardMemoryFact",
    "UncertainMemoryFact",
    "StyleMemory",
    # Allowed sets (useful for validation elsewhere)
    "_FRAME_ROLE_ALLOWED",
    "_FRAME_ROLE_DEFAULT",
    "_TEMPO_ALLOWED",
    "_TEMPO_DEFAULT",
    "_USAGE_RULE_ALLOWED",
    "_USAGE_RULE_DEFAULT",
]
