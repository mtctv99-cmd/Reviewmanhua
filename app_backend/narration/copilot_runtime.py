"""Copilot rotator + rotating client for the narration agent.

Owns the credential round-robin and lazy browser client construction the
agent uses when a CallProfile picks the ``copilot`` backend (vision fallback
in the new engine). Lifted out of the legacy ``streaming_pipeline`` package
so the agent has no reverse dependency on V->S->W code.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

from app_backend.copilot_engine.client import BuiltinCopilotClient
from app_backend.copilot_engine.service import CopilotEngine
from app_backend.core.ports.ai_ports import AIProviderError

logger = logging.getLogger("MKStudio.Narration.CopilotRuntime")

ACCOUNT_RATE_LIMIT_COOLDOWN_SEC: float = 600.0
ACCOUNT_ERROR_COOLDOWN_SEC: float = 120.0


class AccountRotator:
    """Round-robin selector with cool-downs across multiple Copilot accounts."""

    def __init__(self, accounts: list[dict]) -> None:
        self._accounts: list[dict] = [dict(a) for a in (accounts or [])]
        self._cooldown_until: dict[str, float] = {}
        self._lock = threading.Lock()
        self._round_robin_cursor = 0

    def has_any(self) -> bool:
        return bool(self._accounts)

    def _is_headless_usable(self, account: dict) -> bool:
        return bool(str(account.get("password") or "").strip())

    def _account_key(self, account: dict) -> str:
        return str(account.get("id") or account.get("email") or "").strip().lower()

    def pick_for_pool(self, pool_name: str, *, require_password: bool = False) -> dict | None:
        with self._lock:
            if not self._accounts:
                return None
            now = time.monotonic()
            available = [
                a
                for a in self._accounts
                if self._cooldown_until.get(self._account_key(a), 0.0) <= now
                and (not require_password or self._is_headless_usable(a))
            ]
            if available:
                idx = self._round_robin_cursor % len(available)
                self._round_robin_cursor += 1
                chosen = available[idx]
                logger.info(
                    "narration.account_rotator.pick pool=%s account=%s available=%d/%d",
                    pool_name,
                    chosen.get("email") or chosen.get("id"),
                    len(available),
                    len(self._accounts),
                )
                return chosen
            return None

    def has_fresh(self, *, require_password: bool = False) -> bool:
        now = time.monotonic()
        return any(
            self._cooldown_until.get(self._account_key(a), 0.0) <= now
            and (not require_password or self._is_headless_usable(a))
            for a in self._accounts
        )

    def mark_rate_limited(self, account: dict) -> None:
        with self._lock:
            key = self._account_key(account)
            self._cooldown_until[key] = time.monotonic() + ACCOUNT_RATE_LIMIT_COOLDOWN_SEC
            logger.warning(
                "narration.account_rotator.rate_limited account=%s",
                account.get("email") or account.get("id"),
            )

    def mark_failed(self, account: dict) -> None:
        with self._lock:
            key = self._account_key(account)
            current = self._cooldown_until.get(key, 0.0)
            proposed = time.monotonic() + ACCOUNT_ERROR_COOLDOWN_SEC
            if proposed > current:
                self._cooldown_until[key] = proposed
                logger.warning(
                    "narration.account_rotator.failed account=%s cooldown=%.0fs",
                    account.get("email") or account.get("id"),
                    ACCOUNT_ERROR_COOLDOWN_SEC,
                )


class RotatingCopilotClient:
    """Lazy Copilot browser client that swaps accounts on rate-limit / error."""

    def __init__(
        self,
        *,
        rotator: AccountRotator,
        pool_name: str,
        profile_root: Path,
        pool_profile_name: str = "",
        headless: bool = True,
    ) -> None:
        self._rotator = rotator
        self._pool_name = pool_name
        self._profile_root = profile_root
        self._pool_profile_name = pool_profile_name
        self._headless = headless
        self._active_client: Any = None
        self._active_account: dict | None = None

    def _build_client(self, account: dict) -> Any:
        profile_dir = str(
            self._profile_root / self._pool_name / f"acc_{account.get('id', 'default')[:8]}"
        )
        engine = CopilotEngine(
            timeout_sec=120,
            user_data_dir=profile_dir,
            headless=self._headless,
        )
        return BuiltinCopilotClient(
            engine=engine,
            login_email=account.get("email") or "",
            login_password=account.get("password") or "",
        )

    def _pick_new_client(self, *, require_password: bool = False) -> None:
        account = self._rotator.pick_for_pool(self._pool_name, require_password=require_password)
        if account is None:
            if self._rotator.has_any():
                message = "Tất cả tài khoản Copilot đang tạm không sẵn sàng."
                error_code = "copilot_all_rate_limited"
                if require_password and not any(
                    str(a.get("password") or "").strip() for a in self._rotator._accounts
                ):
                    message = "Không có tài khoản Copilot nào có password để auto-login headless."
                    error_code = "login_required_no_credentials"
                raise AIProviderError(message, error_code=error_code, retryable=True)
            raise RuntimeError(f"No Copilot accounts available for pool {self._pool_name}")
        self._active_account = account
        self._active_client = self._build_client(account)
        logger.info(
            "narration.rotating_client.build pool=%s profile=%s account=%s",
            self._pool_name,
            getattr(self._active_client, "profile", ""),
            account.get("email") or account.get("id"),
        )

    def rotate_on_rate_limit(self) -> None:
        old_account = self._active_account
        if old_account:
            self._rotator.mark_rate_limited(old_account)
        self.close()
        try:
            self._pick_new_client()
        except AIProviderError as exc:
            if exc.error_code != "copilot_all_rate_limited":
                raise
            logger.warning(
                "narration.rotating_client.no_fresh_after_rate_limit pool=%s from=%s",
                self._pool_name,
                (old_account or {}).get("email") or (old_account or {}).get("id"),
            )
            return
        logger.warning(
            "narration.rotating_client.rotated_rate_limit pool=%s from=%s to=%s",
            self._pool_name,
            (old_account or {}).get("email") or (old_account or {}).get("id"),
            (self._active_account or {}).get("email") or (self._active_account or {}).get("id"),
        )

    def rotate_on_error(self, *, require_password: bool = False) -> None:
        old_account = self._active_account
        if old_account:
            self._rotator.mark_failed(old_account)
        self.close()
        self._pick_new_client(require_password=require_password)
        logger.warning(
            "narration.rotating_client.rotated_error pool=%s from=%s to=%s require_password=%s",
            self._pool_name,
            (old_account or {}).get("email") or (old_account or {}).get("id"),
            (self._active_account or {}).get("email") or (self._active_account or {}).get("id"),
            require_password,
        )

    def chat_completion(self, messages: list[dict], **kwargs) -> str:
        if self._active_client is None:
            self._pick_new_client()
        try:
            return self._active_client.chat_completion(messages, **kwargs)
        except AIProviderError as exc:
            if exc.error_code in {"copilot_rate_limited", "http_429"}:
                # Rotate account on rate-limit, then re-raise so ChatRouter
                # can fall back to provider. Next Copilot call uses fresh account.
                self.rotate_on_rate_limit()
                raise
            if exc.error_code == "login_required":
                self.rotate_on_error(require_password=self._headless)
                return self._active_client.chat_completion(messages, **kwargs)
            raise

    def close(self) -> None:
        if self._active_client:
            try:
                self._active_client.close()
            except Exception:
                logger.exception("narration.rotating_client.close_failed pool=%s", self._pool_name)
        self._active_client = None
        self._active_account = None
