"""StreamingPipelineService — Vision + Summarize + Compose pipeline."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from app_backend.copilot_engine.client import BuiltinCopilotClient
from app_backend.copilot_engine.service import CopilotEngine
from app_backend.core.ports.ai_ports import AIProviderError
from app_backend.core.settings import Settings
from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.context import ContextManager
from app_backend.streaming_pipeline.models import StreamingPipelineSettings
from app_backend.streaming_pipeline.orchestrator import BatchOrchestrator
from app_backend.streaming_pipeline.pools.base import PoolPausedError
from app_backend.streaming_pipeline.pools.summary import SummaryPoolWorker
from app_backend.streaming_pipeline.pools.vision import VisionPoolWorker
from app_backend.streaming_pipeline.pools.writer import WriterPoolWorker
from app_backend.streaming_pipeline.settings import load_streaming_pipeline_settings
from app_backend.streaming_pipeline.story_context_bridge import (
    apply_story_context_seed,
    load_story_context_seed,
)

logger = logging.getLogger(__name__)

_ACCOUNT_RATE_LIMIT_COOLDOWN_SEC: float = 600.0
_ACCOUNT_ERROR_COOLDOWN_SEC: float = 120.0


class _AccountRotator:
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
                    "streaming.account_rotator.pick pool=%s account=%s available=%d/%d",
                    pool_name,
                    chosen.get("email") or chosen.get("id"),
                    len(available),
                    len(self._accounts),
                )
                return chosen
            return None

    def has_fresh(self, *, require_password: bool = False) -> bool:
        """True if at least one matching account is off cooldown."""
        now = time.monotonic()
        return any(
            self._cooldown_until.get(self._account_key(a), 0.0) <= now
            and (not require_password or self._is_headless_usable(a))
            for a in self._accounts
        )

    def mark_rate_limited(self, account: dict) -> None:
        with self._lock:
            key = self._account_key(account)
            self._cooldown_until[key] = time.monotonic() + _ACCOUNT_RATE_LIMIT_COOLDOWN_SEC
            logger.warning(
                "streaming.account_rotator.rate_limited account=%s",
                account.get("email") or account.get("id"),
            )

    def mark_failed(self, account: dict) -> None:
        """Mark account as failed (non-rate-limit). Shorter cooldown."""
        with self._lock:
            key = self._account_key(account)
            current = self._cooldown_until.get(key, 0.0)
            proposed = time.monotonic() + _ACCOUNT_ERROR_COOLDOWN_SEC
            if proposed > current:
                self._cooldown_until[key] = proposed
                logger.warning(
                    "streaming.account_rotator.failed account=%s cooldown=%.0fs",
                    account.get("email") or account.get("id"),
                    _ACCOUNT_ERROR_COOLDOWN_SEC,
                )


class _RotatingCopilotClient:
    def __init__(
        self,
        *,
        rotator: _AccountRotator,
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
            "streaming.rotating_client.build pool=%s profile=%s account=%s",
            self._pool_name,
            getattr(self._active_client, "profile", ""),
            account.get("email") or account.get("id"),
        )

    def rotate_on_rate_limit(self) -> None:
        """Mark current account rate-limited and switch to a fresh one if available."""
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
                "streaming.rotating_client.no_fresh_after_rate_limit pool=%s from=%s",
                self._pool_name,
                (old_account or {}).get("email") or (old_account or {}).get("id"),
            )
            return
        logger.warning(
            "streaming.rotating_client.rotated_rate_limit pool=%s from=%s to=%s",
            self._pool_name,
            (old_account or {}).get("email") or (old_account or {}).get("id"),
            (self._active_account or {}).get("email") or (self._active_account or {}).get("id"),
        )

    def rotate_on_error(self, *, require_password: bool = False) -> None:
        """Mark current account failed (non-rate-limit) and switch."""
        old_account = self._active_account
        if old_account:
            self._rotator.mark_failed(old_account)
        self.close()
        self._pick_new_client(require_password=require_password)
        logger.warning(
            "streaming.rotating_client.rotated_error pool=%s from=%s to=%s require_password=%s",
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
            if exc.error_code != "login_required":
                raise
            self.rotate_on_error(require_password=self._headless)
            return self._active_client.chat_completion(messages, **kwargs)

    def close(self) -> None:
        if self._active_client:
            try:
                self._active_client.close()
            except Exception:
                logger.exception("streaming.rotating_client.close_failed pool=%s", self._pool_name)
        self._active_client = None
        self._active_account = None


class StreamingPipelineService:
    def __init__(self, project_service: Any, event_hub: EventHub) -> None:
        self._project_service = project_service
        self._event_hub = event_hub
        self._narrative_state: dict[str, Any] = {}

    def _get_project_dir(self) -> Path:
        file_path = self._project_service.manager.file_path
        if not file_path:
            raise RuntimeError("No project file path set.")
        return Path(file_path).resolve().parent

    def _load_settings(self, project_dir: Path) -> StreamingPipelineSettings:
        return load_streaming_pipeline_settings(project_dir)

    def _get_frames(self, start_frame_index: int = 0) -> list[dict]:
        all_frames = self._project_service.list_frames()
        if start_frame_index > 0:
            all_frames = all_frames[start_frame_index:]
        return all_frames

    def validate_ai_runtime_ready(self) -> None:
        settings = self._load_settings(self._get_project_dir())
        accounts = Settings.load_copilot_accounts()
        rotator = _AccountRotator(accounts)
        vision_profile = settings.pools.get("vision")
        if vision_profile is None or not vision_profile.browser_profile:
            raise RuntimeError(
                "Vision pool config missing — cần cấu hình Copilot profile cho pool vision."
            )
        vision_account = rotator.pick_for_pool("vision")
        if vision_account is None:
            raise RuntimeError("Không có Copilot account nào được cấu hình.")
        logger.info(
            "service.validate_ai_runtime_ready: vision=pool_v account=%s",
            vision_account.get("email") or vision_account.get("id"),
        )

    def _headless_enabled(self) -> bool:
        return os.environ.get("MK_STUDIO_COPILOT_HEADLESS", "1").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

    def _build_pool_client(
        self,
        *,
        rotator: _AccountRotator,
        pool_name: str,
        project_dir: Path,
        settings: StreamingPipelineSettings,
    ) -> _RotatingCopilotClient:
        pool_profiles_root = project_dir / ".narration_pipeline" / "profiles"
        pool_config = settings.pools[pool_name]
        return _RotatingCopilotClient(
            rotator=rotator,
            pool_name=pool_name,
            profile_root=pool_profiles_root,
            pool_profile_name=pool_config.browser_profile,
            headless=self._headless_enabled(),
        )

    def _create_orchestrator(
        self,
        *,
        project_dir: Path,
        settings: StreamingPipelineSettings,
    ) -> tuple[BatchOrchestrator, list[_RotatingCopilotClient]]:
        accounts = Settings.load_copilot_accounts()
        rotator = _AccountRotator(accounts)
        vision_client = self._build_pool_client(
            rotator=rotator,
            pool_name="vision",
            project_dir=project_dir,
            settings=settings,
        )
        summary_client = self._build_pool_client(
            rotator=rotator,
            pool_name="summary",
            project_dir=project_dir,
            settings=settings,
        )
        writer_client = self._build_pool_client(
            rotator=rotator,
            pool_name="writer",
            project_dir=project_dir,
            settings=settings,
        )
        orchestrator = BatchOrchestrator(
            context_manager=ContextManager(project_dir),
            vision_worker=VisionPoolWorker(
                copilot_client=vision_client,
                event_hub=self._event_hub,
                pool_name="vision",
            ),
            summary_worker=SummaryPoolWorker(
                copilot_client=summary_client,
                event_hub=self._event_hub,
                pool_name="summary",
            ),
            writer_worker=WriterPoolWorker(
                copilot_client=writer_client,
                event_hub=self._event_hub,
                pool_name="writer",
            ),
            event_hub=self._event_hub,
            settings=settings,
        )
        return orchestrator, [vision_client, summary_client, writer_client]

    def _inject_story_context(self, project_dir: Path) -> None:
        """Seed streaming context from the project-level Story Memory binding."""
        seed = load_story_context_seed(self._project_service)
        if seed is None:
            return
        context_manager = ContextManager(project_dir)
        current = context_manager.read_permanent()
        seeded = apply_story_context_seed(current, seed)
        context_manager.write_permanent(seeded, writer="pool_s")
        logger.info(
            "streaming.story_context_seed.injected story_id=%s characters=%d memory=%d lore=%d",
            seed.story_id,
            len(seed.characters),
            len(seed.story_memory),
            len(seed.story_lore),
        )

    async def run_batch(
        self,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Any | None = None,
        cancel_check: Any | None = None,
        start_frame_index: int = 0,
        continue_review: bool = False,
        job_id: str | None = None,
    ) -> dict:
        project_dir = self._get_project_dir()
        settings = self._load_settings(project_dir)
        frames = self._get_frames(start_frame_index)
        if not frames:
            return {"status": "completed", "total_frames": 0, "narrations": []}
        if dry_run:
            return {"status": "dry_run", "total_frames": len(frames), "narrations": []}
        full_rerun_from_start = force and start_frame_index == 0
        if full_rerun_from_start and hasattr(self._project_service, "clear_generated_frame_texts"):
            self._project_service.clear_generated_frame_texts(0)

        self._inject_story_context(project_dir)
        orchestrator, clients = self._create_orchestrator(
            project_dir=project_dir,
            settings=settings,
        )
        try:
            if full_rerun_from_start:
                orchestrator._context_manager.reset_narration()
            try:
                narrations = await orchestrator.run_all_batches(
                    frames=frames,
                    on_progress=on_progress,
                    cancel_check=cancel_check,
                    resume_from_batch=0,
                    update_progress=True,
                    job_id=job_id,
                )
            except PoolPausedError as exc:
                return {
                    "status": "paused",
                    "reason": "all_rate_limited",
                    "message": str(exc),
                    "total_frames": len(frames),
                    "narrations": [],
                }
            if len(narrations) != len(frames):
                raise RuntimeError(f"Pipeline returned {len(narrations)}/{len(frames)} narrations")
            if hasattr(self._project_service, "save_generated_frame_text"):
                for frame, narration in zip(frames, narrations):
                    self._project_service.save_generated_frame_text(
                        int(frame.get("index", 0)),
                        narration,
                    )
            return {
                "status": "completed",
                "total_frames": len(frames),
                "narrations": narrations,
            }
        finally:
            for client in clients:
                client.close()

    async def run_frame(
        self,
        frame_index: int,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Any | None = None,
        cancel_check: Any | None = None,
        job_id: str | None = None,
    ) -> dict:
        """Process a single frame through the V→S→W orchestrator."""
        project_dir = self._get_project_dir()
        settings = self._load_settings(project_dir)
        frames = self._get_frames(0)
        frame = next((f for f in frames if int(f.get("index", -1)) == frame_index), None)
        if frame is None and 0 <= frame_index < len(frames):
            frame = frames[frame_index]
        if frame is None:
            return {"status": "completed", "total_frames": 0, "narrations": []}
        if dry_run:
            return {"status": "dry_run", "total_frames": 1, "narrations": []}

        self._inject_story_context(project_dir)
        orchestrator, clients = self._create_orchestrator(
            project_dir=project_dir,
            settings=settings,
        )
        try:
            try:
                narrations = await orchestrator.run_all_batches(
                    frames=[frame],
                    on_progress=on_progress,
                    cancel_check=cancel_check,
                    resume_from_batch=0,
                    update_progress=False,
                    job_id=job_id,
                )
            except PoolPausedError as exc:
                return {
                    "status": "paused",
                    "reason": "all_rate_limited",
                    "message": str(exc),
                    "total_frames": 1,
                    "narrations": [],
                }
            if len(narrations) != 1:
                raise RuntimeError(f"Pipeline returned {len(narrations)}/1 narrations")
            if hasattr(self._project_service, "save_generated_frame_text"):
                self._project_service.save_generated_frame_text(
                    int(frame.get("index", frame_index)),
                    narrations[0],
                )
            return {
                "status": "completed",
                "total_frames": 1,
                "narrations": narrations,
            }
        finally:
            for client in clients:
                client.close()
