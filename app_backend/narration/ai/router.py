"""ChatRouter — pick a ChatPort per CallProfile, with model + backend fallback.

The router tries the primary model on the primary backend; on any error
it falls through to fallback_models on the same backend, then the next
backend. No retries — the gateway is intermittent and repeat calls to the
same model waste time without improving success rate.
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
    # Backend name prefix for named providers — "provider:gw1" → lookup "gw1"
    _PROVIDER_PREFIX = "provider:"

    def __init__(
        self,
        *,
        provider: ChatPort | None = None,
        copilot: ChatPort | None = None,
        **named_providers: ChatPort,
    ) -> None:
        self._ports: dict[str, ChatPort] = {}
        if provider is not None:
            self._ports[BACKEND_PROVIDER] = provider
        if copilot is not None:
            self._ports[BACKEND_COPILOT] = copilot
        # Named providers registered as "provider:<name>" so CallProfile.chain()
        # can reference them via fallback list.
        for pname, port in named_providers.items():
            key = f"{self._PROVIDER_PREFIX}{pname}"
            self._ports[key] = port

    def available_backends(self) -> list[str]:
        return list(self._ports.keys())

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
        try:
            logger.info(
                "chat_router.dispatch call_site=%s backend=%s model=%r",
                profile.call_site,
                port.name,
                model or "(default)",
            )
            result = port.complete(messages, profile=trial)
            logger.info(
                "chat_router.ok call_site=%s backend=%s model=%r used_model=%r",
                profile.call_site,
                port.name,
                model or "(default)",
                getattr(result, "model", None),
            )
            return result
        except RateLimited:
            logger.warning(
                "chat_router.rate_limited call_site=%s backend=%s model=%r -> fallback",
                profile.call_site,
                port.name,
                model or "(default)",
            )
            raise
        except ChatError as exc:
            logger.warning(
                "chat_router.model_failed call_site=%s backend=%s model=%r error=%s -> fallback",
                profile.call_site,
                port.name,
                model or "(default)",
                exc,
            )
            return None

    def _resolve_port(self, backend: str, profile: CallProfile) -> ChatPort | None:
        """Resolve a backend string to a ChatPort, respecting provider_name."""
        if backend == BACKEND_PROVIDER and profile.provider_name:
            key = f"{self._PROVIDER_PREFIX}{profile.provider_name}"
            return self._ports.get(key) or self._ports.get(BACKEND_PROVIDER)
        if backend.startswith(self._PROVIDER_PREFIX):
            return self._ports.get(backend)
        return self._ports.get(backend)

    def _resolve_chain(self, profile: CallProfile) -> list[ChatPort]:
        chain: list[ChatPort] = []
        for backend in profile.chain():
            port = self._resolve_port(backend, profile)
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
