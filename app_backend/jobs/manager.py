from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app_backend.events.hub import EventHub
from app_backend.jobs.models import Job, utc_now
from app_backend.services.project_service import ProjectService


class JobManager:
    _ACTIVE_STATUSES = {"queued", "pending", "running", "stopping"}
    _PIPELINE_JOB_TYPES = {"pipeline.run-frame", "pipeline.run-batch"}
    _PROGRESS_PUBLISH_INTERVAL_SEC = 1.0

    @staticmethod
    def _coerce_bool(value: Any, default: bool = False) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"1", "true", "yes", "y", "on"}:
                return True
            if normalized in {"0", "false", "no", "n", "off", ""}:
                return False
        return default

    @staticmethod
    def _coerce_int(value: Any, default: int = 0) -> int:
        try:
            if value is None or value == "":
                return default
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _summarize_result_for_log(result: Any) -> Any:
        if not isinstance(result, dict):
            return result

        summarized: dict[str, Any] = {}
        for key in ("status", "error", "message", "provider_blocked"):
            if key in result:
                summarized[key] = result.get(key)
        if isinstance(result.get("summary"), dict):
            summarized["summary"] = result.get("summary")
        if isinstance(result.get("results"), list):
            summarized["results_count"] = len(result.get("results") or [])

        runtime_state = result.get("agent_runtime_state")
        if isinstance(runtime_state, dict):
            runtime_summary: dict[str, Any] = {}
            for key in ("updated_at", "provider_blocked", "provider_blocked_message"):
                if key in runtime_state:
                    runtime_summary[key] = runtime_state.get(key)
            registry = runtime_state.get("character_registry")
            if isinstance(registry, dict):
                runtime_summary["character_registry"] = {
                    key: registry.get(key)
                    for key in (
                        "error_code",
                        "provider_blocked",
                        "provider_blocked_message",
                        "attempt",
                        "total_unique_characters",
                        "registry_confidence",
                    )
                    if key in registry
                }
            if runtime_summary:
                summarized["agent_runtime_state"] = runtime_summary

        return summarized or {
            "status": result.get("status"),
            "keys": sorted(str(key) for key in result.keys()),
        }

    def __init__(
        self,
        event_hub: EventHub,
        project_service: ProjectService,
        streaming_pipeline_service: Any,
        render_video_service: Any,
    ) -> None:
        self._logger = logging.getLogger("MKStudio.JobManager")
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._event_hub = event_hub
        self._project_service = project_service
        self._streaming_pipeline_service = streaming_pipeline_service
        self._render_video_service = render_video_service
        self._last_progress_publish_at: dict[str, float] = {}

    def list_jobs(self) -> list[dict]:
        return [job.to_dict() for job in self._jobs.values()]

    def get_job(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def _is_job_active(self, job: Job) -> bool:
        if job.status not in self._ACTIVE_STATUSES:
            return False
        task = self._tasks.get(job.id)
        return task is None or not task.done()

    def _find_active_job(self, job_types: set[str]) -> Job | None:
        for job in reversed(list(self._jobs.values())):
            if job.type in job_types and self._is_job_active(job):
                return job
        return None

    async def enqueue_pipeline_frame(self, frame_index: int, force: bool, dry_run: bool) -> Job:
        active = self._find_active_job(self._PIPELINE_JOB_TYPES)
        if active is not None:
            self._logger.info(
                "job_enqueue_reused_active requested=pipeline.run-frame "
                "active_id=%s active_type=%s",
                active.id,
                active.type,
            )
            return active
        return await self._enqueue(
            Job(
                type="pipeline.run-frame",
                payload={"frame_index": frame_index, "force": force, "dry_run": dry_run},
            ),
            self._run_pipeline_frame,
        )

    async def enqueue_pipeline_batch(
        self,
        force: bool,
        dry_run: bool,
        start_frame_index: int = 0,
    ) -> Job:
        active = self._find_active_job(self._PIPELINE_JOB_TYPES)
        if active is not None:
            self._logger.info(
                "job_enqueue_reused_active requested=pipeline.run-batch "
                "active_id=%s active_type=%s",
                active.id,
                active.type,
            )
            return active
        return await self._enqueue(
            Job(
                type="pipeline.run-batch",
                payload={
                    "force": force,
                    "dry_run": dry_run,
                    "start_frame_index": start_frame_index,
                },
            ),
            self._run_pipeline_batch,
        )

    async def enqueue_tool(self, tool_id: str, payload: dict) -> Job:
        return await self._enqueue(
            Job(type=f"tool.{tool_id}", payload=payload),
            self._simulate_tool,
        )

    async def enqueue_render_video(self) -> Job:
        return await self._enqueue(
            Job(type="render.video", payload={}),
            self._run_render_video,
        )

    async def retry(self, job_id: str) -> Job | None:
        existing = self._jobs.get(job_id)
        if existing is None:
            return None
        kind = existing.type
        payload = dict(existing.payload or {})
        if kind in self._PIPELINE_JOB_TYPES:
            active = self._find_active_job(self._PIPELINE_JOB_TYPES)
            if active is not None:
                self._logger.info(
                    "job_retry_reused_active requested=%s active_id=%s active_type=%s",
                    kind,
                    active.id,
                    active.type,
                )
                return active
        if kind == "pipeline.run-frame":
            return await self._enqueue(
                Job(
                    type="pipeline.run-frame",
                    payload={
                        "frame_index": self._coerce_int(payload.get("frame_index", 0)),
                        "force": self._coerce_bool(payload.get("force", False)),
                        "dry_run": self._coerce_bool(payload.get("dry_run", False)),
                    },
                ),
                self._run_pipeline_frame,
            )
        if kind == "pipeline.run-batch":
            return await self._enqueue(
                Job(
                    type="pipeline.run-batch",
                    payload={
                        "force": self._coerce_bool(payload.get("force", False)),
                        "dry_run": self._coerce_bool(payload.get("dry_run", False)),
                        "start_frame_index": self._coerce_int(payload.get("start_frame_index", 0)),
                    },
                ),
                self._run_pipeline_batch,
            )
        if kind == "render.video":
            return await self.enqueue_render_video()
        tool_id = kind.replace("tool.", "", 1)
        return await self.enqueue_tool(tool_id, payload)

    async def cancel(self, job_id: str) -> dict:
        job = self._jobs.get(job_id)
        if job is None:
            return {"cancelled": False}
        task = self._tasks.get(job_id)
        if job.status in {"completed", "failed", "cancelled"} or (task is not None and task.done()):
            return {"cancelled": False, "job_id": job_id, "cancel_requested": False}
        job.cancel_requested = True
        if job.status in {"queued", "running", "stopping"}:
            job.status = "stopping"
        job.message = "Đang yêu cầu dừng tác vụ..."
        await self._publish(job)
        return {"cancelled": True, "job_id": job_id, "cancel_requested": True}

    async def _enqueue(self, job: Job, runner: Callable[[Job], Awaitable[None]]) -> Job:
        self._jobs[job.id] = job
        self._logger.info("job_enqueue id=%s type=%s payload=%s", job.id, job.type, job.payload)
        await self._publish(job)
        self._tasks[job.id] = asyncio.create_task(runner(job))
        return job

    async def _publish(self, job: Job) -> None:
        await self._event_hub.publish("job.updated", job.to_dict())

    def _is_job_cancelled(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        return bool(job and job.cancel_requested)

    async def _mark_running(self, job: Job, message: str) -> None:
        job.status = "running"
        job.started_at = utc_now()
        job.message = message
        await self._publish(job)

    async def _mark_cancelled(
        self, job: Job, result: Any = None, message: str | None = None
    ) -> None:
        job.status = "cancelled"
        job.finished_at = utc_now()
        if message is not None:
            job.message = message
        if result is not None:
            job.result = result
        await self._publish(job)

    async def _mark_completed(
        self,
        job: Job,
        result: Any,
        message: str,
        progress_detail: dict | None = None,
    ) -> None:
        job.status = "completed"
        job.progress = 100
        job.finished_at = utc_now()
        job.message = message
        job.result = result
        if progress_detail is not None:
            job.progress_detail = progress_detail
        await self._publish(job)

    async def _mark_failed(self, job: Job, exc: Exception, log_label: str) -> None:
        job.status = "failed"
        job.error = str(exc)
        job.finished_at = utc_now()
        self._logger.exception("%s:failed id=%s error=%s", log_label, job.id, exc)
        await self._publish(job)

    async def _mark_failed_result(
        self,
        job: Job,
        *,
        result: Any,
        message: str,
        log_label: str,
    ) -> None:
        job.status = "failed"
        job.progress = min(max(int(job.progress or 0), 0), 100)
        job.error = message
        job.message = message
        job.result = result
        job.finished_at = utc_now()
        self._logger.error(
            "%s:failed_result id=%s error=%s result=%s",
            log_label,
            job.id,
            message,
            self._summarize_result_for_log(result),
        )
        await self._publish(job)

    def _make_progress_callback(self, job: Job):
        loop = asyncio.get_running_loop()
        job_id = job.id

        def on_prog(msg, val, detail=None):
            active_job = self._jobs.get(job_id)
            if active_job and active_job.cancel_requested:
                return
            # ``job.message`` is consumed by the renderer as a string. Pool
            # workers occasionally hand us a dict / number / None when their
            # progress event is malformed; coerce here so the SSE payload
            # never breaks ``message.toLowerCase()`` on the frontend.
            job.message = msg if isinstance(msg, str) else "" if msg is None else str(msg)
            job.progress = val
            job.progress_detail = detail
            if isinstance(detail, dict) and isinstance(detail.get("frame_result"), dict):
                asyncio.run_coroutine_threadsafe(
                    self._event_hub.publish(
                        "pipeline.frame.updated",
                        {
                            "job_id": job_id,
                            "job_type": job.type,
                            "frame_result": detail["frame_result"],
                            "progress_detail": detail,
                        },
                    ),
                    loop,
                )
            now = time.monotonic()
            last_publish = self._last_progress_publish_at.get(job_id, 0.0)
            detail_phase = detail.get("phase") if isinstance(detail, dict) else ""
            if now - last_publish < self._PROGRESS_PUBLISH_INTERVAL_SEC and detail_phase not in {
                "failed",
                "completed",
                "cancelled",
            }:
                return
            self._last_progress_publish_at[job_id] = now
            asyncio.run_coroutine_threadsafe(self._publish(job), loop)

        return on_prog

    async def _run_pipeline_job(
        self,
        job: Job,
        *,
        log_label: str,
        running_message: str,
        runner: Callable[..., Awaitable[Any]],
        runner_kwargs: dict[str, Any],
        cancelled_message_factory: Callable[[Any], str],
        success_message_factory: Callable[[Any], tuple[str, dict | None]],
    ) -> None:
        try:
            self._logger.info("%s:start id=%s payload=%s", log_label, job.id, job.payload)
            await self._mark_running(job, running_message)
            result = await runner(
                **runner_kwargs,
                on_progress=self._make_progress_callback(job),
                cancel_check=lambda: self._is_job_cancelled(job.id),
            )
            if isinstance(result, dict) and result.get("status") == "cancelled":
                await self._mark_cancelled(
                    job, result=result, message=cancelled_message_factory(result)
                )
                return
            if isinstance(result, dict) and result.get("status") == "failed":
                error_message = str(
                    result.get("error") or result.get("message") or "Tác vụ thất bại."
                )
                await self._mark_failed_result(
                    job,
                    result=result,
                    message=error_message,
                    log_label=log_label,
                )
                return
            success_message, progress_detail = success_message_factory(result)
            self._logger.info(
                "%s:completed id=%s result=%s",
                log_label,
                job.id,
                self._summarize_result_for_log(result),
            )
            await self._mark_completed(
                job, result=result, message=success_message, progress_detail=progress_detail
            )
        except asyncio.CancelledError:
            await self._mark_cancelled(job)
            raise
        except Exception as exc:
            await self._mark_failed(job, exc, log_label)
        finally:
            self._last_progress_publish_at.pop(job.id, None)

    async def _run_pipeline_frame(self, job: Job) -> None:
        await self._run_pipeline_job(
            job,
            log_label="job_run_frame",
            running_message="Initializing AI Pipeline...",
            runner=self._streaming_pipeline_service.run_frame,
            runner_kwargs={
                "frame_index": int(job.payload.get("frame_index", 0)),
                "force": bool(job.payload.get("force", False)),
                "dry_run": bool(job.payload.get("dry_run", False)),
            },
            cancelled_message_factory=lambda _result: "Đã dừng xử lý khung.",
            success_message_factory=lambda _result: ("Pipeline frame completed successfully", None),
        )

    async def _run_pipeline_batch(self, job: Job) -> None:
        def build_cancelled_message(result: Any) -> str:
            if isinstance(result, dict):
                summary = result.get("summary") if isinstance(result.get("summary"), dict) else {}
                if not summary:
                    summary = result
                return (
                    f"Đã dừng batch: {summary.get('completed', 0)} xong, "
                    f"{summary.get('failed', 0)} lỗi, {summary.get('skipped', 0)} bỏ qua."
                )
            return "Đã dừng batch."

        def build_success_message(result: Any) -> tuple[str, dict | None]:
            summary = result.get("summary") if isinstance(result, dict) else None
            if isinstance(summary, dict):
                message = (
                    f"Hoàn tất batch: {summary.get('completed', 0)}/"
                    f"{summary.get('total', 0)} khung thành công, "
                    f"{summary.get('failed', 0)} lỗi, {summary.get('skipped', 0)} bỏ qua."
                )
                return (
                    message,
                    {
                        "phase": "completed",
                        "completed": summary.get("completed", 0),
                        "failed": summary.get("failed", 0),
                        "skipped": summary.get("skipped", 0),
                        "cancelled": summary.get("cancelled", 0),
                        "total_frames": summary.get("total", 0),
                        "message": message,
                    },
                )
            total = result.get("total", 0) if isinstance(result, dict) else 0
            return (f"Batch processing finished. Total: {total}", None)

        await self._run_pipeline_job(
            job,
            log_label="job_run_batch",
            running_message="Starting Batch processing...",
            runner=self._streaming_pipeline_service.run_batch,
            runner_kwargs={
                "force": bool(job.payload.get("force", False)),
                "dry_run": bool(job.payload.get("dry_run", False)),
                "start_frame_index": int(job.payload.get("start_frame_index", 0)),
            },
            cancelled_message_factory=build_cancelled_message,
            success_message_factory=build_success_message,
        )

    async def _run_render_video(self, job: Job) -> None:
        try:
            self._logger.info("job_render_video:start id=%s", job.id)
            await self._mark_running(job, "Render video…")
            job.progress = 0
            await self._publish(job)
            result = await self._render_video_service.run(
                on_progress=self._make_progress_callback(job),
                cancel_check=lambda: self._is_job_cancelled(job.id),
            )
            self._logger.info("job_render_video:completed id=%s result=%s", job.id, result)
            await self._mark_completed(job, result=result, message="Render video hoàn tất.")
        except asyncio.CancelledError:
            await self._mark_cancelled(job)
            raise
        except Exception as exc:
            await self._mark_failed(job, exc, "job_render_video")

    async def _simulate_tool(self, job: Job) -> None:
        try:
            await self._mark_running(job, "Running tool job")
            job.progress = 20
            await self._publish(job)
            await asyncio.sleep(0.2)
            await self._mark_completed(
                job,
                result={"integration_state": "pending_real_tool_adapter"},
                message="Tool job completed",
            )
        except asyncio.CancelledError:
            await self._mark_cancelled(job)
            raise
        except Exception as exc:  # noqa: BLE001
            await self._mark_failed(job, exc, "tool_job")
