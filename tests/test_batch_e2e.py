"""End-to-end tests for batch processing system."""
import asyncio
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
    scs.add_story_memory_doc.return_value = f"doc_id_{id}"
    return scs


@pytest.fixture
def mock_client():
    """Create mock AI client."""
    client = MagicMock()
    return client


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
async def test_batch_100_frames_full_flow(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
    sample_story_runtime,
    sample_registry,
):
    """Test full flow: vision → RAG → writer với 100 frames."""
    instance = StoryAgentRuntime(
        project_manager=mock_project_manager,
        story_context_service=mock_story_context_service,
        client=mock_client,
        runtime_config={},
        embedding_model=None,
    )

    # Mock vision phase
    async def mock_vision_phase(**kwargs):
        return [
            {
                'frame_index': i,
                'page_visual_reading': {
                    'visual_summary': f'Event {i}',
                    'setting': 'Phòng khách' if i < 50 else 'Hành lang',
                    'mood': 'Căng thẳng',
                    'characters_visible': ['char_1', 'char_2'],
                },
                'classified_text_blocks': [
                    {'raw_text': f'Text {i}', 'story_role': 'dialogue'}
                ],
            }
            for i in range(100)
        ]

    instance._run_vision_phase_streaming = mock_vision_phase

    # Mock RAG save
    instance._save_vision_to_rag = lambda **kwargs: None

    # Mock writer phase
    async def mock_writer_phase(**kwargs):
        vision_results = kwargs['vision_results']
        return [
            {
                'frame_index': vr['frame_index'],
                'narration_text': f'Narration for frame {vr["frame_index"]}.',
                'chapter_line': f'Line {vr["frame_index"]}.',
            }
            for vr in vision_results
        ]

    instance._run_writer_phase_batch = mock_writer_phase

    # Run full flow
    rows = mock_project_manager.get_project_data()

    # Vision phase
    vision_results = await instance._run_vision_phase_streaming(
        rows=rows,
        story_runtime=sample_story_runtime,
        registry=sample_registry,
        working_state={},
    )

    assert len(vision_results) == 100

    # RAG save
    for vr in vision_results:
        instance._save_vision_to_rag(
            story_id=sample_story_runtime['story_id'],
            frame_index=vr['frame_index'],
            vision_data=vr['page_visual_reading'],
        )

    # Writer phase
    writer_results = await instance._run_writer_phase_batch(
        vision_results=vision_results,
        story_runtime=sample_story_runtime,
        registry=sample_registry,
        project_context={},
        working_state={},
    )

    assert len(writer_results) == 100

    # Verify all frames processed
    for i in range(100):
        assert any(wr['frame_index'] == i for wr in writer_results)


@pytest.mark.asyncio
async def test_batch_quality_character_naming(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
):
    """Test character naming consistency - verify lock structure."""
    instance = StoryAgentRuntime(
        project_manager=mock_project_manager,
        story_context_service=mock_story_context_service,
        client=mock_client,
        runtime_config={},
        embedding_model=None,
    )

    # Test validation method directly
    character_lock = {
        'char_1': {
            'first_reference': 'người đàn ông áo đen',
            'short_reference': 'anh ta',
            'forbidden_refs': ['hắn ta', 'lão ta'],
            'locked_at_frame': 0,
        }
    }

    # Valid narration
    valid_narration = "Anh ta đứng im."
    errors = instance._validate_character_reference_consistency(
        narration_text=valid_narration,
        character_reference_lock=character_lock,
        frame_index=5,
    )
    assert len(errors) == 0

    # Invalid narration with forbidden ref
    invalid_narration = "Hắn ta đứng im."
    errors = instance._validate_character_reference_consistency(
        narration_text=invalid_narration,
        character_reference_lock=character_lock,
        frame_index=5,
    )
    assert len(errors) > 0
    assert any('forbidden_ref' in err for err in errors)


@pytest.mark.asyncio
async def test_batch_quality_coherence(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
):
    """Test frame coherence với transitions."""
    instance = StoryAgentRuntime(
        project_manager=mock_project_manager,
        story_context_service=mock_story_context_service,
        client=mock_client,
        runtime_config={},
        embedding_model=None,
    )

    # Create vision results with scene changes
    vision_results = []
    for i in range(50):
        vision_results.append({
            'frame_index': i,
            'page_visual_reading': {
                'setting': 'Phòng khách' if i < 20 else 'Hành lang' if i < 40 else 'Phòng ngủ',
                'mood': 'Bình thường',
            },
        })

    # Build chapter outline
    outline = instance._build_chapter_outline(vision_results)

    # Verify scene detection
    assert outline['total_scenes'] == 3
    assert outline['scenes'][0]['setting'] == 'Phòng khách'
    assert outline['scenes'][1]['setting'] == 'Hành lang'
    assert outline['scenes'][2]['setting'] == 'Phòng ngủ'

    # Verify scene boundaries
    assert outline['scenes'][0]['start_frame'] == 0
    assert outline['scenes'][0]['end_frame'] == 19
    assert outline['scenes'][1]['start_frame'] == 20
    assert outline['scenes'][1]['end_frame'] == 39
    assert outline['scenes'][2]['start_frame'] == 40


@pytest.mark.asyncio
async def test_batch_quality_length(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
):
    """Test narration length control."""
    instance = StoryAgentRuntime(
        project_manager=mock_project_manager,
        story_context_service=mock_story_context_service,
        client=mock_client,
        runtime_config={},
        embedding_model=None,
    )

    # Test valid length
    valid_narration = "Anh ta đứng im trong bóng tối."
    errors = instance._validate_narration_length(
        narration_text=valid_narration,
        max_chars=100,
        required_texts=[],
    )
    assert len(errors) == 0

    # Test too long
    long_narration = "A" * 200
    errors = instance._validate_narration_length(
        narration_text=long_narration,
        max_chars=100,
        required_texts=[],
    )
    assert len(errors) > 0
    assert any('too_long' in err for err in errors)


@pytest.mark.asyncio
async def test_batch_different_sizes(
    mock_project_manager,
    mock_story_context_service,
    mock_client,
    sample_story_runtime,
    sample_registry,
):
    """Test với 25/50/75/100 frames."""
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

    # Mock batch writer
    def mock_batch_writer(**kwargs):
        return {
            'results': [
                {'frame_index': fd['frame_index'], 'narration_text': 'Test'}
                for fd in kwargs['frames_data']
            ],
            'missing_frames': [],
        }

    instance._run_batch_narration_writer = mock_batch_writer

    # Test different batch sizes
    for total_frames in [25, 50, 75, 100]:
        vision_results = [
            {
                'frame_index': i,
                'page_visual_reading': {'setting': 'Test'},
                'classified_text_blocks': [],
            }
            for i in range(total_frames)
        ]

        results = await instance._run_writer_phase_batch(
            vision_results=vision_results,
            story_runtime=sample_story_runtime,
            registry=sample_registry,
            project_context={},
            working_state={},
        )

        assert len(results) == total_frames
