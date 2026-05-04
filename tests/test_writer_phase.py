"""Test writer phase batch integration."""
import asyncio
from unittest.mock import MagicMock

import pytest

from app_backend.services.story_agent_runtime import StoryAgentRuntime


@pytest.fixture
def mock_runtime():
    """Create mock runtime."""
    runtime = MagicMock()
    runtime.logger = MagicMock()
    return runtime


@pytest.fixture
def sample_vision_results():
    """Create sample vision results."""
    return [
        {
            'frame_index': i,
            'page_visual_reading': {
                'visual_summary': f'Event {i}',
                'setting': 'Phòng khách' if i < 5 else 'Hành lang',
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
        for i in range(10)
    ]


@pytest.fixture
def sample_story_runtime():
    """Create sample story runtime."""
    return {
        'story_id': 'test_story',
        'story_name': 'Test Story',
    }


@pytest.fixture
def sample_registry():
    """Create sample character registry."""
    return {
        'char_1': {
            'char_id': 'char_1',
            'visual_signature': 'người đàn ông áo đen',
        },
        'char_2': {
            'char_id': 'char_2',
            'visual_signature': 'cô gái tóc dài',
        },
    }


@pytest.mark.asyncio
async def test_run_writer_phase_batch_success(
    mock_runtime,
    sample_vision_results,
    sample_story_runtime,
    sample_registry,
):
    """Test successful writer phase batch."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    # Mock dependencies
    instance._build_chapter_outline = lambda vision_results: {
        'total_frames': len(vision_results),
        'total_scenes': 2,
        'scenes': [
            {'start_frame': 0, 'end_frame': 4, 'setting': 'Phòng khách'},
            {'start_frame': 5, 'end_frame': 9, 'setting': 'Hành lang'},
        ],
    }

    instance._build_chapter_reference_lock = lambda **kwargs: {
        'char_1': {
            'first_reference': 'Minh',
            'short_reference': 'anh ta',
            'forbidden_refs': ['hắn ta'],
        }
    }

    instance._retrieve_memory = lambda **kwargs: [
        {'content_text': 'RAG context', 'doc_type': 'frame_vision'}
    ]

    instance._build_identity_sheet = lambda registry, context: {}

    instance._run_batch_narration_writer = lambda **kwargs: {
        'results': [
            {
                'frame_index': i,
                'narration_text': f'Narration {i}.',
                'chapter_line': f'Line {i}.',
                'episodic_fact': f'Fact {i}',
            }
            for i in range(len(kwargs['frames_data']))
        ],
        'missing_frames': [],
    }

    # Run writer phase
    results = await instance._run_writer_phase_batch(
        vision_results=sample_vision_results,
        story_runtime=sample_story_runtime,
        registry=sample_registry,
        project_context={},
        working_state={},
    )

    # Verify results
    assert len(results) == 10
    for i, result in enumerate(results):
        assert result['frame_index'] == i
        assert 'narration_text' in result
        assert 'chapter_line' in result


@pytest.mark.asyncio
async def test_run_writer_phase_batch_with_batch_size(
    mock_runtime,
    sample_vision_results,
    sample_story_runtime,
    sample_registry,
):
    """Test writer phase respects batch size."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    # Mock dependencies
    instance._build_chapter_outline = lambda vision_results: {
        'total_frames': len(vision_results),
        'total_scenes': 1,
        'scenes': [],
    }

    instance._build_chapter_reference_lock = lambda **kwargs: {}
    instance._retrieve_memory = lambda **kwargs: []
    instance._build_identity_sheet = lambda registry, context: {}

    # Track batch sizes
    batch_sizes = []

    def mock_batch_writer(**kwargs):
        batch_sizes.append(len(kwargs['frames_data']))
        return {
            'results': [
                {'frame_index': fd['frame_index'], 'narration_text': 'Test'}
                for fd in kwargs['frames_data']
            ],
            'missing_frames': [],
        }

    instance._run_batch_narration_writer = mock_batch_writer

    # Test with default batch_size (25) - should process all 10 frames in 1 batch
    results = await instance._run_writer_phase_batch(
        vision_results=sample_vision_results,
        story_runtime=sample_story_runtime,
        registry=sample_registry,
        project_context={},
        working_state={},
    )

    # Should process in 1 batch since 10 < 25
    assert len(batch_sizes) == 1
    assert batch_sizes[0] == 10
    assert len(results) == 10


@pytest.mark.asyncio
async def test_run_writer_phase_batch_retry_missing_frames(
    mock_runtime,
    sample_vision_results,
    sample_story_runtime,
    sample_registry,
):
    """Test writer phase retries missing frames."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    # Mock dependencies
    instance._build_chapter_outline = lambda vision_results: {
        'total_frames': len(vision_results),
        'total_scenes': 1,
        'scenes': [],
    }

    instance._build_chapter_reference_lock = lambda **kwargs: {}
    instance._retrieve_memory = lambda **kwargs: []
    instance._build_identity_sheet = lambda registry, context: {}

    # Mock batch writer to return missing frames on first call
    call_count = 0

    def mock_batch_writer(**kwargs):
        nonlocal call_count
        call_count += 1

        if call_count == 1:
            # First call: return incomplete results
            return {
                'results': [
                    {'frame_index': fd['frame_index'], 'narration_text': 'Test'}
                    for fd in kwargs['frames_data']
                    if fd['frame_index'] != 2  # Skip frame 2
                ],
                'missing_frames': [2],
            }
        else:
            # Second call: return complete results
            return {
                'results': [
                    {'frame_index': fd['frame_index'], 'narration_text': 'Test'}
                    for fd in kwargs['frames_data']
                ],
                'missing_frames': [],
            }

    instance._run_batch_narration_writer = mock_batch_writer

    # Test with default batch_size (25)
    results = await instance._run_writer_phase_batch(
        vision_results=sample_vision_results,
        story_runtime=sample_story_runtime,
        registry=sample_registry,
        project_context={},
        working_state={},
    )

    # Should retry and get all frames
    assert call_count == 2
    assert len(results) == 10


@pytest.mark.asyncio
async def test_run_writer_phase_batch_empty_vision_results(
    mock_runtime,
    sample_story_runtime,
    sample_registry,
):
    """Test writer phase with empty vision results."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    results = await instance._run_writer_phase_batch(
        vision_results=[],
        story_runtime=sample_story_runtime,
        registry=sample_registry,
        project_context={},
        working_state={},
    )

    assert len(results) == 0


@pytest.mark.asyncio
async def test_run_writer_phase_batch_with_progress_callback(
    mock_runtime,
    sample_vision_results,
    sample_story_runtime,
    sample_registry,
):
    """Test writer phase calls progress callback."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    # Mock dependencies
    instance._build_chapter_outline = lambda vision_results: {
        'total_frames': len(vision_results),
        'total_scenes': 1,
        'scenes': [],
    }

    instance._build_chapter_reference_lock = lambda **kwargs: {}
    instance._retrieve_memory = lambda **kwargs: []
    instance._build_identity_sheet = lambda registry, context: {}

    instance._run_batch_narration_writer = lambda **kwargs: {
        'results': [
            {'frame_index': fd['frame_index'], 'narration_text': 'Test'}
            for fd in kwargs['frames_data']
        ],
        'missing_frames': [],
    }

    # Track progress calls
    progress_calls = []

    def progress_callback(message, percent, metadata):
        progress_calls.append({'message': message, 'percent': percent, 'metadata': metadata})

    # Test with default batch_size (25)
    results = await instance._run_writer_phase_batch(
        vision_results=sample_vision_results,
        story_runtime=sample_story_runtime,
        registry=sample_registry,
        project_context={},
        working_state={},
        progress_callback=progress_callback,
    )

    # Should have progress calls
    assert len(progress_calls) > 0
    assert any('batch' in call['message'].lower() for call in progress_calls)
