from __future__ import annotations

import logging
import queue
import random
import re
import time as time_mod
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import AIProviderError
from app_backend.copilot_engine.browser_service import (
    CopilotBrowserError,
    CopilotLoginRequired,
    CopilotRateLimitError,
    _default_profile_dir,
)
from app_backend.copilot_engine.service import CopilotEngine, build_models_response

logger = logging.getLogger("MKStudio.CopilotClient")

_SHARED_ENGINE = CopilotEngine()
_SHARED_WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mk-copilot")
_SHARED_CREDENTIALS_LOCK = Lock()
_STAGE_CLIENTS: dict[str, "BuiltinCopilotClient"] = {}
_STAGE_CLIENTS_LOCK = Lock()

_ACCOUNT_RATE_LIMIT_COOLDOWN_SEC = 600.0


def _safe_profile_key(value: str) -> str:
    key = re.sub(r"[^a-zA-Z0-9_.-]+", "-", str(value or "").strip()).strip(".-_")
    return key or "default"


def build_role_copilot_engine(role_name: str, *, timeout_sec: int) -> CopilotEngine:
    safe_role = _safe_profile_key(str(role_name or "other").lower())
    role_root = Path(_default_profile_dir()).parent / "copilot-roles"
    profile_dir = role_root / safe_role
    logger.info(
        "copilot.role_engine.create role=%s timeout=%ss profile=%s",
        safe_role,
        timeout_sec,
        profile_dir,
    )
    return CopilotEngine(
        timeout_sec=float(timeout_sec),
        user_data_dir=str(profile_dir),
    )


def _stage_pool_client(
    stage_pool: dict[str, Any],
    *,
    timeout_sec: int,
    login_email: str,
    login_password: str,
) -> "BuiltinCopilotClient | None":
    if not isinstance(stage_pool, dict):
        return None
    # Only route into the stage-pool registry when the caller explicitly
    # asked for it via ``_mk_stage_pool`` keys. An empty dict (or one with
    # only blank values) means "use my own client/engine" — without this
    # guard every call from streaming_pipeline pool workers got shunted
    # into a shared ``stage--stage`` browser, breaking pool isolation and
    # masking each pool's dedicated profile.
    has_explicit_routing = any(
        str(stage_pool.get(field) or "").strip()
        for field in ("stage", "pool_key", "profile")
    )
    if not has_explicit_routing:
        return None
    stage_key = _safe_profile_key(str(stage_pool.get("stage") or "stage"))
    profile = _safe_profile_key(str(stage_pool.get("profile") or ""))
    pool_key = _safe_profile_key(str(stage_pool.get("pool_key") or stage_key))
    if not pool_key or pool_key == "default":
        return None
    profile_key = f"{stage_key}--{pool_key}--{profile}" if profile != "default" else f"{stage_key}--{pool_key}"
    browser_visible = bool(stage_pool.get("browser_visible"))
    cache_key = f"stage={stage_key}|pool={pool_key}|profile={profile_key}|visible={int(browser_visible)}"
    with _STAGE_CLIENTS_LOCK:
        existing = _STAGE_CLIENTS.get(cache_key)
        if existing is not None:
            return existing
        profile_dir = Path(_default_profile_dir()).parent / "copilot-stage-pools" / profile_key
        client = BuiltinCopilotClient(
            timeout_sec=timeout_sec,
            engine=CopilotEngine(
                timeout_sec=float(timeout_sec),
                user_data_dir=str(profile_dir),
                headless=not browser_visible,
            ),
            login_email=login_email,
            login_password=login_password,
        )
        _STAGE_CLIENTS[cache_key] = client
        logger.info(
            "copilot.stage_pool.client.init stage=%s pool_key=%s visible=%s profile=%s",
            stage_pool.get("stage") or "",
            pool_key,
            browser_visible,
            profile_dir,
        )
        return client


class BuiltinCopilotClient:
    def __init__(
        self,
        *,
        timeout_sec: int = 120,
        engine: CopilotEngine | None = None,
        login_email: str = "",
        login_password: str = "",
    ):
        self.timeout_sec = timeout_sec
        self.engine = engine or _SHARED_ENGINE
        self.engine.timeout_sec = float(timeout_sec)
        self.login_email = login_email
        self.login_password = login_password
        self._worker = (
            _SHARED_WORKER
            if engine is None
            else ThreadPoolExecutor(max_workers=1, thread_name_prefix="mk-copilot-pool")
        )
        self.profile_dir = str(getattr(self.engine._browser(), "user_data_dir", ""))
        self._healthy = True
        self._last_probe_message = "Copilot tích hợp dùng engine nội bộ của MK Studio."
        logger.info(
            "copilot.client.init profile=%s timeout=%ss custom_engine=%s "
            "login_email_set=%s password_set=%s",
            self.profile_dir,
            timeout_sec,
            engine is not None,
            bool(str(login_email or "").strip()),
            bool(login_password),
        )

    @property
    def base_url(self) -> str:
        return "builtin://copilot"

    def get_effective_transport_profile(self) -> str:
        return "builtin_copilot"

    def get_effective_transport_label(self) -> str:
        return "MK Studio Copilot"

    def get_last_probe_message(self) -> str:
        return self._last_probe_message

    def probe_connection(self) -> dict[str, Any]:
        status = self.engine.status()
        ready = bool(status.get("browser_ready"))
        self._last_probe_message = (
            "Copilot browser đã sẵn sàng."
            if ready
            else "Copilot tích hợp đã được cấu hình; browser sẽ khởi động khi gửi request đầu tiên."
        )
        return {
            "ok": True,
            "detected_profile": "builtin_copilot",
            "transport_label": "MK Studio Copilot",
            "message": self._last_probe_message,
            "count": len(self.list_models()),
        }

    def list_models(self) -> list[str]:
        return [str(item["id"]) for item in build_models_response()["data"]]

    def post_json(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        if "chat/completions" not in str(endpoint or ""):
            raise AIProviderError(
                f"Copilot tích hợp chưa hỗ trợ endpoint {endpoint}.",
                error_code="unsupported_endpoint",
                retryable=False,
            )
        request_payload = dict(payload or {})
        stage_pool = request_payload.pop("_mk_stage_pool", None)
        stage_client = _stage_pool_client(
            stage_pool if isinstance(stage_pool, dict) else {},
            timeout_sec=self.timeout_sec,
            login_email=self.login_email,
            login_password=self.login_password,
        )
        if stage_client is not None and stage_client is not self:
            return stage_client.post_json(endpoint, request_payload)
        messages = (
            request_payload.get("messages")
            if isinstance(request_payload.get("messages"), list)
            else []
        )
        logger.info(
            "copilot.request.start profile=%s model=%s messages=%s timeout=%ss stage=%s pool_key=%s",
            self.profile_dir,
            request_payload.get("model") or "copilot",
            len(messages),
            self.timeout_sec,
            stage_pool.get("stage") if isinstance(stage_pool, dict) else "",
            stage_pool.get("pool_key") if isinstance(stage_pool, dict) else "",
        )
        try:
            response = self._run_in_worker(self._complete_chat_sync, request_payload)
            choices = response.get("choices") if isinstance(response, dict) else []
            logger.info(
                "copilot.request.done profile=%s model=%s choices=%s",
                self.profile_dir,
                request_payload.get("model") or "copilot",
                len(choices) if isinstance(choices, list) else 0,
            )
            return response
        except ValueError as exc:
            logger.warning("copilot.request.bad_request profile=%s error=%s", self.profile_dir, exc)
            raise AIProviderError(str(exc), error_code="bad_request", retryable=False) from exc
        except CopilotLoginRequired as exc:
            logger.warning(
                "copilot.request.login_required profile=%s error=%s", self.profile_dir, exc
            )
            raise AIProviderError(str(exc), error_code="login_required", retryable=False) from exc
        except CopilotRateLimitError as exc:
            logger.warning("copilot.request.rate_limit profile=%s error=%s", self.profile_dir, exc)
            raise AIProviderError(
                str(exc), error_code="copilot_rate_limited", retryable=True
            ) from exc
        except CopilotBrowserError as exc:
            logger.warning(
                "copilot.request.browser_error profile=%s error=%s", self.profile_dir, exc
            )
            raise AIProviderError(
                str(exc), error_code="copilot_browser_error", retryable=True
            ) from exc

    def _complete_chat_sync(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.login_email or self.login_password:
            with _SHARED_CREDENTIALS_LOCK:
                browser = self.engine._browser()
                browser.login_email = self.login_email
                browser.login_password = self.login_password
            # Request OUTSIDE lock — cho phép pool client khác start browser song song
        return self.engine.complete_chat_sync(payload)

    def _run_in_worker(self, func, *args):
        return self._worker.submit(func, *args).result()

    def chat_completion(
        self,
        messages: list,
        model: str = "copilot",
        temperature: float = 0.3,
        max_tokens: int = 4000,
        **kwargs,
    ) -> dict[str, Any]:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            **kwargs,
        }
        return self.post_json("/v1/chat/completions", payload)

    def mark_unhealthy(self) -> None:
        self._healthy = False

    def close(self) -> None:
        if self.engine is not _SHARED_ENGINE:
            try:
                self._run_in_worker(self.engine._browser().stop)
            except Exception:
                pass
            self._worker.shutdown(wait=False, cancel_futures=True)


class BuiltinCopilotClientPool:
    def __init__(
        self,
        *,
        pool_size: int,
        timeout_sec: int = 120,
        login_email: str = "",
        login_password: str = "",
        accounts: list[dict] | None = None,
    ):
        self.pool_size = max(1, int(pool_size or 1))
        self.timeout_sec = timeout_sec
        self.login_email = login_email
        self.login_password = login_password
        self._accounts = accounts or []
        self._account_cooldown_until: dict[str, float] = {}
        pool_root = Path(_default_profile_dir()).parent / "copilot-pool"
        self._pool_lock = Lock()
        self._clients: list[BuiltinCopilotClient] = []
        self._available: queue.Queue[BuiltinCopilotClient | None] = queue.Queue()
        self._client_account_emails: list[str] = []

        enabled_accounts = [a for a in self._accounts if a.get("enabled", True)]
        if not enabled_accounts:
            enabled_accounts = [
                {"email": login_email, "password": login_password, "label": "Default"}
            ]

        for index in range(self.pool_size):
            acct = self._pick_account(enabled_accounts, index)
            acct_email = acct.get("email", login_email)
            acct_password = acct.get("password", login_password)

            client = BuiltinCopilotClient(
                timeout_sec=timeout_sec,
                engine=CopilotEngine(
                    timeout_sec=float(timeout_sec),
                    user_data_dir=str(pool_root / f"pool-{index}"),
                ),
                login_email=acct_email,
                login_password=acct_password,
            )
            self._clients.append(client)
            self._available.put(client)
            self._client_account_emails.append(acct_email)
            logger.info(
                "copilot.pool.client.init index=%s profile=pool-%s account=%s",
                index,
                index,
                acct_email,
            )

        self._stopped = False
        self._next_profile_index = self.pool_size
        unique_emails = set(self._client_account_emails)
        self._last_probe_message = (
            f"Copilot Vision pool {self.pool_size} browser, "
            f"{len(unique_emails)} tài khoản ({', '.join(sorted(unique_emails))})"
        )
        logger.info(
            "copilot.pool.init size=%s accounts=%s profiles=%s",
            self.pool_size,
            [a.get("email", "?") for a in enabled_accounts],
            [f"pool-{i}" for i in range(self.pool_size)],
        )

    def _pick_account(self, enabled_accounts: list[dict], index: int) -> dict:
        now = time_mod.monotonic()
        available = []
        for a in enabled_accounts:
            email_key = a.get("email", "").strip().lower()
            cooldown_until = self._account_cooldown_until.get(email_key, 0.0)
            if cooldown_until <= now:
                available.append(a)

        if not available:
            cooldowns = [
                (
                    a.get("email", ""),
                    max(
                        0.0,
                        self._account_cooldown_until.get(a.get("email", "").strip().lower(), 0.0)
                        - now,
                    ),
                )
                for a in enabled_accounts
            ]
            cooldowns.sort(key=lambda x: x[1])
            min_cooldown = cooldowns[0][1] if cooldowns else 0.0
            logger.warning(
                "copilot.pool.all_rate_limited cooldowns=%s min_remaining=%.0fs",
                cooldowns,
                min_cooldown,
            )
            raise AIProviderError(
                f"Tất cả {len(enabled_accounts)} tài khoản Copilot đã bị rate limit. "
                f"Nhẹ nhất còn {min_cooldown:.0f}s. Hãy đợi hoặc thêm tài khoản mới.",
                error_code="copilot_all_rate_limited",
                retryable=True,
            )

        if len(available) >= self.pool_size:
            return available[index % len(available)]
        return random.choice(available)

    @property
    def base_url(self) -> str:
        return "builtin://copilot"

    def get_effective_transport_profile(self) -> str:
        return "builtin_copilot_pool"

    def get_effective_transport_label(self) -> str:
        return f"MK Studio Copilot pool x{self.pool_size}"

    def get_last_probe_message(self) -> str:
        return self._last_probe_message

    def probe_connection(self) -> dict[str, Any]:
        self._last_probe_message = (
            f"Copilot Vision pool sẽ khởi động {self.pool_size} browser khi chạy batch."
        )
        return {
            "ok": True,
            "detected_profile": "builtin_copilot_pool",
            "transport_label": self.get_effective_transport_label(),
            "message": self._last_probe_message,
            "count": len(self.list_models()),
        }

    def list_models(self) -> list[str]:
        return [str(item["id"]) for item in build_models_response()["data"]]

    def post_json(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        client = self._acquire(timeout=self.timeout_sec)
        try:
            logger.info(
                "copilot.pool.acquire profile=%s available=%s",
                client.profile_dir,
                self._available.qsize(),
            )
            return client.post_json(endpoint, payload)
        except AIProviderError as exc:
            if exc.error_code == "copilot_rate_limited":
                client.mark_unhealthy()
                self._mark_account_rate_limited(client.login_email)
            else:
                client.mark_unhealthy()
            raise
        except Exception:
            client.mark_unhealthy()
            raise
        finally:
            self._release(client)

    def _mark_account_rate_limited(self, email: str) -> None:
        email_key = (email or "").strip().lower()
        if not email_key:
            return
        cooldown_until = time_mod.monotonic() + _ACCOUNT_RATE_LIMIT_COOLDOWN_SEC
        self._account_cooldown_until[email_key] = cooldown_until
        logger.warning(
            "copilot.pool.account_rate_limited email=%s cooldown=%.0fs remaining_accounts=%s",
            email_key,
            _ACCOUNT_RATE_LIMIT_COOLDOWN_SEC,
            sum(
                1
                for a in (self._accounts or [])
                if a.get("enabled", True)
                and self._account_cooldown_until.get(a.get("email", "").strip().lower(), 0.0)
                <= time_mod.monotonic()
            ),
        )

    def _acquire(self, timeout: int = 30) -> BuiltinCopilotClient:
        if self._stopped:
            raise AIProviderError(
                "Copilot pool đã dừng.", error_code="pool_stopped", retryable=True
            )
        try:
            client = self._available.get(block=True, timeout=max(1, int(timeout or 30)))
        except queue.Empty as exc:
            raise AIProviderError(
                "Không có Copilot browser rảnh trong thời gian chờ.",
                error_code="copilot_pool_exhausted",
                retryable=True,
            ) from exc
        if client is None:
            raise AIProviderError(
                "Copilot pool đã dừng.", error_code="pool_stopped", retryable=True
            )
        return client

    def _release(self, client: BuiltinCopilotClient) -> None:
        if self._stopped:
            return
        if not client._healthy or not client.engine.is_healthy():
            logger.warning(
                "copilot.pool.rebuild profile=%s healthy=%s engine_healthy=%s",
                client.profile_dir,
                client._healthy,
                client.engine.is_healthy() if hasattr(client.engine, "is_healthy") else "?",
            )
            client.close()
            replacement = self._build_replacement()
            with self._pool_lock:
                self._clients.append(replacement)
            self._available.put(replacement)
        else:
            self._available.put(client)

    def _build_replacement(self) -> BuiltinCopilotClient:
        pool_root = Path(_default_profile_dir()).parent / "copilot-pool"
        with self._pool_lock:
            idx = self._next_profile_index
            self._next_profile_index += 1

        enabled_accounts = [a for a in self._accounts if a.get("enabled", True)]
        if not enabled_accounts:
            enabled_accounts = [{"email": self.login_email, "password": self.login_password}]

        acct = self._pick_account(enabled_accounts, idx)
        acct_email = acct.get("email", self.login_email)
        acct_password = acct.get("password", self.login_password)

        logger.info(
            "copilot.pool.replacement profile=pool-%s account=%s",
            idx,
            acct_email,
        )
        return BuiltinCopilotClient(
            timeout_sec=self.timeout_sec,
            engine=CopilotEngine(
                timeout_sec=float(self.timeout_sec),
                user_data_dir=str(pool_root / f"pool-{idx}"),
            ),
            login_email=acct_email,
            login_password=acct_password,
        )

    def _warm_all(self) -> None:
        for client in list(self._clients):
            try:
                client.engine._browser().start()
            except Exception:
                pass

    def chat_completion(
        self,
        messages: list,
        model: str = "copilot",
        temperature: float = 0.3,
        max_tokens: int = 4000,
        **kwargs,
    ) -> dict[str, Any]:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            **kwargs,
        }
        return self.post_json("/v1/chat/completions", payload)

    def close(self) -> None:
        self._stopped = True
        with self._pool_lock:
            clients = list(self._clients)
        for _ in range(len(clients) + 2):
            try:
                self._available.put(None, block=False)
            except Exception:
                break
        for client in clients:
            client.close()
