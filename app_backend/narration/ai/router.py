"""ChatRouter — pick a ChatPort per CallProfile, with model + backend fallback.

The router owns the (at most) two backends and dispatches each call to the
profile's backend chain: it tries the primary model, then fallback_models
on the same backend, then the next backend. This is where
"use provider model X, fall back to main_model on error" lives.
"""

from __future__ import annotations

import logging
import time

from app_backend.narration.ai.call_profile import (
    BACKEND_COPILOT,
    BACKEND_PROVIDER,
    CallProfile,
)
from app_backend.narration.ai.chat_port import (
    ChatError,
    ChatMessage,
    ChatPort,
    ChatResult,
    RateLimited,
)

logger = logging.getLogger("MKStudio.Narration.ChatRouter")

_RATE_LIMIT_RETRIES = 2
_RATE_LIMIT_DELAYS = (2, 5)


class AllBackendsFailed(ChatError):
    """Raised when every backend in a profile's chain failed."""


class ChatRouter:
    def __init__(
        self,
        *,
        provider: ChatPort | None = None,
        copilot: ChatPort | None = None,
    ) -> None:
        self._ports: dict[str, ChatPort] = {}
        if provider is not None:
            self._ports[BACKEND_PROVIDER] = provider
        if copilot is not None:
            self._ports[BACKEND_COPILOT] = copilot

    def available_backends(self) -> list[str]:
        return list(self._ports.keys())

    def _resolve_chain(self, profile: CallProfile) -> list[ChatPort]:
        chain: list[ChatPort] = []
        for backend in profile.chain():
            port = self._ports.get(backend)
            if port is not None and port not in chain:
                chain.append(port)
        return chain

    def _try_model(
        self,
        port: ChatPort,
        messages: list[ChatMessage],
        profile: CallProfile,
        model: str,
    ) -> ChatResult | None:
        """Try one model on one backend, return None if model exhausted."""
        trial = CallProfile(
            call_site=profile.call_site,
            backend=profile.backend,
            model=model,
            temperature=profile.temperature,
            max_tokens=profile.max_tokens,
            fallback=profile.fallback,
        )
        for retry in range(_RATE_LIMIT_RETRIES + 1):
            try:
                logger.info(
                    "chat_router.dispatch call_site=%s backend=%s model=%r attempt=%d",
                    profile.call_site, port.name, model or "(default)", retry + 1,
                )
                result = port.complete(messages, profile=trial)
                logger.info(
                    "chat_router.ok call_site=%s backend=%s model=%r used_model=%r",
                    profile.call_site, port.name, model or "(default)",
                    getattr(result, "model", None),
                )
                return result
            except RateLimited as exc:
                if retry < _RATE_LIMIT_RETRIES:
                    delay = _RATE_LIMIT_DELAYS[min(retry, len(_RATE_LIMIT_DELAYS) - 1)]
                    logger.warning(
                        "chat_router.rate_limited call_site=%s backend=%s model=%r retry=%d/%d wait=%ds",
                        profile.call_site, port.name, model, retry + 1, _RATE_LIMIT_RETRIES, delay,
                    )
                    time.sleep(delay)
                else:
                    logger.warning(
                        "chat_router.rate_limited_exhausted call_site=%s backend=%s model=%r -> fallback",
                        profile.call_site, port.name, model,
                    )
                    raise  # RateLimited across retries, try next backend
            except ChatError as exc:
                logger.warning(
                    "chat_router.model_failed call_site=%s backend=%s model=%r error=%s retryable=%s",
                    profile.call_site, port.name, model, exc, exc.retryable,
                )
                if exc.retryable and retry < _RATE_LIMIT_RETRIES:
                    delay = _RATE_LIMIT_DELAYS[min(retry, len(_RATE_LIMIT_DELAYS) - 1)]
                    time.sleep(delay)
                    continue
                return None  # model exhausted on this backend
        return None

    def complete(self, messages: list[ChatMessage], *, profile: CallProfile) -> ChatResult:
        chain = self._resolve_chain(profile)
        if not chain:
            raise AllBackendsFailed(
                f"No backend available for call_site={profile.call_site} "
                f"(wanted {profile.chain()}, have {self.available_backends()})",
                backend="",
            )

        # Build model list: primary + fallback_models
        models = [profile.model] if profile.model else [""]
        for fm in profile.fallback_models:
            if fm and fm not in models:
                models.append(fm)

        last_error: Exception | None = None
        for port in chain:
            for model in models:
                try:
                    result = self._try_model(port, messages, profile, model)
                    if result is not None:
                        return result
                except ChatError as exc:
                    last_error = exc
                    break  # RateLimited exhausted, try next backend
        raise AllBackendsFailed(
            f"All backends failed for call_site={profile.call_site}: {last_error}",
            backend="",
        ) from last_error
