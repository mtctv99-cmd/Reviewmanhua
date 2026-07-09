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


@dataclass(slots=True)
class CharLocks:
    """Naming constraints for the writer on a single frame."""

    allowed_names: list[str] = field(default_factory=list)
    allowed_descriptors: dict[str, str] = field(default_factory=dict)
    forbidden_names: list[str] = field(default_factory=list)
    speaker_ref: str = ""
    usage_rule: str = "neutral_ref"  # can_name|neutral_ref|describe_only


@dataclass(slots=True)
class Draft:
    """A writer's draft narration before critique.

    Sau refactor v3.1: chỉ còn 1 trường ``text`` liền mạch (đã embed
    inline dialogue/SFX/system + paraphrase narration_box). UI và TTS
    đều đọc trường này. Marker ``[Hệ thống]/[Lời dẫn]/[Âm thanh]`` và
    pattern ``Speaker: "..."`` bị Critic hard-fail.
    """

    frame_index: int
    text: str = ""
    opener: str = ""
    connector: str = ""
    speaker_id: str = ""
    is_narration_heavy: bool = False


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
class CriticReport:
    """Result of one critic review pass."""

    frame_index: int
    passed: bool = False
    score: float = 0.0  # 0..10
    issues: list[str] = field(default_factory=list)
    repaired_text: str = ""
    needs_review: bool = False


@dataclass(slots=True)
class FrameResult:
    """Final narration for a frame after the critic loop.

    Sau refactor v3.1: ``narration_text`` là đoạn liền mạch duy nhất
    (đã embed inline dialogue/SFX/system, không marker). TTS và UI
    đọc trực tiếp trường này. ``ocr_raw_typed`` giữ raw OCR đã phân
    loại từ Vision cho audit/debug.
    """

    frame_index: int
    narration_text: str = ""
    error: str = ""
    is_narration_heavy: bool = False
    critic_score: float = 0.0
    critic_issues: list[str] = field(default_factory=list)
    needs_review: bool = False
    rounds: int = 0
    speaker_id: str = ""
    # Snapshot of the evidence the writer/critic decided from. Persisting it
    # next to the frame lets the editor surface "why was this scored 6?" and
    # makes downstream audit/debug possible without replaying the run.
    scene_id: str = ""
    scene_purpose: str = ""
    scene_tempo: str = ""
    visual_event: str = ""
    scene_description: str = ""
    emotion: str = ""
    camera_focus: str = ""
    importance_score: float = 0.0
    scene_tension: float = 0.0
    vision_confidence: float = 0.0
    # Raw typed OCR snapshot for audit. UI ẩn theo mặc định, hiện qua
    # toggle "Audit". Pipeline KHÔNG ghép field này vào TTS hay UI text.
    ocr_raw_typed: list[dict[str, Any]] = field(default_factory=list)
    characters_visible: list[str] = field(default_factory=list)
    unmatched_candidates: list[dict[str, Any]] = field(default_factory=list)
    prosody: dict[str, Any] = field(default_factory=dict)
