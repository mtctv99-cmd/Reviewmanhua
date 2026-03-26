"""
Tests for OpenAI compatible adapter functionality.

Tests AI adapter initialization and API calls.
"""
import pytest
from unittest.mock import Mock, patch


def test_openai_client_init():
    """Test OpenAI client initialization."""
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    client = OpenAICompatibleClient(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        timeout_sec=30
    )

    assert client.base_url == "https://api.openai.com/v1"
    assert client.api_key == "test-key"
    assert client.timeout_sec == 30


def test_openai_client_headers():
    """Test OpenAI client headers generation."""
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    client = OpenAICompatibleClient(
        base_url="https://api.openai.com/v1",
        api_key="test-key"
    )

    headers = client._headers()
    assert "Authorization" in headers
    assert headers["Authorization"] == "Bearer test-key"
    assert headers["Content-Type"] == "application/json"


def test_endpoint_candidates():
    """Test endpoint candidate generation."""
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    client = OpenAICompatibleClient(
        base_url="https://api.openai.com",
        api_key="test-key"
    )

    # Test with /v1/ prefix
    candidates = client._endpoint_candidates("/v1/chat/completions")
    assert "/v1/chat/completions" in candidates

    # Test without /v1/ prefix
    candidates = client._endpoint_candidates("/chat/completions")
    assert "/v1/chat/completions" in candidates or "/chat/completions" in candidates


def test_base_has_v1_prefix():
    """Test checking if base URL has /v1 prefix."""
    from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient

    # With /v1
    client = OpenAICompatibleClient(
        base_url="https://api.openai.com/v1",
        api_key="test-key"
    )
    assert client._base_has_v1_prefix() is True

    # Without /v1
    client = OpenAICompatibleClient(
        base_url="https://api.openai.com",
        api_key="test-key"
    )
    assert client._base_has_v1_prefix() is False


def test_text_lang_hint():
    """Test language detection."""
    from app_backend.adapters.ai.openai_compatible_adapter import _text_lang_hint

    # Chinese
    assert _text_lang_hint("你好") == "zh"

    # Japanese
    assert _text_lang_hint("こんにちは") == "ja"

    # Korean
    assert _text_lang_hint("안녕하세요") == "ko"

    # Latin
    assert _text_lang_hint("hello") == "latin"

    # Unknown
    assert _text_lang_hint("123") == "unknown"


def test_normalize_spaces():
    """Test space normalization."""
    from app_backend.adapters.ai.openai_compatible_adapter import _normalize_spaces

    assert _normalize_spaces("hello   world") == "hello world"
    assert _normalize_spaces("  hello  ") == "hello"
    assert _normalize_spaces("hello\nworld") == "hello world"


def test_safe_block_type():
    """Test block type normalization."""
    from app_backend.adapters.ai.openai_compatible_adapter import _safe_block_type

    assert _safe_block_type("speech_bubble") == "speech_bubble"
    assert _safe_block_type("speech-bubble") == "speech_bubble"
    assert _safe_block_type("invalid_type") == "unknown"
    # "Speech Bubble" with space becomes "speech bubble" which is not in allowed set
    assert _safe_block_type("Speech Bubble") == "unknown"


def test_take_max_sentences():
    """Test sentence truncation."""
    from app_backend.adapters.ai.openai_compatible_adapter import _take_max_sentences

    text = "First sentence. Second sentence. Third sentence."
    result = _take_max_sentences(text, max_sentences=2)
    assert "First sentence" in result
    assert "Second sentence" in result
    assert "Third sentence" not in result


def test_vision_adapter_init():
    """Test vision adapter initialization."""
    from app_backend.adapters.ai.openai_compatible_adapter import (
        OpenAICompatibleClient,
        OpenAICompatibleVisionAdapter
    )

    client = OpenAICompatibleClient(
        base_url="https://api.openai.com/v1",
        api_key="test-key"
    )

    adapter = OpenAICompatibleVisionAdapter(
        client=client,
        model="gpt-4o-mini",
        instruction_prompt="Test prompt"
    )

    assert adapter.client == client
    assert adapter.model == "gpt-4o-mini"
    assert adapter.instruction_prompt == "Test prompt"


def test_summary_adapter_init():
    """Test summary adapter initialization."""
    from app_backend.adapters.ai.openai_compatible_adapter import (
        OpenAICompatibleClient,
        OpenAICompatibleSummaryAdapter
    )

    client = OpenAICompatibleClient(
        base_url="https://api.openai.com/v1",
        api_key="test-key"
    )

    adapter = OpenAICompatibleSummaryAdapter(
        client=client,
        model="gpt-4o-mini",
        instruction_prompt="Test prompt"
    )

    assert adapter.client == client
    assert adapter.model == "gpt-4o-mini"
    assert adapter.instruction_prompt == "Test prompt"


def test_embedding_adapter_init():
    """Test embedding adapter initialization."""
    from app_backend.adapters.ai.openai_compatible_adapter import (
        OpenAICompatibleClient,
        OpenAICompatibleEmbeddingAdapter
    )

    client = OpenAICompatibleClient(
        base_url="https://api.openai.com/v1",
        api_key="test-key"
    )

    adapter = OpenAICompatibleEmbeddingAdapter(
        client=client,
        model="text-embedding-3-small"
    )

    assert adapter.client == client
    assert adapter.model == "text-embedding-3-small"
