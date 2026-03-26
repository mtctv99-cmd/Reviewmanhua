"""
Tests for story agent runtime functionality.

Tests story processing and text cleanup functions.
"""
import pytest


def test_safe_text():
    """Test safe text normalization."""
    from app_backend.services.story_agent_runtime import _safe_text

    # Test with normal text
    assert _safe_text("hello world") == "hello world"

    # Test with extra whitespace
    assert _safe_text("hello   world") == "hello world"

    # Test with None
    assert _safe_text(None) == ""

    # Test with newlines
    assert _safe_text("hello\nworld") == "hello world"


def test_ascii_fold():
    """Test ASCII folding for Unicode normalization."""
    from app_backend.services.story_agent_runtime import _ascii_fold

    # Test with Vietnamese
    result = _ascii_fold("Tiếng Việt")
    assert "Tieng" in result or "Tiêng" in result

    # Test with normal ASCII
    assert _ascii_fold("hello") == "hello"


def test_safe_confidence():
    """Test confidence value parsing."""
    from app_backend.services.story_agent_runtime import _safe_confidence

    # Test with percentage
    assert _safe_confidence("85%") == 0.85
    assert _safe_confidence("100%") == 1.0

    # Test with decimal
    assert _safe_confidence(0.75) == 0.75
    assert _safe_confidence(75) == 0.75

    # Test with invalid
    assert _safe_confidence("invalid") == 0.0
    assert _safe_confidence(None) == 0.0


def test_cleanup_final_vietnamese():
    """Test Vietnamese text cleanup."""
    from app_backend.services.story_agent_runtime import _cleanup_final_vietnamese

    # Test with mixed text
    text = "Hello 你好 안녕하세요 Xin chào"
    result = _cleanup_final_vietnamese(text)
    assert "Hello" in result
    assert "Xin chào" in result
    # Chinese and Korean should be removed
    assert "你好" not in result
    assert "안녕하세요" not in result


def test_strip_story_text_labels():
    """Test stripping story text labels."""
    from app_backend.services.story_agent_runtime import _strip_story_text_labels

    # Test with label
    assert _strip_story_text_labels("Text: Hello world") == "Hello world"
    assert _strip_story_text_labels("Thoại: Xin chào") == "Xin chào"

    # Test without label
    assert _strip_story_text_labels("Hello world") == "Hello world"

    # Test with quotes
    assert _strip_story_text_labels('"Hello world"') == "Hello world"


def test_canonical_character_key():
    """Test canonical character key generation."""
    from app_backend.services.story_agent_runtime import _canonical_character_key

    # Test normalization
    key1 = _canonical_character_key("Main Character")
    key2 = _canonical_character_key("main-character")
    key3 = _canonical_character_key("MAIN CHARACTER")

    # All should normalize to same key
    assert key1 == key2 == key3


def test_replace_case_insensitive():
    """Test case-insensitive replacement."""
    from app_backend.services.story_agent_runtime import _replace_case_insensitive

    text = "Hello World, hello world"
    result = _replace_case_insensitive(text, "hello", "Hi")

    assert "Hi World" in result
    assert "Hi world" in result


def test_json_loads_safe():
    """Test safe JSON loading."""
    from app_backend.services.story_agent_runtime import _json_loads_safe

    # Test valid JSON
    result = _json_loads_safe('{"key": "value"}', {})
    assert result == {"key": "value"}

    # Test invalid JSON
    result = _json_loads_safe("invalid json", {"default": True})
    assert result == {"default": True}


def test_utc_now():
    """Test UTC timestamp generation."""
    from app_backend.services.story_agent_runtime import _utc_now

    timestamp = _utc_now()
    assert isinstance(timestamp, str)
    assert "T" in timestamp  # ISO format
