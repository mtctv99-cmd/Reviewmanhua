"""Unit tests for streaming_pipeline.settings module.

Tests the from_settings() loader, validate() method, and default behavior.
"""

import json
import os

import pytest

from app_backend.streaming_pipeline.models import StreamingPipelineSettings
from app_backend.streaming_pipeline.settings import load_streaming_pipeline_settings


@pytest.fixture
def tmp_project(tmp_path):
    """Create a temporary project directory."""
    return tmp_path


def _write_settings(project_dir, data: dict):
    """Helper to write a settings.json file."""
    path = os.path.join(str(project_dir), "settings.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


class TestFromSettings:
    """Tests for StreamingPipelineSettings.from_settings() / load_streaming_pipeline_settings."""

    def test_reads_narration_engine_key(self, tmp_project):
        """from_settings reads batch_size and max_retry from narration_engine."""
        _write_settings(tmp_project, {
            "narration_engine": {
                "batch_size": 20,
                "max_retry_per_call": 2,
                "writer_mode": "per_frame",
            }
        })
        settings = load_streaming_pipeline_settings(tmp_project)
        assert settings.batch_size == 20
        assert settings.max_retry_per_call == 2
        assert settings.writer_mode == "per_frame"

    def test_defaults_when_narration_engine_missing(self, tmp_project):
        """When narration_engine key is missing, use all defaults (Req 10.7)."""
        _write_settings(tmp_project, {"some_other_key": "value"})
        settings = load_streaming_pipeline_settings(tmp_project)
        assert settings.batch_size == 15
        assert settings.max_retry_per_call == 1

    def test_defaults_when_settings_file_missing(self, tmp_project):
        """When settings.json doesn't exist, use all defaults."""
        settings = load_streaming_pipeline_settings(tmp_project)
        assert settings.batch_size == 15
        assert settings.max_retry_per_call == 1

    def test_pools_config_read(self, tmp_project):
        """Pool configuration is read from narration_engine.pools."""
        _write_settings(tmp_project, {
            "narration_engine": {
                "pools": {
                    "vision": {"browser_profile": "my_v", "model": "gpt4"},
                    "summary": {"browser_profile": "my_s", "model": "copilot"},
                    "writer": {"browser_profile": "my_w", "model": "copilot"},
                }
            }
        })
        settings = load_streaming_pipeline_settings(tmp_project)
        assert settings.pools["vision"].browser_profile == "my_v"
        assert settings.pools["vision"].model == "gpt4"
        assert settings.pools["summary"].browser_profile == "my_s"

    def test_default_pools_when_not_specified(self, tmp_project):
        """Default pool configs are used when pools key is missing."""
        _write_settings(tmp_project, {"narration_engine": {}})
        settings = load_streaming_pipeline_settings(tmp_project)
        assert "vision" in settings.pools
        assert "summary" in settings.pools
        assert "writer" in settings.pools
        assert settings.pools["vision"].browser_profile == "pool_v"

    def test_corrupted_json_uses_defaults(self, tmp_project):
        """Corrupted settings.json falls back to defaults."""
        path = os.path.join(str(tmp_project), "settings.json")
        with open(path, "w") as f:
            f.write("not valid json {{{")
        settings = load_streaming_pipeline_settings(tmp_project)
        assert settings.batch_size == 15
        assert settings.max_retry_per_call == 1


class TestValidate:
    """Tests for StreamingPipelineSettings.validate()."""

    def test_valid_settings_pass(self):
        """Valid settings don't raise."""
        s = StreamingPipelineSettings(batch_size=15, max_retry_per_call=1)
        s.validate()  # Should not raise

    def test_batch_size_too_low(self, tmp_project):
        """batch_size < 1 raises ValueError (Req 10.6)."""
        _write_settings(tmp_project, {
            "narration_engine": {"batch_size": 0, "max_retry_per_call": 1}
        })
        with pytest.raises(ValueError, match="batch_size"):
            load_streaming_pipeline_settings(tmp_project)

    def test_batch_size_too_high(self, tmp_project):
        """batch_size > 50 raises ValueError (Req 10.6)."""
        _write_settings(tmp_project, {
            "narration_engine": {"batch_size": 51, "max_retry_per_call": 1}
        })
        with pytest.raises(ValueError, match="batch_size"):
            load_streaming_pipeline_settings(tmp_project)

    def test_batch_size_boundary_low(self):
        """batch_size = 1 is valid."""
        s = StreamingPipelineSettings(batch_size=1)
        s.validate()

    def test_batch_size_boundary_high(self):
        """batch_size = 50 is valid."""
        s = StreamingPipelineSettings(batch_size=50)
        s.validate()

    def test_max_retry_too_low(self, tmp_project):
        """max_retry_per_call < 0 raises ValueError (Req 10.6)."""
        _write_settings(tmp_project, {
            "narration_engine": {"batch_size": 15, "max_retry_per_call": -1}
        })
        with pytest.raises(ValueError, match="max_retry_per_call"):
            load_streaming_pipeline_settings(tmp_project)

    def test_max_retry_too_high(self, tmp_project):
        """max_retry_per_call > 3 raises ValueError (Req 10.6)."""
        _write_settings(tmp_project, {
            "narration_engine": {"batch_size": 15, "max_retry_per_call": 4}
        })
        with pytest.raises(ValueError, match="max_retry_per_call"):
            load_streaming_pipeline_settings(tmp_project)

    def test_max_retry_boundary_low(self):
        """max_retry_per_call = 0 is valid."""
        s = StreamingPipelineSettings(max_retry_per_call=0)
        s.validate()

    def test_max_retry_boundary_high(self):
        """max_retry_per_call = 3 is valid."""
        s = StreamingPipelineSettings(max_retry_per_call=3)
        s.validate()

    def test_validate_called_directly(self):
        """validate() raises on invalid instance."""
        s = StreamingPipelineSettings(batch_size=100)
        with pytest.raises(ValueError, match="batch_size"):
            s.validate()


class TestFromSettingsClassmethod:
    """Test that from_settings is accessible as a classmethod on the model."""

    def test_classmethod_accessible(self, tmp_project):
        """StreamingPipelineSettings.from_settings() works as classmethod."""
        _write_settings(tmp_project, {
            "narration_engine": {"batch_size": 25}
        })
        settings = StreamingPipelineSettings.from_settings(tmp_project)
        assert settings.batch_size == 25
