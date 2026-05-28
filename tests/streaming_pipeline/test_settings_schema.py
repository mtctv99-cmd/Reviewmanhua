"""Unit tests for streaming_pipeline.validation.settings_schema module.

Tests validate_pipeline_settings() for narration_engine validation.
Requirements: 10.3, 10.6, 10.7
"""

from app_backend.streaming_pipeline.validation.settings_schema import (
    validate_pipeline_settings,
)


class TestNarrationEngineBatchSize:
    """Tests for narration_engine.batch_size validation (Req 10.6)."""

    def test_valid_batch_size_min(self):
        """batch_size = 1 is valid."""
        errors = validate_pipeline_settings({
            "narration_engine": {"batch_size": 1}
        })
        assert errors == []

    def test_valid_batch_size_max(self):
        """batch_size = 50 is valid."""
        errors = validate_pipeline_settings({
            "narration_engine": {"batch_size": 50}
        })
        assert errors == []

    def test_valid_batch_size_mid(self):
        """batch_size = 15 is valid."""
        errors = validate_pipeline_settings({
            "narration_engine": {"batch_size": 15}
        })
        assert errors == []

    def test_batch_size_too_low(self):
        """batch_size = 0 produces an error."""
        errors = validate_pipeline_settings({
            "narration_engine": {"batch_size": 0}
        })
        assert len(errors) == 1
        assert "batch_size" in errors[0]

    def test_batch_size_too_high(self):
        """batch_size = 51 produces an error."""
        errors = validate_pipeline_settings({
            "narration_engine": {"batch_size": 51}
        })
        assert len(errors) == 1
        assert "batch_size" in errors[0]

    def test_batch_size_negative(self):
        """batch_size = -5 produces an error."""
        errors = validate_pipeline_settings({
            "narration_engine": {"batch_size": -5}
        })
        assert len(errors) == 1
        assert "batch_size" in errors[0]

    def test_batch_size_not_integer(self):
        """Non-integer batch_size produces an error."""
        errors = validate_pipeline_settings({
            "narration_engine": {"batch_size": "fifteen"}
        })
        assert len(errors) == 1
        assert "batch_size" in errors[0]
        assert "integer" in errors[0]

    def test_batch_size_float(self):
        """Float batch_size produces an error."""
        errors = validate_pipeline_settings({
            "narration_engine": {"batch_size": 15.5}
        })
        assert len(errors) == 1
        assert "batch_size" in errors[0]

    def test_batch_size_boolean(self):
        """Boolean batch_size produces an error (bool is subclass of int)."""
        errors = validate_pipeline_settings({
            "narration_engine": {"batch_size": True}
        })
        assert len(errors) == 1
        assert "batch_size" in errors[0]

    def test_batch_size_missing_no_error(self):
        """Missing batch_size is fine — defaults apply."""
        errors = validate_pipeline_settings({
            "narration_engine": {}
        })
        assert errors == []


class TestNarrationEngineMaxRetry:
    """Tests for narration_engine.max_retry_per_call validation (Req 10.6)."""

    def test_valid_max_retry_min(self):
        """max_retry_per_call = 0 is valid."""
        errors = validate_pipeline_settings({
            "narration_engine": {"max_retry_per_call": 0}
        })
        assert errors == []

    def test_valid_max_retry_max(self):
        """max_retry_per_call = 3 is valid."""
        errors = validate_pipeline_settings({
            "narration_engine": {"max_retry_per_call": 3}
        })
        assert errors == []

    def test_max_retry_too_low(self):
        """max_retry_per_call = -1 produces an error."""
        errors = validate_pipeline_settings({
            "narration_engine": {"max_retry_per_call": -1}
        })
        assert len(errors) == 1
        assert "max_retry_per_call" in errors[0]

    def test_max_retry_too_high(self):
        """max_retry_per_call = 4 produces an error."""
        errors = validate_pipeline_settings({
            "narration_engine": {"max_retry_per_call": 4}
        })
        assert len(errors) == 1
        assert "max_retry_per_call" in errors[0]

    def test_max_retry_not_integer(self):
        """Non-integer max_retry_per_call produces an error."""
        errors = validate_pipeline_settings({
            "narration_engine": {"max_retry_per_call": "one"}
        })
        assert len(errors) == 1
        assert "max_retry_per_call" in errors[0]
        assert "integer" in errors[0]

    def test_max_retry_boolean(self):
        """Boolean max_retry_per_call produces an error."""
        errors = validate_pipeline_settings({
            "narration_engine": {"max_retry_per_call": False}
        })
        assert len(errors) == 1
        assert "max_retry_per_call" in errors[0]

    def test_max_retry_missing_no_error(self):
        """Missing max_retry_per_call is fine — defaults apply."""
        errors = validate_pipeline_settings({
            "narration_engine": {}
        })
        assert errors == []


class TestNarrationEngineTopLevel:
    """Tests for narration_engine top-level validation."""

    def test_narration_engine_missing_no_error(self):
        """Missing narration_engine is fine — defaults apply (Req 10.7)."""
        errors = validate_pipeline_settings({})
        assert errors == []

    def test_narration_engine_not_dict(self):
        """Non-dict narration_engine produces an error."""
        errors = validate_pipeline_settings({"narration_engine": "invalid"})
        assert len(errors) == 1
        assert "narration_engine" in errors[0]
        assert "object" in errors[0]

    def test_narration_engine_null(self):
        """Null narration_engine is treated as missing — no error."""
        errors = validate_pipeline_settings({"narration_engine": None})
        assert errors == []


class TestMultipleErrors:
    """Tests that multiple validation errors are collected."""

    def test_both_fields_invalid(self):
        """Both batch_size and max_retry_per_call invalid produces 2 errors."""
        errors = validate_pipeline_settings({
            "narration_engine": {
                "batch_size": 100,
                "max_retry_per_call": 10,
            }
        })
        assert len(errors) == 2
        assert any("batch_size" in e for e in errors)
        assert any("max_retry_per_call" in e for e in errors)

    def test_all_valid_combined(self):
        """All valid settings produce no errors."""
        errors = validate_pipeline_settings({
            "narration_engine": {
                "batch_size": 15,
                "max_retry_per_call": 1,
            },
        })
        assert errors == []
