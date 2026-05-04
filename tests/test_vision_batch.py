"""Test vision chunk processor with retry."""
import asyncio
from unittest.mock import MagicMock, patch

import pytest

from app_backend.services.story_agent_runtime import StoryAgentRuntime


@pytest.fixture
def mock_runtime():
    """Create mock runtime for testing."""
    runtime = MagicMock(spec=StoryAgentRuntime)
    runtime.logger = MagicMock()
    return runtime


@pytest.fixture
def sample_chunk():
    """Create sample chunk of 5 frames."""
    return [
        {
            'frame_index': i,
            'image_path': f'/test/frame_{i}.jpg',
            'story_name': 'Test Story',
            'total_frames': 20,
        }
        for i in range(5)
    ]


@pytest.fixture
def story_runtime():
    """Create sample story runtime."""
    return {
        'story_id': 'test_story',
        'story_name': 'Test Story',
        'story_context': {},
        'project_uid': 'test_project',
    }


@pytest.fixture
def registry():
    """Create sample character registry."""
    return {
        'characters': [
            {
                'char_id': 'char_1',
                'canonical_name': 'Nhân vật chính',
                'visual_signature': 'Tóc đen, áo trắng',
            }
        ]
    }


@pytest.fixture
def working_state():
    """Create sample working state."""
    return {
        'current_plot': 'Test plot',
        'current_scene': 'Test scene',
        'active_characters': ['char_1'],
    }


@pytest.mark.asyncio
async def test_process_vision_chunk_success(
    mock_runtime, sample_chunk, story_runtime, registry, working_state
):
    """Test successful processing of 5 frames."""
    from app_backend.services.story_agent._vision import VisionMixin

    # Create instance with mixin
    instance = VisionMixin()
    instance.logger = mock_runtime.logger

    # Mock _run_unified_vision_analyzer to return valid data
    def mock_vision_analyzer(*args, **kwargs):
        frame_index = kwargs.get('frame_index', 0)
        return (
            {
                'visual_summary': f'Frame {frame_index} summary',
                'setting': 'Test setting',
                'mood': 'Test mood',
                'characters_visible': ['char_1'],
                'focus_point': 'Test focus',
                'visual_only_action': '',
            },
            [
                {
                    'block_id': 'b1',
                    'raw_text': 'Test text',
                    'translated_text': 'Test translation',
                    'story_role': 'dialogue',
                    'speaker_char_id': 'char_1',
                    'narrative_weight': 3,
                }
            ],
            {
                'scene': 'Test setting',
                'key_event': f'Frame {frame_index} event',
                'mood': 'Test mood',
            },
        )

    instance._run_unified_vision_analyzer = mock_vision_analyzer

    # Process chunk
    results = await instance._process_vision_chunk_with_retry(
        chunk=sample_chunk,
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
        max_retries=3,
    )

    # Verify results
    assert len(results) == 5
    for i, result in enumerate(results):
        assert result['frame_index'] == i
        assert 'page_visual_reading' in result
        assert 'classified_text_blocks' in result
        assert 'evidence_packet' in result


@pytest.mark.asyncio
async def test_process_vision_chunk_with_retry(
    mock_runtime, sample_chunk, story_runtime, registry, working_state
):
    """Test retry logic when some frames fail."""
    from app_backend.services.story_agent._vision import VisionMixin

    instance = VisionMixin()
    instance.logger = mock_runtime.logger

    call_count = 0

    def mock_vision_analyzer(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        frame_index = kwargs.get('frame_index', 0)

        # Fail frame 2 on first attempt
        if call_count <= 5 and frame_index == 2:
            raise Exception('Temporary error')

        return (
            {'visual_summary': f'Frame {frame_index}'},
            [],
            {'key_event': f'Event {frame_index}'},
        )

    instance._run_unified_vision_analyzer = mock_vision_analyzer

    results = await instance._process_vision_chunk_with_retry(
        chunk=sample_chunk,
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
        max_retries=3,
    )

    # Should eventually succeed with retry
    assert len(results) == 5
    assert call_count > 5  # More than 5 calls due to retry


@pytest.mark.asyncio
async def test_process_vision_chunk_max_retries(
    mock_runtime, sample_chunk, story_runtime, registry, working_state
):
    """Test max retries limit."""
    from app_backend.services.story_agent._vision import VisionMixin

    instance = VisionMixin()
    instance.logger = mock_runtime.logger

    def mock_vision_analyzer(*args, **kwargs):
        frame_index = kwargs.get('frame_index', 0)
        # Always fail frame 2
        if frame_index == 2:
            raise Exception('Permanent error')
        return ({'visual_summary': f'Frame {frame_index}'}, [], {})

    instance._run_unified_vision_analyzer = mock_vision_analyzer

    results = await instance._process_vision_chunk_with_retry(
        chunk=sample_chunk,
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
        max_retries=3,
    )

    # Should return 4 results (frame 2 failed)
    assert len(results) == 4
    frame_indices = {r['frame_index'] for r in results}
    assert 2 not in frame_indices


@pytest.mark.asyncio
async def test_process_single_vision_frame(
    mock_runtime, story_runtime, registry, working_state
):
    """Test single frame processing."""
    from app_backend.services.story_agent._vision import VisionMixin

    instance = VisionMixin()
    instance.logger = mock_runtime.logger

    def mock_vision_analyzer(*args, **kwargs):
        return (
            {'visual_summary': 'Test summary'},
            [{'block_id': 'b1', 'raw_text': 'Test'}],
            {'key_event': 'Test event'},
        )

    instance._run_unified_vision_analyzer = mock_vision_analyzer

    frame_data = {
        'frame_index': 0,
        'image_path': '/test/frame_0.jpg',
        'story_name': 'Test Story',
        'total_frames': 20,
    }

    result = await instance._process_single_vision_frame(
        frame_data=frame_data,
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
    )

    assert result['frame_index'] == 0
    assert result['page_visual_reading']['visual_summary'] == 'Test summary'
    assert len(result['classified_text_blocks']) == 1
    assert result['evidence_packet']['key_event'] == 'Test event'
