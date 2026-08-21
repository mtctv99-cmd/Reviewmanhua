"""State schema and data models for the 4-Tier Hierarchical Narration Engine (LangGraph).

Defines NarrationGraphState TypedDict and create_initial_state factory function.
"""

from __future__ import annotations

from typing import Any, Optional, TypedDict

from app_backend.narration.models import (
    ChapterMemory,
    CharacterBibleEntry,
    EpistemicStatus,
    Evidence,
    FrameEvidence,
    GlobalMemory,
    PageFrameMemory,
    PlanGuidance,
    QCIssue,
    QCReport,
    SceneMemory,
    WriterGuidance,
)


class NarrationGraphState(TypedDict, total=False):
    """LangGraph State schema for 4-tier hierarchical narration generation.

    Carries persistent chapter context across batches, current batch inputs,
    lookahead preview buffers, intermediate station outputs, 4-tier memories,
    and QC/repair loop state.
    """

    # ── Persistent Chapter & Story Context (Tier 2 Memory) ────────────
    rolling_summary: str  # Tóm tắt diễn biến lũy kế (<= 5000 chars)
    character_bible: Any  # CharacterBible instance or dict
    unlocked_characters: set[str]  # Set of unlocked character names / IDs
    chapter_index: int  # Số thứ tự chapter đang xử lý
    story_id: str  # ID của bộ truyện
    global_memory: Optional[GlobalMemory]  # Bộ nhớ toàn cục cấp 1
    chapter_memory: Optional[ChapterMemory]  # Bộ nhớ chương cấp 2
    scene_memory: Optional[SceneMemory]  # Bộ nhớ phân cảnh cấp 3 (10 frames)

    # ── Current Batch Inputs & Lookahead ──────────────────────────────
    current_frame_ids: list[int]  # Danh sách frame_index trong batch (e.g. [1, 2, 3, 4, 5])
    images_paths: dict[int, str]  # Map {frame_index: image_file_path}
    lookahead_evidences: dict[int, FrameEvidence]  # Buffer quét trước 5-10 frames

    # ── Station 1 (Vision) Outputs ────────────────────────────────────
    evidences: dict[int, FrameEvidence]  # Map {frame_index: FrameEvidence}

    # ── Station 2 (Story Planner & Logic) Outputs ─────────────────────
    plan_guidance: dict[int, PlanGuidance]  # Map {frame_index: PlanGuidance} (Tier 3)
    logic_guidance: dict[int, WriterGuidance]  # Map {frame_index: WriterGuidance}

    # ── Station 3 (Writer) Outputs ────────────────────────────────────
    draft_scripts: dict[int, str]  # Map {frame_index: generated_tts_script}
    final_scripts: dict[
        int, str
    ]  # Map {frame_index: final_sanitized_script} (khởi tạo = draft_scripts.copy())

    # ── Station 4 & 5 (QC & Repair) State ─────────────────────────────
    qc_report: Optional[QCReport]  # Kết quả đánh giá chất lượng của batch
    repair_count: int  # Số lần đã qua trạm repair (khởi tạo = 0, max = 2)

    # ── Metadata & Runtime Flags ──────────────────────────────────────
    job_id: str  # Job ID phục vụ log & progress SSE
    error: Optional[str]  # Ghi nhận lỗi nếu có exception


def create_initial_state(
    current_frame_ids: list[int] | None = None,
    images_paths: dict[int, str] | None = None,
    *,
    rolling_summary: str = "",
    character_bible: Any = None,
    unlocked_characters: set[str] | None = None,
    chapter_index: int = 1,
    story_id: str = "",
    job_id: str = "",
    global_memory: GlobalMemory | None = None,
    chapter_memory: ChapterMemory | None = None,
    scene_memory: SceneMemory | None = None,
    lookahead_evidences: dict[int, FrameEvidence] | None = None,
    plan_guidance: dict[int, PlanGuidance] | None = None,
) -> NarrationGraphState:
    """Helper to construct a cleanly initialized NarrationGraphState with 4-tier memory support."""
    gm = (
        global_memory
        if global_memory is not None
        else GlobalMemory(story_id=story_id, character_bible=character_bible)
    )
    cm = (
        chapter_memory
        if chapter_memory is not None
        else ChapterMemory(chapter_index=chapter_index, rolling_summary=rolling_summary)
    )
    sm = scene_memory if scene_memory is not None else SceneMemory()

    return {
        "rolling_summary": rolling_summary,
        "character_bible": character_bible,
        "unlocked_characters": (set(unlocked_characters) if unlocked_characters else set()),
        "chapter_index": chapter_index,
        "story_id": story_id,
        "global_memory": gm,
        "chapter_memory": cm,
        "scene_memory": sm,
        "current_frame_ids": (list(current_frame_ids) if current_frame_ids else []),
        "images_paths": dict(images_paths) if images_paths else {},
        "lookahead_evidences": (dict(lookahead_evidences) if lookahead_evidences else {}),
        "evidences": {},
        "plan_guidance": dict(plan_guidance) if plan_guidance else {},
        "logic_guidance": {},
        "draft_scripts": {},
        "final_scripts": {},
        "qc_report": None,
        "repair_count": 0,
        "job_id": job_id,
        "error": None,
    }


__all__ = [
    "NarrationGraphState",
    "FrameEvidence",
    "Evidence",
    "CharacterBibleEntry",
    "GlobalMemory",
    "ChapterMemory",
    "SceneMemory",
    "PageFrameMemory",
    "PlanGuidance",
    "EpistemicStatus",
    "WriterGuidance",
    "QCReport",
    "QCIssue",
    "create_initial_state",
]
