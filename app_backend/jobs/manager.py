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
    _MAX_COMPLETED_JOBS = 50
    _COMPLETED_JOB_TTL_SEC = 3600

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
        narration_pipeline_service: Any,
        render_video_service: Any,
    ) -> None:
        self._logger = logging.getLogger("MKStudio.JobManager")
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._event_hub = event_hub
        self._project_service = project_service
        self._narration_pipeline_service = narration_pipeline_service
        self._render_video_service = render_video_service
        self._last_progress_publish_at: dict[str, float] = {}

    def list_jobs(self) -> list[dict]:
        return [job.to_dict() for job in self._jobs.values()]

    def get_job(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def _evict_completed_jobs(self) -> None:
        terminal = {"completed", "failed", "cancelled"}
        now = time.time()
        to_remove: list[str] = []
        for job_id, job in self._jobs.items():
            if job.status not in terminal:
                continue
            if job.finished_at:
                try:
                    from datetime import datetime, timezone

                    finished_dt = datetime.fromisoformat(job.finished_at)
                    if finished_dt.tzinfo is None:
                        finished_dt = finished_dt.replace(tzinfo=timezone.utc)
                    if (now - finished_dt.timestamp()) > self._COMPLETED_JOB_TTL_SEC:
                        to_remove.append(job_id)
                except (ValueError, TypeError):
                    pass
        if len(self._jobs) - len(to_remove) > self._MAX_COMPLETED_JOBS:
            terminal_jobs = sorted(
                (j for j in self._jobs.values() if j.status in terminal and j.id not in to_remove),
                key=lambda j: j.finished_at or j.started_at or "",
            )
            excess = len(self._jobs) - len(to_remove) - self._MAX_COMPLETED_JOBS
            for j in terminal_jobs[:excess]:
                to_remove.append(j.id)
        for job_id in to_remove:
            self._jobs.pop(job_id, None)
            self._tasks.pop(job_id, None)
            self._last_progress_publish_at.pop(job_id, None)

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
        runner = self._simulate_tool
        if tool_id == "merge-videos":
            runner = self._run_merge_videos
        return await self._enqueue(
            Job(type=f"tool.{tool_id}", payload=payload),
            runner,
        )

    async def enqueue_render_video(
        self, profile: dict | None = None, force_tts: bool = False
    ) -> Job:
        active = self._find_active_job(self._PIPELINE_JOB_TYPES | {"render.video", "render.full"})
        if active is not None:
            self._logger.info(
                "job_enqueue_reused_active requested=render.video active_id=%s active_type=%s",
                active.id,
                active.type,
            )
            return active
        payload = {}
        if profile:
            payload["profile"] = profile
        if force_tts:
            payload["force_tts"] = True
        return await self._enqueue(
            Job(type="render.video", payload=payload),
            self._run_render_video,
        )

    async def enqueue_render_full(
        self,
        *,
        force_text: bool = False,
        force_tts: bool = False,
        start_frame_index: int | None = None,
        profile: dict | None = None,
    ) -> Job:
        active = self._find_active_job(self._PIPELINE_JOB_TYPES | {"render.video", "render.full"})
        if active is not None:
            self._logger.info(
                "job_enqueue_reused_active requested=render.full active_id=%s active_type=%s",
                active.id,
                active.type,
            )
            return active
        payload: dict = {
            "force_text": bool(force_text),
            "force_tts": bool(force_tts),
            "start_frame_index": 0 if start_frame_index is None else int(start_frame_index),
        }
        if profile:
            payload["profile"] = profile
        return await self._enqueue(
            Job(type="render.full", payload=payload),
            self._run_render_full,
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
            return await self.enqueue_render_video(
                profile=payload.get("profile"),
                force_tts=self._coerce_bool(payload.get("force_tts", False)),
            )
        if kind == "render.full":
            return await self.enqueue_render_full(
                force_text=self._coerce_bool(payload.get("force_text", False)),
                force_tts=self._coerce_bool(payload.get("force_tts", False)),
                start_frame_index=self._coerce_int(payload.get("start_frame_index", 0)),
                profile=payload.get("profile"),
            )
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
        self._evict_completed_jobs()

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
        self._evict_completed_jobs()

    async def _mark_failed(self, job: Job, exc: Exception, log_label: str) -> None:
        job.status = "failed"
        job.error = str(exc)
        job.finished_at = utc_now()
        self._logger.exception("%s:failed id=%s error=%s", log_label, job.id, exc)
        await self._publish(job)
        self._evict_completed_jobs()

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
        self._evict_completed_jobs()

    def _make_progress_callback(self, job: Job, start_pct: int = 0, end_pct: int = 100):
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
            if detail is None:
                detail = {}

            job.message = msg if isinstance(msg, str) else "" if msg is None else str(msg)
            mapped_pct = start_pct + (val / 100.0) * (end_pct - start_pct)
            job.progress = int(mapped_pct)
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
            if isinstance(result, dict) and result.get("status") == "paused":
                await self._mark_cancelled(
                    job,
                    result=result,
                    message=str(result.get("message") or "Pipeline tạm dừng, có thể resume sau."),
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
            runner=self._narration_pipeline_service.run_frame,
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
            total = result.get("total_frames", 0) if isinstance(result, dict) else 0
            return f"Đã dừng narration pipeline tại {total} frames."

        def build_success_message(result: Any) -> tuple[str, dict | None]:
            total = result.get("total_frames", 0) if isinstance(result, dict) else 0
            narrations = result.get("narrations", []) if isinstance(result, dict) else []
            count = len([n for n in narrations if n]) if narrations else 0
            message = f"Hoàn tất narration pipeline: {count}/{total} frame có text."
            wiki_err = result.get("wiki_error") if isinstance(result, dict) else None
            if wiki_err:
                message += f" (Cảnh báo Story Brain: {wiki_err})"
            return (
                message,
                {
                    "phase": "completed",
                    "total_frames": total,
                    "with_text": count,
                    "message": message,
                    "wiki_error": wiki_err,
                },
            )

        await self._run_pipeline_job(
            job,
            log_label="job_run_batch",
            running_message="Starting narration pipeline...",
            runner=self._narration_pipeline_service.run_batch,
            runner_kwargs={
                "force": bool(job.payload.get("force", False)),
                "dry_run": bool(job.payload.get("dry_run", False)),
                "start_frame_index": int(job.payload.get("start_frame_index", 0)),
                "continue_review": bool(job.payload.get("continue_review", False)),
                "job_id": job.id,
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
            if bool(job.payload.get("force_tts", False)):
                if hasattr(self._project_service, "clear_generated_tts_and_video"):
                    self._project_service.clear_generated_tts_and_video()
            result = await self._render_video_service.run(
                on_progress=self._make_progress_callback(job),
                cancel_check=lambda: self._is_job_cancelled(job.id),
                profile=job.payload.get("profile"),
                force_tts=bool(job.payload.get("force_tts", False)),
            )
            if isinstance(result, dict) and result.get("status") == "cancelled":
                await self._mark_cancelled(job, result=result, message="Đã dừng render video.")
                return
            if isinstance(result, dict) and result.get("status") == "failed":
                await self._mark_failed_result(
                    job,
                    result=result,
                    message=str(
                        result.get("error") or result.get("message") or "Render video thất bại."
                    ),
                    log_label="job_render_video",
                )
                return
            self._logger.info("job_render_video:completed id=%s result=%s", job.id, result)
            await self._mark_completed(job, result=result, message="Render video hoàn tất.")
        except asyncio.CancelledError:
            await self._mark_cancelled(job)
            raise
        except Exception as exc:
            await self._mark_failed(job, exc, "job_render_video")

    async def _run_render_full(self, job: Job) -> None:
        try:
            self._logger.info("job_render_full:start id=%s payload=%s", job.id, job.payload)
            await self._mark_running(job, "Đang tạo lời…")
            job.progress = 0
            job.progress_detail = {"phase": "text", "stage": "queued", "message": job.message}
            await self._publish(job)

            force_text = bool(job.payload.get("force_text", False))
            force_tts = bool(job.payload.get("force_tts", False))
            start_frame_index = int(job.payload.get("start_frame_index", 0) or 0)

            if force_tts:
                if hasattr(self._project_service, "clear_generated_tts_and_video"):
                    self._project_service.clear_generated_tts_and_video()

            # Xác định xem có cần chạy bước tạo text (AI) khong
            run_text_pipeline = True
            if not force_text:
                if hasattr(self._project_service, "list_frames"):
                    frames = self._project_service.list_frames()
                    first_empty_index = -1
                    for idx, f in enumerate(frames):
                        if idx >= start_frame_index:
                            txt = (f.get("text") or "").strip()
                            pst = f.get("pipeline_state") or {}
                            pst_txt = (pst.get("narration_text") or "").strip()
                            if not txt and not pst_txt:
                                first_empty_index = idx
                                break
                    if first_empty_index == -1:
                        run_text_pipeline = False
                    else:
                        start_frame_index = first_empty_index

            pipeline_result = None
            if run_text_pipeline:
                pipeline_result = await self._narration_pipeline_service.run_batch(
                    force=force_text,
                    dry_run=False,
                    start_frame_index=start_frame_index,
                    on_progress=self._make_progress_callback(job, 0, 45),
                    cancel_check=lambda: self._is_job_cancelled(job.id),
                    job_id=job.id,
                )
                if isinstance(pipeline_result, dict) and pipeline_result.get("status") == "cancelled":
                    await self._mark_cancelled(
                        job, result=pipeline_result, message="Đã dừng ở bước text."
                    )
                    return
                if isinstance(pipeline_result, dict) and pipeline_result.get("status") == "paused":
                    await self._mark_cancelled(
                        job,
                        result=pipeline_result,
                        message=str(
                            pipeline_result.get("message") or "Tạm dừng ở bước text, có thể resume."
                        ),
                    )
                    return
                if isinstance(pipeline_result, dict) and pipeline_result.get("status") == "failed":
                    await self._mark_failed_result(
                        job,
                        result=pipeline_result,
                        message=str(
                            pipeline_result.get("error")
                            or pipeline_result.get("message")
                            or "Sinh text thất bại."
                        ),
                        log_label="job_render_full",
                    )
                    return
            else:
                self._logger.info("job_render_full: all frames have text, skipping text pipeline")
                pipeline_result = {"status": "completed", "skipped": True}

            job.message = "Đang tạo audio và dựng video…"
            job.progress = 45
            job.progress_detail = {
                "phase": "tts",
                "stage": "queued",
                "message": job.message,
            }
            await self._publish(job)

            render_result = await self._render_video_service.run(
                on_progress=self._make_progress_callback(job, 45, 99),
                cancel_check=lambda: self._is_job_cancelled(job.id),
                profile=job.payload.get("profile"),
                force_tts=force_tts,
            )
            if isinstance(render_result, dict) and render_result.get("status") == "cancelled":
                await self._mark_cancelled(
                    job, result=render_result, message="Đã dừng ở bước video."
                )
                return
            result = {
                "pipeline": pipeline_result,
                **(render_result if isinstance(render_result, dict) else {"render": render_result}),
            }
            self._logger.info(
                "job_render_full:completed id=%s result=%s",
                job.id,
                self._summarize_result_for_log(result),
            )
            await self._mark_completed(
                job,
                result=result,
                message="Hoàn tất.",
                progress_detail={
                    "phase": "completed",
                    "stage": "completed",
                    "message": "Hoàn tất.",
                },
            )
        except asyncio.CancelledError:
            await self._mark_cancelled(job)
            raise
        except Exception as exc:
            await self._mark_failed(job, exc, "job_render_full")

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

    async def _run_merge_videos(self, job: Job) -> None:
        try:
            await self._mark_running(job, "Đang ghép video...")
            input_files = job.payload.get("input_files", [])
            output_file = job.payload.get("output_file")
            if not input_files or not output_file:
                raise ValueError("Thiếu dữ liệu đầu vào hoặc đầu ra.")

            import asyncio
            from pathlib import Path

            from app_backend.services.ffmpeg_builder import _concat_simple
            from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin

            ffmpeg_bin = resolve_ffmpeg_bin()
            segment_paths = [Path(p) for p in input_files]
            out_path = Path(output_file)

            job.progress = 30
            await self._publish(job)

            # Run the concat copy in a thread pool since it's blocking subprocess
            await asyncio.to_thread(_concat_simple, ffmpeg_bin, segment_paths, out_path)

            job.progress = 100
            await self._publish(job)

            await self._mark_completed(
                job,
                result={"output_file": str(out_path.resolve())},
                message="Ghép video hoàn tất",
            )
        except asyncio.CancelledError:
            await self._mark_cancelled(job)
            raise
        except Exception as exc:
            await self._mark_failed(job, exc, "merge_videos")
