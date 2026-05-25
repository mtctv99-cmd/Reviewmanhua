"""Unit tests for evidence validation."""

from app_backend.streaming_pipeline.models import Evidence
from app_backend.streaming_pipeline.validation.evidence import validate_evidence


class TestValidateEvidence:
    """Tests for validate_evidence function."""

    def test_valid_response_returns_evidence(self):
        response = {
            "frame_index": 0,
            "visual_event": "character enters room",
            "ocr_blocks": ["Hello", "World"],
            "characters_visible": ["char_001"],
            "scene": "indoor_office",
        }
        result = validate_evidence(response)
        assert result is not None
        assert isinstance(result, Evidence)
        assert result.frame_index == 0
        assert result.visual_event == "character enters room"
        assert result.ocr_blocks == ["Hello", "World"]
        assert result.characters_visible == ["char_001"]
        assert result.scene == "indoor_office"

    def test_missing_frame_index_returns_none(self):
        response = {
            "visual_event": "event",
            "ocr_blocks": [],
            "characters_visible": [],
            "scene": "scene",
        }
        assert validate_evidence(response) is None

    def test_missing_visual_event_returns_none(self):
        response = {
            "frame_index": 1,
            "ocr_blocks": [],
            "characters_visible": [],
            "scene": "scene",
        }
        assert validate_evidence(response) is None

    def test_missing_ocr_blocks_returns_none(self):
        response = {
            "frame_index": 1,
            "visual_event": "event",
            "characters_visible": [],
            "scene": "scene",
        }
        assert validate_evidence(response) is None

    def test_missing_characters_visible_defaults_to_empty(self):
        # Pool_V occasionally drops this field; we accept the partial
        # response and fall back to an empty list rather than rejecting
        # the whole frame.
        response = {
            "frame_index": 1,
            "visual_event": "event",
            "ocr_blocks": [],
            "scene": "scene",
        }
        ev = validate_evidence(response)
        assert ev is not None
        assert ev.characters_visible == []

    def test_missing_scene_defaults_to_empty_string(self):
        response = {
            "frame_index": 1,
            "visual_event": "event",
            "ocr_blocks": [],
            "characters_visible": [],
        }
        ev = validate_evidence(response)
        assert ev is not None
        assert ev.scene == ""

    def test_wrong_type_frame_index_returns_none(self):
        response = {
            "frame_index": "not_an_int",
            "visual_event": "event",
            "ocr_blocks": [],
            "characters_visible": [],
            "scene": "scene",
        }
        assert validate_evidence(response) is None

    def test_wrong_type_visual_event_returns_none(self):
        response = {
            "frame_index": 1,
            "visual_event": 123,
            "ocr_blocks": [],
            "characters_visible": [],
            "scene": "scene",
        }
        assert validate_evidence(response) is None

    def test_wrong_type_ocr_blocks_returns_none(self):
        response = {
            "frame_index": 1,
            "visual_event": "event",
            "ocr_blocks": "not_a_list",
            "characters_visible": [],
            "scene": "scene",
        }
        assert validate_evidence(response) is None

    def test_wrong_type_characters_visible_defaults_to_empty(self):
        response = {
            "frame_index": 1,
            "visual_event": "event",
            "ocr_blocks": [],
            "characters_visible": "not_a_list",
            "scene": "scene",
        }
        ev = validate_evidence(response)
        assert ev is not None
        assert ev.characters_visible == []

    def test_wrong_type_scene_defaults_to_empty_string(self):
        response = {
            "frame_index": 1,
            "visual_event": "event",
            "ocr_blocks": [],
            "characters_visible": [],
            "scene": 999,
        }
        ev = validate_evidence(response)
        assert ev is not None
        assert ev.scene == ""

    def test_empty_dict_returns_none(self):
        assert validate_evidence({}) is None

    def test_extra_fields_are_ignored(self):
        response = {
            "frame_index": 5,
            "visual_event": "action",
            "ocr_blocks": ["text"],
            "characters_visible": ["char_002"],
            "scene": "outdoor",
            "extra_field": "ignored",
            "another": 42,
        }
        result = validate_evidence(response)
        assert result is not None
        assert result.frame_index == 5

    def test_empty_lists_are_valid(self):
        response = {
            "frame_index": 0,
            "visual_event": "",
            "ocr_blocks": [],
            "characters_visible": [],
            "scene": "",
        }
        result = validate_evidence(response)
        assert result is not None
        assert result.ocr_blocks == []
        assert result.characters_visible == []

    def test_float_frame_index_returns_none(self):
        """float is not int, should be rejected."""
        response = {
            "frame_index": 1.5,
            "visual_event": "event",
            "ocr_blocks": [],
            "characters_visible": [],
            "scene": "scene",
        }
        assert validate_evidence(response) is None

    def test_none_field_value_returns_none(self):
        response = {
            "frame_index": 1,
            "visual_event": None,
            "ocr_blocks": [],
            "characters_visible": [],
            "scene": "scene",
        }
        assert validate_evidence(response) is None
