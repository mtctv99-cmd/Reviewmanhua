"""Test validation logic for quality."""
from unittest.mock import MagicMock

import pytest

from app_backend.services.story_agent._narration import NarrationMixin


@pytest.fixture
def mock_runtime():
    """Create mock runtime with narration mixin."""
    runtime = MagicMock()
    runtime.logger = MagicMock()
    return runtime


@pytest.fixture
def sample_character_lock():
    """Create sample character reference lock."""
    return {
        'char_1': {
            'first_reference': 'người đàn ông áo đen',
            'short_reference': 'anh ta',
            'forbidden_refs': ['hắn ta', 'lão ta', 'thằng này'],
            'locked_at_frame': 0,
        },
        'char_2': {
            'first_reference': 'cô gái tóc dài',
            'short_reference': 'cô ấy',
            'forbidden_refs': ['con này', 'em này'],
            'locked_at_frame': 0,
        },
    }


def test_validate_character_reference_consistency_valid(mock_runtime, sample_character_lock):
    """Test validation with valid references."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Valid narration using short reference
    narration = "Anh ta đứng im. Cô ấy nhìn về phía anh."

    errors = instance._validate_character_reference_consistency(
        narration_text=narration,
        character_reference_lock=sample_character_lock,
        frame_index=5,
    )

    # Should have no errors
    assert len(errors) == 0


def test_validate_character_reference_consistency_forbidden(mock_runtime, sample_character_lock):
    """Test validation detects forbidden references."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Invalid narration using forbidden reference
    narration = "Hắn ta đứng im. Lão ta nhìn về phía cô."

    errors = instance._validate_character_reference_consistency(
        narration_text=narration,
        character_reference_lock=sample_character_lock,
        frame_index=5,
    )

    # Should detect forbidden refs
    assert len(errors) >= 1
    assert any('forbidden_ref' in err for err in errors)
    assert any('hắn ta' in err for err in errors)


def test_validate_character_reference_consistency_multiple_violations(
    mock_runtime, sample_character_lock
):
    """Test validation detects multiple violations."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Multiple forbidden references
    narration = "Hắn ta và con này đứng đối diện nhau."

    errors = instance._validate_character_reference_consistency(
        narration_text=narration,
        character_reference_lock=sample_character_lock,
        frame_index=5,
    )

    # Should detect both violations
    assert len(errors) >= 2


def test_validate_narration_length_valid(mock_runtime):
    """Test length validation with valid narration."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Mock _description_char_count
    instance._description_char_count = lambda text, required: len(text) - sum(
        len(r) for r in required
    )

    narration = "Anh ta đứng im trong bóng tối."
    required_texts = []

    errors = instance._validate_narration_length(
        narration_text=narration,
        max_chars=100,
        required_texts=required_texts,
    )

    # Should have no errors
    assert len(errors) == 0


def test_validate_narration_length_too_long(mock_runtime):
    """Test length validation detects too long narration."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Mock _description_char_count to return large value
    instance._description_char_count = lambda text, required: 150

    narration = "A" * 200  # Very long text
    required_texts = []

    errors = instance._validate_narration_length(
        narration_text=narration,
        max_chars=100,
        required_texts=required_texts,
    )

    # Should detect too long
    assert len(errors) >= 1
    assert any('too_long' in err for err in errors)


def test_validate_narration_length_too_many_sentences(mock_runtime):
    """Test validation detects too many sentences."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Mock _description_char_count
    instance._description_char_count = lambda text, required: 50

    # 5 sentences (too many)
    narration = "Câu một. Câu hai. Câu ba. Câu bốn. Câu năm."
    required_texts = []

    errors = instance._validate_narration_length(
        narration_text=narration,
        max_chars=200,
        required_texts=required_texts,
    )

    # Should detect too many sentences
    assert len(errors) >= 1
    assert any('too_many_sentences' in err for err in errors)


def test_validate_narration_length_sentence_too_long(mock_runtime):
    """Test validation detects overly long sentences."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Mock _description_char_count
    instance._description_char_count = lambda text, required: 100

    # One very long sentence
    narration = "A" * 200 + "."
    required_texts = []

    errors = instance._validate_narration_length(
        narration_text=narration,
        max_chars=300,
        required_texts=required_texts,
    )

    # Should detect long sentence
    assert len(errors) >= 1
    assert any('sentence' in err and 'too_long' in err for err in errors)


def test_validate_narration_length_with_required_texts(mock_runtime):
    """Test length validation excludes required texts."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Mock _description_char_count to simulate excluding required texts
    def mock_char_count(text, required):
        remaining = len(text)
        for req in required:
            if req in text:
                remaining -= len(req)
        return remaining

    instance._description_char_count = mock_char_count

    narration = 'Anh ta nói: "Text dài này là required".'
    required_texts = ['"Text dài này là required"']

    errors = instance._validate_narration_length(
        narration_text=narration,
        max_chars=50,
        required_texts=required_texts,
    )

    # Should pass because required text is excluded
    assert len([e for e in errors if 'too_long' in e]) == 0


def test_validate_character_reference_empty_lock(mock_runtime):
    """Test validation with empty lock."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    narration = "Người đó đứng im."

    errors = instance._validate_character_reference_consistency(
        narration_text=narration,
        character_reference_lock={},
        frame_index=0,
    )

    # Should have no errors with empty lock
    assert len(errors) == 0


def test_validate_narration_length_empty_text(mock_runtime):
    """Test length validation with empty text."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    instance._description_char_count = lambda text, required: 0

    errors = instance._validate_narration_length(
        narration_text="",
        max_chars=100,
        required_texts=[],
    )

    # Should have no errors for empty text
    assert len(errors) == 0
