"""
Tests for settings module.

Tests settings loading, saving, and validation.
"""
import pytest
from app_backend.core.settings import Settings


def test_settings_load_ai_settings():
    """Test loading AI settings."""
    settings = Settings.load_ai_settings()
    assert isinstance(settings, dict)
    assert "provider" in settings
    assert "preset" in settings


def test_settings_preset_values():
    """Test that preset has valid values."""
    settings = Settings.load_ai_settings()
    assert settings["preset"] in ["fast", "balanced", "best_quality"]


def test_settings_save_ai_settings():
    """Test saving AI settings."""
    # Get current settings
    current = Settings.load_ai_settings()

    # Save with modifications
    modified = current.copy()
    modified["preset"] = "balanced"

    Settings.save_ai_settings(modified)

    # Load and verify
    loaded = Settings.load_ai_settings()
    assert loaded["preset"] == "balanced"


def test_settings_build_preset_models():
    """Test preset model building."""
    test_settings = {
        "preset": "balanced",
        "models": {
            "vision_facts": "custom-vision",
            "text_filter_translate": "",
            "narrator": "",
            "chapter_writer": "",
            "embedding": "",
            "crop_agent": ""
        }
    }

    # Build preset models
    effective = Settings._build_preset_models(test_settings)

    # Should return dict with all model keys
    assert isinstance(effective, dict)
    assert "vision_facts" in effective
    assert "narrator" in effective
    assert "embedding" in effective
    assert len(effective) == 6

    # Custom model should be preserved
    assert effective["vision_facts"] == "custom-vision"
