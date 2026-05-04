"""Test writer batch size settings."""
import os
import tempfile

import pytest

from app_backend.core.settings import Settings


@pytest.fixture
def temp_settings_file():
    """Create temporary settings file."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        temp_path = f.name
        f.write('{}')

    # Override settings file path
    original_file = Settings._json_file
    Settings._json_file = temp_path

    yield temp_path

    # Restore original and cleanup
    Settings._json_file = original_file
    if os.path.exists(temp_path):
        os.unlink(temp_path)


def test_get_writer_batch_size_default(temp_settings_file):
    """Test default batch size is 25."""
    batch_size = Settings.get_writer_batch_size()
    assert batch_size == 25


def test_set_writer_batch_size_valid_values(temp_settings_file):
    """Test setting valid batch sizes."""
    for size in [25, 50, 75, 100]:
        result = Settings.set_writer_batch_size(size)
        assert result['writer_batch_size'] == size

        # Verify it persists
        loaded_size = Settings.get_writer_batch_size()
        assert loaded_size == size


def test_set_writer_batch_size_invalid_value(temp_settings_file):
    """Test setting invalid batch size raises error."""
    with pytest.raises(ValueError, match="Invalid batch size"):
        Settings.set_writer_batch_size(30)

    with pytest.raises(ValueError, match="Invalid batch size"):
        Settings.set_writer_batch_size(200)

    with pytest.raises(ValueError, match="Invalid batch size"):
        Settings.set_writer_batch_size(0)


def test_get_writer_batch_size_clamps_to_nearest(temp_settings_file):
    """Test getter clamps invalid values to nearest allowed."""
    # Manually set invalid value
    ai_settings = Settings.load_ai_settings()
    ai_settings['writer_batch_size'] = 40
    Settings.save_ai_settings(ai_settings)

    # Should clamp to 50 (nearest to 40)
    batch_size = Settings.get_writer_batch_size()
    assert batch_size == 50


def test_get_writer_batch_size_clamps_boundaries(temp_settings_file):
    """Test getter clamps at boundaries."""
    test_cases = [
        (10, 25),   # Below minimum
        (25, 25),   # Exact minimum
        (37, 25),   # Midpoint 25-50, rounds down
        (38, 50),   # Just above midpoint
        (50, 50),   # Exact value
        (62, 50),   # Midpoint 50-75, rounds down
        (63, 75),   # Just above midpoint
        (75, 75),   # Exact value
        (87, 75),   # Midpoint 75-100, rounds down
        (88, 100),  # Just above midpoint
        (100, 100), # Exact maximum
        (150, 100), # Above maximum
    ]

    for input_size, expected_size in test_cases:
        # Manually set value
        ai_settings = Settings.load_ai_settings()
        ai_settings['writer_batch_size'] = input_size
        Settings.save_ai_settings(ai_settings)

        # Check clamping
        batch_size = Settings.get_writer_batch_size()
        assert batch_size == expected_size, f"Input {input_size} should clamp to {expected_size}, got {batch_size}"


def test_get_writer_batch_size_handles_invalid_types(temp_settings_file):
    """Test getter handles invalid types gracefully."""
    # Set invalid type
    ai_settings = Settings.load_ai_settings()
    ai_settings['writer_batch_size'] = "invalid"
    Settings.save_ai_settings(ai_settings)

    # Should return default
    batch_size = Settings.get_writer_batch_size()
    assert batch_size == 25


def test_writer_batch_size_in_default_ai_settings():
    """Test writer_batch_size is in default AI settings."""
    defaults = Settings._default_ai_settings()
    assert 'writer_batch_size' in defaults
    assert defaults['writer_batch_size'] == 25


def test_writer_batch_size_persists_across_loads(temp_settings_file):
    """Test batch size persists across multiple loads."""
    # Set to 75
    Settings.set_writer_batch_size(75)

    # Load multiple times
    for _ in range(3):
        batch_size = Settings.get_writer_batch_size()
        assert batch_size == 75


def test_set_writer_batch_size_preserves_other_settings(temp_settings_file):
    """Test setting batch size doesn't affect other settings."""
    # Set some other AI settings
    ai_settings = Settings.load_ai_settings()
    ai_settings['reviewer_max_chars'] = 200
    ai_settings['base_url'] = 'https://custom.api.com/v1'
    Settings.save_ai_settings(ai_settings)

    # Set batch size
    Settings.set_writer_batch_size(50)

    # Verify other settings preserved
    ai_settings = Settings.load_ai_settings()
    assert ai_settings['reviewer_max_chars'] == 200
    assert ai_settings['base_url'] == 'https://custom.api.com/v1'
    assert ai_settings['writer_batch_size'] == 50
