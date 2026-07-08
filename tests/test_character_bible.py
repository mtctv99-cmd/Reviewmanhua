from __future__ import annotations

from dataclasses import dataclass, field
from unittest.mock import patch

from app_backend.narration.character_bible import CharacterBible


@dataclass
class FakeCharacter:
    character_id: str
    canonical_name: str = ""
    role: str = ""
    appearance: str = ""
    gender_hint: str = "unknown"
    aliases: list[str] = field(default_factory=list)
    relationship_notes: str = ""


class FakeStore:
    def __init__(self, _service):
        pass

    def list_characters(self, _story_id: str):
        return [
            FakeCharacter("hero", canonical_name="Lâm Phong", role="nam chính"),
            FakeCharacter("heroine", canonical_name="A Ly", role="heroine"),
            FakeCharacter("villain", canonical_name="Hắc Sứ", role="phản diện", gender_hint="male"),
            FakeCharacter("elder", canonical_name="Lão Hắc"),
            FakeCharacter("girl", canonical_name="Người lạ", appearance="nữ tử áo đỏ"),
            FakeCharacter("unknown", canonical_name="Bóng mờ"),
        ]


def test_character_bible_load_from_story_brain_infers_display_names():
    bible = CharacterBible(story_context_service=object(), story_id="story_1")

    with patch("app_backend.story_brain.store.StoryBrainStore", FakeStore):
        bible.load_from_story_brain()

    assert bible.get("hero").display_name == "Thanh niên"
    assert bible.get("heroine").display_name == "Cô gái"
    assert bible.get("villain").display_name == "Gã"
    assert bible.get("elder").display_name == "Ông lão"
    assert bible.get("girl").display_name == "Cô gái"
    assert bible.get("unknown").display_name == "Người này"


def test_character_bible_sanitizes_internal_display_name_without_crashing():
    bible = CharacterBible(story_context_service=object(), story_id="story_1")

    with patch("app_backend.story_brain.store.StoryBrainStore", FakeStore):
        bible.load_from_story_brain()

    assert all(not entry.display_name.startswith("character_") for entry in bible.all_entries())
