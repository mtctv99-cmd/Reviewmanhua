"""StreamingPipelineService — main entry point for the 3-pool streaming narration pipeline.

Orchestrates the V→S→W pipeline across batches of frames, handles resume/cancel
logic, crash recovery, and publishes lifecycle SSE events.

Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 11.3, 11.5
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app_backend.adapters.ai.openai_compatible_adapter import AIProviderError
from app_backend.copilot_engine.client import BuiltinCopilotClient
from app_backend.copilot_engine.service import CopilotEngine
from app_backend.core.settings import Settings
from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.context import ContextManager
from app_backend.streaming_pipeline.events import (
    PIPELINE_CANCELLED,
    PIPELINE_COMPLETED,
    PIPELINE_FAILED,
    PIPELINE_RESUMED,
    pipeline_cancelled_payload,
    pipeline_completed_payload,
    pipeline_failed_payload,
    pipeline_resumed_payload,
)
from app_backend.streaming_pipeline.models import (
    PipelineProgress,
    StreamingPipelineSettings,
)
from app_backend.streaming_pipeline.orchestrator import BatchOrchestrator
from app_backend.streaming_pipeline.pools.summary import SummaryPoolWorker
from app_backend.streaming_pipeline.pools.vision import VisionPoolWorker
from app_backend.streaming_pipeline.pools.writer import WriterPoolWorker
from app_backend.streaming_pipeline.settings import load_streaming_pipeline_settings

logger = logging.getLogger(__name__)

# Cooldown after a Copilot account hits ``copilot_rate_limited``. Mirrors
# the single-pool default in ``BuiltinCopilotClientPool`` so the streaming
# pipeline behaves the same way users already expect.
_ACCOUNT_RATE_LIMIT_COOLDOWN_SEC: float = 600.0


class _AccountRotator:
    """Per-run book-keeping that picks Copilot accounts for the 3 pools.

    Each Copilot account has its own cookie/profile dir; the streaming
    pipeline rotates V/S/W across the configured account list so a single
    rate-limited account doesn't block the whole run. Cooldowns are
    tracked here in memory: when a pool reports ``copilot_rate_limited``,
    the rotator marks that account unavailable for ~10 min and the next
    ``pick_for_pool`` call returns a different one. If every account is
    on cooldown the pool worker re-raises so the orchestrator stops the
    run rather than spinning.
    """

    def __init__(self, accounts: list[dict]) -> None:
        # Snapshot the configured accounts at run start. Each entry keeps
        # ``id``, ``email``, ``password`` (we treat blank password as
        # "interactive login already done in this profile").
        self._accounts: list[dict] = [dict(a) for a in (accounts or [])]
        self._cooldown_until: dict[str, float] = {}
        self._lock = threading.Lock()
        self._round_robin_cursor = 0

    def has_any(self) -> bool:
        return bool(self._accounts)

    def _account_key(self, account: dict) -> str:
        return str(account.get("id") or account.get("email") or "").strip().lower()

    def pick_for_pool(self, pool_name: str) -> dict | None:
        """Return the next available account for ``pool_name`` or None.

        ``None`` is returned only when no accounts are configured at all.
        When some accounts are on cooldown, we skip them; if every
        configured account is on cooldown we return the soonest-available
        one — the call will likely fail with rate-limited again, and the
        orchestrator will surface the error instead of spinning here.
        """
        with self._lock:
            if not self._accounts:
                return None
            now = time.monotonic()
            available = [
                a
                for a in self._accounts
                if self._cooldown_until.get(self._account_key(a), 0.0) <= now
            ]
            if available:
                # Round-robin across available accounts so V/S/W in one
                # run land on different accounts when multiple are free.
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
            # All on cooldown — pick the soonest one and let the call
            # surface its own error.
            soonest = min(
                self._accounts,
                key=lambda a: self._cooldown_until.get(self._account_key(a), 0.0),
            )
            remaining = max(
                0.0,
                self._cooldown_until.get(self._account_key(soonest), 0.0) - now,
            )
            logger.warning(
                "streaming.account_rotator.all_cooldown pool=%s soonest=%s remaining=%.0fs",
                pool_name,
                soonest.get("email") or soonest.get("id"),
                remaining,
            )
            return soonest

    def mark_rate_limited(self, account: dict | None) -> None:
        """Put ``account`` on cooldown so subsequent picks skip it."""
        if not account:
            return
        key = self._account_key(account)
        if not key:
            return
        with self._lock:
            self._cooldown_until[key] = (
                time.monotonic() + _ACCOUNT_RATE_LIMIT_COOLDOWN_SEC
            )
        logger.warning(
            "streaming.account_rotator.cooldown account=%s seconds=%d",
            account.get("email") or account.get("id"),
            int(_ACCOUNT_RATE_LIMIT_COOLDOWN_SEC),
        )


class _RotatingCopilotClient:
    """Pool-facing wrapper that swaps to a fresh account on rate-limit.

    Pool workers (Vision/Summary/Writer) call ``chat_completion`` exactly
    like a normal ``BuiltinCopilotClient``. On the first
    ``copilot_rate_limited`` for the active account, we mark that account
    as cooled-down on the rotator, build a new ``BuiltinCopilotClient``
    with the next available account, and retry the call once. If the
    next account also fails (or no other account exists) we re-raise so
    the pool's own retry/backoff machinery takes over.
    """

    def __init__(
        self,
        rotator: _AccountRotator,
        pool_name: str,
        profile_root: Path,
        pool_profile_name: str,
        timeout_sec: float = 120.0,
    ) -> None:
        self._rotator = rotator
        self._pool_name = pool_name
        self._profile_root = profile_root
        self._pool_profile_name = pool_profile_name
        self._timeout_sec = timeout_sec
        self._active_account: dict | None = None
        self._active_client: BuiltinCopilotClient | None = None
        self._owned_clients: list[BuiltinCopilotClient] = []

    def _build_client(self, account: dict | None) -> BuiltinCopilotClient:
        account_id = (account or {}).get("id") or "default"
        profile_dir = str(
            self._profile_root / self._pool_profile_name / account_id
        )
        engine = CopilotEngine(
            timeout_sec=self._timeout_sec,
            user_data_dir=profile_dir,
            headless=False,
        )
        client = BuiltinCopilotClient(
            engine=engine,
            login_email=str((account or {}).get("email") or ""),
            login_password=str((account or {}).get("password") or ""),
        )
        self._owned_clients.append(client)
        logger.info(
            "streaming.rotating_client.build pool=%s profile=%s account=%s",
            self._pool_name,
            profile_dir,
            (account or {}).get("email") or "<none>",
        )
        return client

    def _ensure_active(self) -> tuple[BuiltinCopilotClient, dict | None]:
        if self._active_client is None:
            account = self._rotator.pick_for_pool(self._pool_name)
            self._active_account = account
            self._active_client = self._build_client(account)
        return self._active_client, self._active_account

    def chat_completion(self, messages: list, **kwargs: Any) -> dict[str, Any]:
        client, account = self._ensure_active()
        try:
            return client.chat_completion(messages, **kwargs)
        except AIProviderError as exc:
            if exc.error_code != "copilot_rate_limited":
                raise
            # Account hit limit — cool it down, swap, retry once.
            self._rotator.mark_rate_limited(account)
            next_account = self._rotator.pick_for_pool(self._pool_name)
            if not next_account or next_account is account:
                raise
            logger.info(
                "streaming.rotating_client.swap pool=%s from=%s to=%s",
                self._pool_name,
                (account or {}).get("email") or "<none>",
                next_account.get("email") or next_account.get("id"),
            )
            self._active_account = next_account
            self._active_client = self._build_client(next_account)
            return self._active_client.chat_completion(messages, **kwargs)

    def close(self) -> None:
        for client in self._owned_clients:
            try:
                client.close()
            except Exception:
                logger.exception(
                    "streaming.rotating_client.close_failed pool=%s", self._pool_name
                )
        self._owned_clients.clear()
        self._active_client = None
        self._active_account = None


class StreamingPipelineService:
    """Main service for the streaming 3-pool narration pipeline.

    Registered in ServiceContainer alongside the existing PipelineService.
    Exposes run_batch/run_frame with a compatible interface for transparent routing.
    """

    def __init__(
        self,
        project_service: Any,
        event_hub: EventHub,
    ) -> None:
        self._project_service = project_service
        self._event_hub = event_hub

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_project_dir(self) -> Path:
        """Derive the project directory from the project service's file_path."""
        file_path = self._project_service.manager.file_path
        if not file_path:
            raise RuntimeError(
                "No project is currently open. Open or create a project first."
            )
        return Path(os.path.dirname(os.path.abspath(file_path)))

    def _load_settings(self, project_dir: Path) -> StreamingPipelineSettings:
        """Load and validate streaming pipeline settings for the project."""
        return load_streaming_pipeline_settings(project_dir)

    def _create_orchestrator(
        self,
        project_dir: Path,
        settings: StreamingPipelineSettings,
    ) -> tuple[BatchOrchestrator, ContextManager, list[Any]]:
        """Create the BatchOrchestrator and ContextManager for a pipeline run.

        Returns the orchestrator, context manager, and the list of
        owned clients so the caller can close them in a finally block.
        Each client is a ``_RotatingCopilotClient`` that swaps to a
        fresh Copilot account on rate-limit, sharing one rotator across
        the 3 pools so cooldowns are global per-run.
        """
        context_manager = ContextManager(project_dir)
        pool_profiles_root = project_dir / ".narration_pipeline" / "profiles"

        accounts = Settings.load_copilot_accounts()
        # Even with zero configured accounts the rotator is still
        # safe to use — ``pick_for_pool`` returns None and the wrapper
        # falls back to a profile-only client without auto-login.
        rotator = _AccountRotator(accounts)

        vision_client = _RotatingCopilotClient(
            rotator=rotator,
            pool_name="vision",
            profile_root=pool_profiles_root,
            pool_profile_name=settings.pools["vision"].browser_profile,
        )
        summary_client = _RotatingCopilotClient(
            rotator=rotator,
            pool_name="summary",
            profile_root=pool_profiles_root,
            pool_profile_name=settings.pools["summary"].browser_profile,
        )
        writer_client = _RotatingCopilotClient(
            rotator=rotator,
            pool_name="writer",
            profile_root=pool_profiles_root,
            pool_profile_name=settings.pools["writer"].browser_profile,
        )

        vision_worker = VisionPoolWorker(
            copilot_client=vision_client,
            event_hub=self._event_hub,
            pool_name="vision",
        )
        summary_worker = SummaryPoolWorker(
            copilot_client=summary_client,
            event_hub=self._event_hub,
            pool_name="summary",
        )
        writer_worker = WriterPoolWorker(
            copilot_client=writer_client,
            event_hub=self._event_hub,
            pool_name="writer",
        )

        orchestrator = BatchOrchestrator(
            context_manager=context_manager,
            vision_worker=vision_worker,
            summary_worker=summary_worker,
            writer_worker=writer_worker,
            event_hub=self._event_hub,
            settings=settings,
        )

        return orchestrator, context_manager, [vision_client, summary_client, writer_client]

    @staticmethod
    def _close_clients(clients: list[Any]) -> None:
        """Close all owned copilot clients, swallowing per-client errors."""
        for client in clients:
            try:
                client.close()
            except Exception:
                logger.exception("service.close_client.failed")

    def _get_frames(self, start_frame_index: int = 0) -> list[dict]:
        """Get frames from the project service, starting from start_frame_index."""
        all_frames = self._project_service.list_frames()
        if start_frame_index > 0:
            all_frames = all_frames[start_frame_index:]
        return all_frames

    def _determine_resume_point(
        self,
        context_manager: ContextManager,
        settings: StreamingPipelineSettings,
        total_frames: int,
    ) -> int:
        """Determine the batch index to resume from based on pipeline_progress.json.

        Resume logic:
        - If no progress file exists: start from batch 0
        - If status is "completed": start from batch 0 (re-run, unless force skips this)
        - If status is "running" (crash recovery): resume from last_completed_batch + 1
        - If status is "cancelled" or "paused": resume from last_completed_batch + 1

        Returns:
            The batch index to resume from.
        """
        progress = context_manager.read_progress()
        if progress is None:
            return 0

        if progress.status == "completed":
            # Already completed — caller should check force flag
            return 0

        # For running (crash), cancelled, paused, or failed: resume from next batch
        last_completed = progress.last_completed_batch_index
        if last_completed < 0:
            return 0

        return last_completed + 1

    def _handle_crash_recovery(
        self,
        context_manager: ContextManager,
        progress: PipelineProgress | None,
    ) -> None:
        """Handle crash recovery: discard batch_local.json if status was 'running'.

        If the previous run crashed (status == "running"), batch_local.json may be
        corrupt or incomplete. Discard it so Pool_V re-runs for the incomplete batch.
        """
        if progress is not None and progress.status == "running":
            logger.info(
                "service.crash_recovery: discarding batch_local.json (previous status=running)"
            )
            context_manager.reset_batch_local()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def run_batch(
        self,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Callable[[int, int, str], Any] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        start_frame_index: int = 0,
    ) -> dict:
        """Main entry point: run the streaming pipeline on all frames in batches.

        Args:
            force: If True, ignore previous progress and start from the beginning.
            dry_run: If True, validate setup without actually running the pipeline.
            on_progress: Callback(batch_index, total_batches, status) for progress.
            cancel_check: Callable returning True if pipeline should be cancelled.
            start_frame_index: Frame index to start processing from.

        Returns:
            Dict with pipeline results including narration texts and metadata.
        """
        project_dir = self._get_project_dir()
        settings = self._load_settings(project_dir)
        orchestrator, context_manager, owned_clients = self._create_orchestrator(
            project_dir, settings
        )

        try:
            # Get frames to process
            frames = self._get_frames(start_frame_index)
            if not frames:
                return {
                    "narrations": [],
                    "total_frames": 0,
                    "total_batches": 0,
                    "status": "completed",
                }

            total_frames = len(frames)
            total_batches = (total_frames + settings.batch_size - 1) // settings.batch_size

            # Determine resume point
            resume_from_batch = 0
            if not force:
                progress = context_manager.read_progress()
                # Handle crash recovery
                self._handle_crash_recovery(context_manager, progress)
                resume_from_batch = self._determine_resume_point(
                    context_manager, settings, total_frames
                )
                # If already completed and not force, return early
                if progress is not None and progress.status == "completed":
                    logger.info("service.run_batch: already completed, use force=True to re-run")
                    return {
                        "narrations": [],
                        "total_frames": total_frames,
                        "total_batches": total_batches,
                        "status": "already_completed",
                    }

            if dry_run:
                return {
                    "narrations": [],
                    "total_frames": total_frames,
                    "total_batches": total_batches,
                    "resume_from_batch": resume_from_batch,
                    "status": "dry_run",
                }

            # Publish resume event if resuming from a non-zero batch
            if resume_from_batch > 0:
                await self._event_hub.publish(
                    PIPELINE_RESUMED,
                    pipeline_resumed_payload(batch_index=resume_from_batch),
                )

            # Write initial progress
            start_time = time.time()
            initial_progress = PipelineProgress(
                last_completed_batch_index=resume_from_batch - 1,
                total_batches=total_batches,
                total_frames=total_frames,
                status="running",
                last_updated=datetime.now(timezone.utc).isoformat(),
            )
            context_manager.write_progress(initial_progress)

            # Run the orchestrator
            try:
                narrations = await orchestrator.run_all_batches(
                    frames=frames,
                    on_progress=on_progress,
                    cancel_check=cancel_check,
                    resume_from_batch=resume_from_batch,
                )
            except Exception as exc:
                duration_seconds = time.time() - start_time
                progress_state = context_manager.read_progress()
                last_completed_batch = (
                    progress_state.last_completed_batch_index
                    if progress_state
                    else resume_from_batch - 1
                )
                failed_progress = PipelineProgress(
                    last_completed_batch_index=last_completed_batch,
                    total_batches=total_batches,
                    total_frames=total_frames,
                    status="failed",
                    last_updated=datetime.now(timezone.utc).isoformat(),
                )
                context_manager.write_progress(failed_progress)
                await self._event_hub.publish(
                    PIPELINE_FAILED,
                    pipeline_failed_payload(
                        error=str(exc),
                        last_completed_batch_index=last_completed_batch,
                        total_batches=total_batches,
                    ),
                )
                logger.exception("service.run_batch.failed: %s", str(exc))
                return {
                    "narrations": [],
                    "total_frames": total_frames,
                    "total_batches": total_batches,
                    "status": "failed",
                    "error": str(exc),
                    "duration_seconds": duration_seconds,
                }

            # Determine final status
            duration_seconds = time.time() - start_time
            cancelled = cancel_check() if cancel_check else False

            if cancelled:
                # On cancel: preserve permanent.json and narration.json (already persisted by pools)
                # Update progress to cancelled
                progress_state = context_manager.read_progress()
                last_completed_batch = (
                    progress_state.last_completed_batch_index
                    if progress_state
                    else -1
                )
                cancelled_progress = PipelineProgress(
                    last_completed_batch_index=last_completed_batch,
                    total_batches=total_batches,
                    total_frames=total_frames,
                    status="cancelled",
                    last_updated=datetime.now(timezone.utc).isoformat(),
                )
                context_manager.write_progress(cancelled_progress)

                # Publish cancelled event. Pool_W appends "" for frames that
                # failed extraction or writer validation, so we count only
                # non-empty narrations to find the genuinely completed
                # frame index.
                completed_count = sum(1 for n in narrations if n)
                last_completed_frame = (
                    start_frame_index + completed_count - 1
                    if completed_count > 0
                    else -1
                )
                await self._event_hub.publish(
                    PIPELINE_CANCELLED,
                    pipeline_cancelled_payload(
                        last_completed_frame_index=last_completed_frame,
                        last_completed_batch_index=last_completed_batch,
                    ),
                )

                return {
                    "narrations": narrations,
                    "total_frames": total_frames,
                    "total_batches": total_batches,
                    "status": "cancelled",
                    "duration_seconds": duration_seconds,
                }

            # Pipeline completed successfully
            completed_progress = PipelineProgress(
                last_completed_batch_index=total_batches - 1,
                total_batches=total_batches,
                total_frames=total_frames,
                status="completed",
                last_updated=datetime.now(timezone.utc).isoformat(),
            )
            context_manager.write_progress(completed_progress)

            # Publish completed event
            await self._event_hub.publish(
                PIPELINE_COMPLETED,
                pipeline_completed_payload(
                    total_frames_processed=len(narrations),
                    total_batches=total_batches,
                    total_duration_seconds=round(duration_seconds, 2),
                    failed_frames=[],  # TODO: collect from orchestrator
                ),
            )

            return {
                "narrations": narrations,
                "total_frames": total_frames,
                "total_batches": total_batches,
                "status": "completed",
                "duration_seconds": duration_seconds,
            }
        finally:
            self._close_clients(owned_clients)

    async def run_frame(
        self,
        frame_index: int,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Callable[[int, int, str], Any] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict:
        """Process a single frame through V→S→W.

        Creates a batch of size 1 containing just the specified frame.

        Args:
            frame_index: The index of the frame to process.
            force: If True, process even if already completed.
            dry_run: If True, validate setup without running.
            on_progress: Progress callback.
            cancel_check: Cancellation check callable.

        Returns:
            Dict with the narration result for the single frame.
        """
        project_dir = self._get_project_dir()
        settings = self._load_settings(project_dir)
        orchestrator, context_manager, owned_clients = self._create_orchestrator(
            project_dir, settings
        )

        try:
            # Get the specific frame
            frame = self._project_service.get_frame(frame_index)
            if frame is None:
                raise ValueError(f"Frame {frame_index} not found in project.")

            if dry_run:
                return {
                    "narrations": [],
                    "frame_index": frame_index,
                    "status": "dry_run",
                }

            # Process as a single-frame batch
            start_time = time.time()
            try:
                narrations = await orchestrator.run_all_batches(
                    frames=[frame],
                    on_progress=on_progress,
                    cancel_check=cancel_check,
                    resume_from_batch=0,
                    update_progress=False,
                )
            except Exception as exc:
                duration_seconds = time.time() - start_time
                logger.exception("service.run_frame.failed: %s", str(exc))
                return {
                    "narrations": [],
                    "frame_index": frame_index,
                    "status": "failed",
                    "error": str(exc),
                    "duration_seconds": duration_seconds,
                }

            duration_seconds = time.time() - start_time
            cancelled = cancel_check() if cancel_check else False

            if cancelled:
                return {
                    "narrations": narrations,
                    "frame_index": frame_index,
                    "status": "cancelled",
                    "duration_seconds": duration_seconds,
                }

            return {
                "narrations": narrations,
                "frame_index": frame_index,
                "status": "completed",
                "duration_seconds": duration_seconds,
            }
        finally:
            self._close_clients(owned_clients)

    def validate_ai_runtime_ready(self) -> None:
        """Check that browser profiles for all 3 pools are available.

        Validates that the copilot engine can be initialized for each pool's
        configured browser profile. Raises RuntimeError if any pool is not ready.
        """
        project_dir = self._get_project_dir()
        settings = self._load_settings(project_dir)

        missing_profiles: list[str] = []

        for pool_name, pool_config in settings.pools.items():
            profile_name = pool_config.browser_profile
            if not profile_name:
                missing_profiles.append(
                    f"{pool_name}: no browser_profile configured"
                )
                continue

            # The profile directory doesn't need to exist yet (it will be created
            # on first use), but we validate the configuration is present
            if not profile_name.strip():
                missing_profiles.append(
                    f"{pool_name}: browser_profile is empty"
                )

        if missing_profiles:
            raise RuntimeError(
                "AI runtime not ready. Missing browser profiles:\n"
                + "\n".join(f"  - {m}" for m in missing_profiles)
            )

        logger.info(
            "service.validate_ai_runtime_ready: all pools configured — %s",
            ", ".join(
                f"{name}={cfg.browser_profile}"
                for name, cfg in settings.pools.items()
            ),
        )
