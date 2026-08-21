"""ChatRouter — pick a ChatPort per CallProfile, with model + backend fallback.

The router tries the primary model on the primary backend; on any error
it falls through to fallback_models on the same backend, then the next
backend. No retries — the gateway is intermittent and repeat calls to the
same model waste time without improving success rate.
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
        cooldown_seconds: float = 30.0,
        **named_providers: ChatPort,
    ) -> None:
        self._ports: dict[str, ChatPort] = {}
        self._cooldown_seconds = max(5.0, float(cooldown_seconds))
        self._cooldown_until: dict[str, float] = {}
        if provider is not None:
            self._ports[BACKEND_PROVIDER] = provider
        # Named providers registered as "provider:<id>" / "provider:<name>"
        for pname, port in named_providers.items():
            key = f"{self._PROVIDER_PREFIX}{pname}"
            self._ports[key] = port
        if copilot is not None:
            self._ports[BACKEND_COPILOT] = copilot

    def available_backends(self) -> list[str]:
        return list(self._ports.keys())

    def _is_cooling_down(self, port_key: str) -> bool:
        until = self._cooldown_until.get(port_key, 0.0)
        return time.time() < until

    def _mark_failure(self, port_key: str, reason: str = "") -> None:
        self._cooldown_until[port_key] = time.time() + self._cooldown_seconds
        logger.warning(
            "chat_router.cooldown port=%s for %.1fs (reason: %s)",
            port_key,
            self._cooldown_seconds,
            reason,
        )

    def _try_model(
        self,
        port: ChatPort,
        port_key: str,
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
            # Thành công: gỡ cooldown nếu có
            self._cooldown_until.pop(port_key, None)
            return result
        except RateLimited as exc:
            self._mark_failure(port_key, "RateLimited")
            logger.warning(
                "chat_router.rate_limited call_site=%s backend=%s model=%r -> fallback",
                profile.call_site,
                port.name,
                model or "(default)",
            )
            raise
        except ChatError as exc:
            # 5xx, cookie expired, network errors -> mark failure for port
            err_str = str(exc).lower()
            if "503" in err_str or "502" in err_str or "500" in err_str or "connection" in err_str or "cookie" in err_str:
                self._mark_failure(port_key, str(exc)[:80])
            logger.warning(
                "chat_router.model_failed call_site=%s backend=%s model=%r error=%s -> fallback",
                profile.call_site,
                port.name,
                model or "(default)",
                exc,
            )
            return None

    def _resolve_port(self, backend: str, profile: CallProfile) -> tuple[str, ChatPort] | None:
        """Resolve a backend string to (port_key, ChatPort), respecting provider_id/provider_name."""
        if backend == BACKEND_PROVIDER:
            if profile.provider_id:
                key = f"{self._PROVIDER_PREFIX}{profile.provider_id}"
                if key in self._ports:
                    return key, self._ports[key]
            if profile.provider_name:
                key = f"{self._PROVIDER_PREFIX}{profile.provider_name}"
                if key in self._ports:
                    return key, self._ports[key]
            if BACKEND_PROVIDER in self._ports:
                return BACKEND_PROVIDER, self._ports[BACKEND_PROVIDER]
            return None

        if backend.startswith(self._PROVIDER_PREFIX):
            if backend in self._ports:
                return backend, self._ports[backend]
            # Strip prefix and check if matches by name or id
            raw_id = backend[len(self._PROVIDER_PREFIX):]
            if raw_id in self._ports:
                return raw_id, self._ports[raw_id]
            return None

        if backend in self._ports:
            return backend, self._ports[backend]
        return None

    def _resolve_chain(self, profile: CallProfile) -> list[tuple[str, ChatPort]]:
        chain: list[tuple[str, ChatPort]] = []
        for backend in profile.chain():
            pair = self._resolve_port(backend, profile)
            if pair is not None:
                port_key, port = pair
                if not any(k == port_key for k, _ in chain):
                    chain.append((port_key, port))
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

        # Ưu tiên các port không bị cooldown trước, nếu tất cả bị cooldown thì mới thử lại
        active_chain = [(k, p) for k, p in chain if not self._is_cooling_down(k)]
        if not active_chain:
            logger.info("chat_router: all ports in cooldown, trying full chain anyway")
            active_chain = list(chain)

        last_error: Exception | None = None
        for port_key, port in active_chain:
            for model in models:
                try:
                    result = self._try_model(port, port_key, messages, profile, model)
                    if result is not None:
                        return result
                except ChatError as exc:
                    last_error = exc
                    break  # RateLimited exhausted, try next backend
        raise AllBackendsFailed(
            f"All backends failed for call_site={profile.call_site}: {last_error}",
            backend="",
        ) from last_error
