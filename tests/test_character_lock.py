"""Test character reference lock."""
from unittest.mock import MagicMock

import pytest

from app_backend.services.story_agent._state import WorkingStateMixin


@pytest.fixture
def mock_runtime():
    """Create mock runtime with state mixin."""
    runtime = MagicMock()
    runtime.logger = MagicMock()
    return runtime


@pytest.fixture
def sample_registry():
    """Create sample character registry."""
    return {
        'characters': [
            {
                'char_id': 'char_1',
                'canonical_name': 'Minh',
                'visual_signature': 'Tóc đen, áo trắng',
            },
            {
                'char_id': 'char_2',
                'canonical_name': 'Lan',
                'visual_signature': 'Tóc dài, váy đỏ',
            },
        ]
    }


@pytest.fixture
def sample_vision_results():
    """Create sample vision results."""
    return [
        {
            'frame_index': 0,
            'page_visual_reading': {
                'characters_visible': ['Người đàn ông áo trắng', 'Cô gái váy đỏ'],
            },
        },
        {
            'frame_index': 1,
            'page_visual_reading': {
                'characters_visible': ['Người đàn ông', 'Cô gái'],
            },
        },
        {
            'frame_index': 2,
            'page_visual_reading': {
                'characters_visible': ['Anh ta', 'Cô ấy'],
            },
        },
    ]


def test_build_chapter_reference_lock(mock_runtime, sample_registry, sample_vision_results):
    """Test building chapter reference lock."""
    instance = WorkingStateMixin()
    instance.logger = mock_runtime.logger

    # Mock _character_registry_map
    def mock_registry_map(registry):
        return {
            'char_1': {
                'canonical_name': 'Minh',
                'visual_signature': 'Tóc đen, áo trắng',
            },
            'char_2': {
                'canonical_name': 'Lan',
                'visual_signature': 'Tóc dài, váy đỏ',
            },
        }

    instance._character_registry_map = mock_registry_map

    # Build reference lock
    reference_lock = instance._build_chapter_reference_lock(
        vision_results=sample_vision_results,
        registry=sample_registry,
    )

    # Verify lock was created
    assert len(reference_lock) == 2

    # Verify char_1 lock
    assert 'char_1' in reference_lock
    char1_lock = reference_lock['char_1']
    assert 'first_reference' in char1_lock
    assert 'short_reference' in char1_lock
    assert 'forbidden_refs' in char1_lock
    assert 'locked_at_frame' in char1_lock
    assert char1_lock['locked_at_frame'] == 0

    # Verify char_2 lock
    assert 'char_2' in reference_lock
    char2_lock = reference_lock['char_2']
    assert char2_lock['locked_at_frame'] == 0


def test_match_character_from_description(mock_runtime, sample_registry):
    """Test matching character from description."""
    instance = WorkingStateMixin()
    instance.logger = mock_runtime.logger

    def mock_registry_map(registry):
        return {
            'char_1': {
                'canonical_name': 'Minh',
                'visual_signature': 'Tóc đen, áo trắng',
            },
            'char_2': {
                'canonical_name': 'Lan',
                'visual_signature': 'Tóc dài, váy đỏ',
            },
        }

    instance._character_registry_map = mock_registry_map

    # Test canonical name match
    char_id = instance._match_character_from_description(
        'Minh đứng im',
        sample_registry,
    )
    assert char_id == 'char_1'

    # Test visual signature match
    char_id = instance._match_character_from_description(
        'Người áo trắng',
        sample_registry,
    )
    assert char_id == 'char_1'

    # Test no match
    char_id = instance._match_character_from_description(
        'Người lạ mặt',
        sample_registry,
    )
    assert char_id == ''


def test_generate_short_reference(mock_runtime, sample_registry):
    """Test generating short reference."""
    instance = WorkingStateMixin()
    instance.logger = mock_runtime.logger

    # Test male reference
    short_ref = instance._generate_short_reference(
        'Người đàn ông áo đen',
        'char_1',
        sample_registry,
    )
    assert short_ref == 'anh ta'

    # Test female reference
    short_ref = instance._generate_short_reference(
        'Cô gái tóc dài',
        'char_2',
        sample_registry,
    )
    assert short_ref == 'cô ấy'

    # Test monster reference
    short_ref = instance._generate_short_reference(
        'Con quỷ khổng lồ',
        'char_3',
        sample_registry,
    )
    assert short_ref == 'hắn'

    # Test generic reference
    short_ref = instance._generate_short_reference(
        'Người bí ẩn',
        'char_4',
        sample_registry,
    )
    assert short_ref == 'người đó'


def test_generate_forbidden_references(mock_runtime, sample_registry):
    """Test generating forbidden references."""
    instance = WorkingStateMixin()
    instance.logger = mock_runtime.logger

    # Test polite reference forbids rude ones
    forbidden = instance._generate_forbidden_references(
        'Anh ta đứng im',
        'char_1',
        sample_registry,
    )
    assert 'hắn ta' in forbidden
    assert 'lão ta' in forbidden

    # Test specific title forbids generic ones
    forbidden = instance._generate_forbidden_references(
        'Cô gái tóc dài',
        'char_2',
        sample_registry,
    )
    assert 'người phụ nữ' in forbidden or 'bà ấy' in forbidden


def test_build_chapter_reference_lock_empty_results(mock_runtime, sample_registry):
    """Test building lock with empty vision results."""
    instance = WorkingStateMixin()
    instance.logger = mock_runtime.logger

    def mock_registry_map(registry):
        return {}

    instance._character_registry_map = mock_registry_map

    reference_lock = instance._build_chapter_reference_lock(
        vision_results=[],
        registry=sample_registry,
    )

    assert len(reference_lock) == 0


def test_build_chapter_reference_lock_no_characters(mock_runtime, sample_registry):
    """Test building lock with no characters visible."""
    instance = WorkingStateMixin()
    instance.logger = mock_runtime.logger

    def mock_registry_map(registry):
        return {}

    instance._character_registry_map = mock_registry_map

    vision_results = [
        {
            'frame_index': 0,
            'page_visual_reading': {
                'characters_visible': [],
            },
        },
    ]

    reference_lock = instance._build_chapter_reference_lock(
        vision_results=vision_results,
        registry=sample_registry,
    )

    assert len(reference_lock) == 0
