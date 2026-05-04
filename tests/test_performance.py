"""Performance benchmarks for batch processing system."""
import asyncio
import time
from unittest.mock import MagicMock

import pytest

from app_backend.services.story_agent_runtime import StoryAgentRuntime


@pytest.fixture
def mock_project_manager():
    """Create mock project manager."""
    pm = MagicMock()
    pm.get_project_data.return_value = [
        (f"frame_{i}.jpg",) for i in range(100)
    ]
    return pm


@pytest.fixture
def mock_story_context_service():
    """Create mock story context service."""
    scs = MagicMock()
    scs.add_story_memory_doc.return_value = f"doc_id"
    return scs


@pytest.fixture
def mock_client():
    """Create mock AI client."""
    client = MagicMock()
    return client


@pytest.mark.asyncio
async def test_performance_vision_streaming_100_frames(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
):
    """Benchmark vision streaming với 100 frames."""
    instance = StoryAgentRuntime(
        project_manager=mock_project_manager,
        story_context_service=mock_story_context_service,
        client=mock_client,
        runtime_config={},
        embedding_model=None,
    )

    # Mock vision processing with realistic delay
    async def mock_process_chunk(**kwargs):
        await asyncio.sleep(0.01)  # Simulate 10ms per chunk
        return [
            {
                'frame_index': frame['frame_index'],
                'page_visual_reading': {'setting': 'Test'},
                'classified_text_blocks': [],
            }
            for frame in kwargs['chunk']
        ]

    instance._process_vision_chunk_with_retry = mock_process_chunk

    rows = mock_project_manager.get_project_data()

    start_time = time.time()

    results = await instance._run_vision_phase_streaming(
        rows=rows,
        story_runtime={'story_id': 'test', 'story_name': 'Test'},
        registry={},
        working_state={},
    )

    elapsed = time.time() - start_time

    assert len(results) == 100
    print(f"\nVision streaming 100 frames: {elapsed:.2f}s")

    # Should be fast due to concurrent processing
    # With 20 chunks of 5 frames, 500ms delay between sends
    # Expected: ~10s (20 chunks * 0.5s delay + processing time)
    assert elapsed < 15.0, f"Too slow: {elapsed:.2f}s"


@pytest.mark.asyncio
async def test_performance_writer_batch_100_frames(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
):
    """Benchmark writer batch với 100 frames."""
    instance = StoryAgentRuntime(
        project_manager=mock_project_manager,
        story_context_service=mock_story_context_service,
        client=mock_client,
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

    # Mock batch writer with realistic delay
    def mock_batch_writer(**kwargs):
        time.sleep(0.05)  # Simulate 50ms per batch
        return {
            'results': [
                {'frame_index': fd['frame_index'], 'narration_text': 'Test'}
                for fd in kwargs['frames_data']
            ],
            'missing_frames': [],
        }

    instance._run_batch_narration_writer = mock_batch_writer

    vision_results = [
        {
            'frame_index': i,
            'page_visual_reading': {'setting': 'Test'},
            'classified_text_blocks': [],
        }
        for i in range(100)
    ]

    start_time = time.time()

    results = await instance._run_writer_phase_batch(
        vision_results=vision_results,
        story_runtime={'story_id': 'test', 'story_name': 'Test'},
        registry={},
        project_context={},
        working_state={},
    )

    elapsed = time.time() - start_time

    assert len(results) == 100
    print(f"\nWriter batch 100 frames: {elapsed:.2f}s")

    # With batch_size=25, should process in 4 batches
    # Expected: ~0.2s (4 batches * 50ms)
    assert elapsed < 1.0, f"Too slow: {elapsed:.2f}s"


@pytest.mark.asyncio
async def test_performance_batch_size_comparison(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
):
    """Compare performance across different batch sizes."""
    instance = StoryAgentRuntime(
        project_manager=mock_project_manager,
        story_context_service=mock_story_context_service,
        client=mock_client,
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

    vision_results = [
        {
            'frame_index': i,
            'page_visual_reading': {'setting': 'Test'},
            'classified_text_blocks': [],
        }
        for i in range(100)
    ]

    timings = {}

    for batch_size in [25, 50, 75, 100]:
        # Mock batch writer
        def mock_batch_writer(**kwargs):
            time.sleep(0.05)  # 50ms per batch
            return {
                'results': [
                    {'frame_index': fd['frame_index'], 'narration_text': 'Test'}
                    for fd in kwargs['frames_data']
                ],
                'missing_frames': [],
            }

        instance._run_batch_narration_writer = mock_batch_writer

        # Mock Settings to return specific batch size
        from unittest.mock import patch

        with patch('app_backend.core.settings.Settings.get_writer_batch_size', return_value=batch_size):
            start_time = time.time()

            results = await instance._run_writer_phase_batch(
                vision_results=vision_results,
                story_runtime={'story_id': 'test', 'story_name': 'Test'},
                registry={},
                project_context={},
                working_state={},
            )

            elapsed = time.time() - start_time
            timings[batch_size] = elapsed

            assert len(results) == 100

    print("\nBatch size performance comparison:")
    for size, elapsed in timings.items():
        batches = 100 // size
        print(f"  {size} frames: {elapsed:.3f}s ({batches} batches)")

    # Larger batch sizes should be faster (fewer batches)
    assert timings[100] < timings[25], "Batch 100 should be faster than batch 25"


@pytest.mark.asyncio
async def test_performance_memory_usage(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
):
    """Test memory usage doesn't grow excessively."""
    import gc
    import sys

    instance = StoryAgentRuntime(
        project_manager=mock_project_manager,
        story_context_service=mock_story_context_service,
        client=mock_client,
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

    def mock_batch_writer(**kwargs):
        return {
            'results': [
                {'frame_index': fd['frame_index'], 'narration_text': 'Test'}
                for fd in kwargs['frames_data']
            ],
            'missing_frames': [],
        }

    instance._run_batch_narration_writer = mock_batch_writer

    vision_results = [
        {
            'frame_index': i,
            'page_visual_reading': {'setting': 'Test'},
            'classified_text_blocks': [],
        }
        for i in range(100)
    ]

    # Force garbage collection
    gc.collect()

    # Get initial memory
    initial_objects = len(gc.get_objects())

    # Run multiple times
    for _ in range(3):
        results = await instance._run_writer_phase_batch(
            vision_results=vision_results,
            story_runtime={'story_id': 'test', 'story_name': 'Test'},
            registry={},
            project_context={},
            working_state={},
        )
        assert len(results) == 100

    # Force garbage collection
    gc.collect()

    # Get final memory
    final_objects = len(gc.get_objects())

    # Memory growth should be minimal
    growth = final_objects - initial_objects
    print(f"\nMemory growth: {growth} objects")

    # Allow some growth but not excessive
    assert growth < 1000, f"Excessive memory growth: {growth} objects"


@pytest.mark.asyncio
async def test_performance_concurrent_chunks(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
):
    """Test concurrent chunk processing is actually concurrent."""
    instance = StoryAgentRuntime(
        project_manager=mock_project_manager,
        story_context_service=mock_story_context_service,
        client=mock_client,
        runtime_config={},
        embedding_model=None,
    )

    # Mock vision processing with delay
    async def mock_process_chunk(**kwargs):
        await asyncio.sleep(0.1)  # 100ms per chunk
        return [
            {
                'frame_index': frame['frame_index'],
                'page_visual_reading': {'setting': 'Test'},
                'classified_text_blocks': [],
            }
            for frame in kwargs['chunk']
        ]

    instance._process_vision_chunk_with_retry = mock_process_chunk

    rows = [(f"frame_{i}.jpg",) for i in range(20)]  # 4 chunks of 5

    start_time = time.time()

    results = await instance._run_vision_phase_streaming(
        rows=rows,
        story_runtime={'story_id': 'test', 'story_name': 'Test'},
        registry={},
        working_state={},
    )

    elapsed = time.time() - start_time

    assert len(results) == 20
    print(f"\nConcurrent processing 20 frames (4 chunks): {elapsed:.2f}s")

    # If sequential: 4 chunks * 100ms = 400ms
    # If concurrent: ~100ms (all chunks process in parallel after delays)
    # With 500ms delays between sends: 4 chunks * 0.5s = 1.5s + 100ms processing
    # Expected: ~1.6s
    assert elapsed < 3.0, f"Not concurrent enough: {elapsed:.2f}s"
    assert elapsed > 1.5, f"Too fast, delays not working: {elapsed:.2f}s"
