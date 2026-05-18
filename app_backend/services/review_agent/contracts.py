from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, cast

ReviewMode = Literal["quick", "engaging", "detailed"]
ReviewRunStatus = Literal["pending", "running", "completed", "failed", "cancelled"]
OcrBlockType = Literal[
    "dialogue",
    "thought",
    "narration_box",
    "system",
    "system_ui",
    "sfx",
    "sign_ui",
    "metadata",
    "other",
]
Severity = Literal["low", "medium", "high"]
EvidenceRisk = Literal["low", "medium", "high"]
ScriptSegmentStatus = Literal[
    "draft",
    "approved",
    "needs_rewrite",
    "needs_revision",
    "user_edited",
]


def safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_review_mode(value: Any) -> ReviewMode:
    return cast(ReviewMode, value if value in {"quick", "engaging", "detailed"} else "engaging")


def parse_ocr_block_type(value: Any) -> OcrBlockType:
    return cast(
        OcrBlockType,
        (
            value
            if value
            in {
                "dialogue",
                "thought",
                "narration_box",
                "system",
                "system_ui",
                "sfx",
                "sign_ui",
                "metadata",
                "other",
            }
            else "other"
        ),
    )


def parse_severity(value: Any) -> Severity:
    return cast(Severity, value if value in {"low", "medium", "high"} else "medium")


def parse_evidence_risk(value: Any) -> EvidenceRisk:
    return cast(EvidenceRisk, value if value in {"low", "medium", "high"} else "low")


def parse_script_status(value: Any) -> ScriptSegmentStatus:
    return cast(
        ScriptSegmentStatus,
        (
            value
            if value in {"draft", "approved", "needs_rewrite", "needs_revision", "user_edited"}
            else "draft"
        ),
    )


def clamp_confidence(value: Any, default: float = 0.0) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        confidence = default
    return max(0.0, min(1.0, confidence))


@dataclass(slots=True)
class ReviewAgentRunConfig:
    project_id: str = "current"
    story_id: str | None = None
    mode: ReviewMode = "engaging"
    frame_start: int = 1
    frame_end: int | None = None
    auto_render: bool = False
    write_policy: str = "draft_only"
    model_overrides: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReviewAgentRunConfig":
        frame_start = max(1, safe_int(data.get("frame_start"), 1))
        raw_frame_end = data.get("frame_end")
        frame_end = safe_int(raw_frame_end) if raw_frame_end is not None else None
        raw_overrides = data.get("model_overrides")
        model_overrides = (
            {
                str(key): str(value)
                for key, value in raw_overrides.items()
                if str(key) and str(value)
            }
            if isinstance(raw_overrides, dict)
            else {}
        )
        return cls(
            project_id=str(data.get("project_id") or "current"),
            story_id=str(data["story_id"]) if data.get("story_id") else None,
            mode=parse_review_mode(data.get("mode")),
            frame_start=frame_start,
            frame_end=frame_end,
            auto_render=bool(data.get("auto_render", False)),
            write_policy=str(data.get("write_policy") or "draft_only"),
            model_overrides=model_overrides,
        )


@dataclass(slots=True)
class OcrBlock:
    text: str
    type: OcrBlockType = "other"
    speaker_candidate: str = ""
    target_candidate: str = ""
    confidence: float = 0.0
    order: int = 0

    @classmethod
    def from_dict(cls, data: dict[str, Any], order: int = 0) -> "OcrBlock":
        return cls(
            text=str(data.get("text") or ""),
            type=parse_ocr_block_type(data.get("type")),
            speaker_candidate=str(data.get("speaker_candidate") or ""),
            target_candidate=str(data.get("target_candidate") or ""),
            confidence=clamp_confidence(data.get("confidence")),
            order=safe_int(data.get("order"), order),
        )


@dataclass(slots=True)
class VisualCharacter:
    temp_id: str
    description: str
    position: str = ""
    emotion: str = ""
    confidence: float = 0.0

    @classmethod
    def from_dict(cls, data: dict[str, Any], index: int = 0) -> "VisualCharacter":
        return cls(
            temp_id=str(data.get("temp_id") or data.get("id") or f"person_{index + 1}"),
            description=str(data.get("description") or ""),
            position=str(data.get("position") or ""),
            emotion=str(data.get("emotion") or ""),
            confidence=clamp_confidence(data.get("confidence")),
        )


@dataclass(slots=True)
class VisualEvent:
    summary: str
    type: str = "event"
    confidence: float = 0.0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VisualEvent":
        return cls(
            summary=str(data.get("summary") or ""),
            type=str(data.get("type") or "event"),
            confidence=clamp_confidence(data.get("confidence")),
        )


@dataclass(slots=True)
class FrameObservation:
    frame_index: int
    image_hash: str = ""
    ocr_blocks: list[OcrBlock] = field(default_factory=list)
    visual_characters: list[VisualCharacter] = field(default_factory=list)
    visual_events: list[VisualEvent] = field(default_factory=list)
    uncertainties: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FrameObservation":
        return cls(
            frame_index=safe_int(data.get("frame_index"), 0),
            image_hash=str(data.get("image_hash") or ""),
            ocr_blocks=[
                OcrBlock.from_dict(item, index + 1)
                for index, item in enumerate(data.get("ocr_blocks") or [])
                if isinstance(item, dict)
            ],
            visual_characters=[
                VisualCharacter.from_dict(item, index)
                for index, item in enumerate(data.get("visual_characters") or [])
                if isinstance(item, dict)
            ],
            visual_events=[
                VisualEvent.from_dict(item)
                for item in data.get("visual_events") or []
                if isinstance(item, dict)
            ],
            uncertainties=[str(item) for item in data.get("uncertainties") or [] if str(item)],
            raw=dict(data),
        )


@dataclass(slots=True)
class FrameEvidence:
    frame_index: int
    image_hash: str = ""
    ocr_blocks: list[OcrBlock] = field(default_factory=list)
    character_temp_ids: list[str] = field(default_factory=list)
    character_descriptions: dict[str, str] = field(default_factory=dict)
    event_summaries: list[str] = field(default_factory=list)
    uncertainties: list[str] = field(default_factory=list)
    confidence: float = 0.0

    @classmethod
    def from_observation(cls, observation: FrameObservation) -> "FrameEvidence":
        confidence_values = [
            *(block.confidence for block in observation.ocr_blocks),
            *(character.confidence for character in observation.visual_characters),
            *(event.confidence for event in observation.visual_events),
        ]
        confidence = sum(confidence_values) / len(confidence_values) if confidence_values else 0.0
        return cls(
            frame_index=observation.frame_index,
            image_hash=observation.image_hash,
            ocr_blocks=list(observation.ocr_blocks),
            character_temp_ids=[c.temp_id for c in observation.visual_characters],
            character_descriptions={
                c.temp_id: (c.description or "").strip()
                for c in observation.visual_characters
                if (c.description or "").strip()
            },
            event_summaries=[event.summary for event in observation.visual_events if event.summary],
            uncertainties=list(observation.uncertainties),
            confidence=clamp_confidence(confidence),
        )


@dataclass(slots=True)
class CharacterDecision:
    temp_person_id: str
    character_id: str | None = None
    canonical_name: str = ""
    confidence: float = 0.0
    evidence_frames: list[int] = field(default_factory=list)
    reason: str = ""
    user_confirmed: bool = False


@dataclass(slots=True)
class ReviewScene:
    scene_id: str
    scene_index: int
    frames: list[int]
    purpose: str
    pace: str = "medium"
    narration_density: str = "balanced"
    key_beats: list[str] = field(default_factory=list)
    must_tell: bool = False
    suspense_notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class EvidenceLink:
    sentence_index: int
    frame: int
    reason: str
    risk: EvidenceRisk = "low"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvidenceLink":
        return cls(
            sentence_index=safe_int(data.get("sentence_index"), 0),
            frame=safe_int(data.get("frame"), 0),
            reason=str(data.get("reason") or ""),
            risk=parse_evidence_risk(data.get("risk")),
        )


@dataclass(slots=True)
class ScriptSegment:
    segment_id: str
    scene_id: str
    frames: list[int]
    text_tts: str
    target_duration_sec: float | None = None
    style_tags: list[str] = field(default_factory=list)
    evidence_links: list[EvidenceLink] = field(default_factory=list)
    status: ScriptSegmentStatus = "draft"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ScriptSegment":
        target = data.get("target_duration_sec")
        try:
            target_duration_sec = float(target) if target is not None else None
        except (TypeError, ValueError):
            target_duration_sec = None
        return cls(
            segment_id=str(data.get("segment_id") or ""),
            scene_id=str(data.get("scene_id") or ""),
            frames=[safe_int(item) for item in data.get("frames") or []],
            text_tts=str(data.get("text_tts") or ""),
            target_duration_sec=target_duration_sec,
            style_tags=[str(item) for item in data.get("style_tags") or []],
            evidence_links=[
                EvidenceLink.from_dict(item)
                for item in data.get("evidence_links") or []
                if isinstance(item, dict)
            ],
            status=parse_script_status(data.get("status")),
        )


@dataclass(slots=True)
class FrameNarration:
    frame_index: int
    scene_id: str
    text_tts: str
    character_mentions: list[str] = field(default_factory=list)
    evidence_links: list[EvidenceLink] = field(default_factory=list)
    continues_from_previous: bool = False
    leads_to_next: bool = False
    risk: EvidenceRisk = "low"
    status: ScriptSegmentStatus = "draft"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FrameNarration":
        return cls(
            frame_index=safe_int(data.get("frame_index"), 0),
            scene_id=str(data.get("scene_id") or ""),
            text_tts=str(data.get("text_tts") or ""),
            character_mentions=[str(item) for item in data.get("character_mentions") or []],
            evidence_links=[
                EvidenceLink.from_dict(item)
                for item in data.get("evidence_links") or []
                if isinstance(item, dict)
            ],
            continues_from_previous=bool(data.get("continues_from_previous", False)),
            leads_to_next=bool(data.get("leads_to_next", False)),
            risk=parse_evidence_risk(data.get("risk")),
            status=parse_script_status(data.get("status")),
        )


@dataclass(slots=True)
class CriticIssue:
    type: str
    severity: Severity
    problem: str
    fix_instruction: str = ""
    frame: int | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CriticIssue":
        frame = data.get("frame")
        return cls(
            type=str(data.get("type") or "unknown"),
            severity=parse_severity(data.get("severity")),
            problem=str(data.get("problem") or ""),
            fix_instruction=str(data.get("fix_instruction") or ""),
            frame=safe_int(frame) if frame is not None else None,
        )


@dataclass(slots=True)
class CriticReport:
    passed: bool
    score: float
    issues: list[CriticIssue] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CriticReport":
        return cls(
            passed=bool(data.get("pass", data.get("passed", False))),
            score=clamp_confidence(data.get("score")),
            issues=[
                CriticIssue.from_dict(item)
                for item in data.get("issues") or []
                if isinstance(item, dict)
            ],
        )
