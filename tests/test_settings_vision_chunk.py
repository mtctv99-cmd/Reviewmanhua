"""Tests for vision chunk size settings."""
import pytest
from app_backend.core.settings import Settings


def test_get_vision_chunk_size_default():
    """Test default vision chunk size is 5."""
    # Reset to default first
    Settings.set_vision_chunk_size(5)
    chunk_size = Settings.get_vision_chunk_size()
    assert chunk_size == 5


def test_set_vision_chunk_size_valid_values():
    """Test setting valid vision chunk sizes."""
    for size in [3, 5, 10]:
        result = Settings.set_vision_chunk_size(size)
        assert result["vision_chunk_size"] == size
        assert Settings.get_vision_chunk_size() == size


def test_set_vision_chunk_size_invalid_value():
    """Test setting invalid vision chunk size raises ValueError."""
    with pytest.raises(ValueError, match="Invalid chunk size"):
        Settings.set_vision_chunk_size(7)


def test_get_vision_chunk_size_clamps_to_nearest():
    """Test that invalid stored values are clamped to nearest valid value."""
    # Manually set invalid value
    ai_settings = Settings.load_ai_settings()
    ai_settings["vision_chunk_size"] = 4
    Settings.save_ai_settings(ai_settings)

    # Should clamp to 5 (nearest to 4)
    assert Settings.get_vision_chunk_size() == 5


def test_get_vision_chunk_size_clamps_boundaries():
    """Test clamping at boundaries."""
    # Test lower boundary
    ai_settings = Settings.load_ai_settings()
    ai_settings["vision_chunk_size"] = 2
    Settings.save_ai_settings(ai_settings)
    assert Settings.get_vision_chunk_size() == 3

    # Test upper boundary
    ai_settings["vision_chunk_size"] = 15
    Settings.save_ai_settings(ai_settings)
    assert Settings.get_vision_chunk_size() == 10


def test_get_vision_chunk_size_handles_invalid_types():
    """Test that invalid types default to 5."""
    ai_settings = Settings.load_ai_settings()
    ai_settings["vision_chunk_size"] = "invalid"
    Settings.save_ai_settings(ai_settings)

    assert Settings.get_vision_chunk_size() == 5


def test_vision_chunk_size_in_default_ai_settings():
    """Test that vision_chunk_size is included in default AI settings."""
    defaults = Settings._default_ai_settings()
    assert "vision_chunk_size" in defaults
    assert defaults["vision_chunk_size"] == 5


def test_vision_chunk_size_persists_across_loads():
    """Test that vision chunk size persists across settings loads."""
    Settings.set_vision_chunk_size(10)

    # Reload settings
    ai_settings = Settings.load_ai_settings()
    assert ai_settings["vision_chunk_size"] == 10

    # Get via method
    assert Settings.get_vision_chunk_size() == 10


def test_set_vision_chunk_size_preserves_other_settings():
    """Test that setting vision chunk size doesn't affect other settings."""
    # Set initial state
    Settings.set_writer_batch_size(50)
    initial_settings = Settings.load_ai_settings()
    initial_main_model = initial_settings.get("models", {}).get("main_model")

    # Change vision chunk size
    Settings.set_vision_chunk_size(10)

    # Verify other settings unchanged
    updated_settings = Settings.load_ai_settings()
    assert updated_settings.get("writer_batch_size") == 50
    assert updated_settings.get("models", {}).get("main_model") == initial_main_model
