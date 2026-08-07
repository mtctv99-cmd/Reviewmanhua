"""Shared dataclasses for the narration engine v3 (agent architecture).

These are intentionally standalone (not inheriting from streaming_pipeline)
so the old V->S->W engine can be deleted later without breaking the agent.
Fields mirror the streaming Evidence shape closely enough to reuse the
proven vision/writer prompts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class CharacterBibleEntry:
    """Persistent state for one character across the chapter."""

    character_id: str = ""
    display_name: str = ""
    canonical_name: str = ""
    visual_descriptors: list[str] = field(default_factory=list)
    role: str = ""
    unlocked: bool = False
    unlock_frame: int = -1
    last_seen_frame: int = -1
    relationship: str = ""
    aliases: list[str] = field(default_factory=list)
    gender_hint: str = "unknown"
    confidence: float = 0.0
    # ── Xưng hô ───────────────────────────────────────────────────
    pronoun: str = ""  # "hắn" | "anh" | "cô" | "nó" | "hắn ta"...
    fallback_ref: str = ""  # tên gọi khi chưa unlock (VD: "thanh niên", "ông lão")
    address_notes: str = ""  # chỉ dẫn đặc biệt (VD: "gọi 'Lưu Hồng Viễn' sau khi hồi sinh")


@dataclass
class SceneContext:
    """Scene-level context produced by Context Builder (Trạm 2)."""

    scene_id: str = ""
    frame_indices: list[int] = field(default_factory=list)
    vision_outputs: list[VisionOutput] = field(default_factory=list)
    summary: str = ""
    energy_curve: list[float] = field(default_factory=list)
    boundary_type: str = "continuous"  # continuous|transition|hard_cut
    is_scene_end: bool = False
    hook: str = ""
    unlocked_names: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class VisionOutput:
    """Raw structured output from Vision Analyzer before coercion to Evidence."""

    frame_index: int
    frame_type: str = "action"
    visual_event: str = ""
    characters: list[dict[str, Any]] = field(default_factory=list)
    text_elements: list[dict[str, Any]] = field(default_factory=list)
    emotion: str = ""
    camera_focus: str = ""
    importance_score: float = 0.5
    scene_tension: float = 0.0
    scene_tempo: str = ""
    confidence: float = 0.0
    reasoning: str = ""
    continuity_type: str = "none"
    continuity_line: str = ""
    extraction_failed: bool = False
    narration_text: str = ""
    compressed_summary: str = ""


@dataclass(slots=True)
class FrameRef:
    """A frame to narrate: its index + on-disk image path."""

    index: int
    image_path: str = ""
    image_hash: str = ""


@dataclass(slots=True)
class Scene:
    """A group of consecutive frames forming one narrative beat.

    ``frame_indices`` is capped at 5 to match Copilot MAX_ATTACHMENTS so the
    whole scene can be analysed in a single multi-image vision call.
    """

    scene_id: str
    frame_indices: list[int]
    purpose: str = (
        "setup"  # setup|tension_rise|reveal|impact|aftermath|transition|dialogue_exchange|character_intro
    )
    tempo: str = "medium"  # high|medium|low|pause
    emotion: str = ""
    primary_beat_frame: int = 0
    core_message_vi: str = ""

    def needs_deep_rag(self) -> bool:
        """Decision D2: lore-heavy scenes pull more story context."""
        return self.purpose in {"reveal", "character_intro"}

    def skip_rag(self) -> bool:
        return self.purpose == "transition"


@dataclass(slots=True)
class DirectorPlan:
    """Chỉ đạo sản xuất từ SceneDirector (Narrative Brain) cho 1 frame."""

    story_function: str = ""  # buildup|climax|impact|aftermath|dialogue|transition|setup
    beat: str = ""
    must_mention: list[str] = field(default_factory=list)
    must_keep_ocr: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    writer_intent: str = ""


@dataclass(slots=True)
class Evidence:
    """Structured visual evidence extracted from one frame."""

    frame_index: int
    frame_type: str = "action"
    visual_event: str = ""
    scene: str = ""
    ocr_blocks: list[str] = field(default_factory=list)
    ocr_typed: list[dict[str, Any]] = field(default_factory=list)
    characters_visible: list[str] = field(default_factory=list)
    unmatched_candidates: list[dict[str, Any]] = field(default_factory=list)
    emotion: str = ""
    camera_focus: str = ""
    continuity_type: str = "none"
    continuity_line: str = ""
    importance_score: float = 0.5
    scene_tension: float = 0.0
    confidence: float = 0.0
    extraction_failed: bool = False
    director_plan: DirectorPlan | None = None

    def is_thin(self) -> bool:
        """Decision D1: thin/failed evidence triggers single-image re-vision."""
        if self.extraction_failed:
            return True
        if not self.visual_event.strip():
            return True
        return self.confidence < 0.35


# --- MỚI: Các cấu trúc dữ liệu chặt chẽ cho 5 trạm ---


@dataclass(slots=True)
class OcrTranslation:
    raw_ocr: str = ""
    corrected_ocr: str = ""
    translated_vi: str = ""
    must_include: bool = True
    type: str = "dialogue"
    speaker: str = "unknown"


@dataclass(slots=True)
class CharacterResolution:
    temp_id: str = ""
    resolved_character_id: str = "unknown"
    confidence: float = 0.0
    reason: str = ""


@dataclass(slots=True)
class WriterGuidance:
    focus: str = ""
    must_include_lines: list[dict[str, str]] = field(default_factory=list)
    ocr_plan: list[dict[str, str]] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    tone: str = ""


@dataclass(slots=True)
class LogicOutput:
    """Đầu ra của Logic Agent (Trạm 2)"""

    ocr_translations: list[OcrTranslation] = field(default_factory=list)
    character_resolutions: list[CharacterResolution] = field(default_factory=list)
    event_summary: str = ""
    writer_guidance: WriterGuidance = field(default_factory=WriterGuidance)


@dataclass(slots=True)
class WriterOutput:
    """Đầu ra của Writer Agent (Trạm 3)"""

    tts_script: str = ""
    included_ocr: list[str] = field(default_factory=list)
    style_notes: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class QCIssue:
    type: str = ""
    frame_index: int = -1
    severity: str = "medium"
    description: str = ""
    suggested_fix: str = ""


@dataclass(slots=True)
class QCReport:
    """Đầu ra của QC Agent (Trạm 4)"""

    status: str = "pass"  # pass | fail
    issues: list[QCIssue] = field(default_factory=list)
    repair_instruction: str = ""


@dataclass(slots=True)
class RepairOutput:
    """Đầu ra của Repair Agent (Trạm 5)"""

    repaired_scripts: dict[int, str] = field(default_factory=dict)
    changes_made: list[str] = field(default_factory=list)
    remaining_risks: list[str] = field(default_factory=list)


@dataclass(slots=True)
class FrameSummary:
    """Per-frame tóm tắt cho short-term context."""

    frame_index: int
    visual_event: str = ""
    characters: list[str] = field(default_factory=list)
    actions: list[str] = field(default_factory=list)
    dialogue: list[str] = field(default_factory=list)
    emotion: str = ""
    speaker: str = ""
    compressed_summary: str = ""


@dataclass(slots=True)
class FramePreview:
    """Preview frame tiếp theo — chỉ dùng cho Writer."""

    next_frame_index: int
    visual_event: str = ""
    suspect_characters: list[str] = field(default_factory=list)
    scene_position: str = ""


@dataclass(slots=True)
class FrameResult:
    """Kết quả cuối cùng của 1 frame."""

    frame_index: int
    narration_text: str = ""
    error: str = ""
    is_narration_heavy: bool = False
    speaker_id: str = ""
    scene_id: str = ""
    scene_purpose: str = ""
    visual_event: str = ""
    scene_description: str = ""
    emotion: str = ""
    camera_focus: str = ""
    importance_score: float = 0.0
    scene_tension: float = 0.0
    vision_confidence: float = 0.0
    ocr_raw_typed: list[dict[str, Any]] = field(default_factory=list)
    characters_visible: list[str] = field(default_factory=list)
    unmatched_candidates: list[dict[str, Any]] = field(default_factory=list)
    prosody: dict[str, Any] = field(default_factory=dict)
