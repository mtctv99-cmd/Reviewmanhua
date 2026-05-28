"""Unit tests for BasePoolWorker retry and rate-limit logic."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app_backend.core.ports.ai_ports import AIProviderError
from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.pools.base import BasePoolWorker, PoolCallError


def _make_chat_response(content: str) -> dict:
    """Create a mock chat completion response."""
    return {
        "choices": [
            {"message": {"content": content}}
        ]
    }


@pytest.fixture
def event_hub():
    hub = EventHub()
    hub.publish = AsyncMock()
    return hub


@pytest.fixture
def mock_client():
    client = MagicMock()
    return client


@pytest.fixture
def worker(mock_client, event_hub):
    return BasePoolWorker(
        copilot_client=mock_client,
        event_hub=event_hub,
        pool_name="test_pool",
    )


class TestCallWithRetry:
    """Tests for _call_with_retry method."""

    @pytest.mark.asyncio
    async def test_success_on_first_attempt(self, worker, mock_client):
        """Valid response on first try returns (result, was_retried=False)."""
        mock_client.chat_completion.return_value = _make_chat_response(
            '{"visual_event": "action", "scene": "forest"}'
        )

        def validate(parsed):
            if isinstance(parsed, dict) and "visual_event" in parsed:
                return parsed
            return None

        result, was_retried = await worker._call_with_retry(
            [{"role": "user", "content": "test"}],
            validate,
        )

        assert result == {"visual_event": "action", "scene": "forest"}
        assert was_retried is False
        assert mock_client.chat_completion.call_count == 1

    @pytest.mark.asyncio
    async def test_success_on_retry(self, worker, mock_client):
        """First attempt fails validation, second succeeds — returns (result, True)."""
        mock_client.chat_completion.side_effect = [
            _make_chat_response("invalid json garbage"),
            _make_chat_response('{"valid": true}'),
        ]

        def validate(parsed):
            if isinstance(parsed, dict) and parsed.get("valid"):
                return parsed
            return None

        result, was_retried = await worker._call_with_retry(
            [{"role": "user", "content": "test"}],
            validate,
        )

        assert result == {"valid": True}
        assert was_retried is True
        assert mock_client.chat_completion.call_count == 2

    @pytest.mark.asyncio
    async def test_raises_after_all_retries_exhausted(self, worker, mock_client):
        """Both attempts fail validation — raises PoolCallError."""
        mock_client.chat_completion.return_value = _make_chat_response("bad")

        def validate(parsed):
            return None  # Always fails

        with pytest.raises(PoolCallError) as exc_info:
            await worker._call_with_retry(
                [{"role": "user", "content": "test"}],
                validate,
            )

        assert "test_pool" in str(exc_info.value)
        assert mock_client.chat_completion.call_count == 2

    @pytest.mark.asyncio
    async def test_retry_adds_lower_temperature_instruction(self, worker, mock_client):
        """On retry, an additional system message is appended."""
        mock_client.chat_completion.side_effect = [
            _make_chat_response("bad"),
            _make_chat_response('{"ok": true}'),
        ]

        def validate(parsed):
            if isinstance(parsed, dict) and parsed.get("ok"):
                return parsed
            return None

        await worker._call_with_retry(
            [{"role": "user", "content": "test"}],
            validate,
        )

        # Second call should have the extra system message
        second_call_messages = mock_client.chat_completion.call_args_list[1][0][0]
        assert len(second_call_messages) == 2
        assert second_call_messages[1]["role"] == "system"
        assert "precisely" in second_call_messages[1]["content"].lower()

    @pytest.mark.asyncio
    async def test_max_retries_zero_no_retry(self, worker, mock_client):
        """With max_retries=0, only one attempt is made."""
        mock_client.chat_completion.return_value = _make_chat_response("bad")

        def validate(parsed):
            return None

        with pytest.raises(PoolCallError):
            await worker._call_with_retry(
                [{"role": "user", "content": "test"}],
                validate,
                max_retries=0,
            )

        assert mock_client.chat_completion.call_count == 1

    @pytest.mark.asyncio
    async def test_exception_on_first_attempt_retries(self, worker, mock_client):
        """Non-rate-limit exception on first attempt triggers retry."""
        mock_client.chat_completion.side_effect = [
            AIProviderError("browser error", error_code="copilot_browser_error", retryable=True),
            _make_chat_response('{"ok": true}'),
        ]

        def validate(parsed):
            if isinstance(parsed, dict) and parsed.get("ok"):
                return parsed
            return None

        result, was_retried = await worker._call_with_retry(
            [{"role": "user", "content": "test"}],
            validate,
        )

        assert result == {"ok": True}
        assert was_retried is True


class TestHandleRateLimit:
    """Tests for _handle_rate_limit method."""

    @pytest.mark.asyncio
    async def test_publishes_sse_event(self, worker, event_hub):
        """Rate-limit handler publishes SSE event with pool info."""
        with patch("asyncio.sleep", new_callable=AsyncMock):
            await worker._handle_rate_limit("test_pool")

        event_hub.publish.assert_called_once_with(
            "streaming_pipeline.pool.paused",
            {
                "pool_name": "test_pool",
                "reason": "rate_limit",
                "estimated_resume_seconds": 30.0,
            },
        )

    @pytest.mark.asyncio
    async def test_exponential_backoff(self, worker, event_hub):
        """Consecutive rate-limits increase backoff exponentially."""
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            await worker._handle_rate_limit("test_pool")
            assert mock_sleep.call_args[0][0] == 30.0

            await worker._handle_rate_limit("test_pool")
            assert mock_sleep.call_args[0][0] == 60.0

            await worker._handle_rate_limit("test_pool")
            assert mock_sleep.call_args[0][0] == 120.0

    @pytest.mark.asyncio
    async def test_backoff_capped_at_max(self, worker, event_hub):
        """Backoff never exceeds 120 seconds."""
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            # Simulate many consecutive rate limits
            for _ in range(10):
                await worker._handle_rate_limit("test_pool")

            assert mock_sleep.call_args[0][0] == 120.0

    @pytest.mark.asyncio
    async def test_rate_limit_during_call_with_retry(self, worker, mock_client, event_hub):
        """Rate-limit during _call_with_retry triggers backoff then retries."""
        mock_client.chat_completion.side_effect = [
            AIProviderError("rate limited", error_code="copilot_rate_limited", retryable=True),
            _make_chat_response('{"ok": true}'),
        ]

        def validate(parsed):
            if isinstance(parsed, dict) and parsed.get("ok"):
                return parsed
            return None

        with patch("asyncio.sleep", new_callable=AsyncMock):
            result, was_retried = await worker._call_with_retry(
                [{"role": "user", "content": "test"}],
                validate,
            )

        assert result == {"ok": True}
        # Rate-limit SSE event was published
        event_hub.publish.assert_called()


class TestParseResponse:
    """Tests for _parse_response helper."""

    def test_parses_valid_json(self, worker):
        result = worker._parse_response('{"key": "value"}')
        assert result == {"key": "value"}

    def test_strips_markdown_code_fences(self, worker):
        text = '```json\n{"key": "value"}\n```'
        result = worker._parse_response(text)
        assert result == {"key": "value"}

    def test_returns_raw_text_on_invalid_json(self, worker):
        text = "This is plain narration text."
        result = worker._parse_response(text)
        assert result == text

    def test_empty_string(self, worker):
        result = worker._parse_response("")
        assert result == ""


class TestExtractResponseText:
    """Tests for _extract_response_text helper."""

    def test_extracts_content_from_choices(self, worker):
        response = {"choices": [{"message": {"content": "hello world"}}]}
        assert worker._extract_response_text(response) == "hello world"

    def test_empty_choices(self, worker):
        response = {"choices": []}
        assert worker._extract_response_text(response) == ""

    def test_missing_choices(self, worker):
        response = {}
        assert worker._extract_response_text(response) == ""
