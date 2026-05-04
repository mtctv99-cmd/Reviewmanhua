"""Test vision streaming orchestrator."""
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch

import pytest

from app_backend.services.story_agent_runtime import StoryAgentRuntime


@pytest.fixture
def mock_runtime():
    """Create mock runtime for testing."""
    runtime = MagicMock(spec=StoryAgentRuntime)
    runtime.logger = MagicMock()
    return runtime


@pytest.fixture
def sample_rows():
    """Create sample rows (20 frames)."""
    return [
        (f'/test/frame_{i}.jpg', '', '')
        for i in range(20)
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
async def test_run_vision_phase_streaming_success(
    mock_runtime, sample_rows, story_runtime, registry, working_state
):
    """Test successful streaming of 20 frames (4 chunks)."""
    from app_backend.services.story_agent_runtime import StoryAgentRuntime

    # Create real instance
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    # Mock _process_vision_chunk_with_retry
    async def mock_process_chunk(chunk, **kwargs):
        # Return results for all frames in chunk
        return [
            {
                'frame_index': frame_data['frame_index'],
                'page_visual_reading': {
                    'visual_summary': f"Frame {frame_data['frame_index']} summary"
                },
                'classified_text_blocks': [],
                'evidence_packet': {},
            }
            for frame_data in chunk
        ]

    instance._process_vision_chunk_with_retry = mock_process_chunk

    # Run streaming
    results = await instance._run_vision_phase_streaming(
        rows=sample_rows,
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
        progress_callback=None,
    )

    # Verify results
    assert len(results) == 20
    for i, result in enumerate(results):
        assert result['frame_index'] == i


@pytest.mark.asyncio
async def test_run_vision_phase_streaming_with_progress(
    mock_runtime, sample_rows, story_runtime, registry, working_state
):
    """Test streaming with progress callback."""
    from app_backend.services.story_agent_runtime import StoryAgentRuntime

    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    async def mock_process_chunk(chunk, **kwargs):
        await asyncio.sleep(0.01)  # Simulate processing
        return [
            {
                'frame_index': frame_data['frame_index'],
                'page_visual_reading': {},
                'classified_text_blocks': [],
                'evidence_packet': {},
            }
            for frame_data in chunk
        ]

    instance._process_vision_chunk_with_retry = mock_process_chunk

    # Track progress calls
    progress_calls = []

    def progress_callback(message, percent, data):
        progress_calls.append({
            'message': message,
            'percent': percent,
            'data': data,
        })

    results = await instance._run_vision_phase_streaming(
        rows=sample_rows,
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
        progress_callback=progress_callback,
    )

    # Verify results
    assert len(results) == 20

    # Verify progress was called
    assert len(progress_calls) > 0

    # Check sending phase (0-30%)
    sending_calls = [c for c in progress_calls if c['data'].get('stage') == 'sending_chunks']
    assert len(sending_calls) == 4  # 4 chunks

    # Check processing phase (30-100%)
    processing_calls = [c for c in progress_calls if c['data'].get('stage') == 'processing_chunks']
    assert len(processing_calls) == 4  # 4 chunks


@pytest.mark.asyncio
async def test_run_vision_phase_streaming_empty_rows(
    mock_runtime, story_runtime, registry, working_state
):
    """Test streaming with empty rows."""
    from app_backend.services.story_agent_runtime import StoryAgentRuntime

    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    results = await instance._run_vision_phase_streaming(
        rows=[],
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
        progress_callback=None,
    )

    assert len(results) == 0


@pytest.mark.asyncio
async def test_run_vision_phase_streaming_skip_empty_images(
    mock_runtime, story_runtime, registry, working_state
):
    """Test streaming skips rows without images."""
    from app_backend.services.story_agent_runtime import StoryAgentRuntime

    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    async def mock_process_chunk(chunk, **kwargs):
        return [
            {
                'frame_index': frame_data['frame_index'],
                'page_visual_reading': {},
                'classified_text_blocks': [],
                'evidence_packet': {},
            }
            for frame_data in chunk
        ]

    instance._process_vision_chunk_with_retry = mock_process_chunk

    # Rows with some empty images
    rows = [
        ('/test/frame_0.jpg', '', ''),
        (None, '', ''),  # Empty
        ('/test/frame_2.jpg', '', ''),
        ('', '', ''),  # Empty
        ('/test/frame_4.jpg', '', ''),
    ]

    results = await instance._run_vision_phase_streaming(
        rows=rows,
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
        progress_callback=None,
    )

    # Should only process 3 frames (0, 2, 4)
    assert len(results) == 3
    assert results[0]['frame_index'] == 0
    assert results[1]['frame_index'] == 2
    assert results[2]['frame_index'] == 4


@pytest.mark.asyncio
async def test_run_vision_phase_streaming_chunk_failure(
    mock_runtime, sample_rows, story_runtime, registry, working_state
):
    """Test streaming handles chunk failures gracefully."""
    from app_backend.services.story_agent_runtime import StoryAgentRuntime

    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    call_count = 0

    async def mock_process_chunk(chunk, **kwargs):
        nonlocal call_count
        call_count += 1

        # Fail second chunk
        if call_count == 2:
            raise Exception('Chunk 2 failed')

        return [
            {
                'frame_index': frame_data['frame_index'],
                'page_visual_reading': {},
                'classified_text_blocks': [],
                'evidence_packet': {},
            }
            for frame_data in chunk
        ]

    instance._process_vision_chunk_with_retry = mock_process_chunk

    results = await instance._run_vision_phase_streaming(
        rows=sample_rows,
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
        progress_callback=None,
    )

    # Should have 15 results (20 - 5 from failed chunk)
    assert len(results) == 15
