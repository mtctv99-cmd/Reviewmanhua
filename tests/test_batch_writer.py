"""Test batch narration writer."""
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
def sample_frames_data():
    """Create sample frames data."""
    return [
        {
            'frame_index': i,
            'page_visual_reading': {
                'visual_summary': f'Event {i}',
                'setting': 'Phòng khách',
                'mood': 'Căng thẳng',
                'characters_visible': ['Minh', 'Lan'],
                'focus_point': f'Focus {i}',
            },
            'classified_text_blocks': [
                {
                    'raw_text': f'Text {i}',
                    'translated_text': f'Dịch {i}',
                    'story_role': 'dialogue',
                }
            ],
        }
        for i in range(5)
    ]


@pytest.fixture
def sample_chapter_rag():
    """Create sample chapter RAG context."""
    return [
        {
            'content_text': 'RAG context 1',
            'doc_type': 'story_fact',
        },
        {
            'content_text': 'RAG context 2',
            'doc_type': 'frame_vision',
        },
    ]


@pytest.fixture
def sample_chapter_outline():
    """Create sample chapter outline."""
    return {
        'total_frames': 5,
        'total_scenes': 1,
        'scenes': [
            {
                'start_frame': 0,
                'end_frame': 4,
                'setting': 'Phòng khách',
                'characters': ['Minh', 'Lan'],
            }
        ],
    }


@pytest.fixture
def sample_character_lock():
    """Create sample character reference lock."""
    return {
        'char_1': {
            'first_reference': 'Minh',
            'short_reference': 'anh ta',
            'forbidden_refs': ['hắn ta'],
        }
    }


def test_run_batch_narration_writer_success(
    mock_runtime,
    sample_frames_data,
    sample_chapter_rag,
    sample_chapter_outline,
    sample_character_lock,
):
    """Test successful batch narration writing."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Mock _chat_json to return valid response
    def mock_chat_json(*args, **kwargs):
        return {
            'frames': [
                {
                    'frame_index': i,
                    'narration_text': f'Narration for frame {i}.',
                    'chapter_line': f'Chapter line {i}.',
                    'episodic_fact': f'Fact {i}',
                    'selected_text_extracts': [f'Text {i}'],
                }
                for i in range(5)
            ]
        }

    instance._chat_json = mock_chat_json

    # Mock validation methods
    instance._validate_character_reference_consistency = lambda **kwargs: []
    instance._validate_narration_length = lambda **kwargs: []

    # Mock scene helpers
    instance._get_scene_index = lambda frame_index, outline: 0
    instance._is_scene_start = lambda frame_index, outline: frame_index == 0

    # Run batch writer
    result = instance._run_batch_narration_writer(
        frames_data=sample_frames_data,
        chapter_rag=sample_chapter_rag,
        chapter_outline=sample_chapter_outline,
        chapter_reference_lock=sample_character_lock,
        batch_size=5,
        story_name='Test Story',
        story_context={},
        project_context={},
        identity_sheet={},
        working_state={},
    )

    # Verify results
    assert 'results' in result
    assert 'missing_frames' in result
    assert len(result['results']) == 5
    assert len(result['missing_frames']) == 0

    # Verify each result
    for i, frame_result in enumerate(result['results']):
        assert frame_result['frame_index'] == i
        assert 'narration_text' in frame_result
        assert 'chapter_line' in frame_result
        assert 'episodic_fact' in frame_result


def test_run_batch_narration_writer_missing_frames(
    mock_runtime,
    sample_frames_data,
    sample_chapter_rag,
    sample_chapter_outline,
    sample_character_lock,
):
    """Test batch writer detects missing frames."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    # Mock _chat_json to return incomplete response (missing frame 2)
    def mock_chat_json(*args, **kwargs):
        return {
            'frames': [
                {
                    'frame_index': i,
                    'narration_text': f'Narration {i}.',
                    'chapter_line': f'Line {i}.',
                    'episodic_fact': f'Fact {i}',
                }
                for i in range(5)
                if i != 2  # Skip frame 2
            ]
        }

    instance._chat_json = mock_chat_json
    instance._validate_character_reference_consistency = lambda **kwargs: []
    instance._validate_narration_length = lambda **kwargs: []
    instance._get_scene_index = lambda frame_index, outline: 0
    instance._is_scene_start = lambda frame_index, outline: False

    result = instance._run_batch_narration_writer(
        frames_data=sample_frames_data,
        chapter_rag=sample_chapter_rag,
        chapter_outline=sample_chapter_outline,
        chapter_reference_lock=sample_character_lock,
        batch_size=5,
        story_name='Test Story',
        story_context={},
        project_context={},
        identity_sheet={},
        working_state={},
    )

    # Should detect missing frame 2
    assert len(result['results']) == 4
    assert 2 in result['missing_frames']


def test_run_batch_narration_writer_validation_errors(
    mock_runtime,
    sample_frames_data,
    sample_chapter_rag,
    sample_chapter_outline,
    sample_character_lock,
):
    """Test batch writer includes validation errors."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    def mock_chat_json(*args, **kwargs):
        return {
            'frames': [
                {
                    'frame_index': 0,
                    'narration_text': 'Hắn ta đứng im.',  # Uses forbidden ref
                    'chapter_line': 'Line 0.',
                    'episodic_fact': 'Fact 0',
                }
            ]
        }

    instance._chat_json = mock_chat_json

    # Mock validation to return errors
    instance._validate_character_reference_consistency = lambda **kwargs: [
        'used_forbidden_ref:char_1:hắn ta'
    ]
    instance._validate_narration_length = lambda **kwargs: []
    instance._get_scene_index = lambda frame_index, outline: 0
    instance._is_scene_start = lambda frame_index, outline: False

    result = instance._run_batch_narration_writer(
        frames_data=[sample_frames_data[0]],
        chapter_rag=sample_chapter_rag,
        chapter_outline=sample_chapter_outline,
        chapter_reference_lock=sample_character_lock,
        batch_size=1,
        story_name='Test Story',
        story_context={},
        project_context={},
        identity_sheet={},
        working_state={},
    )

    # Should include validation errors
    assert len(result['results']) == 1
    assert len(result['results'][0]['validation_errors']) > 0


def test_run_batch_narration_writer_retry_on_failure(
    mock_runtime,
    sample_frames_data,
    sample_chapter_rag,
    sample_chapter_outline,
    sample_character_lock,
):
    """Test batch writer retries on failure."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    call_count = 0

    def mock_chat_json(*args, **kwargs):
        nonlocal call_count
        call_count += 1

        # Fail first attempt, succeed second
        if call_count == 1:
            raise Exception('Temporary error')

        return {
            'frames': [
                {
                    'frame_index': i,
                    'narration_text': f'Narration {i}.',
                    'chapter_line': f'Line {i}.',
                    'episodic_fact': f'Fact {i}',
                }
                for i in range(5)
            ]
        }

    instance._chat_json = mock_chat_json
    instance._validate_character_reference_consistency = lambda **kwargs: []
    instance._validate_narration_length = lambda **kwargs: []
    instance._get_scene_index = lambda frame_index, outline: 0
    instance._is_scene_start = lambda frame_index, outline: False

    result = instance._run_batch_narration_writer(
        frames_data=sample_frames_data,
        chapter_rag=sample_chapter_rag,
        chapter_outline=sample_chapter_outline,
        chapter_reference_lock=sample_character_lock,
        batch_size=5,
        story_name='Test Story',
        story_context={},
        project_context={},
        identity_sheet={},
        working_state={},
    )

    # Should succeed after retry
    assert len(result['results']) == 5
    assert call_count == 2


def test_run_batch_narration_writer_empty_frames(
    mock_runtime,
    sample_chapter_rag,
    sample_chapter_outline,
    sample_character_lock,
):
    """Test batch writer with empty frames."""
    instance = NarrationMixin()
    instance.logger = mock_runtime.logger

    instance._chat_json = lambda *args, **kwargs: {'frames': []}
    instance._get_scene_index = lambda frame_index, outline: 0
    instance._is_scene_start = lambda frame_index, outline: False

    result = instance._run_batch_narration_writer(
        frames_data=[],
        chapter_rag=sample_chapter_rag,
        chapter_outline=sample_chapter_outline,
        chapter_reference_lock=sample_character_lock,
        batch_size=0,
        story_name='Test Story',
        story_context={},
        project_context={},
        identity_sheet={},
        working_state={},
    )

    assert len(result['results']) == 0
    assert len(result['missing_frames']) == 0
