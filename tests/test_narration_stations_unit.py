"""Unit tests for the 6 individual Station Nodes and QC router."""

import pytest

from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.graph_state import (
    FrameEvidence,
    QCIssue,
    QCReport,
    WriterGuidance,
    create_initial_state,
)
from app_backend.narration.station_nodes import (
    logic_station_node,
    memory_manager_node,
    qc_router,
    qc_station_node,
    repair_station_node,
    vision_station_node,
    writer_station_node,
)


@pytest.mark.asyncio
async def test_vision_station_auto_unlock():
    """Station 1 auto-unlocks character names found in OCR with word boundaries."""
    bible = CharacterBible()
    bible.add_character("char_1", "Lâm Phong", ["áo đen"], role="nam chính")
    assert bible.get("char_1").unlocked is False

    evidences = {
        0: FrameEvidence(
            frame_index=0,
            frame_type="dialogue_heavy",
            visual_event="Gã hét lớn",
            ocr_typed=[
                {"type": "dialogue", "text": "Lâm Phong, ngươi đứng lại!", "speaker_id": "unknown"}
            ],
        )
    }

    state = create_initial_state(
        current_frame_ids=[0],
        character_bible=bible,
    )
    state["evidences"] = evidences

    updates = await vision_station_node(state)
    assert "Lâm Phong" in updates["unlocked_characters"]
    assert bible.get("char_1").unlocked is True


@pytest.mark.asyncio
async def test_logic_station_separates_dialogue_and_ocr_plan():
    """Station 2 routes dialogue to must_include_lines and system/caption text to ocr_plan."""
    evidences = {
        1: FrameEvidence(
            frame_index=1,
            visual_event="Nhân vật nhìn bảng trạng thái",
            ocr_typed=[
                {"type": "dialogue", "text": "Không thể nào!", "speaker_id": "char_1"},
                {"type": "system", "text": "Cấp độ kỹ năng đã tăng lên cấp 5.", "speaker_id": ""},
                {"type": "sound_effect", "text": "RẦM!", "speaker_id": ""},
            ],
            scene_tension=0.7,
        )
    }

    state = create_initial_state(current_frame_ids=[1])
    state["evidences"] = evidences

    updates = await logic_station_node(state)
    guidance: WriterGuidance = updates["logic_guidance"][1]

    # Only dialogue should be in must_include_lines
    assert len(guidance.must_include_lines) == 1
    assert guidance.must_include_lines[0]["text"] == "Không thể nào!"
    assert guidance.must_include_lines[0]["speaker"] == "char_1"

    # System and sound_effect should be in ocr_plan
    assert len(guidance.ocr_plan) == 2
    types_in_plan = {p["type"] for p in guidance.ocr_plan}
    assert "system" in types_in_plan
    assert "sound_effect" in types_in_plan


@pytest.mark.asyncio
async def test_writer_station_sequential_chaining_and_final_scripts_copy():
    """Station 3 enforces chained sequential prev_narration and copies draft_scripts to final_scripts."""
    bible = CharacterBible()
    evidences = {
        0: FrameEvidence(
            frame_index=0,
            visual_event="Lâm Phong bước vào căn phòng",
            characters_visible=["char_1"],
        ),
        1: FrameEvidence(
            frame_index=1,
            visual_event="Hắn giơ kiếm chỉ về phía đối thủ",
            characters_visible=["char_1"],
            ocr_typed=[{"type": "dialogue", "text": "Đầu hàng đi!", "speaker_id": "char_1"}],
        ),
    }
    guidance = {
        0: WriterGuidance(focus="Bối cảnh ban đầu"),
        1: WriterGuidance(
            focus="Cao trào đối đầu",
            must_include_lines=[{"speaker": "char_1", "text": "Đầu hàng đi!", "type": "dialogue"}],
        ),
    }

    state = create_initial_state(
        current_frame_ids=[0, 1],
        character_bible=bible,
    )
    state["evidences"] = evidences
    state["logic_guidance"] = guidance

    updates = await writer_station_node(state)

    # final_scripts MUST be a non-empty copy of draft_scripts
    assert updates["final_scripts"] == updates["draft_scripts"]
    assert 0 in updates["final_scripts"]
    assert 1 in updates["final_scripts"]
    assert len(updates["final_scripts"][0]) > 0
    assert '"Đầu hàng đi!"' in updates["final_scripts"][1]


@pytest.mark.asyncio
async def test_qc_station_detects_missing_ocr_and_flow_break():
    """Station 4 flags missing mandatory OCR and empty script."""
    state = create_initial_state(current_frame_ids=[0, 1])
    state["evidences"] = {
        0: FrameEvidence(frame_index=0, visual_event="Vung đao"),
        1: FrameEvidence(frame_index=1, visual_event="Đối thoại"),
    }
    state["logic_guidance"] = {
        0: WriterGuidance(must_include_lines=[{"text": "Ngươi phải chết!"}]),
        1: WriterGuidance(),
    }
    # Frame 0 is missing mandatory dialogue; Frame 1 is empty
    state["draft_scripts"] = {
        0: "Hắn vung đao chém mạnh.",
        1: "",
    }
    state["final_scripts"] = state["draft_scripts"].copy()

    updates = await qc_station_node(state)
    report: QCReport = updates["qc_report"]

    assert report.status == "fail"
    issue_types = {i.type for i in report.issues}
    assert "missing_ocr" in issue_types
    assert "flow_break" in issue_types


@pytest.mark.asyncio
async def test_repair_station_surgical_patch():
    """Station 5 surgically fixes only defective frames and increments repair_count."""
    state = create_initial_state(current_frame_ids=[0, 1])
    state["evidences"] = {
        0: FrameEvidence(frame_index=0, visual_event="Hắn vung đao"),
        1: FrameEvidence(frame_index=1, visual_event="Gã đứng yên"),
    }
    state["logic_guidance"] = {
        0: WriterGuidance(must_include_lines=[{"text": "Ngươi phải chết!"}]),
        1: WriterGuidance(),
    }
    state["draft_scripts"] = {
        0: "Hắn vung đao.",
        1: "Gã đứng yên không nhúc nhích.",
    }
    state["final_scripts"] = state["draft_scripts"].copy()
    state["repair_count"] = 0
    state["qc_report"] = QCReport(
        status="fail",
        issues=[
            QCIssue(
                type="missing_ocr",
                frame_index=0,
                description="Thiếu 'Ngươi phải chết!'",
                suggested_fix='Thêm "Ngươi phải chết!"',
            )
        ],
    )

    updates = await repair_station_node(state)

    assert updates["repair_count"] == 1
    # Frame 0 was patched with missing quote
    assert '"Ngươi phải chết!"' in updates["final_scripts"][0]
    # Frame 1 remained intact (surgical patch invariant)
    assert updates["final_scripts"][1] == "Gã đứng yên không nhúc nhích."


@pytest.mark.asyncio
async def test_memory_manager_compaction_and_transient_reset():
    """Station 6 compacts summary <= 5000 chars and resets transient QC/repair state."""
    state = create_initial_state(
        current_frame_ids=[0, 1],
        rolling_summary="Tóm tắt trước đó.",
    )
    state["final_scripts"] = {
        0: "Lâm Phong vượt qua ải đầu.",
        1: "Hắn tiến vào thần điện.",
    }
    state["evidences"] = {
        0: FrameEvidence(frame_index=0, visual_event="Vượt ải"),
        1: FrameEvidence(frame_index=1, visual_event="Vào điện"),
    }
    state["qc_report"] = QCReport(status="pass")
    state["repair_count"] = 1

    updates = await memory_manager_node(state)

    assert updates["qc_report"] is None
    assert updates["repair_count"] == 0
    assert "Lâm Phong vượt qua ải đầu" in updates["rolling_summary"]
    assert "Hắn tiến vào thần điện" in updates["rolling_summary"]
    assert len(updates["rolling_summary"]) <= 5000


def test_qc_router_branching():
    """qc_router routes to repair_station if fail and repair_count < 2, else memory_manager."""
    # Fail with 0 repairs -> repair_station
    state_fail_0 = {"qc_report": QCReport(status="fail"), "repair_count": 0}
    assert qc_router(state_fail_0) == "repair_station"

    # Fail with 1 repair -> repair_station
    state_fail_1 = {"qc_report": QCReport(status="fail"), "repair_count": 1}
    assert qc_router(state_fail_1) == "repair_station"

    # Fail with 2 repairs (max reached) -> memory_manager (circuit breaker!)
    state_fail_2 = {"qc_report": QCReport(status="fail"), "repair_count": 2}
    assert qc_router(state_fail_2) == "memory_manager"

    # Pass -> memory_manager
    state_pass = {"qc_report": QCReport(status="pass"), "repair_count": 0}
    assert qc_router(state_pass) == "memory_manager"
