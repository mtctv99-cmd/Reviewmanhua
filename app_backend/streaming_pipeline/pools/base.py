"""Base pool worker with shared retry logic, validation, and rate-limit handling."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Callable

from app_backend.core.ports.ai_ports import AIProviderError
from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.events import POOL_PAUSED, pool_paused_payload

logger = logging.getLogger(__name__)

# Strip a leading ``JSON`` / ``json`` / ``Output:`` label some Copilot models
# prepend before the actual JSON body. Without this, ``json.loads`` chokes on
# the prefix and we fall through to raw text which fails validation downstream.
_JSON_PREFIX_RE = re.compile(r"^\s*(?:JSON|json|Output|Response|Result)\s*:?\s*\n", re.IGNORECASE)


class PoolCallError(Exception):
    """Raised when a pool call fails after all retries are exhausted."""

    def __init__(self, pool_name: str, message: str, *, context: dict | None = None):
        super().__init__(f"[{pool_name}] {message}")
        self.pool_name = pool_name
        self.context = context or {}


class PoolPausedError(PoolCallError):
    """Raised when the pool must pause because no account can continue."""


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

                # Validation returned falsy — treat as failure with diagnostics
                parsed_type = type(parsed).__name__
                parsed_keys = list(parsed.keys()) if isinstance(parsed, dict) else None
                last_error = PoolCallError(
                    self._pool_name,
                    f"Validation failed on attempt {attempt + 1}",
                    context={"raw_response": response_text},
                )
                logger.warning(
                    "pool.%s.validation_failed attempt=%d parsed_type=%s parsed_keys=%s response_preview=%s",
                    self._pool_name,
                    attempt + 1,
                    parsed_type,
                    parsed_keys,
                    response_text[:200] if response_text else "",
                )

            except AIProviderError as exc:
                if exc.error_code == "copilot_all_rate_limited":
                    await self._publish_pool_paused(self._pool_name, "all_rate_limited", 0.0)
                    raise PoolPausedError(
                        self._pool_name,
                        str(exc),
                        context={"error_code": exc.error_code},
                    ) from exc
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
                    self._rotate_client_on_error()
                    logger.warning(
                        "pool.%s.call_error attempt=%d error_code=%s error=%s",
                        self._pool_name,
                        attempt + 1,
                        exc.error_code,
                        str(exc),
                    )

            except Exception as exc:
                last_error = exc
                self._rotate_client_on_error()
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

    def _rotate_client_on_rate_limit(self) -> None:
        """Rotate client account on rate-limit if the method exists."""
        fn = getattr(self._client, "rotate_on_rate_limit", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                logger.exception("pool.%s.rotate_on_rate_limit_failed", self._pool_name)

    def _rotate_client_on_error(self) -> None:
        """Rotate client account on non-rate-limit error if the method exists."""
        fn = getattr(self._client, "rotate_on_error", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                logger.exception("pool.%s.rotate_on_error_failed", self._pool_name)

    def _has_fresh_account(self) -> bool:
        """Check if the rotator has any fresh account available."""
        fn = getattr(self._client, "_rotator", None)
        if fn and hasattr(fn, "has_fresh"):
            try:
                return fn.has_fresh()
            except Exception:
                pass
        return False

    async def _handle_rate_limit(self, pool_name: str) -> None:
        """Pause only this pool on rate-limit, publish SSE event, sleep with backoff.

        Rotates account immediately, then uses deterministic exponential backoff (30-120s).
        """
        self._rate_limit_consecutive += 1

        self._rotate_client_on_rate_limit()

        backoff_seconds = min(
            self._RATE_LIMIT_BASE_SECONDS * (2 ** (self._rate_limit_consecutive - 1)),
            self._RATE_LIMIT_MAX_SECONDS,
        )

        logger.info(
            "pool.%s.rate_limit_pause consecutive=%d backoff=%.1fs fresh=%s",
            pool_name,
            self._rate_limit_consecutive,
            backoff_seconds,
            self._has_fresh_account(),
        )

        await self._publish_pool_paused(pool_name, "rate_limit", backoff_seconds)

        await asyncio.sleep(backoff_seconds)

    async def _publish_pool_paused(
        self, pool_name: str, reason: str, remaining: float
    ) -> None:
        await self._event_hub.publish(
            POOL_PAUSED,
            pool_paused_payload(
                pool_name=pool_name,
                reason=reason,
                remaining=remaining,
            ),
        )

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

        Tries, in order:
        1. Plain ``json.loads`` on the response.
        2. Strip leading ``JSON``/``Output:`` style label.
        3. Strip ``markdown`` code fences.
        4. Extract the largest balanced ``{...}`` block via regex.

        Falls back to the raw text only if every attempt fails (Pool_W can
        return plain narration so the caller still gets something to validate).
        """
        if not text:
            return text

        # Fast path: response is already pure JSON.
        try:
            return json.loads(text)
        except (json.JSONDecodeError, ValueError):
            pass

        cleaned = text

        # Strip a leading "JSON\n" / "Output:\n" / "Response:\n" label.
        prefix_match = _JSON_PREFIX_RE.match(cleaned)
        if prefix_match:
            cleaned = cleaned[prefix_match.end():]

        # Strip markdown code fences if present.
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            if lines[-1].strip() == "```":
                lines = lines[1:-1]
            else:
                lines = lines[1:]
            cleaned = "\n".join(lines)

        try:
            return json.loads(cleaned)
        except (json.JSONDecodeError, ValueError):
            pass

        # Last resort: pull out the first balanced ``{...}`` block. Copilot
        # sometimes wraps the JSON in commentary (e.g. ``Here's the result:
        # {...}. Let me know if...``); the regex below grabs the JSON body.
        brace_start = cleaned.find("{")
        if brace_start != -1:
            depth = 0
            in_string = False
            escape = False
            for idx in range(brace_start, len(cleaned)):
                ch = cleaned[idx]
                if escape:
                    escape = False
                    continue
                if ch == "\\" and in_string:
                    escape = True
                    continue
                if ch == '"':
                    in_string = not in_string
                    continue
                if in_string:
                    continue
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        candidate = cleaned[brace_start: idx + 1]
                        try:
                            return json.loads(candidate)
                        except (json.JSONDecodeError, ValueError):
                            break

        # Truncation recovery: Copilot sometimes hits an output budget
        # mid-array, leaving an unterminated ``{...`` blob. We try to
        # close all open arrays/objects from the right and parse the
        # repaired text. The repair is conservative — we only ever
        # ADD closing tokens — so it never invents fields, just lets
        # the caller see whatever made it past the cut.
        repaired = self._repair_truncated_json(cleaned)
        if repaired is not None:
            try:
                return json.loads(repaired)
            except (json.JSONDecodeError, ValueError):
                pass

        # Return raw text — Pool_W validation handles plain narration.
        return text

    @staticmethod
    def _repair_truncated_json(text: str) -> str | None:
        """Best-effort close of an unterminated JSON object/array.

        Walks the string tracking quote state + brace/bracket depth.
        If the cursor ends inside a string, drops back to the last
        complete value (last ``,`` or ``[``/``{``). Then closes any
        still-open containers in reverse order. Returns the repaired
        string, or ``None`` if there's no JSON to repair.
        """
        if not text or "{" not in text:
            return None
        # Strip a trailing partial token like ``"foo`` so json.loads
        # won't choke on the unterminated string.
        stack: list[str] = []
        in_string = False
        escape = False
        last_safe = -1  # last index after which truncation is safe
        for idx, ch in enumerate(text):
            if escape:
                escape = False
                continue
            if ch == "\\" and in_string:
                escape = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch in "{[":
                stack.append(ch)
            elif ch in "}]":
                if stack:
                    stack.pop()
            elif ch == "," and stack:
                last_safe = idx  # comma between elements is a safe cut
        if not stack:
            return None
        body = text
        if in_string:
            # Trim back to the last complete element.
            if last_safe == -1:
                return None
            body = text[:last_safe]
            # Recompute open container stack on the trimmed body.
            stack = []
            in_string = False
            escape = False
            for ch in body:
                if escape:
                    escape = False
                    continue
                if ch == "\\" and in_string:
                    escape = True
                    continue
                if ch == '"':
                    in_string = not in_string
                    continue
                if in_string:
                    continue
                if ch in "{[":
                    stack.append(ch)
                elif ch in "}]":
                    if stack:
                        stack.pop()
        # Drop a trailing comma; JSON forbids it before a closing bracket.
        body = body.rstrip()
        if body.endswith(","):
            body = body[:-1]
        # Close still-open containers in reverse.
        closers = {"{": "}", "[": "]"}
        suffix = "".join(closers[c] for c in reversed(stack))
        return body + suffix
