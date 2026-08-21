"""Tests for NarrationGraphState data models, schema invariants, and helpers."""

from app_backend.narration.graph_state import (
    ChapterMemory,
    EpistemicStatus,
    FrameEvidence,
    GlobalMemory,
    PageFrameMemory,
    PlanGuidance,
    QCIssue,
    QCReport,
    SceneMemory,
    WriterGuidance,
    create_initial_state,
)


def test_create_initial_state_defaults():
    """Verify create_initial_state populates all mandatory fields with valid defaults."""
    state = create_initial_state(
        current_frame_ids=[0, 1, 2],
        images_paths={0: "img0.jpg", 1: "img1.jpg", 2: "img2.jpg"},
        rolling_summary="Summary so far",
        chapter_index=2,
        story_id="story_123",
        job_id="job_abc",
    )

    assert state["current_frame_ids"] == [0, 1, 2]
    assert state["images_paths"][1] == "img1.jpg"
    assert state["rolling_summary"] == "Summary so far"
    assert state["chapter_index"] == 2
    assert state["story_id"] == "story_123"
    assert state["job_id"] == "job_abc"
    assert state["evidences"] == {}
    assert state["plan_guidance"] == {}
    assert state["logic_guidance"] == {}
    assert state["draft_scripts"] == {}
    assert state["final_scripts"] == {}
    assert state["qc_report"] is None
    assert state["repair_count"] == 0
    assert state["error"] is None
    assert isinstance(state["unlocked_characters"], set)
    assert isinstance(state["global_memory"], GlobalMemory)
    assert isinstance(state["chapter_memory"], ChapterMemory)
    assert isinstance(state["scene_memory"], SceneMemory)
    assert isinstance(state["lookahead_evidences"], dict)


def test_frame_evidence_and_guidance_invariants():
    """Verify FrameEvidence and WriterGuidance dataclass slots and types."""
    ev = FrameEvidence(
        frame_index=1,
        frame_type="action",
        visual_event="Thanh niên vung kiếm chém tới tấp",
        characters_visible=["char_main"],
        ocr_typed=[{"type": "dialogue", "text": "Chết đi!", "speaker_id": "char_main"}],
        emotion="tức giận",
        scene_tension=0.8,
        confidence=0.95,
    )
    assert ev.frame_index == 1
    assert ev.is_thin() is False
    assert len(ev.ocr_typed) == 1

    wg = WriterGuidance(
        focus="Tập trung vào sự quyết đoán",
        must_include_lines=[{"speaker": "char_main", "text": "Chết đi!", "type": "dialogue"}],
        ocr_plan=[],
        avoid=["Người này", "khung này"],
        tone="kịch tính",
    )
    assert wg.focus == "Tập trung vào sự quyết đoán"
    assert len(wg.must_include_lines) == 1


def test_qc_report_and_issue_structures():
    """Verify QCReport and QCIssue structure and statuses."""
    issue = QCIssue(
        type="missing_ocr",
        frame_index=1,
        severity="high",
        description="Thiếu câu thoại bắt buộc",
        suggested_fix='Thêm "Chết đi!"',
        dimension="Fact Check",
    )
    report = QCReport(
        status="fail",
        issues=[issue],
        repair_instruction="Sửa frame 1",
        dimension_scores={
            "Fact Check": 0.5,
            "Continuity": 1.0,
            "Narrative Hook": 1.0,
            "TTS Flow": 1.0,
        },
    )
    assert report.status == "fail"
    assert len(report.issues) == 1
    assert report.issues[0].frame_index == 1
    assert report.issues[0].dimension == "Fact Check"
    assert report.dimension_scores["Fact Check"] == 0.5


def test_4_tier_models_and_schemas_invariants():
    """Verify 4-Tier Memory and PlanGuidance schemas instantiate and validate cleanly."""
    gm = GlobalMemory(story_id="s1", world_setting="Tu Tiên")
    cm = ChapterMemory(chapter_index=1, chapter_goal="Khởi đầu hành trình")
    sm = SceneMemory(scene_id="sc1", scene_goal="Gặp mặt sư phụ")
    plan = PlanGuidance(
        scene_goal="Nhận kiếm lệnh",
        epistemic_tags={"kiếm_cổ": EpistemicStatus.FACT, "nguồn_gốc": EpistemicStatus.UNKNOWN},
    )
    pfm = PageFrameMemory(
        frame_index=1,
        evidence=FrameEvidence(frame_index=1, visual_event="Nhận bảo kiếm"),
        plan_guidance=plan,
    )

    assert gm.world_setting == "Tu Tiên"
    assert cm.chapter_goal == "Khởi đầu hành trình"
    assert sm.scene_goal == "Gặp mặt sư phụ"
    assert plan.epistemic_tags["kiếm_cổ"] == EpistemicStatus.FACT
    assert plan.epistemic_tags["nguồn_gốc"] == EpistemicStatus.UNKNOWN
    assert pfm.evidence is not None and pfm.evidence.frame_index == 1
