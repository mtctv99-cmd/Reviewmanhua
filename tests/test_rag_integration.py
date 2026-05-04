"""Test RAG integration for vision results."""
import asyncio
from unittest.mock import MagicMock, AsyncMock

import pytest

from app_backend.services.story_agent._memory import MemoryMixin


@pytest.fixture
def mock_runtime():
    """Create mock runtime with memory mixin."""
    runtime = MagicMock()
    runtime.logger = MagicMock()
    runtime.runtime = {
        'memory_rag': {
            'enabled': True,
            'mode': 'story',
            'top_k': 5,
        }
    }
    runtime.embedding_model = MagicMock()
    runtime.embedding_model.embed_texts = MagicMock(return_value=[[0.1] * 768])
    runtime.story_context = MagicMock()
    runtime.PIPELINE_VERSION = 'test-v1'
    runtime._is_fast_preset = MagicMock(return_value=False)
    return runtime


@pytest.fixture
def sample_vision_data():
    """Create sample vision data."""
    return {
        'frame_index': 0,
        'page_visual_reading': {
            'visual_summary': 'Người đàn ông đứng trong phòng tối',
            'setting': 'Phòng khách tối',
            'mood': 'Căng thẳng',
            'characters_visible': ['Người đàn ông áo đen', 'Cô gái tóc dài'],
            'focus_point': 'Ánh mắt lạnh lẽo',
        },
        'classified_text_blocks': [
            {
                'block_id': 'b1',
                'raw_text': 'Test text',
                'translated_text': 'Text dịch',
            }
        ],
        'evidence_packet': {},
    }


def test_save_vision_to_rag(mock_runtime, sample_vision_data):
    """Test saving single vision result to RAG."""
    instance = MemoryMixin()
    instance.logger = mock_runtime.logger
    instance.runtime = mock_runtime.runtime
    instance.embedding_model = mock_runtime.embedding_model
    instance.story_context = mock_runtime.story_context
    instance.PIPELINE_VERSION = mock_runtime.PIPELINE_VERSION
    instance._is_fast_preset = mock_runtime._is_fast_preset

    # Mock story_context methods
    mock_runtime.story_context.delete_memory_docs_by_frame = MagicMock()
    mock_runtime.story_context.add_story_memory_doc = MagicMock(return_value='doc_123')
    mock_runtime.story_context.upsert_vector_for_doc = MagicMock()

    # Save vision to RAG
    instance._save_vision_to_rag(
        story_id='test_story',
        frame_index=0,
        vision_data=sample_vision_data,
    )

    # Verify delete was called
    mock_runtime.story_context.delete_memory_docs_by_frame.assert_called_once_with(
        story_id='test_story',
        frame_id='frame_0',
        doc_type='frame_vision',
    )

    # Verify add_story_memory_doc was called
    assert mock_runtime.story_context.add_story_memory_doc.called
    call_args = mock_runtime.story_context.add_story_memory_doc.call_args
    assert call_args.kwargs['story_id'] == 'test_story'
    assert call_args.kwargs['doc_type'] == 'frame_vision'
    assert 'Người đàn ông đứng trong phòng tối' in call_args.kwargs['content_text']
    assert call_args.kwargs['metadata']['frame_index'] == 0

    # Verify embedding was called
    mock_runtime.embedding_model.embed_texts.assert_called_once()

    # Verify upsert_vector_for_doc was called
    mock_runtime.story_context.upsert_vector_for_doc.assert_called_once()


def test_save_vision_to_rag_empty_data(mock_runtime):
    """Test saving empty vision data."""
    instance = MemoryMixin()
    instance.logger = mock_runtime.logger
    instance.runtime = mock_runtime.runtime
    instance.embedding_model = mock_runtime.embedding_model
    instance.story_context = mock_runtime.story_context
    instance.PIPELINE_VERSION = mock_runtime.PIPELINE_VERSION
    instance._is_fast_preset = mock_runtime._is_fast_preset

    mock_runtime.story_context.delete_memory_docs_by_frame = MagicMock()
    mock_runtime.story_context.add_story_memory_doc = MagicMock()

    # Save empty vision data
    instance._save_vision_to_rag(
        story_id='test_story',
        frame_index=0,
        vision_data={'page_visual_reading': {}},
    )

    # Should not save anything
    mock_runtime.story_context.add_story_memory_doc.assert_not_called()


@pytest.mark.asyncio
async def test_save_all_vision_to_rag(mock_runtime, sample_vision_data):
    """Test saving all vision results to RAG."""
    instance = MemoryMixin()
    instance.logger = mock_runtime.logger
    instance.runtime = mock_runtime.runtime
    instance.embedding_model = mock_runtime.embedding_model
    instance.story_context = mock_runtime.story_context
    instance.PIPELINE_VERSION = mock_runtime.PIPELINE_VERSION
    instance._is_fast_preset = mock_runtime._is_fast_preset

    mock_runtime.story_context.delete_memory_docs_by_frame = MagicMock()
    mock_runtime.story_context.add_story_memory_doc = MagicMock(return_value='doc_123')
    mock_runtime.story_context.upsert_vector_for_doc = MagicMock()

    # Create 10 vision results
    vision_results = [
        {
            'frame_index': i,
            'page_visual_reading': {
                'visual_summary': f'Frame {i} summary',
                'setting': f'Setting {i}',
                'mood': 'Test mood',
            },
            'classified_text_blocks': [],
            'evidence_packet': {},
        }
        for i in range(10)
    ]

    # Track progress calls
    progress_calls = []

    def progress_callback(message, percent, data):
        progress_calls.append({'message': message, 'percent': percent, 'data': data})

    # Save all
    await instance._save_all_vision_to_rag(
        story_id='test_story',
        vision_results=vision_results,
        progress_callback=progress_callback,
    )

    # Verify all frames were saved
    assert mock_runtime.story_context.add_story_memory_doc.call_count == 10

    # Verify progress was called
    assert len(progress_calls) == 1  # Called at frame 10


def test_retrieve_memory_with_frame_vision(mock_runtime):
    """Test retrieving memory with frame_vision docs."""
    instance = MemoryMixin()
    instance.logger = mock_runtime.logger
    instance.runtime = mock_runtime.runtime
    instance.embedding_model = mock_runtime.embedding_model
    instance.story_context = mock_runtime.story_context
    instance._is_fast_preset = mock_runtime._is_fast_preset

    # Mock retrieve_story_context
    mock_doc = MagicMock()
    mock_doc.doc_type = 'frame_vision'
    mock_doc.content_text = 'Test vision content'
    mock_doc.metadata = {'frame_index': 0}
    mock_doc.final_score = 0.9
    mock_doc.bm25_norm = 0.5
    mock_doc.vector_norm = 0.4

    mock_runtime.story_context.retrieve_story_context = MagicMock(return_value=[mock_doc])

    # Retrieve with include_frame_vision=True
    results = instance._retrieve_memory(
        story_id='test_story',
        query_text='Test query',
        include_frame_vision=True,
    )

    # Verify retrieve was called with correct allowed_doc_types
    call_args = mock_runtime.story_context.retrieve_story_context.call_args
    assert 'frame_vision' in call_args.kwargs['allowed_doc_types']

    # Verify results
    assert len(results) == 1
    assert results[0]['doc_type'] == 'frame_vision'
    assert results[0]['content_text'] == 'Test vision content'


def test_retrieve_memory_without_frame_vision(mock_runtime):
    """Test retrieving memory without frame_vision docs."""
    instance = MemoryMixin()
    instance.logger = mock_runtime.logger
    instance.runtime = mock_runtime.runtime
    instance.embedding_model = mock_runtime.embedding_model
    instance.story_context = mock_runtime.story_context
    instance._is_fast_preset = mock_runtime._is_fast_preset

    mock_runtime.story_context.retrieve_story_context = MagicMock(return_value=[])

    # Retrieve with include_frame_vision=False (default)
    results = instance._retrieve_memory(
        story_id='test_story',
        query_text='Test query',
        include_frame_vision=False,
    )

    # Verify retrieve was called without frame_vision in allowed_doc_types
    call_args = mock_runtime.story_context.retrieve_story_context.call_args
    allowed_types = call_args.kwargs.get('allowed_doc_types')
    assert allowed_types is None or 'frame_vision' not in allowed_types
