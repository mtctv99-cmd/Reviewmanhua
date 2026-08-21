"""Regression Testing & Invariant Verification Suite for Milestone 2 (Challenger 2).

Verifies:
1. Backward compatibility of vision_station_node and memory_manager_node with legacy (M1) vs new (M2) NarrationGraphState.
2. Invariant properties under missing/None/corrupted state keys.
3. Behavior with and without LookaheadBuffer in vision_station_node.
4. Behavior of memory_manager_node with and without ChapterMemory / SceneMemory.
5. End-to-end StateGraph workflow compatibility across legacy and 4-tier memory states.
"""

from __future__ import annotations

from typing import Any
import pytest

from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.graph import build_narration_graph
from app_backend.narration.graph_state import create_initial_state
from app_backend.narration.models import (
    ChapterMemory,
    CharacterBibleEntry,
    FrameEvidence,
    FrameRef,
    QCIssue,
    QCReport,
    SceneMemory,
)
from app_backend.narration.station_nodes import (
    memory_manager_node,
    qc_router,
    vision_station_node,
)
from app_backend.narration.vision_stream import LookaheadBuffer


# ══════════════════════════════════════════════════════════════════════════════
# 1. Backward Compatibility & Invariant Tests for vision_station_node
# ══════════════════════════════════════════════════════════════════════════════


class MockVisionAnalyzer:
    """Mock vision analyzer implementing analyze_batch."""

    def __init__(self, lookahead_buffer: LookaheadBuffer | None = None):
        self.lookahead_buffer = lookahead_buffer
        self.calls: list[list[FrameRef]] = []

    async def analyze_batch(self, refs: list[FrameRef]) -> list[FrameEvidence]:
        self.calls.append(refs)
        results = []
        for ref in refs:
            results.append(
                FrameEvidence(
                    frame_index=ref.index,
                    frame_type="dialogue",
                    characters_visible=["char_main"],
                    visual_event=f"Nhân vật chính tại frame {ref.index}",
                    dialogue_ocr=[f"Thoại frame {ref.index}"],
                    ocr_typed=[
                        {
                            "type": "dialogue",
                            "text": f"Thoại frame {ref.index} từ Khương Thái Hằng",
                        }
                    ],
                    confidence=0.95,
                )
            )
        return results


@pytest.mark.asyncio
async def test_vision_station_legacy_state_dict_without_m2_fields():
    """Verify vision_station_node runs seamlessly when given a legacy state dictionary lacking M2 keys."""
    legacy_state: dict[str, Any] = {
        "current_frame_ids": [1, 2],
        "images_paths": {1: "path/1.png", 2: "path/2.png"},
        "rolling_summary": "Tóm tắt chương cũ",
        "unlocked_characters": set(),
        "evidences": {},
        # Intentionally missing: lookahead_evidences, global_memory, chapter_memory, scene_memory
    }

    # Execute without analyzer (fallback evidence generation)
    result = await vision_station_node(legacy_state)  # type: ignore

    assert "evidences" in result
    assert 1 in result["evidences"]
    assert 2 in result["evidences"]
    assert result["evidences"][1].extraction_failed is True
    assert "lookahead_evidences" in result
    assert isinstance(result["unlocked_characters"], set)


@pytest.mark.asyncio
async def test_vision_station_with_m2_lookahead_buffer():
    """Verify vision_station_node populates both evidences and lookahead_evidences when buffer is provided."""
    buf = LookaheadBuffer(window_size=5, max_buffer_size=20)
    analyzer = MockVisionAnalyzer(lookahead_buffer=buf)

    # Pre-populate some lookahead frames in buffer
    for fid in [3, 4, 5]:
        buf.add_evidence(
            FrameEvidence(
                frame_index=fid,
                visual_event=f"Lookahead event {fid}",
                confidence=0.9,
            )
        )

    state = create_initial_state(
        current_frame_ids=[1, 2],
        images_paths={1: "p1.png", 2: "p2.png"},
        story_id="story_m2",
    )

    result = await vision_station_node(state, config={"vision_analyzer": analyzer})

    assert 1 in result["evidences"]
    assert 2 in result["evidences"]
    assert result["evidences"][1].visual_event == "Nhân vật chính tại frame 1"
    # Lookahead buffer should have received frames 1 and 2
    assert buf.get_frame(1) is not None
    assert buf.get_frame(2) is not None
    # Lookahead evidences returned to state should include frames 3, 4, 5
    assert 3 in result["lookahead_evidences"]
    assert 4 in result["lookahead_evidences"]


@pytest.mark.asyncio
async def test_vision_station_auto_unlock_with_bible_object():
    """Verify vision_station_node auto-unlocks characters using CharacterBible object."""
    bible = CharacterBible(story_id="story_unlock")
    bible.upsert(
        CharacterBibleEntry(
            character_id="char_kth",
            canonical_name="Khương Thái Hằng",
            aliases=["Thái Hằng"],
            unlocked=False,
        )
    )

    state = create_initial_state(
        current_frame_ids=[1],
        images_paths={1: "p1.png"},
        character_bible=bible,
        unlocked_characters=set(),
    )
    # Pre-set evidence with OCR mentioning the canonical name
    state["evidences"] = {
        1: FrameEvidence(
            frame_index=1,
            ocr_typed=[{"type": "dialogue", "text": "Khương Thái Hằng, ngươi đứng lại!"}],
        )
    }

    result = await vision_station_node(state)
    assert "Khương Thái Hằng" in result["unlocked_characters"]
    entry = bible.get_by_name("Khương Thái Hằng")
    assert entry is not None
    assert entry.unlocked is True


@pytest.mark.asyncio
async def test_vision_station_pronoun_stopwords_not_unlocked():
    """Verify pronouns (hắn, cô ấy, ngươi, ta) never trigger false positive unlock."""
    bible = CharacterBible(story_id="story_stopwords")
    bible.upsert(
        CharacterBibleEntry(
            character_id="char_tmp",
            canonical_name="Hắn",
            aliases=["hắn ta"],
            unlocked=False,
        )
    )

    state = create_initial_state(
        current_frame_ids=[1],
        images_paths={1: "p1.png"},
        character_bible=bible,
        unlocked_characters=set(),
    )
    state["evidences"] = {
        1: FrameEvidence(
            frame_index=1,
            ocr_typed=[{"type": "dialogue", "text": "Hắn ta lập tức rút kiếm."}],
        )
    }

    result = await vision_station_node(state)
    assert "Hắn" not in result["unlocked_characters"]
    entry = bible.get_by_name("Hắn")
    assert entry is not None
    assert entry.unlocked is False


# ══════════════════════════════════════════════════════════════════════════════
# 2. Backward Compatibility & Invariant Tests for memory_manager_node
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_memory_manager_legacy_state_without_m2_memories():
    """Verify memory_manager_node works cleanly with legacy state (only rolling_summary, no 4-tier objects)."""
    legacy_state: dict[str, Any] = {
        "current_frame_ids": [1, 2],
        "final_scripts": {
            1: "Khương Thái Hằng tiến vào đại điện.",
            2: "Mọi người xung quanh đều kinh ngạc.",
        },
        "evidences": {
            1: FrameEvidence(frame_index=1, visual_event="Đại điện nguy nga"),
            2: FrameEvidence(frame_index=2, visual_event="Đám đông xôn xao"),
        },
        "rolling_summary": "Khởi đầu câu chuyện.",
        "qc_report": QCReport(status="pass", issues=[]),
        "repair_count": 1,
    }

    result = await memory_manager_node(legacy_state)  # type: ignore

    assert "rolling_summary" in result
    assert "F1" in result["rolling_summary"]
    assert "F2" in result["rolling_summary"]
    assert result["qc_report"] is None
    assert result["repair_count"] == 0
    # No crash even if chapter_memory and scene_memory are None
    assert "chapter_memory" not in result or result.get("chapter_memory") is None


@pytest.mark.asyncio
async def test_memory_manager_with_4tier_memories_sync():
    """Verify memory_manager_node updates ChapterMemory and SceneMemory properly."""
    cm = ChapterMemory(
        chapter_index=1,
        rolling_summary="Bối cảnh ban đầu.",
        key_milestones=["[MILESTONE] Thức tỉnh thần kiếm"],
    )
    sm = SceneMemory(recent_narrations=["Lời dẫn cũ 1", "Lời dẫn cũ 2"])

    state = create_initial_state(
        current_frame_ids=[1, 2],
        chapter_memory=cm,
        scene_memory=sm,
        rolling_summary="Bối cảnh ban đầu.",
    )
    state["final_scripts"] = {
        1: "Khương Thái Hằng vung tay tạo ra luồng kiếm khí xé toạc màn đêm.",
        2: "Đối thủ hoảng sợ lùi lại ba bước.",
    }
    state["evidences"] = {
        1: FrameEvidence(frame_index=1, visual_event="Kiếm khí lóe sáng"),
        2: FrameEvidence(frame_index=2, visual_event="Đối thủ lùi lại"),
    }
    state["qc_report"] = QCReport(status="pass", issues=[])
    state["repair_count"] = 1

    result = await memory_manager_node(state)

    assert result["qc_report"] is None
    assert result["repair_count"] == 0
    assert result["chapter_memory"] is cm
    assert "Bối cảnh ban đầu." in cm.rolling_summary
    assert "Kiếm khí lóe sáng" in cm.rolling_summary
    assert cm.key_milestones == ["[MILESTONE] Thức tỉnh thần kiếm"]
    assert len(sm.recent_narrations) == 4
    assert sm.recent_narrations[-1] == "Đối thủ hoảng sợ lùi lại ba bước."


@pytest.mark.asyncio
async def test_memory_manager_scene_memory_sliding_window_10_items():
    """Verify scene_memory.recent_narrations is bounded to at most 10 items."""
    sm = SceneMemory(recent_narrations=[f"Cũ {i}" for i in range(9)])
    cm = ChapterMemory(chapter_index=1)

    state = create_initial_state(
        current_frame_ids=[10, 11, 12],
        chapter_memory=cm,
        scene_memory=sm,
    )
    state["final_scripts"] = {
        10: "Lời dẫn mới 10",
        11: "Lời dẫn mới 11",
        12: "Lời dẫn mới 12",
    }

    result = await memory_manager_node(state)
    assert result["scene_memory"] is not None
    assert len(sm.recent_narrations) == 10
    assert sm.recent_narrations[-1] == "Lời dẫn mới 12"
    assert sm.recent_narrations[0] == "Cũ 2"  # Evicted Cũ 0 and Cũ 1


# ══════════════════════════════════════════════════════════════════════════════
# 3. End-to-End StateGraph Integration Compatibility
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_stategraph_e2e_execution_happy_path():
    """Verify StateGraph runs from start to finish with 4-tier memory state."""
    graph = build_narration_graph()

    initial_state = create_initial_state(
        current_frame_ids=[1, 2],
        images_paths={1: "frame1.png", 2: "frame2.png"},
        story_id="story_e2e_test",
        chapter_index=1,
    )

    # Execute StateGraph
    final_output = await graph.ainvoke(initial_state)

    assert "final_scripts" in final_output
    assert 1 in final_output["final_scripts"]
    assert 2 in final_output["final_scripts"]
    assert len(final_output["final_scripts"][1]) > 0
    assert len(final_output["final_scripts"][2]) > 0
    assert final_output["qc_report"] is None  # Reset by memory manager
    assert final_output["repair_count"] == 0  # Reset by memory manager
    assert "chapter_memory" in final_output
    assert final_output["chapter_memory"] is not None


@pytest.mark.asyncio
async def test_stategraph_e2e_execution_with_legacy_dictionary():
    """Verify StateGraph runs smoothly even when initiated with a minimal legacy dictionary."""
    graph = build_narration_graph()

    legacy_initial: dict[str, Any] = {
        "current_frame_ids": [10, 20],
        "images_paths": {10: "f10.jpg", 20: "f20.jpg"},
        "rolling_summary": "Tóm tắt trước đó",
        "unlocked_characters": set(),
        "evidences": {},
        "logic_guidance": {},
        "draft_scripts": {},
        "final_scripts": {},
        "repair_count": 0,
    }

    final_output = await graph.ainvoke(legacy_initial)  # type: ignore

    assert 10 in final_output["final_scripts"]
    assert 20 in final_output["final_scripts"]
    assert final_output["repair_count"] == 0


# ══════════════════════════════════════════════════════════════════════════════
# 4. Invariant Stress & Edge Cases
# ══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_vision_station_exception_in_analyzer_graceful_fallback():
    """Verify vision_station_node gracefully falls back to empty FrameEvidence if analyzer crashes."""
    class CrashingAnalyzer:
        async def analyze_batch(self, refs: list[FrameRef]):
            raise RuntimeError("Vision Service 500 Internal Error")

    state = create_initial_state(
        current_frame_ids=[100, 101],
        images_paths={100: "err1.jpg", 101: "err2.jpg"},
    )
    result = await vision_station_node(state, config={"vision_analyzer": CrashingAnalyzer()})

    assert 100 in result["evidences"]
    assert 101 in result["evidences"]
    assert result["evidences"][100].extraction_failed is True
    assert result["evidences"][101].extraction_failed is True


@pytest.mark.asyncio
async def test_memory_manager_1000_frames_sliding_compaction_invariants():
    """Verify memory_manager_node maintains strict token and character invariants across 1000 simulated frames."""
    from app_backend.narration.chapter_context import SlidingCompactor

    cm = ChapterMemory(
        chapter_index=1,
        rolling_summary="",
        key_milestones=["[MILESTONE_1] Khương Thái Hằng thức tỉnh Cửu Kiếm."],
    )
    state = create_initial_state(
        current_frame_ids=[],
        chapter_memory=cm,
        rolling_summary="",
    )

    # Ingest 100 batches of 10 frames (1000 frames total)
    for batch_idx in range(100):
        fids = list(range(batch_idx * 10 + 1, (batch_idx + 1) * 10 + 1))
        scripts = {
            fid: f"Khương Thái Hằng triển khai kiếm thế tại frame {fid}, uy lực kinh người."
            for fid in fids
        }
        evs = {
            fid: FrameEvidence(frame_index=fid, visual_event=f"Hành động kiếm thuật {fid}")
            for fid in fids
        }

        state["current_frame_ids"] = fids
        state["final_scripts"] = scripts
        state["evidences"] = evs

        res = await memory_manager_node(state)
        state["rolling_summary"] = res["rolling_summary"]
        if "chapter_memory" in res and res["chapter_memory"] is not None:
            state["chapter_memory"] = res["chapter_memory"]

        # Assert strict invariants after EVERY batch
        assert len(state["rolling_summary"]) <= 5000
        assert SlidingCompactor.estimate_tokens(state["rolling_summary"]) < 4000

    # Verify latest frame is present in final summary
    assert "F1000" in state["rolling_summary"]


def test_qc_router_invariants():
    """Verify qc_router strictly implements retry circuit-breaking."""
    # 1. No report or pass -> memory_manager
    assert qc_router({"repair_count": 0, "qc_report": None}) == "memory_manager"  # type: ignore
    assert qc_router(
        {"repair_count": 0, "qc_report": QCReport(status="pass", issues=[])}
    ) == "memory_manager"  # type: ignore

    # 2. Fail with repair_count < 2 -> repair_station
    fail_report = QCReport(
        status="fail",
        issues=[QCIssue(type="missing_ocr", description="Thiếu thoại", frame_index=1)],
    )
    assert qc_router({"repair_count": 0, "qc_report": fail_report}) == "repair_station"  # type: ignore
    assert qc_router({"repair_count": 1, "qc_report": fail_report}) == "repair_station"  # type: ignore

    # 3. Fail with repair_count >= 2 -> memory_manager (circuit break)
    assert qc_router({"repair_count": 2, "qc_report": fail_report}) == "memory_manager"  # type: ignore
    assert qc_router({"repair_count": 3, "qc_report": fail_report}) == "memory_manager"  # type: ignore
