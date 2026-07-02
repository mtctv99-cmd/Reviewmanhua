import pytest
from app_backend.narration.text_utils import pre_process_glossary, replace_numbers_in_text
from app_backend.narration.models import Draft, Evidence, CharacterBibleEntry
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.reviewer import ScriptReviewer

def test_pre_process_glossary_word_boundary():
    glossary = {"Phong": "Lâm Phong"}
    # Nên thay thế "Phong" khi đứng độc lập và viết hoa
    assert pre_process_glossary("Phong nói thế", glossary) == "Lâm Phong nói thế"
    # Không thay thế "phong" viết thường trong "phong cảnh"
    assert pre_process_glossary("phong cảnh đẹp", glossary) == "phong cảnh đẹp"
    # Không thay thế "Phong" nếu dính liền
    assert pre_process_glossary("nhanhPhong", glossary) == "nhanhPhong"

def test_pre_process_glossary_forbidden_words():
    glossary = {"hắn": "Lâm Phong", "cô": "Tô Dao"}
    # Các đại từ cấm không được thay thế
    assert pre_process_glossary("hắn là ai", glossary) == "hắn là ai"
    assert pre_process_glossary("cô nói gì", glossary) == "cô nói gì"

def test_pre_process_glossary_vietnamese_accent():
    glossary = {"Đạt": "Trần Đạt"}
    # Hỗ trợ Unicode word boundaries tiếng Việt có dấu
    assert pre_process_glossary("Đạt nói thế", glossary) == "Trần Đạt nói thế"
    assert pre_process_glossary("Đạt! hãy nghe tôi", glossary) == "Trần Đạt! hãy nghe tôi"
    assert pre_process_glossary("tiếnĐạt", glossary) == "tiếnĐạt"

def test_replace_numbers_in_text():
    # Kiểm tra chuyển đổi số chính xác
    assert "năm mươi tỷ" in replace_numbers_in_text("50 tỷ")
    assert "một trăm nghìn" in replace_numbers_in_text("100.000")

@pytest.mark.asyncio
async def test_reviewer_self_review_replaces_unlocked_names():
    bible = CharacterBible()
    entry = CharacterBibleEntry(
        character_id="char_1",
        display_name="Thanh niên",
        canonical_name="Khương Thái Hằng",
        unlocked=False,
    )
    bible.upsert(entry)
    reviewer = ScriptReviewer(router=None, profile=None, character_bible=bible)
    
    draft = Draft(frame_index=1, text="Khương Thái Hằng ngẩng đầu nhìn trời.", speaker_id="")
    evidence = Evidence(frame_index=1, characters_visible=["char_1"])
    
    reviewed = await reviewer.self_review(draft, evidence)
    assert reviewed.text == "Thanh niên ngẩng đầu nhìn trời."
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
    assert "=== BỐI CẢNH & PHONG CÁCH TÁC PHẨM (STORY PROFILE) ===" in rendered
    assert "Tóm tắt truyện: Câu chuyện về Lâm Phong" in rendered
    assert "Sử dụng ma pháp" in rendered
    assert "Nét vẽ anime 2D" in rendered
    assert "Bối cảnh lâu đài bay" in rendered
    assert "Giới tính: female" in rendered
    assert "Mối quan hệ: Sư phụ" in rendered
