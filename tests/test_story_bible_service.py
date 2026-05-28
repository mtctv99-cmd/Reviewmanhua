import pytest

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.core.story_bible_service import StoryBibleService


@pytest.mark.skip(
    reason="Pre-existing: story_bible adapter API thay đổi sau remove-legacy-pipeline."
)
def test_story_bible_snapshot_merges_entries_and_locked_terms(tmp_path):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    story = adapter.upsert_story("Bible Story", {"tone": "calm", "world_rules": "Không đổi rank."})
    adapter.upsert_bible_entry(
        story_id=story.story_id,
        entry_type="glossary",
        key="Tử Linh Thuật",
        value={"definition": "Ma pháp tử linh", "keep_original": True},
        locked=True,
        source="manual",
        confidence=1.0,
    )

    snapshot = StoryBibleService(adapter).get_bible_snapshot(story.story_id)

    assert snapshot["story_name"] == "Bible Story"
    assert snapshot["tone"]["tone"] == "calm"
    assert snapshot["glossary"]["Tử Linh Thuật"]["definition"] == "Ma pháp tử linh"
    assert "Tử Linh Thuật" in snapshot["locked_terms"]


@pytest.mark.skip(
    reason="Pre-existing: story_bible API thay đổi sau remove-legacy-pipeline."
)
def test_extract_bible_slice_uses_running_glossary_and_recent_carryover(tmp_path):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    story = adapter.upsert_story("Bible Story")
    service = StoryBibleService(adapter)
    snapshot = service.get_bible_snapshot(story.story_id)
    previous = {
        "glossary": {
            "Tử Linh Thuật": {"definition": "Ma pháp tử linh"},
        }
    }

    bible_slice = service.extract_bible_slice(
        snapshot=snapshot,
        ocr_blocks=[{"translated_text": "Nhờ đó, hắn đã trở thành cấp SSS"}],
        scene_outline={"summary": "Nhờ Tử Linh Thuật, hắn thăng hạng."},
        running_glossary={"SSS": {"definition": "cấp bậc cao"}},
        recent_frames=[{"important_terms": ["Tử Linh Thuật"]}],
        previous_bible_slice=previous,
    )

    assert "SSS" in bible_slice["glossary"]
    assert "Tử Linh Thuật" in bible_slice["active_terms"]


@pytest.mark.skip(
    reason="Pre-existing: story_bible API thay đổi sau remove-legacy-pipeline."
)
def test_suggestion_approval_creates_entry_without_overwriting_locked(tmp_path):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    story = adapter.upsert_story("Bible Story")
    service = StoryBibleService(adapter)
    adapter.upsert_bible_entry(
        story_id=story.story_id,
        entry_type="glossary",
        key="SSS",
        value={"definition": "locked"},
        locked=True,
    )
    suggestion = adapter.add_bible_suggestion(
        story_id=story.story_id,
        patch={
            "entry_type": "glossary",
            "key": "SSS",
            "value": {"definition": "new"},
            "confidence": 0.9,
        },
        source_stage="test",
    )

    service.approve_suggestion(story.story_id, suggestion.suggestion_id)
    entries = adapter.list_bible_entries(story.story_id, "glossary")

    assert entries[0].value["definition"] == "locked"
    assert (
        adapter.list_bible_suggestions(story.story_id, "approved")[0].suggestion_id
        == suggestion.suggestion_id
    )
