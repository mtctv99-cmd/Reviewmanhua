"""Test chapter outline with scene detection."""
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
def sample_vision_results_single_scene():
    """Create vision results for single scene."""
    return [
        {
            'frame_index': i,
            'page_visual_reading': {
                'setting': 'Phòng khách',
                'mood': 'Căng thẳng',
                'visual_summary': f'Event {i}',
                'characters_visible': ['Minh', 'Lan'],
            },
        }
        for i in range(10)
    ]


@pytest.fixture
def sample_vision_results_multiple_scenes():
    """Create vision results for multiple scenes."""
    results = []

    # Scene 1: Phòng khách (frames 0-4)
    for i in range(5):
        results.append({
            'frame_index': i,
            'page_visual_reading': {
                'setting': 'Phòng khách',
                'mood': 'Bình thường',
                'visual_summary': f'Event {i}',
                'characters_visible': ['Minh'],
            },
        })

    # Scene 2: Hành lang (frames 5-9)
    for i in range(5, 10):
        results.append({
            'frame_index': i,
            'page_visual_reading': {
                'setting': 'Hành lang',
                'mood': 'Căng thẳng',
                'visual_summary': f'Event {i}',
                'characters_visible': ['Minh', 'Lan'],
            },
        })

    # Scene 3: Phòng ngủ (frames 10-14)
    for i in range(10, 15):
        results.append({
            'frame_index': i,
            'page_visual_reading': {
                'setting': 'Phòng ngủ',
                'mood': 'Yên tĩnh',
                'visual_summary': f'Event {i}',
                'characters_visible': ['Lan'],
            },
        })

    return results


def test_build_chapter_outline_single_scene(mock_runtime, sample_vision_results_single_scene):
    """Test building outline with single scene."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    outline = instance._build_chapter_outline(
        vision_results=sample_vision_results_single_scene,
    )

    # Verify outline structure
    assert outline['total_frames'] == 10
    assert outline['total_scenes'] == 1

    # Verify scene
    scene = outline['scenes'][0]
    assert scene['start_frame'] == 0
    assert scene['end_frame'] == 9
    assert scene['setting'] == 'Phòng khách'
    assert 'Minh' in scene['characters']
    assert 'Lan' in scene['characters']


def test_build_chapter_outline_multiple_scenes(mock_runtime, sample_vision_results_multiple_scenes):
    """Test building outline with multiple scenes."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    outline = instance._build_chapter_outline(
        vision_results=sample_vision_results_multiple_scenes,
    )

    # Verify outline structure
    assert outline['total_frames'] == 15
    assert outline['total_scenes'] == 3

    # Verify scene 1
    scene1 = outline['scenes'][0]
    assert scene1['start_frame'] == 0
    assert scene1['end_frame'] == 4
    assert scene1['setting'] == 'Phòng khách'

    # Verify scene 2
    scene2 = outline['scenes'][1]
    assert scene2['start_frame'] == 5
    assert scene2['end_frame'] == 9
    assert scene2['setting'] == 'Hành lang'

    # Verify scene 3
    scene3 = outline['scenes'][2]
    assert scene3['start_frame'] == 10
    assert scene3['end_frame'] == 14
    assert scene3['setting'] == 'Phòng ngủ'


def test_build_chapter_outline_empty_results(mock_runtime):
    """Test building outline with empty results."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    outline = instance._build_chapter_outline(vision_results=[])

    assert outline['total_frames'] == 0
    assert outline['total_scenes'] == 0
    assert len(outline['scenes']) == 0


def test_get_scene_index(mock_runtime, sample_vision_results_multiple_scenes):
    """Test getting scene index for frame."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    outline = instance._build_chapter_outline(
        vision_results=sample_vision_results_multiple_scenes,
    )

    # Test frames in scene 1
    assert instance._get_scene_index(0, outline) == 0
    assert instance._get_scene_index(2, outline) == 0
    assert instance._get_scene_index(4, outline) == 0

    # Test frames in scene 2
    assert instance._get_scene_index(5, outline) == 1
    assert instance._get_scene_index(7, outline) == 1
    assert instance._get_scene_index(9, outline) == 1

    # Test frames in scene 3
    assert instance._get_scene_index(10, outline) == 2
    assert instance._get_scene_index(12, outline) == 2
    assert instance._get_scene_index(14, outline) == 2

    # Test frame not in any scene
    assert instance._get_scene_index(100, outline) == -1


def test_is_scene_start(mock_runtime, sample_vision_results_multiple_scenes):
    """Test checking if frame is scene start."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    outline = instance._build_chapter_outline(
        vision_results=sample_vision_results_multiple_scenes,
    )

    # Test scene starts
    assert instance._is_scene_start(0, outline) is True
    assert instance._is_scene_start(5, outline) is True
    assert instance._is_scene_start(10, outline) is True

    # Test non-scene starts
    assert instance._is_scene_start(1, outline) is False
    assert instance._is_scene_start(6, outline) is False
    assert instance._is_scene_start(11, outline) is False
    assert instance._is_scene_start(100, outline) is False


def test_build_chapter_outline_character_accumulation(mock_runtime):
    """Test that characters accumulate within a scene."""
    instance = StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )

    vision_results = [
        {
            'frame_index': 0,
            'page_visual_reading': {
                'setting': 'Phòng khách',
                'characters_visible': ['Minh'],
            },
        },
        {
            'frame_index': 1,
            'page_visual_reading': {
                'setting': 'Phòng khách',
                'characters_visible': ['Lan'],
            },
        },
        {
            'frame_index': 2,
            'page_visual_reading': {
                'setting': 'Phòng khách',
                'characters_visible': ['Hùng'],
            },
        },
    ]

    outline = instance._build_chapter_outline(vision_results=vision_results)

    # Should have 1 scene with all 3 characters
    assert outline['total_scenes'] == 1
    scene = outline['scenes'][0]
    assert 'Minh' in scene['characters']
    assert 'Lan' in scene['characters']
    assert 'Hùng' in scene['characters']
