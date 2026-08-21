"""Integration tests for the complete 5-Station Narration StateGraph Engine."""

import pytest

from app_backend.narration.graph import (
    SqliteCheckpointer,
    build_narration_graph,
    run_narration_batch,
)
from app_backend.narration.graph_state import (
    FrameEvidence,
    QCIssue,
    QCReport,
    create_initial_state,
)


@pytest.mark.asyncio
async def test_stategraph_happy_path_pass():
    """Happy Path: START -> vision -> logic -> writer -> qc (pass) -> memory_manager -> END."""
    graph = build_narration_graph(use_native=True)

    evidences = {
        0: FrameEvidence(
            frame_index=0,
            frame_type="action",
            visual_event="Lâm Phong vung trường kiếm",
            ocr_typed=[{"type": "dialogue", "text": "Không xong rồi!", "speaker_id": "char_1"}],
        ),
        1: FrameEvidence(
            frame_index=1,
            frame_type="action",
            visual_event="Đòn kiếm chém vỡ tường đá",
            ocr_typed=[],
        ),
    }

    initial_state = create_initial_state(
        current_frame_ids=[0, 1],
        images_paths={0: "dummy0.jpg", 1: "dummy1.jpg"},
        story_id="story_test",
        chapter_index=1,
    )
    initial_state["evidences"] = evidences

    final_state = await run_narration_batch(initial_state, graph=graph)

    # State checks
    assert final_state.get("error") is None
    assert final_state.get("repair_count") == 0
    assert final_state.get("qc_report") is None  # Reset by memory manager

    # final_scripts MUST be present for 100% of input frame IDs
    final_scripts = final_state.get("final_scripts", {})
    assert len(final_scripts) == 2
    assert 0 in final_scripts and len(final_scripts[0]) > 0
    assert 1 in final_scripts and len(final_scripts[1]) > 0

    # Mandatory OCR quote preserved
    assert '"Không xong rồi!"' in final_scripts[0]

    # Rolling summary updated
    assert len(final_state.get("rolling_summary", "")) > 0


@pytest.mark.asyncio
async def test_stategraph_corrective_repair_path():
    """Corrective Path: QC FAIL -> repair_station -> QC PASS -> memory_manager -> END."""
    graph = build_narration_graph(use_native=True)

    # Initial state with defective script in Frame 0 (missing dialogue)
    evidences = {
        0: FrameEvidence(
            frame_index=0,
            frame_type="dialogue_heavy",
            visual_event="Đối thoại căng thẳng",
            ocr_typed=[{"type": "dialogue", "text": "Hãy nhận lấy!", "speaker_id": "char_1"}],
        ),
    }

    initial_state = create_initial_state(
        current_frame_ids=[0],
        images_paths={0: "dummy0.jpg"},
    )
    initial_state["evidences"] = evidences

    final_state = await run_narration_batch(initial_state, graph=graph)

    assert final_state.get("error") is None
    final_scripts = final_state.get("final_scripts", {})
    assert 0 in final_scripts
    # Dialogue quote was included and verified
    assert '"Hãy nhận lấy!"' in final_scripts[0]


@pytest.mark.asyncio
async def test_stategraph_loop_breaker_max_retries():
    """Circuit Breaker: Stubborn QC failures terminate cleanly at MAX_RETRIES = 2."""
    graph = build_narration_graph(use_native=True)

    # Mock a stubborn QC agent that always reports failure
    class StubbornQCAgent:
        async def review_batch(self, batch):
            return QCReport(
                status="fail",
                issues=[
                    QCIssue(
                        type="flow_break",
                        frame_index=0,
                        description="Vẫn chưa hoàn hảo",
                        suggested_fix="Sửa tiếp",
                    )
                ],
            )

        async def repair(self, batch, report):
            return None

    config = {
        "qc_agent": StubbornQCAgent(),
        "repair_agent": StubbornQCAgent(),
    }

    initial_state = create_initial_state(
        current_frame_ids=[0],
        images_paths={0: "dummy0.jpg"},
    )
    initial_state["evidences"] = {0: FrameEvidence(frame_index=0, visual_event="Thử nghiệm")}

    final_state = await run_narration_batch(initial_state, graph=graph, config=config)

    # Graph must NOT hang in an infinite loop!
    assert final_state.get("error") is None
    assert 0 in final_state.get("final_scripts", {})
    assert len(final_state["final_scripts"][0]) > 0


@pytest.mark.asyncio
async def test_sqlite_checkpointer_persistence(tmp_path):
    """Verify SqliteCheckpointer saves and restores state checkpoints."""
    db_file = tmp_path / "checkpoints.db"
    checkpointer = SqliteCheckpointer(db_file)

    graph = build_narration_graph(checkpointer=db_file, use_native=True)

    state = create_initial_state(
        current_frame_ids=[0],
        images_paths={0: "dummy.jpg"},
        story_id="test_story",
    )
    state["evidences"] = {0: FrameEvidence(frame_index=0, visual_event="Lưu checkpoint")}

    config = {"configurable": {"thread_id": "thread_abc"}}
    final_state = await run_narration_batch(state, graph=graph, config=config)
    assert final_state is not None

    latest = checkpointer.load_latest("thread_abc")
    assert latest is not None
    assert latest["story_id"] == "test_story"
