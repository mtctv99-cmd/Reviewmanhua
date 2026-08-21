"""Adversarial Stress Test Suite for 5-Station Narration Engine in MK Studio.

Empirically challenges and stress-tests:
1. Exact Circuit Breaker on stubborn consecutive QC failures (repair_count = 2 -> clean exit to memory_manager -> END).
2. Massive batch execution (10 frames) verifying sequential chaining, lookahead previews, and boundary conditions.
3. Multilingual & Adversarial text attacks: CJK, Hangul, Katakana/Hiragana, Cyrillic, mixed emojis, leaked technical IDs, nested UUIDs, and locked character names.
4. Missing mandatory dialogue quotes detection in QC and surgical restoration in Repair station.
5. Extreme boundary conditions: empty batches, non-contiguous frame IDs, long rolling summary compaction, and corrupted visual extractions.
"""

import pytest

from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.graph import (
    build_narration_graph,
    run_narration_batch,
)
from app_backend.narration.graph_state import (
    FrameEvidence,
    QCIssue,
    QCReport,
    WriterGuidance,
    create_initial_state,
)
from app_backend.narration.models import WriterOutput
from app_backend.narration.reviewer import sanitize_narration_script
from app_backend.narration.station_nodes import (
    logic_station_node,
    memory_manager_node,
    qc_router,
    qc_station_node,
    repair_station_node,
    writer_station_node,
)
from app_backend.narration.text_utils import has_foreign_script

# ============================================================================
# 1. CIRCUIT BREAKER & REPAIR LOOP STRESS TESTS
# ============================================================================


@pytest.mark.asyncio
async def test_exact_circuit_breaker_at_max_retries():
    """Verify exact circuit breaker behavior at repair_count = 2.

    A stubborn QC agent forces consecutive failures. The graph MUST execute:
    - Step 1: Writer -> QC (repair_count = 0, status = fail) -> routes to repair_station
    - Step 2: Repair (repair_count = 1) -> QC (status = fail) -> routes to repair_station
    - Step 3: Repair (repair_count = 2) -> QC (status = fail) -> routes to memory_manager (CIRCUIT BREAKER TRIGGERED)
    - Step 4: Memory Manager resets repair_count = 0 and terminates cleanly at END without hanging.
    """
    call_log = []

    class StubbornAdversarialQC:
        """Adversarial QC agent that unconditionally rejects all scripts."""

        async def review_batch(self, batch):
            call_log.append("qc_review")
            return QCReport(
                status="fail",
                issues=[
                    QCIssue(
                        type="unresolvable_flaw",
                        frame_index=0,
                        severity="critical",
                        description="Adversarial stress test forced failure",
                        suggested_fix="Try again",
                    )
                ],
            )

        async def repair(self, batch, report):
            call_log.append("repair_attempt")
            return None

    config = {
        "qc_agent": StubbornAdversarialQC(),
        "repair_agent": StubbornAdversarialQC(),
    }

    graph = build_narration_graph(use_native=True)

    initial_state = create_initial_state(
        current_frame_ids=[0, 1],
        images_paths={0: "frame0.jpg", 1: "frame1.jpg"},
        story_id="stress_story_cb",
        chapter_index=1,
    )
    initial_state["evidences"] = {
        0: FrameEvidence(frame_index=0, visual_event="Thử nghiệm ngắt mạch 1"),
        1: FrameEvidence(frame_index=1, visual_event="Thử nghiệm ngắt mạch 2"),
    }

    final_state = await run_narration_batch(initial_state, graph=graph, config=config)

    # 1. Must exit without error or hanging
    assert final_state.get("error") is None

    # 2. Must have called repair exactly 2 times before breaking out
    # Review calls: Initial review + After Repair 1 + After Repair 2 = 3 reviews
    # Repair calls: Repair 1 + Repair 2 = 2 repairs
    assert call_log.count("repair_attempt") == 2
    assert call_log.count("qc_review") == 3

    # 3. Output state must have 100% final_scripts intact
    final_scripts = final_state.get("final_scripts", {})
    assert len(final_scripts) == 2
    assert 0 in final_scripts and len(final_scripts[0]) > 0
    assert 1 in final_scripts and len(final_scripts[1]) > 0

    # 4. Memory manager executed and reset transient states
    assert final_state.get("qc_report") is None
    assert final_state.get("repair_count") == 0
    assert "F0" in final_state.get("rolling_summary", "")
    assert "F1" in final_state.get("rolling_summary", "")


def test_qc_router_edge_cases():
    """Test all boundary conditions of qc_router."""
    # QC fail with repair_count = 0 -> repair_station
    assert qc_router({"qc_report": QCReport(status="fail"), "repair_count": 0}) == "repair_station"

    # QC fail with repair_count = 1 -> repair_station
    assert qc_router({"qc_report": QCReport(status="fail"), "repair_count": 1}) == "repair_station"

    # QC fail with repair_count = 2 (max reached) -> memory_manager
    assert qc_router({"qc_report": QCReport(status="fail"), "repair_count": 2}) == "memory_manager"

    # QC fail with repair_count = 99 (exceeded) -> memory_manager
    assert qc_router({"qc_report": QCReport(status="fail"), "repair_count": 99}) == "memory_manager"

    # QC pass with repair_count = 0 -> memory_manager
    assert qc_router({"qc_report": QCReport(status="pass"), "repair_count": 0}) == "memory_manager"

    # QC pass with repair_count = 1 -> memory_manager
    assert qc_router({"qc_report": QCReport(status="pass"), "repair_count": 1}) == "memory_manager"

    # No qc_report present -> memory_manager
    assert qc_router({"qc_report": None, "repair_count": 0}) == "memory_manager"


# ============================================================================
# 2. MASSIVE BATCH & SEQUENTIAL CHAINING & LOOKAHEAD STRESS TESTS
# ============================================================================


@pytest.mark.asyncio
async def test_massive_batch_10_frames_sequential_chaining():
    """Verify a large batch (10 frames) maintains strict sequential chaining and lookahead previews."""
    frame_count = 10
    frame_ids = list(range(frame_count))

    frame_openings = [
        "Khởi đầu hành trình",
        "Bước sang diễn biến",
        "Đối thủ bất ngờ",
        "Không gian xung quanh",
        "Cơn gió dữ dội",
        "Mặt đất rung chuyển",
        "Hắn nâng cao",
        "Tia chớp rạch ngang",
        "Mọi ánh mắt đều",
        "Kết cục trận đấu",
    ]

    evidences = {}
    for fid in frame_ids:
        prefix = frame_openings[fid % len(frame_openings)]
        evidences[fid] = FrameEvidence(
            frame_index=fid,
            frame_type="dialogue_heavy" if fid % 2 == 0 else "action",
            visual_event=f"{prefix} tại khung hình số {fid}",
            ocr_typed=(
                [
                    {
                        "type": "dialogue",
                        "text": f"Lời thoại tại frame {fid}!",
                        "speaker_id": f"char_{fid}",
                    }
                ]
                if fid % 2 == 0
                else []
            ),
            scene_tension=0.8 if fid % 3 == 0 else 0.3,
        )

    # Track inputs passed to writer agent
    recorded_prev_narrations = {}
    recorded_lookahead_counts = {}

    class TrackingWriterAgent:
        async def write(self, evidence, logic_output, prev_narration, preview_evidences, bible):
            fid = evidence.frame_index
            recorded_prev_narrations[fid] = prev_narration
            recorded_lookahead_counts[fid] = len(preview_evidences)

            # Generate deterministic script with unique opening words per frame
            if logic_output.writer_guidance.must_include_lines:
                quote = logic_output.writer_guidance.must_include_lines[0]["text"]
                return WriterOutput(tts_script=f'{evidence.visual_event}, "{quote}"')
            return WriterOutput(tts_script=f"{evidence.visual_event}, nhân vật lập tức hành động.")

    config = {"writer_agent": TrackingWriterAgent()}
    graph = build_narration_graph(use_native=True)

    initial_state = create_initial_state(
        current_frame_ids=frame_ids,
        images_paths={fid: f"frame_{fid}.jpg" for fid in frame_ids},
        rolling_summary="Tóm tắt hồi trước: Nhân vật chính bắt đầu cuộc hành trình.",
    )
    initial_state["evidences"] = evidences

    final_state = await run_narration_batch(initial_state, graph=graph, config=config)

    # 1. State integrity
    assert final_state.get("error") is None
    final_scripts = final_state.get("final_scripts", {})
    assert len(final_scripts) == frame_count

    # 2. Sequential Chaining Verification:
    # Frame 0 receives seed from rolling_summary
    assert (
        recorded_prev_narrations[0] == "Tóm tắt hồi trước: Nhân vật chính bắt đầu cuộc hành trình."
    )
    # Each subsequent frame receives the script generated for frame i-1
    for fid in range(1, frame_count):
        expected_prev = final_scripts[fid - 1]
        assert (
            recorded_prev_narrations[fid] == expected_prev
        ), f"Frame {fid} did not receive prev_narration from frame {fid-1}"

    # 3. Lookahead Preview Verification:
    # Frame 0 to 7 should preview 2 upcoming frames
    for fid in range(frame_count - 2):
        assert (
            recorded_lookahead_counts[fid] == 2
        ), f"Frame {fid} expected 2 preview frames, got {recorded_lookahead_counts[fid]}"
    # Frame 8 (penultimate) should preview 1 frame
    assert recorded_lookahead_counts[frame_count - 2] == 1
    # Frame 9 (last) should preview 0 frames without index out of bounds error
    assert recorded_lookahead_counts[frame_count - 1] == 0

    # 4. Dialogue quote preservation across all even frames
    for fid in range(0, frame_count, 2):
        assert f'"Lời thoại tại frame {fid}!"' in final_scripts[fid]


@pytest.mark.asyncio
async def test_massive_batch_with_repetition_triggers_surgical_repair():
    """Verify that in a large 10-frame batch, consecutive repetition is caught and surgically repaired."""
    frame_ids = list(range(10))
    # Frame 1 and 2 start with exact same 3 words "Lâm Phong vung"
    state = create_initial_state(current_frame_ids=frame_ids)
    state["evidences"] = {
        fid: FrameEvidence(frame_index=fid, visual_event=f"Event {fid}") for fid in frame_ids
    }
    state["draft_scripts"] = {
        0: "Bắt đầu cuộc hành trình mới.",
        1: "Lâm Phong vung trường kiếm sắc bén.",
        2: "Lâm Phong vung trường kiếm chém vỡ đá.",  # Repetition with Frame 1!
        3: "Đối thủ hoảng sợ lùi lại.",
        4: "Trận chiến tiếp diễn căng thẳng.",
        5: "Bụi mù bay tán loạn khắp nơi.",
        6: "Hắn tập trung linh lực vào tay.",
        7: "Chiêu thức thứ hai bộc phát mạnh mẽ.",
        8: "Kẻ địch ngã gục xuống đất.",
        9: "Chiến thắng đã thuộc về hắn.",
    }
    state["final_scripts"] = state["draft_scripts"].copy()

    # Run Station 4: QC
    qc_res = await qc_station_node(state)
    report: QCReport = qc_res["qc_report"]
    assert report.status == "fail"
    assert any(i.type == "repetition" and i.frame_index == 2 for i in report.issues)

    # Run Station 5: Repair
    state["qc_report"] = report
    repair_res = await repair_station_node(state)
    repaired_scripts = repair_res["final_scripts"]

    # Frame 2 was surgically patched
    assert "Ngay lập tức" in repaired_scripts[2]
    # Other frames remained unchanged
    assert repaired_scripts[1] == "Lâm Phong vung trường kiếm sắc bén."
    assert repaired_scripts[3] == "Đối thủ hoảng sợ lùi lại."


@pytest.mark.asyncio
async def test_non_contiguous_and_unordered_frame_ids():
    """Verify writer and graph handle non-contiguous, unordered frame indices seamlessly."""
    frame_ids = [105, 42, 999, 13]
    evidences = {
        fid: FrameEvidence(frame_index=fid, visual_event=f"Khung số {fid}") for fid in frame_ids
    }

    state = create_initial_state(current_frame_ids=frame_ids)
    state["evidences"] = evidences

    # Run stations
    updates_logic = await logic_station_node(state)
    state.update(updates_logic)

    updates_writer = await writer_station_node(state)
    state.update(updates_writer)

    final_scripts = updates_writer["final_scripts"]
    assert set(final_scripts.keys()) == {13, 42, 105, 999}
    for fid in frame_ids:
        assert len(final_scripts[fid]) > 0


# ============================================================================
# 3. MULTILINGUAL, ADVERSARIAL SCRIPT & REGEX GUARDRAIL STRESS TESTS
# ============================================================================


def test_heavy_cjk_hangul_katakana_cyrillic_scrubbing():
    """Test scrubbing of extreme mixed foreign scripts across Chinese, Japanese, Korean, Cyrillic."""
    adversarial_inputs = [
        # Hanzi / Chinese
        (
            "Lâm Phong vung kiếm 斩杀 đối thủ, 仙道 vạn dặm.",
            "Lâm Phong vung kiếm đối thủ, vạn dặm.",
        ),
        # Hangul / Korean
        (
            "Hắn cười lớn 안녕하세요 và thi triển đại chiêu 대박.",
            "Hắn cười lớn và thi triển đại chiêu.",
        ),
        # Katakana & Hiragana / Japanese
        (
            "Tung một quyền スゴイ khiến đối phương kinh ngạc ありがとう.",
            "Tung một quyền khiến đối phương kinh ngạc.",
        ),
        # Cyrillic / Russian
        ("Bí kíp cổ xưa mang tên Привет мир phát sáng.", "Bí kíp cổ xưa mang tên phát sáng."),
        # Mixed combination
        (
            "斩! 안녕! スゴイ! Привет! Hắn đứng sừng sững giữa trời đất.",
            "Hắn đứng sừng sững giữa trời đất.",
        ),
    ]

    for raw, _ in adversarial_inputs:
        cleaned = sanitize_narration_script(raw)
        assert has_foreign_script(cleaned) is False, f"Foreign script leaked in: {cleaned}"
        # Ensure meaningful Vietnamese is preserved
        assert len(cleaned) > 0


def test_mixed_emojis_and_special_symbols_handling():
    """Verify mixed emojis, Kaomoji, and special symbols do not crash or corrupt Vietnamese text."""
    text_with_emojis = "🔥 Lâm Phong ⚔️ vung kiếm chém tan 🐉 rồng lửa! 💥✨ (๑•̀ㅂ•́)و✧"
    cleaned = sanitize_narration_script(text_with_emojis)

    # Must retain Vietnamese core
    assert "Lâm Phong" in cleaned
    assert "vung kiếm chém tan" in cleaned
    assert "rồng lửa!" in cleaned


def test_leaked_technical_ids_and_nested_patterns():
    """Test replacement of diverse leaked technical IDs: character_999, legacy_42, char_abc, speaker_01."""
    bible = CharacterBible()
    bible.add_character("char_hero", "Lâm Phong", ["áo đen"])
    bible.unlock_name("char_hero", 0)
    bible.add_character("char_42", "Tô Dao", ["áo trắng"])
    bible.unlock_name("char_42", 0)

    # 1. Registered IDs
    raw_1 = "Lúc này, character_hero bắt tay cùng legacy_42 nghênh chiến."
    cleaned_1 = sanitize_narration_script(raw_1, bible=bible)
    assert "character_hero" not in cleaned_1
    assert "legacy_42" not in cleaned_1
    assert "Lâm Phong bắt tay cùng Tô Dao nghênh chiến." in cleaned_1

    # 2. Unregistered arbitrary IDs
    raw_2 = "Phía xa, character_999 cùng char_abc và speaker_99 xuất hiện."
    cleaned_2 = sanitize_narration_script(raw_2, bible=bible)
    assert "character_999" not in cleaned_2
    assert "char_abc" not in cleaned_2
    assert "speaker_99" not in cleaned_2
    assert "nhân vật" in cleaned_2


def test_locked_character_names_replacement_and_unlocked_protection():
    """Test that locked character names are replaced with generic roles, while unlocked ones are untouched."""
    bible = CharacterBible()

    # char_locked_f: Locked female character
    bible.add_character("char_locked_f", "Bạch Thiển", ["áo hồng"], role="nữ hiệp")
    entry_f = bible.get("char_locked_f")
    entry_f.gender_hint = "female"
    entry_f.unlocked = False

    # char_locked_m: Locked male elder character
    bible.add_character("char_locked_m", "Lý Huyền Trọng", ["râu bạc"], role="lão tổ")
    entry_m = bible.get("char_locked_m")
    entry_m.gender_hint = "male"
    entry_m.unlocked = False

    # char_unlocked: Unlocked protagonist
    bible.add_character("char_unlocked", "Lâm Phong", ["áo đen"], role="nam chính")
    entry_main = bible.get("char_unlocked")
    entry_main.unlocked = True

    raw_text = "Lâm Phong đưa mắt nhìn Bạch Thiển, sau đó hướng về phía Lý Huyền Trọng cúi chào."
    cleaned = sanitize_narration_script(
        raw_text,
        bible=bible,
        characters_visible=["char_locked_f", "char_locked_m", "char_unlocked"],
        unlocked_characters={"Lâm Phong"},
    )

    # Unlocked protagonist MUST remain
    assert "Lâm Phong" in cleaned
    # Locked characters MUST NOT leak canonical names
    assert "Bạch Thiển" not in cleaned
    assert "Lý Huyền Trọng" not in cleaned
    # Generic fallbacks must be substituted
    assert "cô gái" in cleaned or "nữ hiệp" in cleaned
    assert "ông lão" in cleaned or "lão tổ" in cleaned or "thanh niên" in cleaned


def test_nested_multiple_uuids_and_meta_descriptions():
    """Test stripping of multiple UUIDs and frame meta-descriptions in one complex paragraph."""
    raw = (
        "Ở khung này, trong ảnh 123e4567-e89b-12d3-a456-426614174000 xuất hiện một luồng sáng. "
        "Bức ảnh này tiếp theo dẫn tới mã c73bcdcc-2669-4bf6-81d3-e4ae73fb11ff đầy bí ẩn."
    )
    cleaned = sanitize_narration_script(raw)
    assert "123e4567-e89b-12d3-a456-426614174000" not in cleaned
    assert "c73bcdcc-2669-4bf6-81d3-e4ae73fb11ff" not in cleaned
    assert "ở khung này" not in cleaned.lower()
    assert "trong ảnh" not in cleaned.lower()
    assert "bức ảnh này" not in cleaned.lower()
    assert "tiếp theo" not in cleaned.lower()
    assert "xuất hiện một luồng sáng." in cleaned
    assert "đầy bí ẩn." in cleaned


# ============================================================================
# 4. MANDATORY DIALOGUE QUOTES & QC / REPAIR STRESS TESTS
# ============================================================================


@pytest.mark.asyncio
async def test_missing_mandatory_quotes_detected_by_qc_and_restored_by_repair():
    """Verify QC flags missing quotes and Repair station restores exact double quotes."""
    state = create_initial_state(current_frame_ids=[0])
    state["evidences"] = {
        0: FrameEvidence(
            frame_index=0,
            visual_event="Lâm Phong quát lớn",
            ocr_typed=[{"type": "dialogue", "text": "Dừng tay lại ngay!", "speaker_id": "char_1"}],
        )
    }
    state["logic_guidance"] = {
        0: WriterGuidance(
            must_include_lines=[
                {"text": "Dừng tay lại ngay!", "speaker": "char_1", "type": "dialogue"}
            ],
        )
    }
    # Draft script completely omitted the dialogue
    state["draft_scripts"] = {0: "Lâm Phong quát lớn đầy phẫn nộ."}
    state["final_scripts"] = state["draft_scripts"].copy()

    # 1. Run QC Station
    qc_res = await qc_station_node(state)
    report: QCReport = qc_res["qc_report"]
    assert report.status == "fail"
    assert any(i.type == "missing_ocr" for i in report.issues)
    assert any("Dừng tay lại ngay!" in i.description for i in report.issues)

    # 2. Run Repair Station
    state["qc_report"] = report
    repair_res = await repair_station_node(state)
    repaired_scripts = repair_res["final_scripts"]

    # 3. Verified double quotes in repaired output
    assert 0 in repaired_scripts
    assert '"Dừng tay lại ngay!"' in repaired_scripts[0]
    assert repair_res["repair_count"] == 1

    # 4. Run QC Station again on repaired script -> MUST PASS
    state["final_scripts"] = repaired_scripts
    state["draft_scripts"] = repair_res["draft_scripts"]
    re_qc_res = await qc_station_node(state)
    assert re_qc_res["qc_report"].status == "pass"


@pytest.mark.asyncio
async def test_multiple_dialogues_in_single_frame_preserved():
    """Verify multiple dialogue lines in one frame are all included in quotes."""
    state = create_initial_state(current_frame_ids=[0])
    state["evidences"] = {
        0: FrameEvidence(
            frame_index=0,
            visual_event="Hai bên khẩu chiến",
            ocr_typed=[
                {"type": "dialogue", "text": "Ngươi muốn gì?", "speaker_id": "char_1"},
                {"type": "dialogue", "text": "Ta muốn mạng của ngươi!", "speaker_id": "char_2"},
            ],
        )
    }

    # Station 2: Logic
    logic_res = await logic_station_node(state)
    state.update(logic_res)
    assert len(state["logic_guidance"][0].must_include_lines) == 2

    # Station 3: Writer
    writer_res = await writer_station_node(state)
    state.update(writer_res)
    script = state["final_scripts"][0]

    # Both dialogue quotes must be present with double quotation marks
    assert '"Ngươi muốn gì?"' in script
    assert '"Ta muốn mạng của ngươi!"' in script

    # Station 4: QC
    qc_res = await qc_station_node(state)
    assert qc_res["qc_report"].status == "pass"


# ============================================================================
# 5. ROLLING SUMMARY COMPACTION & EXTREME BOUNDARY CONDITIONS
# ============================================================================


@pytest.mark.asyncio
async def test_rolling_summary_sliding_window_compaction_limit():
    """Verify memory_manager compacts rolling summary to strictly <= 5000 characters."""
    # Create massive historical rolling summary (e.g. 6000 chars)
    long_line = (
        "Tóm tắt chương cũ: Trận đại chiến kéo dài ba ngày ba đêm vô cùng khốc liệt giữa các tông môn. "
        * 30
    )
    assert len(long_line) > 2000

    huge_summary = "\n".join([f"Đoạn {i}: {long_line}" for i in range(10)])
    assert len(huge_summary) > 20000

    state = create_initial_state(
        current_frame_ids=[0, 1],
        rolling_summary=huge_summary,
    )
    state["final_scripts"] = {
        0: "Lâm Phong đột phá cảnh giới mới.",
        1: "Hắn xuất quan nghênh chiến.",
    }
    state["evidences"] = {
        0: FrameEvidence(frame_index=0, visual_event="Đột phá"),
        1: FrameEvidence(frame_index=1, visual_event="Xuất quan"),
    }

    updates = await memory_manager_node(state)
    compacted_summary = updates["rolling_summary"]

    # Must be strictly <= 5000 characters
    assert len(compacted_summary) <= 5000
    # Must contain the latest batch entries
    assert "F0 (Đột phá): Lâm Phong đột phá cảnh giới mới." in compacted_summary
    assert "F1 (Xuất quan): Hắn xuất quan nghênh chiến." in compacted_summary


@pytest.mark.asyncio
async def test_empty_frame_batch_graceful_handling():
    """Verify empty frame IDs batch does not crash any station or graph."""
    graph = build_narration_graph(use_native=True)
    empty_state = create_initial_state(current_frame_ids=[])

    final_state = await run_narration_batch(empty_state, graph=graph)
    assert final_state.get("error") is None
    assert final_state.get("final_scripts") == {}
    assert final_state.get("repair_count") == 0


@pytest.mark.asyncio
async def test_corrupted_extraction_failed_frame_fallback():
    """Verify frames marked extraction_failed=True generate safe fallback narration."""
    state = create_initial_state(current_frame_ids=[0])
    state["evidences"] = {
        0: FrameEvidence(
            frame_index=0,
            extraction_failed=True,
            visual_event="",
            confidence=0.0,
        )
    }

    # Station 2 -> 3 -> 4
    logic_res = await logic_station_node(state)
    state.update(logic_res)

    writer_res = await writer_station_node(state)
    state.update(writer_res)

    qc_res = await qc_station_node(state)
    state.update(qc_res)

    final_script = state["final_scripts"][0]
    assert len(final_script) > 0
    assert state["qc_report"].status == "pass"
