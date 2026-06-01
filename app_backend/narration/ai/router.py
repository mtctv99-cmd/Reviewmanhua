"""ChatRouter — pick a ChatPort per CallProfile, with fallback.

The router owns the (at most) two backends and dispatches each call to the
profile's backend chain: it tries the primary, and on RateLimited /
retryable ChatError moves to the next backend in the chain. This is where
"use Copilot as vision tool, fall back to provider on error" lives.
"""

from __future__ import annotations

import logging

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

    def complete(self, messages: list[ChatMessage], *, profile: CallProfile) -> ChatResult:
        chain = self._resolve_chain(profile)
        if not chain:
            raise AllBackendsFailed(
                f"No backend available for call_site={profile.call_site} "
                f"(wanted {profile.chain()}, have {self.available_backends()})",
                backend="",
            )
        last_error: Exception | None = None
        for port in chain:
            try:
                logger.info(
                    "chat_router.dispatch call_site=%s backend=%s model=%r",
                    profile.call_site,
                    port.name,
                    profile.model,
                )
                result = port.complete(messages, profile=profile)
                logger.info(
                    "chat_router.ok call_site=%s backend=%s model=%r used_model=%r",
                    profile.call_site,
                    port.name,
                    profile.model,
                    getattr(result, "model", None),
                )
                return result
            except RateLimited as exc:
                last_error = exc
                logger.warning(
                    "chat_router.rate_limited call_site=%s backend=%s -> fallback",
                    profile.call_site,
                    port.name,
                )
                continue
            except ChatError as exc:
                last_error = exc
                if not exc.retryable:
                    logger.warning(
                        "chat_router.fatal call_site=%s backend=%s error=%s",
                        profile.call_site,
                        port.name,
                        exc,
                    )
                    # Non-retryable: still try the next backend, the failure
                    # may be backend-specific (e.g. model not found on one
                    # endpoint but present on the other).
                continue
        raise AllBackendsFailed(
            f"All backends failed for call_site={profile.call_site}: {last_error}",
            backend="",
        ) from last_error
