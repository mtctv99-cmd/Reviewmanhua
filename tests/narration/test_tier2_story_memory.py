"""Tests for Tier 2 Hierarchical Story Memory data models and compaction logic.

Validates:
- 4 Memory Tiers: GlobalMemory, ChapterMemory, SceneMemory, PageFrameMemory
- CharacterBibleEntry fields, unlocking mechanism, and fallback pronouns
- SlidingCompactor algorithm: bounding rolling summary length <= 5000 chars across 1000 frames
- Token budget containment (<4000 tokens per call)
- ChapterContext hierarchical lifecycle, rendering, and SQLite snapshot serialization
"""

from __future__ import annotations

from app_backend.narration.chapter_context import ChapterContext, SlidingCompactor
from app_backend.narration.models import (
    ChapterMemory,
    CharacterBibleEntry,
    EpistemicStatus,
    FrameEvidence,
    GlobalMemory,
    PageFrameMemory,
    PlanGuidance,
    SceneMemory,
    WriterGuidance,
)


def test_global_memory_defaults_and_custom_lore():
    """Verify GlobalMemory stores immutable world setting, rules, and CharacterBible."""
    gm = GlobalMemory(
        story_id="tu_tien_001",
        world_setting="Thế giới Tu Tiên Cửu Châu, cảnh giới Luyện Khí -> Trúc Cơ -> Kim Đan",
        style_guide="Văn phong kịch tính, nhịp nhanh, tôn vinh trí tuệ và sự quyết đoán của Main",
        forbidden_terms=["trong ảnh", "khung này", "char_001"],
    )
    assert gm.story_id == "tu_tien_001"
    assert "Tu Tiên Cửu Châu" in gm.world_setting
    assert len(gm.forbidden_terms) == 3


def test_chapter_memory_milestones_and_summary():
    """Verify ChapterMemory tracks chapter progress, goals, and rolling summary."""
    cm = ChapterMemory(
        chapter_index=5,
        chapter_goal="Khương Thái Hằng đột phá cảnh giới Trúc Cơ và trả thù Diệp gia",
        rolling_summary="Khương Thái Hằng tiến vào bí cảnh, thu thập đủ linh dược...",
        key_milestones=["Thu thập Cửu Diệp Thảo", "Đột phá Trúc Cơ", "Đánh bại Diệp Phàm"],
        character_states={"char_main": {"power_level": "Trúc Cơ sơ kỳ", "status": "active"}},
    )
    assert cm.chapter_index == 5
    assert len(cm.key_milestones) == 3
    assert cm.character_states["char_main"]["power_level"] == "Trúc Cơ sơ kỳ"


def test_scene_memory_sliding_window():
    """Verify SceneMemory encapsulates the rolling 10-frame window."""
    sm = SceneMemory(
        scene_id="scene_012",
        scene_goal="Cuộc đối đầu đỉnh cao trước sơn môn",
        frame_indices=list(range(40, 50)),
        recent_narrations=[
            "Khương Thái Hằng rút kiếm, khí thế ngút trời.",
            "Đối phương cười khẩy, vung chưởng nghênh đón.",
        ],
        compressed_scene_history="Hai bên trao đổi chiêu thức dữ dội, bụi bay mù mịt.",
        energy_curve=[0.4, 0.6, 0.7, 0.9, 1.0, 0.8, 0.7, 0.5, 0.4, 0.3],
        current_beat="climax",
    )
    assert sm.scene_id == "scene_012"
    assert len(sm.frame_indices) == 10
    assert sm.current_beat == "climax"
    assert max(sm.energy_curve) == 1.0


def test_page_frame_memory_wiring():
    """Verify PageFrameMemory binds evidence, plan, guidance, and OCR for one frame."""
    evidence = FrameEvidence(
        frame_index=42,
        visual_event="Khương Thái Hằng xuất kiếm",
        dialogue_ocr=["Chết!"],
        confidence=0.9,
    )
    plan = PlanGuidance(
        scene_goal="Hạ gục thủ lĩnh đối phương",
        narrative_hook="Thanh kiếm lóe lên ánh sáng xanh kỳ lạ",
        epistemic_tags={"kiếm_xanh": EpistemicStatus.FACT},
    )
    writer_g = WriterGuidance(
        focus="Đòn tấn công dứt khoát",
        must_include_lines=[{"speaker": "Khương Thái Hằng", "text": "Chết!"}],
    )

    pfm = PageFrameMemory(
        frame_index=42,
        evidence=evidence,
        plan_guidance=plan,
        writer_guidance=writer_g,
        raw_ocr_lines=["Chết!"],
        unlocked_in_this_frame=["Khương Thái Hằng"],
    )

    assert pfm.frame_index == 42
    assert pfm.evidence is not None
    assert pfm.evidence.visual_event == "Khương Thái Hằng xuất kiếm"
    assert pfm.plan_guidance is not None
    assert pfm.plan_guidance.epistemic_tags["kiếm_xanh"] == EpistemicStatus.FACT
    assert pfm.writer_guidance is not None
    assert len(pfm.writer_guidance.must_include_lines) == 1


def test_character_bible_entry_unlocking():
    """Verify CharacterBibleEntry tracks display name, canonical name, and unlock status."""
    entry = CharacterBibleEntry(
        character_id="char_001",
        display_name="thanh niên áo đen",
        canonical_name="Khương Thái Hằng",
        visual_descriptors=["tóc đen", "áo choàng rách", "cầm hắc kiếm"],
        role="protagonist",
        unlocked=False,
        pronoun="hắn",
        fallback_ref="thanh niên",
        address_notes="Gọi là 'Khương Thái Hằng' sau khi unlock ở Frame 10",
    )
    assert entry.unlocked is False
    assert entry.fallback_ref == "thanh niên"

    # Simulate unlocking at frame 10
    entry.unlocked = True
    entry.unlock_frame = 10
    assert entry.unlocked is True
    assert entry.canonical_name == "Khương Thái Hằng"


def test_sliding_compactor_simulation_1000_frames():
    """Verify SlidingCompactor handles 1000 frames keeping rolling summary <= 5000 chars and tokens < 4000."""
    rolling_summary = ""
    milestones = ["F50: Đột phá Luyện Khí tầng 9", "F200: Thu phục Hắc Long Kiếm", "F500: Tiêu diệt Diệp gia chủ"]

    for fid in range(1, 1001):
        new_event = f"F{fid}: Khương Thái Hằng thi triển kiếm pháp tại địa điểm {fid % 10}, hạ gục đối thủ cấp {fid % 5}."
        rolling_summary = SlidingCompactor.compact(
            rolling_summary=rolling_summary,
            new_events=new_event,
            max_chars=5000,
            max_tokens=3800,
            milestones=milestones,
        )

    assert len(rolling_summary) <= 5000
    assert "F1000:" in rolling_summary
    # Kiểm tra token count ước tính luôn < 4000 tokens
    est_tokens = SlidingCompactor.estimate_tokens(rolling_summary)
    assert est_tokens < 3800


def test_sliding_compactor_milestones_preservation():
    """Verify SlidingCompactor prioritizes preserving pinned milestones during pruning."""
    lines = [
        "F1: Mở đầu cuộc hành trình",
        "F2: Gặp gỡ sư phụ [Milestone Quan Trọng]",
        "F3: Luyện tập cơ bản",
        "F4: Đi hái thuốc",
        "F5: Bị thú dữ đuổi",
        "F6: Đột phá Trúc Cơ [Milestone Quan Trọng]",
        "F7: Trở về tông môn",
    ]

    # Compact với max_chars rất hẹp
    compacted = SlidingCompactor.compact(
        rolling_summary="",
        new_events=lines,
        max_chars=200,
        max_tokens=150,
        milestones=["[Milestone Quan Trọng]"],
    )

    assert len(compacted) <= 200
    # Dòng milestone quan trọng phải được bảo tồn
    assert "F6: Đột phá Trúc Cơ [Milestone Quan Trọng]" in compacted


def test_chapter_context_4_tier_lifecycle():
    """Verify ChapterContext initializes, manages, and updates 4 levels of memory."""
    ctx = ChapterContext(story_id="tu_tien_v1", chapter_summary="Khởi đầu tại Thanh Vân Tông.")

    # 1. Global Memory
    gm = GlobalMemory(
        story_id="tu_tien_v1",
        world_setting="Tu Chân Giới",
        style_guide="Kịch tính, tốc độ cao",
        forbidden_terms=["trong ảnh"],
    )
    ctx.set_global_memory(gm)
    assert ctx.get_global_memory().world_setting == "Tu Chân Giới"

    # 2. Chapter Memory
    cm = ctx.update_chapter_memory(
        chapter_index=2,
        chapter_goal="Vượt qua khảo hạch bí cảnh",
        new_events=["F1: Tiến vào bí cảnh sương mù", "F2: Thu thập linh thảo"],
        milestone="Đạt hạng nhất khảo hạch",
    )
    assert cm.chapter_index == 2
    assert "Đạt hạng nhất khảo hạch" in cm.key_milestones
    assert "F2: Thu thập linh thảo" in cm.rolling_summary

    # 3. Scene Memory
    sm = ctx.update_scene_memory(
        scene_id="scene_003",
        scene_goal="Giao tranh quái vật giữ cửa",
        frame_indices=[1, 2, 3, 4, 5],
        recent_narrations=["Hắn vung kiếm dứt khoát."],
        energy_curve=[0.5, 0.7, 0.9, 1.0, 0.8],
        current_beat="climax",
    )
    assert sm.scene_id == "scene_003"
    assert sm.current_beat == "climax"

    # 4. Page/Frame Memory
    pfm = PageFrameMemory(
        frame_index=1,
        evidence=FrameEvidence(frame_index=1, visual_event="Nhân vật rút kiếm"),
        raw_ocr_lines=["Keng!"],
    )
    ctx.set_page_memory(1, pfm)
    assert ctx.get_page_memory(1) is not None
    assert ctx.get_page_memory(1).evidence.visual_event == "Nhân vật rút kiếm"


def test_chapter_context_hierarchical_rendering_token_containment():
    """Verify render_hierarchical_context renders all 4 memory tiers within the token budget."""
    ctx = ChapterContext(story_id="story_4tier")
    ctx.set_global_memory(
        GlobalMemory(
            story_id="story_4tier",
            world_setting="Đại lục Huyền Ảo",
            style_guide="Văn phong YouTube recap cuốn hút",
            forbidden_terms=["trong khung hình"],
        )
    )
    ctx.update_chapter_memory(
        chapter_index=1,
        chapter_goal="Đánh bại Ma Tôn",
        new_events=[f"F{i}: Sự kiện liên tiếp {i}" for i in range(1, 20)],
        milestone="Phá vỡ kết giới",
    )
    ctx.update_scene_memory(
        scene_id="scene_boss",
        scene_goal="Trận chiến sinh tử",
        frame_indices=list(range(10, 20)),
        recent_narrations=["Ma Tôn thét lớn, chưởng lực cuồn cuộn giáng xuống."],
    )

    rendered = ctx.render_hierarchical_context(frame_index=15, token_budget=3500)

    assert "=== [CẤP 1: GLOBAL MEMORY - THẾ GIỚI & NHÂN VẬT] ===" in rendered
    assert "=== [CẤP 2: CHAPTER MEMORY - DIỄN BIẾN TOÀN BỘ CHƯƠNG] ===" in rendered
    assert "=== [CẤP 3: SCENE MEMORY - 10 FRAMES GẦN NHẤT] ===" in rendered
    assert "=== [CẤP 4: PAGE/FRAME MEMORY - FRAME 15] ===" in rendered

    est_tokens = SlidingCompactor.estimate_tokens(rendered)
    assert est_tokens < 3500


def test_chapter_context_serialization_roundtrip():
    """Verify ChapterContext to_dict and from_dict serialize and restore all 4 tiers perfectly."""
    ctx = ChapterContext(
        story_id="story_serialize_test",
        chapter_summary="Tóm tắt chương ban đầu.",
    )
    ctx.set_global_memory(
        GlobalMemory(
            story_id="story_serialize_test",
            world_setting="Tu Chân Thế Giới",
            style_guide="Hào hùng",
            forbidden_terms=["khung tranh"],
        )
    )
    ctx.update_chapter_memory(
        chapter_index=3,
        chapter_goal="Chiếm lĩnh linh khoáng",
        new_events=["F1: Tập hợp quân lực", "F2: Xuất quân"],
        milestone="Đoạt mỏ linh thạch",
    )
    ctx.update_scene_memory(
        scene_id="scene_mine",
        scene_goal="Đột kích ban đêm",
        frame_indices=[1, 2],
        recent_narrations=["Bóng đêm bao trùm mỏ linh thạch."],
        energy_curve=[0.3, 0.8],
        current_beat="setup",
    )

    # Serialize
    data = ctx.to_dict()
    assert data["story_id"] == "story_serialize_test"
    assert data["global_memory"]["world_setting"] == "Tu Chân Thế Giới"
    assert data["chapter_memory"]["chapter_goal"] == "Chiếm lĩnh linh khoáng"
    assert data["scene_memory"]["scene_id"] == "scene_mine"

    # Deserialize
    restored = ChapterContext.from_dict(data)
    assert restored.story_id == "story_serialize_test"
    assert restored.global_memory.world_setting == "Tu Chân Thế Giới"
    assert restored.chapter_memory.chapter_index == 3
    assert restored.chapter_memory.chapter_goal == "Chiếm lĩnh linh khoáng"
    assert "Đoạt mỏ linh thạch" in restored.chapter_memory.key_milestones
    assert restored.scene_memory.scene_id == "scene_mine"
    assert restored.scene_memory.current_beat == "setup"
