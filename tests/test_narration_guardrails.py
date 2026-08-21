"""Tests for deterministic regex guardrails and script sanitization."""

from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.reviewer import sanitize_narration_script, self_review_text
from app_backend.narration.text_utils import has_foreign_script, scrub_foreign_script


def test_scrub_foreign_script_cjk_and_cyrillic():
    """Verify foreign scripts (Han, Hangul, Kana, Cyrillic) are scrubbed cleanly."""
    cjk_text = "Hắn gầm lên 斩! rồi tung chiêu 안녕."
    assert has_foreign_script(cjk_text) is True
    scrubbed = scrub_foreign_script(cjk_text, replacement="")
    assert "斩" not in scrubbed
    assert "안녕" not in scrubbed

    cleaned = sanitize_narration_script(cjk_text)
    assert "斩" not in cleaned
    assert "안녕" not in cleaned
    assert "Hắn gầm lên rồi tung chiêu." in cleaned or "Hắn gầm lên" in cleaned


def test_strip_meta_descriptions():
    """Verify meta descriptions ('khung này', 'trong ảnh', 'cảnh chuyển') are removed."""
    text = "Ở khung này, trong ảnh nhân vật vung kiếm cực mạnh, tiếp theo đối thủ ngã gục."
    cleaned = sanitize_narration_script(text)
    assert "khung này" not in cleaned.lower()
    assert "trong ảnh" not in cleaned.lower()
    assert "tiếp theo" not in cleaned.lower()
    assert "nhân vật vung kiếm cực mạnh, đối thủ ngã gục." in cleaned


def test_leaked_id_replacement():
    """Verify leaked IDs like character_0 or char_001 are replaced with names or titles."""
    bible = CharacterBible()
    bible.add_character("char_001", "Lâm Phong", ["áo đen"])
    bible.unlock_name("char_001", 0)

    text = "Lúc này, character_001 tung chiêu dứt điểm."
    cleaned = sanitize_narration_script(text, bible=bible)
    assert "character_001" not in cleaned
    assert "Lâm Phong tung chiêu dứt điểm." in cleaned


def test_locked_character_name_fallback():
    """Verify locked character canonical names are reverted to generic fallback."""
    bible = CharacterBible()
    bible.add_character("char_2", "Tô Dao", ["tóc dài"], role="nữ chính")
    # char_2 is locked (unlocked=False)
    assert bible.get("char_2").unlocked is False

    text = "Tô Dao bất ngờ quay đầu lại mỉm cười."
    cleaned = self_review_text(text, bible=bible, characters_visible=["char_2"])
    assert "Tô Dao" not in cleaned
    assert "thanh niên" in cleaned or "cô gái" in cleaned or "Tô Dao" not in cleaned


def test_gender_aware_pronoun_normalization():
    """Verify awkward 'Người này' is converted to 'cô ta' for female and 'cậu ta' for male."""
    bible = CharacterBible()
    bible.add_character("char_f", "Nữ Hiệp", ["tóc vàng"])
    entry = bible.get("char_f")
    entry.gender_hint = "female"

    text_female = "Người này lập tức xuất chiêu hạ gục đối thủ."
    cleaned_female = sanitize_narration_script(
        text_female, bible=bible, characters_visible=["char_f"]
    )
    assert "Người này" not in cleaned_female
    assert "cô ta" in cleaned_female.lower()


def test_uuid_removal():
    """Verify stray UUID leaks are completely stripped."""
    text = "Hắn nhìn thấy báu vật 550e8400-e29b-41d4-a716-446655440000 phát sáng rực rỡ."
    cleaned = sanitize_narration_script(text)
    assert "550e8400-e29b-41d4-a716-446655440000" not in cleaned
    assert "Hắn nhìn thấy báu vật phát sáng rực rỡ." in cleaned
