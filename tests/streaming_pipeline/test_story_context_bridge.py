from pathlib import Path

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.core.story_context_service import StoryContextService
from app_backend.streaming_pipeline.models import CharacterEntry, PermanentContext
from app_backend.streaming_pipeline.story_context_bridge import (
    apply_story_context_seed,
    load_story_context_seed,
)


class _DummyManager:
    def __init__(self, story_id: str) -> None:
        self._story_id = story_id

    def get_story_context(self) -> dict:
        return {"story_id": self._story_id, "story_name": "Arc A", "locked": True}


class _DummyProjectService:
    def __init__(self, story_id: str) -> None:
        self.manager = _DummyManager(story_id)


def test_story_context_seed_loads_reusable_arc_memory(tmp_path: Path) -> None:
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story_context.db"))
    service = StoryContextService(adapter)
    story = service.create_story("Arc A")
    adapter.update_story_profile(
        story.story_id,
        {
            "summary": "Main dang bi truy sat trong hoc vien.",
            "tone": "dramatic",
            "narration_notes": "Giu cach goi nhan vat on dinh.",
            "world_rules": "Ma luc quyet dinh dia vi.",
        },
    )
    adapter.upsert_character(
        story_id=story.story_id,
        character_id="char_main",
        canonical_name="Lâm Phong",
        aliases=["main", "thieu nien toc den"],
        role="protagonist",
        appearance_summary="toc den, ao choang xam",
        relationship_notes="doi dau voi Truong Lao Hac",
        confidence=0.95,
    )
    adapter.add_lore_doc(
        story_id=story.story_id,
        doc_type="world",
        content="Hoc vien cam dung cam thuat trong san dau.",
        tags=["hoc vien"],
        priority=5,
    )
    service.add_story_memory_doc(
        story_id=story.story_id,
        doc_type="manual_note",
        content_text="Lâm Phong luôn được gọi đúng tên khi đã match chắc.",
    )

    seed = load_story_context_seed(_DummyProjectService(story.story_id), service)

    assert seed is not None
    assert seed.story_id == story.story_id
    assert "Giu cach goi" in seed.story_profile
    assert seed.characters["char_main"].display_name == "Lâm Phong"
    assert seed.characters["char_main"].usage_rule == "can_name"
    assert seed.characters["char_main"].character_reference_lock == "Lâm Phong"
    assert seed.story_memory == ["Lâm Phong luôn được gọi đúng tên khi đã match chắc."]
    assert seed.story_lore and "Hoc vien" in seed.story_lore[0]


def test_apply_story_context_seed_preserves_runtime_context(tmp_path: Path) -> None:
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story_context.db"))
    service = StoryContextService(adapter)
    story = service.create_story("Arc A")
    adapter.upsert_character(
        story_id=story.story_id,
        character_id="char_main",
        canonical_name="Lâm Phong",
        appearance_summary="toc den",
        confidence=0.95,
    )
    seed = load_story_context_seed(_DummyProjectService(story.story_id), service)
    runtime = PermanentContext(
        character_registry={
            "runtime_unknown": CharacterEntry(
                id="runtime_unknown",
                display_name="thanh niên áo trắng",
                visual_descriptors=["ao trang"],
                usage_rule="describe_only",
                character_reference_lock="",
            )
        },
        chapter_arc_summary="Frame truoc vua mo dau tran dau.",
        open_threads=["ai da tan cong truoc"],
        current_scene="san dau",
    )

    merged = apply_story_context_seed(runtime, seed)

    assert "char_main" in merged.character_registry
    assert "runtime_unknown" in merged.character_registry
    assert merged.chapter_arc_summary == runtime.chapter_arc_summary
    assert merged.open_threads == runtime.open_threads
    assert merged.current_scene == runtime.current_scene
    assert merged.story_id == story.story_id
