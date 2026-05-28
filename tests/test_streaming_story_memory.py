"""Unit tests for buildSlimStoryMemory port."""

from app_backend.streaming_pipeline.context.story_memory import (
    StoryMemory,
    build_story_memory,
)
from app_backend.streaming_pipeline.models import (
    BatchLocalContext,
    CharacterEntry,
    Evidence,
    NarrationContext,
    PermanentContext,
)


def _make_permanent_with_main():
    return PermanentContext(
        character_registry={
            "char_main": CharacterEntry(
                id="char_main",
                display_name="Lâm Phong",
                visual_descriptors=["áo choàng xám", "tóc đen"],
                usage_rule="can_name",
                character_reference_lock="Lâm Phong",
                relationships={"aliases": "Phong, Lâm-tướng"},
            ),
            "char_villain": CharacterEntry(
                id="char_villain",
                display_name="Trưởng lão Hắc",
                visual_descriptors=["mặt nạ đen"],
                usage_rule="describe_only",
                character_reference_lock="kẻ áo đen",
            ),
        },
        chapter_arc_summary="Lâm Phong vừa bước vào sân đấu của Thiên Sát Tông.",
        open_threads=["Đối đầu với Trưởng lão Hắc"],
        current_scene="sân đấu",
        story_id="s1",
        story_name="Bất Tử Vương",
        story_profile="tone: dramatic\ngenre: tiên hiệp",
        story_memory=["Không gọi nhân vật chưa match là main."],
        story_lore=["Thiên Sát Tông là tông môn phản diện chính."],
    )


def test_build_story_memory_uses_can_name_for_main():
    permanent = _make_permanent_with_main()
    memory = build_story_memory(permanent)
    assert memory.main_character == "Lâm Phong"
    assert any(c.get("name") == "Lâm Phong" for c in memory.known_characters)
    assert memory.previous_scene == "sân đấu"
    assert memory.current_chapter_memory.startswith("Lâm Phong")


def test_build_story_memory_falls_back_to_first_character():
    permanent = PermanentContext(
        character_registry={
            "char_unknown": CharacterEntry(
                id="char_unknown",
                display_name="kẻ áo đen",
                visual_descriptors=["áo đen"],
                usage_rule="describe_only",
                character_reference_lock="kẻ áo đen",
            ),
        },
        chapter_arc_summary="",
        open_threads=[],
        current_scene="",
    )
    memory = build_story_memory(permanent)
    assert memory.main_character == "kẻ áo đen"


def test_build_story_memory_includes_previous_panel_from_batch_local():
    permanent = _make_permanent_with_main()
    batch_local = BatchLocalContext.empty()
    batch_local.evidence_buffer.append(
        Evidence(
            frame_index=10,
            visual_event="Lâm Phong rút kiếm.",
            ocr_blocks=[],
            characters_visible=["char_main"],
            scene="sân đấu",
        )
    )
    batch_local.evidence_buffer.append(
        Evidence(
            frame_index=11,
            visual_event="Trưởng lão Hắc bước vào.",
            ocr_blocks=[],
            characters_visible=[],
            scene="sân đấu",
        )
    )
    memory = build_story_memory(permanent, batch_local, current_frame_index=12)
    assert memory.previous_panel is not None
    assert memory.previous_panel["index"] == 11
    assert "Trưởng lão Hắc" in memory.previous_panel["summary"]


def test_build_story_memory_skips_self_frame_when_picking_previous():
    permanent = _make_permanent_with_main()
    batch_local = BatchLocalContext.empty()
    batch_local.evidence_buffer.append(
        Evidence(
            frame_index=10,
            visual_event="Lâm Phong rút kiếm.",
            ocr_blocks=[],
            characters_visible=[],
            scene="sân đấu",
        )
    )
    batch_local.evidence_buffer.append(
        Evidence(
            frame_index=11,
            visual_event="Trưởng lão Hắc bước vào.",
            ocr_blocks=[],
            characters_visible=[],
            scene="sân đấu",
        )
    )
    memory = build_story_memory(permanent, batch_local, current_frame_index=11)
    assert memory.previous_panel is not None
    assert memory.previous_panel["index"] == 10


def test_to_prompt_block_renders_main_and_locks():
    permanent = _make_permanent_with_main()
    memory = build_story_memory(permanent)
    block = memory.to_prompt_block()
    assert "Main character: Lâm Phong" in block
    assert "Known characters" in block
    assert "Previous scene" in block


def test_recent_pages_pulled_from_narration_context():
    permanent = _make_permanent_with_main()
    narration_ctx = NarrationContext(
        recent_narrations=["Lâm Phong tung cú đấm thẳng mặt."],
        recently_used_connectors=[],
        recently_used_openers=[],
    )
    memory = build_story_memory(permanent, narration_ctx=narration_ctx)
    assert memory.story_rag_context["recentPages"]
    first = memory.story_rag_context["recentPages"][0]
    assert "Lâm Phong" in first["summary"]


def test_empty_inputs_produce_empty_memory():
    memory = build_story_memory(None)
    assert isinstance(memory, StoryMemory)
    assert memory.main_character == ""
    assert memory.known_characters == []
