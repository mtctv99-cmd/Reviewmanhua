"""Unit tests for Story Brain models."""

from app_backend.story_brain.models import CharacterCard


def test_character_card_display_short():
    c = CharacterCard(character_id="c1", canonical_name="A", role="boss", appearance="cao")
    assert c.display_short() == "A | boss | cao"


def test_character_card_display_short_minimal():
    c = CharacterCard(character_id="c2", canonical_name="B")
    assert c.display_short() == "B"
