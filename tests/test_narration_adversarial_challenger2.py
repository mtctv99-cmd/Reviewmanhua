"""Adversarial stress-testing suite for the 5-Station Narration StateGraph Engine.

Evaluated by Challenger 2:
1. StateGraph execution paths and data invariants (100% final_scripts population on all paths:
   QC Pass, QC Fail -> Repair Pass, QC Fail -> Repair Fail -> Terminate, sparse IDs, empty frames, agent exceptions).
2. Station 1 Auto-Unlocking logic: Canonical character names vs Vietnamese pronoun false positives ("anh", "hắn", "cô", "gã", etc.).
3. SqliteCheckpointer persistence, thread isolation, and mid-pipeline state recovery.
"""

from __future__ import annotations

from pathlib import Path
import pytest

from app_backend.narration.character_bible import CharacterBible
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
from app_backend.narration.models import CharacterBibleEntry, RepairOutput
from app_backend.narration.station_nodes import (
    logic_station_node,
    memory_manager_node,
    qc_station_node,
    vision_station_node,
    writer_station_node,
)

# ============================================================================
# 1. StateGraph Execution Paths & Data Invariants (100% final_scripts)
# ============================================================================


@pytest.mark.asyncio
async def test_adversarial_final_scripts_100_percent_on_happy_path():
    """Verify final_scripts is populated for 100% of input frame IDs on clean QC Pass."""
    frame_ids = [0, 1, 2, 3, 4]
    evidences = {
        fid: FrameEvidence(
            frame_index=fid,
            frame_type="action" if fid % 2 == 0 else "dialogue_heavy",
            visual_event=f"Khung hình hành động {fid}",
            ocr_typed=(
                [
                    {
                        "type": "dialogue",
                        "text": f"Lời thoại khung {fid}",
                        "speaker_id": f"char_{fid}",
                    }
                ]
                if fid % 2 == 1
                else []
            ),
        )
        for fid in frame_ids
    }

    state = create_initial_state(
        current_frame_ids=frame_ids,
        images_paths={fid: f"path/to/{fid}.jpg" for fid in frame_ids},
        story_id="adversarial_story",
    )
    state["evidences"] = evidences

    graph = build_narration_graph(use_native=True)
    res = await run_narration_batch(state, graph=graph)

    assert res.get("error") is None
    final_scripts = res.get("final_scripts", {})
    assert len(final_scripts) == len(frame_ids)
    for fid in frame_ids:
        assert fid in final_scripts, f"Missing frame {fid} in final_scripts"
        assert isinstance(final_scripts[fid], str)
        assert len(final_scripts[fid].strip()) > 0, f"Frame {fid} has empty script"


@pytest.mark.asyncio
async def test_adversarial_final_scripts_100_percent_on_qc_fail_repair_pass():
    """Verify final_scripts is populated for 100% of frame IDs after QC Fail -> Repair Pass."""
    frame_ids = [10, 20, 30]

    # Frame 20 initially misses required dialogue in guidance
    evidences = {
        10: FrameEvidence(frame_index=10, visual_event="Diễn biến khởi đầu"),
        20: FrameEvidence(
            frame_index=20,
            visual_event="Nhân vật rút bảo kiếm",
            ocr_typed=[{"type": "dialogue", "text": "Kiếm pháp tuyệt luân!", "speaker_id": "c1"}],
        ),
        30: FrameEvidence(frame_index=30, visual_event="Đối thủ lùi bước"),
    }

    state = create_initial_state(
        current_frame_ids=frame_ids,
        images_paths={fid: f"img_{fid}.png" for fid in frame_ids},
    )
    state["evidences"] = evidences

    graph = build_narration_graph(use_native=True)
    res = await run_narration_batch(state, graph=graph)

    assert res.get("error") is None
    final_scripts = res.get("final_scripts", {})
    assert len(final_scripts) == 3
    for fid in frame_ids:
        assert fid in final_scripts and len(final_scripts[fid].strip()) > 0
    assert '"Kiếm pháp tuyệt luân!"' in final_scripts[20]


@pytest.mark.asyncio
async def test_adversarial_final_scripts_100_percent_on_stubborn_fail_max_retries():
    """Verify final_scripts remains 100% populated even if QC relentlessly fails and hits MAX_RETRIES=2."""
    frame_ids = [100, 101, 102]

    class RelentlessFailQC:
        async def review_batch(self, batch):
            return QCReport(
                status="fail",
                issues=[
                    QCIssue(
                        type="missing_ocr",
                        frame_index=100,
                        severity="high",
                        description="Vĩnh viễn không đạt tiêu chuẩn",
                        suggested_fix="Sửa vô tận",
                    ),
                    QCIssue(
                        type="flow_break",
                        frame_index=101,
                        severity="high",
                        description="Mất liên kết cảnh",
                        suggested_fix="Thử lại",
                    ),
                ],
                repair_instruction="Cần sửa lại toàn bộ",
            )

        async def repair(self, batch, report):
            # Repair agent attempts fixes
            return RepairOutput(
                repaired_scripts={
                    100: "Hắn xuất chiêu phá vỡ thế trận.",
                    101: "Khói bụi mù mịt khắp chiến trường.",
                }
            )

    config = {
        "qc_agent": RelentlessFailQC(),
        "repair_agent": RelentlessFailQC(),
    }

    state = create_initial_state(
        current_frame_ids=frame_ids,
        images_paths={fid: f"frame_{fid}.jpg" for fid in frame_ids},
    )
    state["evidences"] = {
        fid: FrameEvidence(frame_index=fid, visual_event=f"Cảnh tượng {fid}") for fid in frame_ids
    }

    graph = build_narration_graph(use_native=True)
    res = await run_narration_batch(state, graph=graph, config=config)

    # Must complete cleanly without hang or infinite recursion
    assert res.get("error") is None
    final_scripts = res.get("final_scripts", {})
    assert len(final_scripts) == len(frame_ids)
    for fid in frame_ids:
        assert fid in final_scripts
        assert (
            len(final_scripts[fid].strip()) > 0
        ), f"Frame {fid} script is empty despite MAX_RETRIES termination"


@pytest.mark.asyncio
async def test_adversarial_sparse_and_non_zero_frame_ids():
    """Stress test with non-sequential, out-of-order, sparse frame IDs."""
    sparse_ids = [999, 42, 1005, 7]
    state = create_initial_state(
        current_frame_ids=sparse_ids,
        images_paths={fid: f"path_{fid}.jpg" for fid in sparse_ids},
    )
    state["evidences"] = {
        fid: FrameEvidence(frame_index=fid, visual_event=f"Hành động tại frame {fid}")
        for fid in sparse_ids
    }

    graph = build_narration_graph(use_native=True)
    res = await run_narration_batch(state, graph=graph)

    assert res.get("error") is None
    final_scripts = res.get("final_scripts", {})
    assert len(final_scripts) == len(sparse_ids)
    for fid in sparse_ids:
        assert fid in final_scripts and len(final_scripts[fid].strip()) > 0


@pytest.mark.asyncio
async def test_adversarial_empty_and_failed_evidences_graceful_recovery():
    """Stress test with empty, failed evidences across all frames (CV/OCR completely failed)."""
    frame_ids = [1, 2, 3]
    state = create_initial_state(
        current_frame_ids=frame_ids,
        images_paths={fid: "" for fid in frame_ids},
    )
    # Evidences map is intentionally empty or marked extraction_failed
    state["evidences"] = {
        1: FrameEvidence(frame_index=1, extraction_failed=True, visual_event="", ocr_typed=[]),
        2: FrameEvidence(frame_index=2, extraction_failed=True, visual_event="", ocr_typed=[]),
    }

    graph = build_narration_graph(use_native=True)
    res = await run_narration_batch(state, graph=graph)

    assert res.get("error") is None
    final_scripts = res.get("final_scripts", {})
    assert len(final_scripts) == len(frame_ids)
    for fid in frame_ids:
        assert fid in final_scripts and len(final_scripts[fid].strip()) > 0


@pytest.mark.asyncio
async def test_adversarial_writer_and_repair_agent_exceptions():
    """Stress test when writer and repair agents raise unexpected exceptions."""

    class CrashingAgent:
        async def write(self, *args, **kwargs):
            raise RuntimeError("Writer API 500 Internal Server Error")

        async def review_batch(self, *args, **kwargs):
            raise ValueError("QC Service Unavailable")

        async def repair(self, *args, **kwargs):
            raise TimeoutError("Repair Timeout")

    config = {
        "writer_agent": CrashingAgent(),
        "qc_agent": CrashingAgent(),
        "repair_agent": CrashingAgent(),
    }

    frame_ids = [5, 6]
    state = create_initial_state(
        current_frame_ids=frame_ids,
        images_paths={5: "5.jpg", 6: "6.jpg"},
    )
    state["evidences"] = {
        5: FrameEvidence(frame_index=5, visual_event="Thử nghiệm lỗi writer"),
        6: FrameEvidence(frame_index=6, visual_event="Thử nghiệm lỗi repair"),
    }

    graph = build_narration_graph(use_native=True)
    res = await run_narration_batch(state, graph=graph, config=config)

    # Engine fallback must protect execution and deliver 100% final_scripts
    assert res.get("error") is None
    final_scripts = res.get("final_scripts", {})
    assert len(final_scripts) == 2
    assert 5 in final_scripts and len(final_scripts[5].strip()) > 0
    assert 6 in final_scripts and len(final_scripts[6].strip()) > 0


# ============================================================================
# 2. Station 1 Auto-Unlocking vs Vietnamese Pronoun False Positives
# ============================================================================


@pytest.mark.asyncio
async def test_adversarial_canonical_name_auto_unlock():
    """Test valid canonical character names and aliases correctly unlock in Station 1."""
    bible = CharacterBible()
    bible.add_character("char_main", "Lâm Phong", role="protagonist")
    c_main = bible.get("char_main")
    c_main.aliases = ["Phong ca", "Tiểu Phong"]

    bible.add_character("char_female", "Tiểu Vi", role="heroine")
    c_female = bible.get("char_female")
    c_female.aliases = ["Vi Nhi"]

    state = create_initial_state(
        current_frame_ids=[0, 1],
        character_bible=bible,
    )
    state["evidences"] = {
        0: FrameEvidence(
            frame_index=0,
            ocr_typed=[{"text": "Lâm Phong, cẩn thận phía sau!", "type": "dialogue"}],
        ),
        1: FrameEvidence(
            frame_index=1,
            ocr_typed=[{"text": "Vi Nhi, mau lui lại!", "type": "dialogue"}],
        ),
    }

    res = await vision_station_node(state)
    unlocked = res.get("unlocked_characters", set())

    assert "Lâm Phong" in unlocked
    assert "Tiểu Vi" in unlocked
    assert c_main.unlocked is True
    assert c_main.unlock_frame == 0
    assert c_female.unlocked is True
    assert c_female.unlock_frame == 1


@pytest.mark.asyncio
async def test_adversarial_vietnamese_pronoun_false_positive_rejection():
    """Adversarial check: Vietnamese pronouns and stopwords MUST NEVER trigger auto-unlock."""
    bible = CharacterBible()

    # Characters with common generic roles and default pronouns
    bible.add_character("char_1", "Thanh Niên", role="protagonist")
    c1 = bible.get("char_1")
    c1.pronoun = "hắn"
    c1.fallback_ref = "thanh niên"

    bible.add_character("char_2", "Cô Gái", role="heroine")
    c2 = bible.get("char_2")
    c2.pronoun = "cô"
    c2.fallback_ref = "cô gái"

    bible.add_character("char_3", "Hắc Y Nhân", role="antagonist")
    c3 = bible.get("char_3")
    c3.pronoun = "gã"
    c3.aliases = ["gã", "hắn ta", "kẻ áo đen"]

    # Exhaustive list of Vietnamese pronouns and stopword phrases
    pronoun_ocr_phrases = [
        "Anh ta đã đến rồi.",
        "Hắn ta thật đáng sợ!",
        "Cô ấy đang khóc trong góc.",
        "Gã này không vừa đâu.",
        "Y cười lạnh một tiếng.",
        "Nó chạy nhanh như chớp.",
        "Ai ở đó vậy?",
        "Gì thế này?",
        "Ông lão vuốt râu mỉm cười.",
        "Bà ấy nhìn theo bóng lưng.",
        "Mẹ ơi cứu con với!",
        "Cha đã dặn dò rất kỹ.",
        "Chị ta bỏ đi không ngoái lại.",
        "Em hãy nghe anh giải thích!",
        "Chú mày còn non và xanh lắm.",
        "Bác có sao không ạ?",
        "Thím Tư vừa sang chơi.",
        "Mợ đừng lo lắng quá.",
        "Cậu ta đúng là thiên tài.",
        "Tớ và cậu cùng đi nhé.",
        "Mình sẽ làm được mà.",
        "Chúng ta phải đoàn kết lại.",
        "Tôi không thể tin được.",
        "Tao sẽ cho mày biết tay!",
        "Họ đang kéo đến rất đông.",
        "Đó là chuyện của ngày xưa.",
        "Đây chính là nơi thần bí nhất.",
        "Nào có chuyện dễ dàng như thế.",
        "Sao ngươi dám làm càn?",
        "Thế là hết rồi sao?",
        "Này các ngươi đang làm gì?",
        "Kia là đỉnh núi linh sơn.",
        "Ấy chớ có hành động khinh suất!",
    ]

    state = create_initial_state(
        current_frame_ids=list(range(len(pronoun_ocr_phrases))),
        character_bible=bible,
    )
    state["evidences"] = {
        i: FrameEvidence(frame_index=i, ocr_typed=[{"text": text, "type": "dialogue"}])
        for i, text in enumerate(pronoun_ocr_phrases)
    }

    res = await vision_station_node(state)
    unlocked = res.get("unlocked_characters", set())

    # None of the generic pronoun/stopword OCR texts should unlock these characters
    assert "Thanh Niên" not in unlocked
    assert "Cô Gái" not in unlocked
    assert "Hắc Y Nhân" not in unlocked
    assert c1.unlocked is False
    assert c2.unlocked is False
    assert c3.unlocked is False


@pytest.mark.asyncio
async def test_adversarial_station1_dict_bible_stopword_rejection():
    """Verify Station 1 raw dictionary / CharacterBibleEntry fallback also rejects pronouns."""
    # When character_bible is passed as a dict of CharacterBibleEntry
    char_entry = CharacterBibleEntry(
        character_id="char_rival",
        canonical_name="Hắc Ma",
        display_name="Gã",
        role="antagonist",
        unlocked=False,
        aliases=["gã", "hắn", "anh"],
    )
    bible_dict = {"char_rival": char_entry}

    state = create_initial_state(
        current_frame_ids=[0],
        character_bible=bible_dict,
    )
    state["evidences"] = {
        0: FrameEvidence(
            frame_index=0,
            ocr_typed=[
                {"text": "Anh hãy buông tay đi, gã này không dễ chọc đâu!", "type": "dialogue"}
            ],
        )
    }

    res = await vision_station_node(state)
    unlocked = res.get("unlocked_characters", set())

    assert "Hắc Ma" not in unlocked
    assert char_entry.unlocked is False

    # Now provide real canonical name "Hắc Ma"
    state["evidences"][0] = FrameEvidence(
        frame_index=0,
        ocr_typed=[{"text": "Hắc Ma! Hôm nay ngươi phải đền tội!", "type": "dialogue"}],
    )
    res2 = await vision_station_node(state)
    unlocked2 = res2.get("unlocked_characters", set())
    assert "Hắc Ma" in unlocked2
    assert char_entry.unlocked is True


# ============================================================================
# 3. SqliteCheckpointer Persistence, Thread Isolation & State Recovery
# ============================================================================


@pytest.mark.asyncio
async def test_adversarial_sqlite_checkpointer_full_pipeline_multi_steps(tmp_path: Path):
    """Verify SqliteCheckpointer saves every node step along the pipeline trajectory."""
    db_file = tmp_path / "trajectory_checkpoints.db"
    checkpointer = SqliteCheckpointer(db_file)

    bible = CharacterBible()
    bible.add_character("c1", "Lý Huyền", role="protagonist")

    state = create_initial_state(
        current_frame_ids=[1, 2],
        images_paths={1: "f1.jpg", 2: "f2.jpg"},
        story_id="epic_story_101",
        character_bible=bible,
        unlocked_characters={"Lý Huyền"},
    )
    state["evidences"] = {
        1: FrameEvidence(frame_index=1, visual_event="Lý Huyền bước lên võ đài"),
        2: FrameEvidence(frame_index=2, visual_event="Khí thế ngút trời"),
    }

    graph = build_narration_graph(checkpointer=db_file, use_native=True)
    config = {"configurable": {"thread_id": "thread_full_run"}}

    res = await run_narration_batch(state, graph=graph, config=config)
    assert res.get("error") is None

    # Verify latest checkpoint
    latest = checkpointer.load_latest("thread_full_run")
    assert latest is not None
    assert latest["story_id"] == "epic_story_101"
    assert "Lý Huyền" in latest["unlocked_characters"]
    assert "final_scripts" in latest
    assert "rolling_summary" in latest

    # Verify all steps were persisted in sqlite
    with checkpointer._get_conn() as conn:
        rows = conn.execute(
            "SELECT checkpoint_id, node_name FROM narration_checkpoints WHERE thread_id = ? ORDER BY checkpoint_id ASC",
            ("thread_full_run",),
        ).fetchall()
        node_sequence = [r["node_name"] for r in rows]

        # Normal clean run visits: vision_station -> logic_station -> writer_station -> qc_station -> memory_manager
        expected = [
            "vision_station",
            "logic_station",
            "writer_station",
            "qc_station",
            "memory_manager",
        ]
        assert node_sequence == expected


@pytest.mark.asyncio
async def test_adversarial_sqlite_checkpointer_thread_isolation(tmp_path: Path):
    """Verify multiple independent threads do not cross-contaminate in the checkpointer."""
    db_file = tmp_path / "threads_isolation.db"
    checkpointer = SqliteCheckpointer(db_file)
    graph = build_narration_graph(checkpointer=db_file, use_native=True)

    # Thread 1: Story Alpha
    state_a = create_initial_state(
        current_frame_ids=[0],
        images_paths={0: "alpha.jpg"},
        story_id="STORY_ALPHA",
    )
    state_a["evidences"] = {0: FrameEvidence(frame_index=0, visual_event="Alpha event")}
    await run_narration_batch(
        state_a, graph=graph, config={"configurable": {"thread_id": "thread_A"}}
    )

    # Thread 2: Story Beta
    state_b = create_initial_state(
        current_frame_ids=[100],
        images_paths={100: "beta.jpg"},
        story_id="STORY_BETA",
    )
    state_b["evidences"] = {100: FrameEvidence(frame_index=100, visual_event="Beta event")}
    await run_narration_batch(
        state_b, graph=graph, config={"configurable": {"thread_id": "thread_B"}}
    )

    # Inspect checkpoints
    latest_a = checkpointer.load_latest("thread_A")
    latest_b = checkpointer.load_latest("thread_B")

    assert latest_a["story_id"] == "STORY_ALPHA"
    assert latest_a["current_frame_ids"] == [0]

    assert latest_b["story_id"] == "STORY_BETA"
    assert latest_b["current_frame_ids"] == [100]


@pytest.mark.asyncio
async def test_adversarial_sqlite_checkpointer_mid_pipeline_state_recovery(tmp_path: Path):
    """Simulate a crash mid-pipeline, recover state from checkpoint, and finish narration."""
    db_file = tmp_path / "crash_recovery.db"
    checkpointer = SqliteCheckpointer(db_file)

    # Step 1: Run manually up to writer_station to simulate state before crash
    bible = CharacterBible()
    bible.add_character("c_recover", "Mục Trần", role="protagonist")

    initial_state = create_initial_state(
        current_frame_ids=[50, 51],
        images_paths={50: "50.jpg", 51: "51.jpg"},
        story_id="recovery_saga",
        character_bible=bible,
    )
    initial_state["evidences"] = {
        50: FrameEvidence(frame_index=50, visual_event="Mục Trần tế xuất Đại Tu La Thủ"),
        51: FrameEvidence(frame_index=51, visual_event="Khí lãng cuộn trào vạn dặm"),
    }

    # Execute Vision -> Logic -> Writer
    s1 = await vision_station_node(initial_state)
    initial_state.update(s1)
    s2 = await logic_station_node(initial_state)
    initial_state.update(s2)
    s3 = await writer_station_node(initial_state)
    initial_state.update(s3)

    # Save checkpoint as if saved at step 3 (writer_station)
    checkpointer.save("thread_crash", 3, "writer_station", initial_state)

    # Step 2: Recover saved state from database
    recovered_json = checkpointer.load_latest("thread_crash")
    assert recovered_json is not None
    assert recovered_json["story_id"] == "recovery_saga"
    assert "draft_scripts" in recovered_json
    assert len(recovered_json["draft_scripts"]) == 2

    # Step 3: Resume pipeline from recovered state: run QC -> Memory Manager
    recovered_state = create_initial_state(
        current_frame_ids=[int(f) for f in recovered_json["current_frame_ids"]],
        images_paths={int(k): v for k, v in recovered_json["images_paths"].items()},
        story_id=recovered_json["story_id"],
    )
    recovered_state["evidences"] = {
        50: FrameEvidence(frame_index=50, visual_event="Mục Trần tế xuất Đại Tu La Thủ"),
        51: FrameEvidence(frame_index=51, visual_event="Khí lãng cuộn trào vạn dặm"),
    }
    recovered_state["draft_scripts"] = {
        int(k): v for k, v in recovered_json["draft_scripts"].items()
    }
    recovered_state["final_scripts"] = {
        int(k): v for k, v in recovered_json["final_scripts"].items()
    }

    # Run QC and Memory Manager
    s4 = await qc_station_node(recovered_state)
    recovered_state.update(s4)
    assert recovered_state["qc_report"].status == "pass"

    s6 = await memory_manager_node(recovered_state)
    recovered_state.update(s6)

    # Validate final state post-recovery
    assert recovered_state["rolling_summary"] != ""
    assert len(recovered_state["final_scripts"]) == 2
    assert 50 in recovered_state["final_scripts"]
    assert 51 in recovered_state["final_scripts"]
