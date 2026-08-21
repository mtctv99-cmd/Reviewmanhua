"""Shared data models for the 4-Tier Hierarchical Narration Engine.

Architecture:
- Tier 1 (Vision Reader): FrameEvidence, VisionOutput, FrameRef
- Tier 2 (Story Memory): GlobalMemory, ChapterMemory, SceneMemory, PageFrameMemory
- Tier 3 (Story Planner): EpistemicStatus, PlanGuidance, WriterGuidance, LogicOutput
- Tier 4 (Writer & QC/Repair): WriterOutput, QCIssue, QCReport, RepairOutput
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

# ── Tier 3 Epistemic Status (Fact vs Inference vs Unknown) ─────────────────


class EpistemicStatus(str, Enum):
    """Phân định tính xác thực của dữ kiện trong kịch bản (Tier 3 Story Planner).

    - FACT: Dữ kiện nhìn thấy rõ ràng trên tranh hoặc OCR chắc chắn -> Khẳng định trực tiếp.
    - INFERENCE: Suy luận logic có căn cứ từ bối cảnh trước -> Viết bằng giọng phỏng đoán/mềm.
    - UNKNOWN: Chi tiết chưa rõ, bí ẩn -> Tuyệt đối không tự bịa thông tin.
    """

    FACT = "FACT"
    INFERENCE = "INFERENCE"
    UNKNOWN = "UNKNOWN"


# ── Tier 1 Data Models (Vision Reader & Factual Extraction) ────────────────


@dataclass(slots=True)
class FrameRef:
    """A frame to narrate: its index + on-disk image path."""

    index: int
    image_path: str = ""
    image_hash: str = ""


@dataclass(slots=True)
class DirectorPlan:
    """Chỉ đạo sản xuất từ SceneDirector cho 1 frame."""

    story_function: str = ""  # buildup|climax|impact|aftermath|dialogue|transition|setup
    beat: str = ""
    must_mention: list[str] = field(default_factory=list)
    must_keep_ocr: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    writer_intent: str = ""


@dataclass
class FrameEvidence:
    """Structured factual visual evidence extracted from one frame (Tier 1 Vision Reader).

    Tuyệt đối không chứa văn xuôi phóng tác để triệt tiêu hallucination.
    """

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
    # ── 4-Tier Extensions ─────────────────────────────────────────
    characters: list[dict[str, Any]] = field(default_factory=list)
    location: str = ""
    visual_events: list[str] = field(default_factory=list)
    dialogue_ocr: list[str] = field(default_factory=list)
    importance: float = 0.5
    scene_tempo: str = ""

    def is_thin(self) -> bool:
        """Decision D1: thin/failed evidence triggers single-image re-vision."""
        if self.extraction_failed:
            return True
        if not self.visual_event.strip() and not self.visual_events:
            return True
        return self.confidence < 0.35


# Evidence is an alias for FrameEvidence for complete backward compatibility
Evidence = FrameEvidence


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


# ── Tier 2 Data Models (Hierarchical Story Memory) ─────────────────────────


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
class GlobalMemory:
    """Tier 2 Memory - Cấp 1: Bối cảnh toàn cục bộ truyện (CharacterBible, World Lore, Style Guide)."""

    story_id: str = ""
    character_bible: Any = None
    world_setting: str = ""
    style_guide: str = ""
    forbidden_terms: list[str] = field(default_factory=list)


@dataclass
class ChapterMemory:
    """Tier 2 Memory - Cấp 2: Tiến trình của chương hiện tại (Rolling Summary, Milestones)."""

    chapter_index: int = 1
    chapter_goal: str = ""
    rolling_summary: str = ""
    key_milestones: list[str] = field(default_factory=list)
    character_states: dict[str, Any] = field(default_factory=dict)


@dataclass
class SceneMemory:
    """Tier 2 Memory - Cấp 3: Cửa sổ trượt 10 frame gần nhất (Rolling Scene Context)."""

    scene_id: str = ""
    scene_goal: str = ""
    frame_indices: list[int] = field(default_factory=list)
    recent_narrations: list[str] = field(default_factory=list)
    compressed_scene_history: str = ""
    energy_curve: list[float] = field(default_factory=list)
    current_beat: str = ""


@dataclass
class PageFrameMemory:
    """Tier 2 Memory - Cấp 4: Dữ liệu chi tiết frame hiện tại."""

    frame_index: int = 0
    evidence: Optional[FrameEvidence] = None
    plan_guidance: Optional[PlanGuidance] = None
    writer_guidance: Optional[WriterGuidance] = None
    raw_ocr_lines: list[str] = field(default_factory=list)
    unlocked_in_this_frame: list[str] = field(default_factory=list)


@dataclass
class SceneContext:
    """Scene-level context produced by Context Builder."""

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
class Scene:
    """A group of consecutive frames forming one narrative beat."""

    scene_id: str
    frame_indices: list[int]
    purpose: str = "setup"
    tempo: str = "medium"
    emotion: str = ""
    primary_beat_frame: int = 0
    core_message_vi: str = ""

    def needs_deep_rag(self) -> bool:
        """Decision D2: lore-heavy scenes pull more story context."""
        return self.purpose in {"reveal", "character_intro"}

    def skip_rag(self) -> bool:
        return self.purpose == "transition"


# ── Tier 3 Data Models (Story Planner: Fact vs Inference & Guidance) ───────


@dataclass
class PlanGuidance:
    """Chỉ đạo kịch bản phân cảnh từ Tier 3 Story Planner."""

    scene_goal: str = ""
    narrative_hook: str = ""
    climax_target: str = ""
    key_events: list[str] = field(default_factory=list)
    epistemic_tags: dict[str, EpistemicStatus] = field(default_factory=dict)
    pacing_instruction: str = ""
    foreshadowing_hints: list[str] = field(default_factory=list)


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


@dataclass
class WriterGuidance:
    """Chỉ đạo chi tiết cho Writer từ Logic / Story Planner."""

    focus: str = ""
    must_include_lines: list[dict[str, str]] = field(default_factory=list)
    ocr_plan: list[dict[str, str]] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    tone: str = ""
    naming_directive: str = ""


@dataclass(slots=True)
class LogicOutput:
    """Đầu ra của Logic / Story Planner Agent."""

    ocr_translations: list[OcrTranslation] = field(default_factory=list)
    character_resolutions: list[CharacterResolution] = field(default_factory=list)
    event_summary: str = ""
    writer_guidance: WriterGuidance = field(default_factory=WriterGuidance)
    plan_guidance: Optional[PlanGuidance] = None


# ── Tier 4 Data Models (Narration Writer, 4D QC & Repair) ──────────────────


@dataclass(slots=True)
class WriterOutput:
    """Đầu ra của Writer Agent (Trạm 3)."""

    tts_script: str = ""
    included_ocr: list[str] = field(default_factory=list)
    style_notes: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass
class QCIssue:
    """Mô tả một vấn đề phát hiện qua kiểm duyệt 4 chiều."""

    type: str = ""
    frame_index: int = -1
    severity: str = "medium"  # low | medium | high | critical
    description: str = ""
    suggested_fix: str = ""
    dimension: str = "TTS Flow"  # "Fact Check" | "Continuity" | "Narrative Hook" | "TTS Flow"


@dataclass
class QCReport:
    """Đầu ra của QC Agent (Trạm 4) kiểm duyệt 4 chiều."""

    status: str = "pass"  # pass | fail
    issues: list[QCIssue] = field(default_factory=list)
    repair_instruction: str = ""
    repair_instructions: dict[int, str] = field(default_factory=dict)
    dimension_scores: dict[str, float] = field(default_factory=dict)


@dataclass(slots=True)
class RepairOutput:
    """Đầu ra của Repair Agent (Trạm 5)."""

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


# Lazy / dynamic re-export to avoid circular imports
def __getattr__(name: str) -> Any:
    if name in {"NarrationGraphState", "create_initial_state"}:
        from app_backend.narration.graph_state import (
            NarrationGraphState,
            create_initial_state,
        )

        globals()["NarrationGraphState"] = NarrationGraphState
        globals()["create_initial_state"] = create_initial_state
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "EpistemicStatus",
    "CharacterBibleEntry",
    "SceneContext",
    "VisionOutput",
    "FrameRef",
    "Scene",
    "DirectorPlan",
    "Evidence",
    "FrameEvidence",
    "GlobalMemory",
    "ChapterMemory",
    "SceneMemory",
    "PageFrameMemory",
    "PlanGuidance",
    "OcrTranslation",
    "CharacterResolution",
    "WriterGuidance",
    "LogicOutput",
    "WriterOutput",
    "QCIssue",
    "QCReport",
    "RepairOutput",
    "FrameSummary",
    "FramePreview",
    "FrameResult",
]
