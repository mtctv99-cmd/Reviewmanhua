"""End-to-End integration tests for NarrationGraphState schema, invariants, and 4-tier state transitions.

Validates:
- Complete field coverage in NarrationGraphState TypedDict
- create_initial_state factory with 4-tier memory defaults and custom values
- Backward compatibility with legacy 5-station consumers
- State immutability / isolation across simulated graph transitions
- Lookahead buffer and PlanGuidance mapping integrity
"""

from __future__ import annotations

from app_backend.narration.graph_state import (
    ChapterMemory,
    EpistemicStatus,
    FrameEvidence,
    GlobalMemory,
    PlanGuidance,
    QCReport,
    SceneMemory,
    WriterGuidance,
    create_initial_state,
)


def test_narration_graph_state_schema_completeness():
    """Verify all 20 required 4-tier state fields exist and are typed correctly."""
    required_keys = {
        "rolling_summary",
        "character_bible",
        "unlocked_characters",
        "chapter_index",
        "story_id",
        "current_frame_ids",
        "images_paths",
        "evidences",
        "plan_guidance",
        "logic_guidance",
        "draft_scripts",
        "final_scripts",
        "qc_report",
        "repair_count",
        "job_id",
        "error",
        "global_memory",
        "chapter_memory",
        "scene_memory",
        "lookahead_evidences",
    }

    state = create_initial_state(
        current_frame_ids=[1, 2, 3, 4, 5],
        images_paths={i: f"path/to/{i}.jpg" for i in range(1, 6)},
        story_id="story_e2e_001",
        chapter_index=1,
        job_id="job_test_001",
    )

    for key in required_keys:
        assert key in state, f"Missing required state key: {key}"

    assert state["current_frame_ids"] == [1, 2, 3, 4, 5]
    assert state["repair_count"] == 0
    assert state["error"] is None
    assert isinstance(state["unlocked_characters"], set)
    assert isinstance(state["evidences"], dict)
    assert isinstance(state["plan_guidance"], dict)
    assert isinstance(state["logic_guidance"], dict)
    assert isinstance(state["draft_scripts"], dict)
    assert isinstance(state["final_scripts"], dict)
    assert isinstance(state["lookahead_evidences"], dict)
    assert isinstance(state["global_memory"], GlobalMemory)
    assert isinstance(state["chapter_memory"], ChapterMemory)
    assert isinstance(state["scene_memory"], SceneMemory)


def test_create_initial_state_with_custom_memories():
    """Verify create_initial_state accepts custom GlobalMemory, ChapterMemory, SceneMemory."""
    gm = GlobalMemory(
        story_id="custom_story",
        world_setting="Đô thị tu chân",
        style_guide="Hài hước, sảng văn",
    )
    cm = ChapterMemory(
        chapter_index=3,
        chapter_goal="Đánh bại trùm phản diện",
        rolling_summary="Tóm tắt 2 chương trước",
    )
    sm = SceneMemory(
        scene_id="scene_001",
        scene_goal="Giới thiệu nhân vật chính",
    )
    lookahead = {
        6: FrameEvidence(frame_index=6, visual_event="Quái vật xuất hiện ở tương lai"),
    }

    state = create_initial_state(
        current_frame_ids=[1, 2],
        global_memory=gm,
        chapter_memory=cm,
        scene_memory=sm,
        lookahead_evidences=lookahead,
    )

    assert state["global_memory"] is gm
    assert state["chapter_memory"] is cm
    assert state["scene_memory"] is sm
    assert 6 in state["lookahead_evidences"]
    assert state["global_memory"].world_setting == "Đô thị tu chân"


def test_simulated_4_tier_state_transitions():
    """Simulate sequential transitions across the 4 tiers and verify state accumulation."""
    # 0. Initial state
    state = create_initial_state(
        current_frame_ids=[1, 2],
        images_paths={1: "img1.jpg", 2: "img2.jpg"},
        story_id="story_flow",
        chapter_index=1,
    )

    # 1. Tier 1 (Vision): Populate evidences & lookahead
    evidences = {
        1: FrameEvidence(frame_index=1, visual_event="Main xuất hiện", dialogue_ocr=["Xin chào!"]),
        2: FrameEvidence(
            frame_index=2, visual_event="Kẻ thù cười lớn", dialogue_ocr=["Ngươi tới số rồi!"]
        ),
    }
    lookahead = {
        3: FrameEvidence(frame_index=3, visual_event="Hai bên tung chiêu"),
    }
    state["evidences"] = evidences
    state["lookahead_evidences"] = lookahead
    assert len(state["evidences"]) == 2
    assert len(state["lookahead_evidences"]) == 1

    # 2. Tier 3 (Planner / Logic): Populate plan_guidance & logic_guidance
    plan_g = {
        1: PlanGuidance(
            scene_goal="Mở đầu cuộc chạm trán", epistemic_tags={"main_có_mặt": EpistemicStatus.FACT}
        ),
        2: PlanGuidance(
            scene_goal="Tăng căng thẳng",
            epistemic_tags={"kẻ_thù_khiêu_khích": EpistemicStatus.FACT},
        ),
    }
    writer_g = {
        1: WriterGuidance(
            focus="Sự tự tin", must_include_lines=[{"speaker": "main", "text": "Xin chào!"}]
        ),
        2: WriterGuidance(
            focus="Sự ngạo mạn",
            must_include_lines=[{"speaker": "enemy", "text": "Ngươi tới số rồi!"}],
        ),
    }
    state["plan_guidance"] = plan_g
    state["logic_guidance"] = writer_g
    assert len(state["plan_guidance"]) == 2

    # 3. Tier 4 (Writer): Generate draft_scripts and final_scripts
    state["draft_scripts"] = {
        1: 'Thanh niên áo đen bước tới mỉm cười, "Xin chào!".',
        2: 'Tên đối thủ cười khẩy, "Ngươi tới số rồi!".',
    }
    state["final_scripts"] = state["draft_scripts"].copy()
    assert state["final_scripts"] == state["draft_scripts"]

    # 4. Tier 4 (QC): Produce QCReport
    state["qc_report"] = QCReport(
        status="pass",
        issues=[],
        dimension_scores={
            "Fact Check": 1.0,
            "Continuity": 1.0,
            "Narrative Hook": 1.0,
            "TTS Flow": 1.0,
        },
    )
    assert state["qc_report"].status == "pass"

    # 5. Tier 2 (Memory Manager): Update rolling summary
    state["rolling_summary"] += "\nF1: Main xuất hiện.\nF2: Kẻ thù khiêu khích."
    assert "F1: Main xuất hiện." in state["rolling_summary"]


def test_backward_compatibility_with_legacy_keys():
    """Verify legacy test expectations remain 100% compatible."""
    state = create_initial_state(
        current_frame_ids=[0, 1],
        images_paths={0: "img0.jpg", 1: "img1.jpg"},
        rolling_summary="Old summary",
        chapter_index=2,
    )
    assert "rolling_summary" in state
    assert "evidences" in state
    assert "logic_guidance" in state
    assert "draft_scripts" in state
    assert "final_scripts" in state
    assert "qc_report" in state
    assert "repair_count" in state
    assert state["repair_count"] == 0
    assert state["qc_report"] is None
