import pytest

from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.models import CharacterBibleEntry


def test_character_bible_story_art_context():
    class MockLoreDoc:
        def __init__(self, doc_type, content):
            self.doc_type = doc_type
            self.content = content

    class MockStoryProfile:
        def __init__(self):
            self.summary = "Câu chuyện về Lâm Phong"
            self.world_rules = "Sử dụng ma pháp"
            self.style_guide = "Nét vẽ anime 2D"
            self.narration_notes = "Kịch tính, nhanh"

    class MockAdapter:
        def get_story_profile(self, story_id):
            return MockStoryProfile()

        def list_lore_docs(self, story_id):
            return [MockLoreDoc("art", "Bối cảnh lâu đài bay")]

    class MockService:
        def __init__(self):
            self.adapter = MockAdapter()

    import sys
    from unittest.mock import MagicMock

    store_mock = MagicMock()
    store_mock.return_value.list_characters.return_value = []

    sys.modules["app_backend.story_brain.store"] = MagicMock()
    import app_backend.story_brain.store

    app_backend.story_brain.store.StoryBrainStore = store_mock

    bible = CharacterBible(story_context_service=MockService(), story_id="story_1")
    bible.load_from_story_brain()

    entry = CharacterBibleEntry(
        character_id="char_female",
        display_name="Thiếu nữ",
        canonical_name="Tô Dao",
        gender_hint="female",
        relationship="Sư phụ",
    )
    bible.upsert(entry)

    rendered = bible.render_for_vision()
    detector_context = bible.render_for_detector()
    writer_context = bible.render_for_writer()
    assert "=== BỐI CẢNH & PHONG CÁCH TÁC PHẨM (STORY PROFILE) ===" in rendered
    assert "Tóm tắt truyện: Câu chuyện về Lâm Phong" in rendered
    assert "Sử dụng ma pháp" in rendered
    assert "Nét vẽ anime 2D" in rendered
    assert "Bối cảnh lâu đài bay" in rendered
    assert "Bối cảnh lâu đài bay" in detector_context
    assert "Bối cảnh lâu đài bay" in writer_context
    assert "Giới tính: female" in rendered
    assert "Mối quan hệ: Sư phụ" in rendered
