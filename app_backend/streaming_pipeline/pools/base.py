"""Base pool worker with shared retry logic, validation, and rate-limit handling."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable

from app_backend.core.ports.ai_ports import AIProviderError
from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.events import POOL_PAUSED, pool_paused_payload

logger = logging.getLogger(__name__)


class PoolCallError(Exception):
    """Raised when a pool call fails after all retries are exhausted."""

    def __init__(self, pool_name: str, message: str, *, context: dict | None = None):
        super().__init__(f"[{pool_name}] {message}")
        self.pool_name = pool_name
        self.context = context or {}


class BasePoolWorker:
    """Shared retry logic, validation, and rate-limit handling for all pool workers.

    Subclasses implement pool-specific processing by calling _call_with_retry
    with appropriate messages and validation functions.
    """

    # Exponential backoff parameters for rate-limit handling
    _RATE_LIMIT_BASE_SECONDS: float = 30.0
    _RATE_LIMIT_MAX_SECONDS: float = 120.0

    def __init__(
        self,
        copilot_client: Any,
        event_hub: EventHub,
        pool_name: str,
    ) -> None:
        self._client = copilot_client
        self._event_hub = event_hub
        self._pool_name = pool_name
        self._rate_limit_consecutive: int = 0

    async def _call_with_retry(
        self,
        messages: list[dict],
        validate_fn: Callable[[Any], Any],
        *,
        max_retries: int = 1,
        retry_messages_extra: list[dict] | None = None,
    ) -> tuple[Any, bool]:
        """Make a copilot call, validate the response, and retry once on failure.

        Args:
            messages: Chat messages to send to the copilot client.
            validate_fn: Function that receives the parsed response and returns
                a truthy validated result on success, or a falsy value on failure.
            max_retries: Maximum number of retries (default 1).
            retry_messages_extra: Optional extra messages appended only on retry
                attempts (in addition to the default lower-temperature
                instruction). Lets pools inject pool-specific guidance
                (e.g. Writer's diversity rewrite prompt) without spending an
                additional call beyond max_retries.

        Returns:
            Tuple of (validated_result, was_retried).

        Raises:
            PoolCallError: If all attempts fail validation or raise exceptions.
        """
        last_error: Exception | None = None
        last_raw_response: str | None = None

        for attempt in range(1 + max_retries):
            was_retried = attempt > 0

            try:
                # If retrying, add a lower-temperature instruction (and any
                # caller-supplied extra messages) so the second call gets a
                # different prompt without consuming an extra retry budget.
                call_messages = messages
                if was_retried:
                    call_messages = messages + [
                        {
                            "role": "system",
                            "content": (
                                "Previous response was invalid. Please respond more precisely "
                                "and conservatively. Output only valid JSON matching the "
                                "required schema. Be exact and avoid creative interpretation."
                            ),
                        }
                    ]
                    if retry_messages_extra:
                        call_messages = call_messages + retry_messages_extra

                # Make the copilot call (synchronous, runs in thread pool)
                raw_response = await asyncio.to_thread(
                    self._client.chat_completion,
                    call_messages,
                )

                # Extract text content from the response
                response_text = self._extract_response_text(raw_response)
                last_raw_response = response_text

                # Try to parse as JSON
                parsed = self._parse_response(response_text)

                # Validate the parsed response
                validated = validate_fn(parsed)
                if validated:
                    # Reset rate-limit counter on success
                    self._rate_limit_consecutive = 0
                    return (validated, was_retried)

                # Validation returned falsy — treat as failure
                last_error = PoolCallError(
                    self._pool_name,
                    f"Validation failed on attempt {attempt + 1}",
                    context={"raw_response": response_text},
                )
                logger.warning(
                    "pool.%s.validation_failed attempt=%d response=%s",
                    self._pool_name,
                    attempt + 1,
                    response_text[:200] if response_text else "",
                )

            except AIProviderError as exc:
                if exc.error_code == "copilot_rate_limited":
                    await self._handle_rate_limit(self._pool_name)
                    # After rate-limit backoff, retry this attempt (don't count it)
                    # But we still respect max_retries for validation failures
                    last_error = exc
                    logger.warning(
                        "pool.%s.rate_limited attempt=%d error=%s",
                        self._pool_name,
                        attempt + 1,
                        str(exc),
                    )
                    continue
                else:
                    last_error = exc
                    logger.warning(
                        "pool.%s.call_error attempt=%d error_code=%s error=%s",
                        self._pool_name,
                        attempt + 1,
                        exc.error_code,
                        str(exc),
                    )

            except Exception as exc:
                last_error = exc
                logger.warning(
                    "pool.%s.unexpected_error attempt=%d error=%s",
                    self._pool_name,
                    attempt + 1,
                    str(exc),
                )

        # All attempts exhausted
        raise PoolCallError(
            self._pool_name,
            f"All {1 + max_retries} attempts failed",
            context={
                "last_error": str(last_error) if last_error else None,
                "last_raw_response": last_raw_response,
            },
        )

    async def _handle_rate_limit(self, pool_name: str) -> None:
        """Pause only this pool on rate-limit, publish SSE event, sleep with backoff.

        Uses exponential backoff starting at 30s, capped at 120s.
        Only this pool is paused; other pools continue unaffected.
        """
        self._rate_limit_consecutive += 1

        # Exponential backoff: base * 2^(consecutive-1), capped at max
        backoff_seconds = min(
            self._RATE_LIMIT_BASE_SECONDS * (2 ** (self._rate_limit_consecutive - 1)),
            self._RATE_LIMIT_MAX_SECONDS,
        )

        logger.info(
            "pool.%s.rate_limit_pause consecutive=%d backoff=%.1fs",
            pool_name,
            self._rate_limit_consecutive,
            backoff_seconds,
        )

        # Publish SSE event so UI knows this pool is paused
        await self._event_hub.publish(
            POOL_PAUSED,
            pool_paused_payload(
                pool_name=pool_name,
                reason="rate_limit",
                estimated_resume_seconds=backoff_seconds,
            ),
        )

        await asyncio.sleep(backoff_seconds)

    def _extract_response_text(self, raw_response: dict) -> str:
        """Extract the text content from a chat completion response."""
        choices = raw_response.get("choices", [])
        if not choices:
            return ""
        message = choices[0].get("message", {})
        content = message.get("content", "")
        return content.strip() if isinstance(content, str) else ""

    def _parse_response(self, text: str) -> Any:
        """Attempt to parse response text as JSON.

        If the response is wrapped in markdown code fences, strip them first.
        If JSON parsing fails, return the raw text (for Pool_W which may
        return plain text narration).
        """
        if not text:
            return text

        # Strip markdown code fences if present
        cleaned = text
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            # Remove first line (```json or ```) and last line (```)
            if lines[-1].strip() == "```":
                lines = lines[1:-1]
            else:
                lines = lines[1:]
            cleaned = "\n".join(lines)

        try:
            return json.loads(cleaned)
        except (json.JSONDecodeError, ValueError):
            # Return raw text — useful for Pool_W which returns plain narration
            return text
