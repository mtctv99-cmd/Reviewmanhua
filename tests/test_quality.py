"""Quality validation tests for batch processing system."""
from unittest.mock import MagicMock

import pytest

from app_backend.services.story_agent_runtime import StoryAgentRuntime


@pytest.fixture
def mock_runtime():
    """Create mock runtime."""
    return StoryAgentRuntime(
        project_manager=MagicMock(),
        story_context_service=MagicMock(),
        client=MagicMock(),
        runtime_config={},
        embedding_model=None,
    )


def test_quality_character_naming_consistency(mock_runtime):
    """Test character naming consistency validation."""
    character_lock = {
        'char_1': {
            'first_reference': 'người đàn ông áo đen',
            'short_reference': 'anh ta',
            'forbidden_refs': ['hắn ta', 'lão ta', 'thằng này'],
            'locked_at_frame': 0,
        }
    }

    # Test valid references
    valid_cases = [
        "Anh ta đứng im.",
        "Người đàn ông áo đen bước vào.",
        "Anh ấy nhìn về phía cửa.",
    ]

    for narration in valid_cases:
        errors = mock_runtime._validate_character_reference_consistency(
            narration_text=narration,
            character_reference_lock=character_lock,
            frame_index=5,
        )
        assert len(errors) == 0, f"Valid narration flagged as error: {narration}"

    # Test forbidden references
    invalid_cases = [
        ("Hắn ta đứng im.", "hắn ta"),
        ("Lão ta bước vào.", "lão ta"),
        ("Thằng này nhìn về phía cửa.", "thằng này"),
    ]

    for narration, forbidden_ref in invalid_cases:
        errors = mock_runtime._validate_character_reference_consistency(
            narration_text=narration,
            character_reference_lock=character_lock,
            frame_index=5,
        )
        assert len(errors) > 0, f"Forbidden ref not detected: {forbidden_ref}"
        assert any(forbidden_ref in err for err in errors)


def test_quality_narration_length_control(mock_runtime):
    """Test narration length validation."""
    # Mock _description_char_count
    mock_runtime._description_char_count = lambda text, required: len(text) - sum(
        len(r) for r in required
    )

    # Test valid lengths
    valid_cases = [
        ("Anh ta đứng im.", 100),
        ("Cô ấy nhìn về phía cửa sổ.", 100),
        ("Họ đối diện nhau trong im lặng.", 100),
    ]

    for narration, max_chars in valid_cases:
        errors = mock_runtime._validate_narration_length(
            narration_text=narration,
            max_chars=max_chars,
            required_texts=[],
        )
        assert len(errors) == 0, f"Valid length flagged as error: {narration}"

    # Test too long
    long_narration = "A" * 200
    errors = mock_runtime._validate_narration_length(
        narration_text=long_narration,
        max_chars=100,
        required_texts=[],
    )
    assert len(errors) > 0
    assert any('too_long' in err for err in errors)

    # Test too many sentences
    many_sentences = "Câu một. Câu hai. Câu ba. Câu bốn. Câu năm."
    errors = mock_runtime._validate_narration_length(
        narration_text=many_sentences,
        max_chars=200,
        required_texts=[],
    )
    assert len(errors) > 0
    assert any('too_many_sentences' in err for err in errors)


def test_quality_scene_coherence(mock_runtime):
    """Test scene detection and coherence."""
    # Test single scene
    single_scene_results = [
        {
            'frame_index': i,
            'page_visual_reading': {
                'setting': 'Phòng khách',
                'mood': 'Bình thường',
            },
        }
        for i in range(20)
    ]

    outline = mock_runtime._build_chapter_outline(single_scene_results)

    assert outline['total_scenes'] == 1
    assert outline['scenes'][0]['setting'] == 'Phòng khách'
    assert outline['scenes'][0]['start_frame'] == 0
    assert outline['scenes'][0]['end_frame'] == 19

    # Test multiple scenes with transitions
    multi_scene_results = []
    for i in range(30):
        if i < 10:
            setting = 'Phòng khách'
        elif i < 20:
            setting = 'Hành lang'
        else:
            setting = 'Phòng ngủ'

        multi_scene_results.append({
            'frame_index': i,
            'page_visual_reading': {
                'setting': setting,
                'mood': 'Bình thường',
            },
        })

    outline = mock_runtime._build_chapter_outline(multi_scene_results)

    assert outline['total_scenes'] == 3
    assert outline['scenes'][0]['setting'] == 'Phòng khách'
    assert outline['scenes'][1]['setting'] == 'Hành lang'
    assert outline['scenes'][2]['setting'] == 'Phòng ngủ'

    # Verify scene boundaries
    assert outline['scenes'][0]['start_frame'] == 0
    assert outline['scenes'][0]['end_frame'] == 9
    assert outline['scenes'][1]['start_frame'] == 10
    assert outline['scenes'][1]['end_frame'] == 19
    assert outline['scenes'][2]['start_frame'] == 20
    assert outline['scenes'][2]['end_frame'] == 29


def test_quality_text_coverage(mock_runtime):
    """Test that required texts are included in narration."""
    # Mock _description_char_count to simulate excluding required texts
    def mock_char_count(text, required):
        remaining = len(text)
        for req in required:
            if req in text:
                remaining -= len(req)
        return remaining

    mock_runtime._description_char_count = mock_char_count

    # Test with required text included
    narration = 'Anh ta nói: "Chúng ta phải đi ngay".'
    required_texts = ['"Chúng ta phải đi ngay"']

    errors = mock_runtime._validate_narration_length(
        narration_text=narration,
        max_chars=50,
        required_texts=required_texts,
    )

    # Should pass because required text is excluded from length check
    assert len([e for e in errors if 'too_long' in e]) == 0


def test_quality_validation_edge_cases(mock_runtime):
    """Test validation edge cases."""
    # Empty character lock
    errors = mock_runtime._validate_character_reference_consistency(
        narration_text="Anh ta đứng im.",
        character_reference_lock={},
        frame_index=0,
    )
    assert len(errors) == 0

    # Empty narration
    mock_runtime._description_char_count = lambda text, required: 0
    errors = mock_runtime._validate_narration_length(
        narration_text="",
        max_chars=100,
        required_texts=[],
    )
    assert len(errors) == 0

    # Single character in lock
    single_char_lock = {
        'char_1': {
            'first_reference': 'Minh',
            'short_reference': 'anh',
            'forbidden_refs': ['hắn'],
            'locked_at_frame': 0,
        }
    }

    errors = mock_runtime._validate_character_reference_consistency(
        narration_text="Anh đứng im.",
        character_reference_lock=single_char_lock,
        frame_index=1,
    )
    assert len(errors) == 0


def test_quality_batch_size_settings():
    """Test batch size settings validation."""
    from app_backend.core.settings import Settings

    # Test valid sizes
    for size in [25, 50, 75, 100]:
        Settings.set_writer_batch_size(size)
        loaded = Settings.get_writer_batch_size()
        assert loaded == size

    # Test invalid sizes are rejected
    with pytest.raises(ValueError):
        Settings.set_writer_batch_size(30)

    with pytest.raises(ValueError):
        Settings.set_writer_batch_size(200)


def test_quality_scene_index_helpers(mock_runtime):
    """Test scene index helper methods."""
    vision_results = []
    for i in range(30):
        if i < 10:
            setting = 'Phòng khách'
        elif i < 20:
            setting = 'Hành lang'
        else:
            setting = 'Phòng ngủ'

        vision_results.append({
            'frame_index': i,
            'page_visual_reading': {'setting': setting},
        })

    outline = mock_runtime._build_chapter_outline(vision_results)

    # Test _get_scene_index
    assert mock_runtime._get_scene_index(0, outline) == 0
    assert mock_runtime._get_scene_index(5, outline) == 0
    assert mock_runtime._get_scene_index(10, outline) == 1
    assert mock_runtime._get_scene_index(15, outline) == 1
    assert mock_runtime._get_scene_index(20, outline) == 2
    assert mock_runtime._get_scene_index(25, outline) == 2
    assert mock_runtime._get_scene_index(100, outline) == -1

    # Test _is_scene_start
    assert mock_runtime._is_scene_start(0, outline) is True
    assert mock_runtime._is_scene_start(10, outline) is True
    assert mock_runtime._is_scene_start(20, outline) is True
    assert mock_runtime._is_scene_start(5, outline) is False
    assert mock_runtime._is_scene_start(15, outline) is False
    assert mock_runtime._is_scene_start(100, outline) is False


def test_quality_overall_metrics():
    """Test overall quality metrics."""
    from app_backend.core.settings import Settings

    # Reset to default first
    Settings.set_writer_batch_size(25)

    # Verify default batch size
    default_size = Settings.get_writer_batch_size()
    assert default_size == 25

    # Verify allowed batch sizes
    allowed_sizes = [25, 50, 75, 100]
    for size in allowed_sizes:
        Settings.set_writer_batch_size(size)
        assert Settings.get_writer_batch_size() == size

    # Verify settings persistence
    Settings.set_writer_batch_size(75)
    loaded = Settings.get_writer_batch_size()
    assert loaded == 75


def test_quality_validation_summary(mock_runtime):
    """Summary test - verify all quality components work together."""
    # Character naming
    character_lock = {
        'char_1': {
            'first_reference': 'Minh',
            'short_reference': 'anh ta',
            'forbidden_refs': ['hắn ta'],
            'locked_at_frame': 0,
        }
    }

    valid_narration = "Anh ta đứng im trong bóng tối."
    errors = mock_runtime._validate_character_reference_consistency(
        narration_text=valid_narration,
        character_reference_lock=character_lock,
        frame_index=5,
    )
    assert len(errors) == 0

    # Length control
    mock_runtime._description_char_count = lambda text, required: len(text)
    errors = mock_runtime._validate_narration_length(
        narration_text=valid_narration,
        max_chars=100,
        required_texts=[],
    )
    assert len(errors) == 0

    # Scene detection
    vision_results = [
        {
            'frame_index': i,
            'page_visual_reading': {'setting': 'Phòng khách'},
        }
        for i in range(10)
    ]
    outline = mock_runtime._build_chapter_outline(vision_results)
    assert outline['total_scenes'] == 1
    assert outline['total_frames'] == 10

    print("\n[OK] All quality validation checks passed!")
