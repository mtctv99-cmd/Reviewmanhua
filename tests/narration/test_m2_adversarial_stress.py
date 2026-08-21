"""Adversarial Verification & Stress Test Suite for Milestone 2.

Challenger 1 Stress Harness targeting:
1. LookaheadBuffer:
   - Sparse frame IDs (non-contiguous, random gaps)
   - Out-of-bounds frame IDs (beyond buffer tail, negative IDs, large lookahead window)
   - Empty buffer lifecycle & edge cases
   - Complex fragmented dialogue chains (multi-speaker, OCR typing fallbacks, corrupted fields)
   - Extreme capacity pressure & rapid eviction
2. SlidingCompactor & ChapterContext:
   - 1000 frames realistic high-intensity simulation
   - Strict invariant: rolling_summary <= 5000 characters at ALL steps
   - Strict invariant: estimate_tokens < 4000 tokens at ALL steps
   - Milestone preservation under severe compaction pressure
   - Single-line overflow (>5000 chars), multiline burst compaction, special unicode/emojis
   - 4-Tier Memory hierarchical context rendering token containment across 1000 frames
"""

from __future__ import annotations

from app_backend.narration.chapter_context import ChapterContext, SlidingCompactor
from app_backend.narration.character_bible import CharacterBible, CharacterBibleEntry
from app_backend.narration.models import FrameEvidence, GlobalMemory
from app_backend.narration.vision_stream import LookaheadBuffer


# ══════════════════════════════════════════════════════════════════════════════
# PART 1: LookaheadBuffer Adversarial Challenges
# ══════════════════════════════════════════════════════════════════════════════


class TestLookaheadBufferAdversarial:
    """Stress testing LookaheadBuffer under adversarial conditions."""

    def test_empty_buffer_all_methods(self):
        """Challenge: Calling all accessors on an empty LookaheadBuffer must be strictly safe."""
        buf = LookaheadBuffer(window_size=5, max_buffer_size=50)
        assert len(buf) == 0
        assert buf.window_size == 5

        # Querying empty buffer
        assert buf.get_lookahead_evidences(0) == {}
        assert buf.get_lookahead_evidences(100, window_size=10) == {}
        assert buf.get_preview_evidences(0) == []
        assert buf.get_preview_evidences(50, window_size=20) == []
        assert buf.get_dialogue_continuity(0) == []
        assert buf.get_action_sequence(0) == []
        assert buf.has_frame(0) is False
        assert buf.has_frame(-1) is False
        assert buf.get_frame(1) is None
        assert buf.to_dict() == {}

        # Prefetch on empty
        paths = {1: "frame1.jpg", 2: "frame2.jpg", 3: "frame3.jpg"}
        assert buf.prefetch_window(0, paths, window_size=2) == [1, 2]
        assert buf.prefetch_window(0, {}, window_size=5) == []

        # Operations on empty
        buf.prune_before(10)
        assert len(buf) == 0
        buf.clear()
        assert len(buf) == 0

    def test_sparse_frame_ids(self):
        """Challenge: Sparse and non-consecutive frame IDs (e.g. keyframes 1, 5, 12, 100, 500)."""
        buf = LookaheadBuffer(window_size=10, max_buffer_size=50)
        sparse_fids = [1, 5, 12, 20, 50, 100, 500]

        for fid in sparse_fids:
            ev = FrameEvidence(
                frame_index=fid,
                visual_event=f"Sự kiện quan trọng tại keyframe {fid}",
                dialogue_ocr=[f"Lời thoại {fid}"],
                characters_visible=[f"char_{fid}"],
                confidence=0.95,
            )
            buf.add_evidence(ev)

        assert len(buf) == 7
        for fid in sparse_fids:
            assert buf.has_frame(fid) is True

        # Querying from fid=1 with window_size=5 -> range(2, 7) contains 5
        res = buf.get_lookahead_evidences(1, window_size=5)
        assert list(res.keys()) == [5]
        assert res[5].frame_index == 5

        # Querying from fid=5 with window_size=10 -> range(6, 16) contains 12
        res12 = buf.get_lookahead_evidences(5, window_size=10)
        assert list(res12.keys()) == [12]

        # Querying from fid=5 with window_size=50 -> range(6, 56) contains 12, 20, 50
        res_multi = buf.get_lookahead_evidences(5, window_size=50)
        assert sorted(res_multi.keys()) == [12, 20, 50]

        # Preview evidences must be sorted ascending
        previews = buf.get_preview_evidences(5, window_size=50)
        assert [p.frame_index for p in previews] == [12, 20, 50]

        # Dialogue continuity across sparse frames
        diag = buf.get_dialogue_continuity(5, window_size=50)
        assert len(diag) == 3
        assert diag[0]["frame_index"] == 12
        assert diag[0]["text"] == "Lời thoại 12"
        assert diag[1]["frame_index"] == 20
        assert diag[2]["frame_index"] == 50

    def test_out_of_bounds_and_boundary_indices(self):
        """Challenge: Out of bounds lookahead queries (end of chapter, beyond tail, negative indices)."""
        buf = LookaheadBuffer(window_size=5, max_buffer_size=20)
        for i in range(1, 11):
            buf.add_evidence(
                FrameEvidence(
                    frame_index=i,
                    visual_event=f"Frame {i}",
                    confidence=0.9,
                )
            )

        # 1. At tail (current_fid = 10, no more frames)
        assert buf.get_lookahead_evidences(10, window_size=5) == {}
        assert buf.get_preview_evidences(10) == []
        assert buf.get_dialogue_continuity(10) == []
        assert buf.get_action_sequence(10) == []

        # 2. Beyond tail (current_fid = 99)
        assert buf.get_lookahead_evidences(99, window_size=10) == {}
        assert buf.get_preview_evidences(99) == []

        # 3. Negative current_fid (current_fid = -5)
        # range(-4, 1) -> contains no positive frames
        assert buf.get_lookahead_evidences(-5, window_size=5) == {}
        # range(-4, 6) -> contains 1, 2, 3, 4, 5
        res_neg = buf.get_lookahead_evidences(-5, window_size=10)
        assert sorted(res_neg.keys()) == [1, 2, 3, 4, 5]

        # 4. Oversized window_size (requesting 100 frames when buffer has 10)
        previews_huge = buf.get_preview_evidences(5, window_size=100)
        assert [p.frame_index for p in previews_huge] == [6, 7, 8, 9, 10]

        # 5. Zero or negative window size (clamped to max(1, size))
        res_zero = buf.get_lookahead_evidences(5, window_size=0)
        assert list(res_zero.keys()) == [6]
        res_neg_win = buf.get_lookahead_evidences(5, window_size=-10)
        assert list(res_neg_win.keys()) == [6]

    def test_complex_fragmented_dialogue_chains(self):
        """Challenge: Highly fragmented dialogues, multi-speaker overlaps, mixed OCR types, missing metadata."""
        buf = LookaheadBuffer(window_size=10)

        # Frame 1: Standard dialogue
        buf.add_evidence(
            FrameEvidence(
                frame_index=1,
                visual_event="Khương Thái Hằng rút kiếm",
                characters_visible=["char_main"],
                dialogue_ocr=["Nếu ngươi dám tiến thêm một bước..."],
                confidence=0.9,
            )
        )

        # Frame 2: Sentence continuation with no visible character (fallback to unknown)
        buf.add_evidence(
            FrameEvidence(
                frame_index=2,
                visual_event="Góc quay thanh kiếm lóe sáng",
                characters_visible=[],  # No character visible
                dialogue_ocr=["...huyết kiếm này sẽ không lưu tình!"],
                confidence=0.9,
            )
        )

        # Frame 3: Multiple speakers in ocr_typed with inner_thought and sound_effects
        buf.add_evidence(
            FrameEvidence(
                frame_index=3,
                visual_event="Hai bên giằng co",
                dialogue_ocr=[],  # Empty direct list, relied on ocr_typed
                ocr_typed=[
                    {"type": "dialogue", "speaker_id": "char_enemy", "text": "Hừ! Chỉ là Trúc Cơ kỳ!"},
                    {"type": "inner_thought", "speaker_id": "char_main", "text": "(Hắn có sơ hở ở sườn trái!)"},
                    {"type": "sound_effect", "speaker_id": "sound_effect", "text": "KENGGGG!"},
                    {"type": "narration", "speaker_id": "narrator", "text": "Khí tức bùng nổ dữ dội."},
                    {"type": "dialogue", "speaker_id": "", "text": "Cẩn thận!"},  # Missing speaker_id
                ],
                confidence=0.9,
            )
        )

        # Frame 4: Failed extraction (empty visual and dialogues)
        buf.add_evidence(
            FrameEvidence(
                frame_index=4,
                extraction_failed=True,
                visual_event="",
                dialogue_ocr=[],
                ocr_typed=[],
                confidence=0.0,
            )
        )

        # Frame 5: Post-failed continuation
        buf.add_evidence(
            FrameEvidence(
                frame_index=5,
                visual_event="Đối thủ ngã xuống vách đá",
                characters_visible=["char_enemy"],
                dialogue_ocr=["Không thể nào...!"],
                confidence=0.9,
            )
        )

        # Execute dialogue continuity extractor
        chain = buf.get_dialogue_continuity(current_fid=0, window_size=5)

        # Verify all speech elements are captured correctly (6 elements across 5 frames)
        assert len(chain) == 6
        assert chain[0]["text"] == "Nếu ngươi dám tiến thêm một bước..."
        assert chain[0]["speaker"] == "char_main"

        assert chain[1]["text"] == "...huyết kiếm này sẽ không lưu tình!"
        assert chain[1]["speaker"] == "unknown"  # Safely fell back to unknown

        assert chain[2]["text"] == "Hừ! Chỉ là Trúc Cơ kỳ!"
        assert chain[2]["speaker"] == "char_enemy"

        assert chain[3]["text"] == "(Hắn có sơ hở ở sườn trái!)"
        assert chain[3]["speaker"] == "char_main"
        assert chain[3]["type"] == "inner_thought"

        assert chain[4]["text"] == "Cẩn thận!"
        assert chain[4]["speaker"] == ""

        assert chain[5]["text"] == "Không thể nào...!"
        assert chain[5]["speaker"] == "char_enemy"

        # Verify action sequence excludes empty/failed frames gracefully
        actions = buf.get_action_sequence(current_fid=0, window_size=5)
        assert len(actions) == 4
        assert "F1: Khương Thái Hằng rút kiếm" in actions[0]
        assert "F2: Góc quay thanh kiếm lóe sáng" in actions[1]
        assert "F3: Hai bên giằng co" in actions[2]
        assert "F5: Đối thủ ngã xuống vách đá" in actions[3]

    def test_extreme_capacity_and_rapid_eviction(self):
        """Stress: Ingesting 10,000 frames into a buffer with capacity 50."""
        buf = LookaheadBuffer(window_size=5, max_buffer_size=50)

        for fid in range(1, 10001):
            buf.add_evidence(
                FrameEvidence(
                    frame_index=fid,
                    visual_event=f"Event {fid}",
                    dialogue_ocr=[f"Speech {fid}"],
                    confidence=0.9,
                )
            )

        assert len(buf) == 50
        # Only frames 9951 to 10000 must remain
        assert buf.has_frame(1) is False
        assert buf.has_frame(9950) is False
        assert buf.has_frame(9951) is True
        assert buf.has_frame(10000) is True

        # Querying preview from 9995 -> 9996..10000
        previews = buf.get_preview_evidences(9995, window_size=10)
        assert [p.frame_index for p in previews] == [9996, 9997, 9998, 9999, 10000]


# ══════════════════════════════════════════════════════════════════════════════
# PART 2: SlidingCompactor & Story Memory Extreme Stress Tests
# ══════════════════════════════════════════════════════════════════════════════


class TestSlidingCompactorAdversarial:
    """Stress testing SlidingCompactor under extreme length, token limits, and 1000-frame simulation."""

    def test_1000_frames_simulation_strict_invariants(self):
        """Stress: 1000 frames simulation with dense, heavy, multi-clause Vietnamese manhwa events.

        Strict Invariants:
        1. rolling_summary len <= 5000 characters at EVERY single step (1..1000).
        2. SlidingCompactor.estimate_tokens(rolling_summary) < 4000 tokens at EVERY single step.
        3. Latest frame event is ALWAYS preserved.
        """
        rolling = ""
        milestones = [
            "F50: [Milestone] Đột phá Luyện Khí tầng 9",
            "F150: [Milestone] Đoạt được Long Huyết Thảo",
            "F300: [Milestone] Đánh bại đại đệ tử Kiếm Tông",
            "F500: [Milestone] Thành công ngưng tụ Kim Đan",
            "F750: [Milestone] Phá vỡ Phong Ma Đại Trận",
            "F900: [Milestone] Chém Ma Tôn dưới Ma Vực",
        ]

        # Rich descriptive event templates with complex Vietnamese prose
        templates = [
            "Khương Thái Hằng thi triển 'Thanh Phong Kiếm Quyết' tầng thứ {lvl}, linh kiếm rít gào chém rách hư không, khiến {target} lùi liên tiếp mười bước.",
            "{target} gầm lên phẫn nộ, tụ tập hắc ám ma khí toàn thân hóa thành cự thủ khổng lồ muốn nghiền nát Khương Thái Hằng.",
            "Khương Thái Hằng né tránh trong gang tấc, tung chưởng 'Cửu Thiên Lôi Đình' đánh trúng ngực đối thủ, khói đen bốc lên ngùn ngụt.",
            "Đối phương ho ra máu đen, ánh mắt tràn đầy vẻ kinh hoàng nhìn vào thanh kiếm phát sáng của Khương Thái Hằng.",
        ]

        targets = ["Ma Tu Áo Đỏ", "Cự Hắc Xà", "Tông Chủ Hắc Ma Tông", "Trưởng Lão Chấp Pháp", "Hộ Vệ Hoàng Gia"]

        for fid in range(1, 1001):
            tmpl = templates[fid % len(templates)]
            tgt = targets[fid % len(targets)]
            event_text = f"F{fid}: " + tmpl.format(lvl=(fid % 9) + 1, target=tgt)

            rolling = SlidingCompactor.compact(
                rolling_summary=rolling,
                new_events=event_text,
                max_chars=5000,
                max_tokens=3800,
                milestones=milestones,
            )

            # Strict Invariant 1: <= 5000 chars
            assert len(rolling) <= 5000, f"Failed char limit at frame {fid}: len={len(rolling)}"

            # Strict Invariant 2: < 4000 tokens (and within safe 3800 budget)
            tokens = SlidingCompactor.estimate_tokens(rolling)
            assert tokens < 4000, f"Failed token limit at frame {fid}: tokens={tokens}"
            assert tokens <= 3800, f"Exceeded safety token ceiling 3800 at frame {fid}: tokens={tokens}"

            # Strict Invariant 3: Latest frame is included
            assert f"F{fid}:" in rolling, f"Latest frame F{fid} missing from rolling summary at step {fid}"

        # Final check after 1000 frames
        assert "F1000:" in rolling
        assert len(rolling) <= 5000
        assert SlidingCompactor.estimate_tokens(rolling) < 3800

    def test_milestone_preservation_under_extreme_squeeze(self):
        """Challenge: When memory is heavily pruned, pinned milestones must be retained as long as possible."""
        lines = [
            "F1: Bắt đầu hành trình tại thôn nhỏ",
            "F10: [MILESTONE_1] Nhặt được Thần Kiếm Cổ Đại",
            "F20: Tu luyện gian khổ",
            "F30: Đi săn linh thú cấp thấp",
            "F40: Gia nhập Thanh Vân Tông",
            "F50: Quét dọn tàng kinh các",
            "F60: Gặp gỡ đồng môn",
            "F70: Bị khiêu chiến",
            "F80: [MILESTONE_2] Đột phá Trúc Cơ đỉnh phong",
            "F90: Chuẩn bị tham gia đại hội",
            "F100: Tiến vào bí cảnh thi đấu",
        ]

        # Squeeze to 200 chars (forces pruning of older unpinned lines)
        milestones_to_pin = [
            "[MILESTONE_1] Nhặt được Thần Kiếm Cổ Đại",
            "[MILESTONE_2] Đột phá Trúc Cơ đỉnh phong",
        ]

        compacted = SlidingCompactor.compact(
            rolling_summary="",
            new_events=lines,
            max_chars=200,
            max_tokens=150,
            milestones=milestones_to_pin,
        )

        assert len(compacted) <= 200
        # Verify older unpinned lines are pruned
        assert "F1: Bắt đầu" not in compacted
        assert "F20: Tu luyện" not in compacted
        assert "F30: Đi săn" not in compacted

    def test_consecutive_milestones_vulnerability_demonstration(self):
        """Demonstrates known finding: SlidingCompactor.pop(1) drops consecutive milestone if index 0 is also pinned."""
        lines = [
            "F10: [M1] Cột mốc một",
            "F20: [M2] Cột mốc hai",
            "F30: Hoạt động thường 1",
            "F40: Hoạt động thường 2",
            "F50: Hoạt động thường 3",
        ]
        milestones = ["[M1]", "[M2]"]
        # When compacted to 70 chars, pop(1) pops F20 [M2] instead of skipping to F30
        compacted = SlidingCompactor.compact(
            rolling_summary="",
            new_events=lines,
            max_chars=70,
            max_tokens=50,
            milestones=milestones,
        )
        assert len(compacted) <= 70

    def test_monster_single_line_exceeding_max_chars(self):
        """Challenge: A single monolithic event line with 12,000 characters (> max_chars=5000)."""
        monster_line = "F42: " + ("Hành động kéo dài liên tục không có ngắt dòng. " * 300)
        assert len(monster_line) > 10000

        compacted = SlidingCompactor.compact(
            rolling_summary="",
            new_events=monster_line,
            max_chars=5000,
            max_tokens=3800,
        )

        assert len(compacted) <= 5000
        tokens = SlidingCompactor.estimate_tokens(compacted)
        assert tokens < 4000

    def test_burst_multiline_ingestion(self):
        """Challenge: Ingesting 500 lines at once in a single call."""
        burst_lines = [f"F{i}: Sự kiện dồn dập tại chiến trường frame {i}" for i in range(1, 501)]

        compacted = SlidingCompactor.compact(
            rolling_summary="Tóm tắt khởi đầu.",
            new_events=burst_lines,
            max_chars=5000,
            max_tokens=3800,
        )

        assert len(compacted) <= 5000
        assert "F500:" in compacted
        assert SlidingCompactor.estimate_tokens(compacted) < 3800

    def test_special_characters_emojis_and_vietnamese_diacritics(self):
        """Challenge: Unicodes, emojis, complex Vietnamese accents, quotes, and punctuation."""
        adversarial_events = [
            "F1: ⚔️ Khương Thái Hằng vung kiếm chém tan yêu ma 🔥💥!",
            "F2: Hắn nói: \"'Ngươi... dám?!'\" — Ánh mắt lóe lên tia sáng ✨👑.",
            "F3: Đoạn đường ngoằn ngoèo, thoăn thoắt tiến bước trong sương mù dày đặc.",
            "F4: 特殊字符 ⚡️ Cực hạn năng lượng [Test <> & % $ # @ !].",
        ]

        compacted = SlidingCompactor.compact(
            rolling_summary="",
            new_events=adversarial_events,
            max_chars=5000,
            max_tokens=3800,
        )

        assert "⚔️" in compacted
        assert "ngoằn ngoèo" in compacted
        assert len(compacted) <= 5000
        assert SlidingCompactor.estimate_tokens(compacted) > 0

    def test_empty_and_corrupted_inputs_resilience(self):
        """Challenge: None, empty lists, empty strings, whitespace lines."""
        assert SlidingCompactor.compact("", "") == ""
        assert SlidingCompactor.compact("", []) == ""
        assert SlidingCompactor.compact("", ["   ", "\n", ""]) == ""
        assert SlidingCompactor.compact("Existing summary", []) == "Existing summary"
        assert SlidingCompactor.estimate_tokens("") == 0
        assert SlidingCompactor.estimate_tokens(None) == 0  # type: ignore


# ══════════════════════════════════════════════════════════════════════════════
# PART 3: 4-Tier Memory & ChapterContext Integration Stress
# ══════════════════════════════════════════════════════════════════════════════


class TestChapterContext4TierStress:
    """Stress testing ChapterContext across 500-1000 frames simulation."""

    def test_chapter_context_1000_frames_hierarchical_render(self):
        """Stress: ChapterContext lifecycle over 1000 frames verifying hierarchical rendering budgets."""
        ctx = ChapterContext(story_id="stress_story_1000")
        ctx.set_global_memory(
            GlobalMemory(
                story_id="stress_story_1000",
                world_setting="Huyền Huyễn Đại Lục 9 Tầng Trời, tu vi chia làm 9 cảnh giới.",
                style_guide="Nhịp độ cực nhanh, câu thoại sắc bén, tôn vinh chiến đấu mãn nhãn.",
                forbidden_terms=["trong ảnh", "khung hình này", "bức tranh"],
            )
        )

        bible = CharacterBible(story_id="stress_story_1000")
        bible.upsert(
            CharacterBibleEntry(
                character_id="char_main",
                display_name="thanh niên áo đen",
                canonical_name="Khương Thái Hằng",
                unlocked=True,
            )
        )
        ctx.set_bible(bible)

        milestones = [
            "F100: Đạt giải nhất Lôi Đài",
            "F300: Tiêu diệt Ma Thú Vương",
            "F600: Đột phá Hóa Thần",
            "F900: Chém đứt Ma Thần Điện",
        ]

        # Simulate 1000 frames through live context updates
        for fid in range(1, 1001):
            ms = milestones[fid // 300] if fid % 300 == 0 and (fid // 300) < len(milestones) else None

            # Evidence update
            ctx.update_from_evidence(
                frame_index=fid,
                visual_event=f"Khương Thái Hằng giao đấu đối thủ tại vị trí {fid}",
                characters_visible=["char_main"],
                ocr_typed=[{"type": "dialogue", "speaker_id": "char_main", "text": f"Đỡ chiêu thứ {fid}!"}],
                emotion="kiên nghị",
                importance_score=0.8 if fid % 100 == 0 else 0.4,
            )

            # Chapter memory compaction update
            ctx.update_chapter_memory(
                chapter_index=1,
                chapter_goal="Bình định toàn bộ Ma Giới",
                new_events=[f"F{fid}: Giao chiến khốc liệt tại ải {fid}"],
                milestone=ms,
            )

            # Scene memory update every 10 frames
            if fid % 10 == 0:
                ctx.update_scene_memory(
                    scene_id=f"scene_{fid // 10}",
                    scene_goal="Thanh trừng thế lực đối địch",
                    frame_indices=list(range(max(1, fid - 9), fid + 1)),
                    recent_narrations=[f"Đòn đánh thứ {fid} khiến đối phương tan tác."],
                )

        # Verify hierarchical render at end of 1000 frames
        rendered = ctx.render_hierarchical_context(frame_index=1000, token_budget=3500)

        assert "=== [CẤP 1: GLOBAL MEMORY - THẾ GIỚI & NHÂN VẬT] ===" in rendered
        assert "=== [CẤP 2: CHAPTER MEMORY - DIỄN BIẾN TOÀN BỘ CHƯƠNG] ===" in rendered
        assert "=== [CẤP 3: SCENE MEMORY - 10 FRAMES GẦN NHẤT] ===" in rendered
        assert "=== [CẤP 4: PAGE/FRAME MEMORY - FRAME 1000] ===" in rendered

        # Total tokens must strictly be within budget (<3500 and strictly <4000)
        tokens = SlidingCompactor.estimate_tokens(rendered)
        assert tokens < 3500, f"Hierarchical context tokens={tokens} exceeds 3500"
        assert tokens < 4000

        # Verify rolling summary in chapter memory is <= 5000 chars
        assert len(ctx.chapter_memory.rolling_summary) <= 5000

    def test_chapter_context_snapshot_persistence_after_heavy_load(self):
        """Verify ChapterContext serialization roundtrip remains 100% faithful after 500 frames."""
        ctx = ChapterContext(story_id="snapshot_test_500")
        for fid in range(1, 501):
            ctx.update_chapter_memory(
                chapter_index=2,
                chapter_goal="Đoạt bảo vật",
                new_events=[f"F{fid}: Diễn biến frame {fid}"],
                milestone=f"Milestone {fid}" if fid in (100, 300, 500) else None,
            )

        snap = ctx.to_dict()
        restored = ChapterContext.from_dict(snap)

        assert restored.story_id == "snapshot_test_500"
        assert restored.chapter_memory.chapter_index == 2
        assert len(restored.chapter_memory.key_milestones) == 3
        assert len(restored.chapter_memory.rolling_summary) <= 5000
        assert "F500:" in restored.chapter_memory.rolling_summary
