from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app_backend.events.hub import EventHub
from app_backend.jobs.models import Job, utc_now
from app_backend.services.project_service import ProjectService
from app_backend.services.tts_service import SubmitFrameResult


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

    async def enqueue_render_full(
        self,
        *,
        force_text: bool = False,
        force_tts: bool = False,
        start_frame_index: int | None = None,
        profile: dict | None = None,
    ) -> Job:
        active = self._find_active_job(self._PIPELINE_JOB_TYPES | {"render.full"})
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

            # Xác định xem có cần chạy bước tạo text (AI) không
            # Resume: chỉ chạy AI cho frame nào chưa có text. Fresh: force_text=True -> luôn chạy lại hết.
            frames_all = (
                self._project_service.list_frames()
                if hasattr(self._project_service, "list_frames")
                else []
            )
            run_text_pipeline = False
            resume_start = start_frame_index
            if force_text:
                run_text_pipeline = True
                # Fresh: text pipeline chạy lại hết từ start_frame_index
            else:
                # Resume: tìm frame trống GẦN NHẤT (có ảnh + text rỗng) từ start_frame_index.
                # Xóa text từ đó về sau để pipeline tạo lại liền mạch, không ghi đè lung tung.
                for f in frames_all:
                    fidx = int(f.get("index", 0))
                    if fidx < start_frame_index:
                        continue
                    if not (f.get("image") or "").strip():
                        continue
                    txt = (f.get("text") or "").strip()
                    if not txt:
                        run_text_pipeline = True
                        resume_start = fidx
                        break
            if run_text_pipeline and not force_text:
                clear_fn = getattr(self._project_service, "clear_generated_frame_texts", None)
                if callable(clear_fn):
                    clear_fn(resume_start)
                    self._logger.info(
                        "job_render_full: resume tiep tuc tu frame=%d, xoa text tu do ve sau",
                        resume_start,
                    )

            # ── Prepare render config ──────────────────────────────
            # Chỉ resolve config khi thực sự cần TTS+segment (sau text pipeline)
            profile = job.payload.get("profile")
            from app_backend.services.render_video_service import (
                RenderVideoService,
                resolve_frame_image_path,
                resolve_frame_video_path,
            )
            from app_backend.services.ffmpeg_builder import (
                _build_segment_blur_contain,
                _rel,
                _manual_zoom_center,
                _infer_auto_zoom_center,
            )
            from pathlib import Path
            from app_backend.services.frame_sync import compute_frame_sync, render_settings_hash

            config: dict[str, Any] | None = None
            engine = voice_id = ffmpeg = ffprobe = ""
            work_root: Path | None = None
            project_root: Path | None = None
            frame_silence_seconds = 0.0
            auto_zoom_enabled = draft_mode = False
            out_w = out_h = fps = blur_luma = blur_chroma = 0
            zoom_delta_max = zoom_speed = transition_dur = 0.0
            transition_type = ""
            render_hash = ""
            stamp = ""

            def _ensure_config():
                nonlocal config, engine, voice_id, ffmpeg, ffprobe
                nonlocal work_root, project_root, frame_silence_seconds
                nonlocal auto_zoom_enabled, draft_mode, out_w, out_h, fps
                nonlocal blur_luma, blur_chroma, render_hash, stamp
                nonlocal zoom_delta_max, zoom_speed, transition_type, transition_dur
                if config is not None:
                    return
                config = self._render_video_service.__class__.resolve_render_config(
                    profile, self._project_service.manager
                )
                engine = config["engine"]
                voice_id = config["voice_id"]
                ffmpeg = config["ffmpeg"]
                ffprobe = config["ffprobe"]
                work_root = config["work_root"]
                project_root = config["project_root"]
                frame_silence_seconds = config["frame_silence_seconds"]
                auto_zoom_enabled = config["auto_zoom_enabled"]
                draft_mode = config["draft_mode"]
                out_w = config["out_w"]
                out_h = config["out_h"]
                fps = config["fps"]
                blur_luma = config["blur_luma"]
                blur_chroma = config["blur_chroma"]
                render_hash = config["render_hash"]
                stamp = config["stamp"]
                zoom_delta_max = config["zoom_delta_max"]
                zoom_speed = config["zoom_speed"]
                transition_type = config["transition_type"]
                transition_dur = config["transition_dur"]

            # ── Workers ────────────────────────────────────────────
            # frame_queue: (idx, narration_text) → submitter (TUẦN TỰ, 3s/frame)
            # audio_queue: (idx, fr, pst, text, submit_result) → builders (SONG SONG)
            frame_queue: asyncio.Queue[tuple[int, str] | None] = asyncio.Queue()
            audio_queue: asyncio.Queue[tuple[int, dict, dict, str, Any] | None] = asyncio.Queue()
            segment_map: dict[int, Path] = {}
            reused_segments: list[int] = []
            sync_updates: list[tuple[int, dict[str, Any]]] = []
            consumer_errors: list[Exception] = []
            tts_submitted_count = 0  # số frame đã fire TTS (để UI progress phản ánh sớm hơn)
            abort_requested = False  # text pipeline fail/cancel → dừng submit nhanh
            render_failed = False  # builder retry hết → dừng pipeline
            _BUILDER_MAX_RETRIES = 3  # số lần retry khi 1 frame lỗi
            # Segment build (ffmpeg) chạy song song nhưng giới hạn theo số nhân CPU;
            # mỗi libx264 đã tự đa luồng, quá nhiều tiến trình sẽ giành CPU.
            _seg_semaphore = asyncio.Semaphore(min(8, max(2, (os.cpu_count() or 4) // 2)))
            # Builder pool: giữ vừa đủ builders để gối đầu audio nhưng
            # không saturate event loop. TTS server xử lý ~10s/frame nên
            # builders chạy SONG SONG sẽ xử lý nhiều frame cùng lúc.
            _BUILDER_CONCURRENT = 8
            _skip_text_phase = not run_text_pipeline  # True khi Resume (bỏ qua bước text)

            async def _tts_submitter():
                """Submit TTS TUẦN TỰ: 1 frame mỗi lần, cách nhau 1s. Không pool.

                Submit gối đầu lên server OmniVoice dễ quá tải/rate-limit nên bước
                này luôn chỉ 1 luồng. Frame sau khi submit (fire-and-forget) được
                đẩy sang audio_queue để các builder dựng segment SONG SONG.
                """
                nonlocal tts_submitted_count
                while True:
                    item = await frame_queue.get()
                    if item is None:
                        frame_queue.task_done()
                        break
                    idx, narration_text = item
                    try:
                        _ensure_config()  # lazy: chỉ resolve khi có frame đầu tiên
                        fr = _frame_by_index.get(idx)
                        if not fr:
                            continue

                        pst = fr.get("pipeline_state") or {}
                        text = (fr.get("text") or "").strip()

                        # ── Reuse segment đã dựng ──
                        if not force_tts:
                            old_sync = (pst.get("sync") or {}) if isinstance(pst, dict) else {}
                            old_segment_rel = str(old_sync.get("segment_path") or "")
                            old_segment_path = (
                                project_root / old_segment_rel if old_segment_rel else None
                            )
                            sync_state = compute_frame_sync(
                                text=text,
                                image_path=fr.get("image"),
                                video_reup_path=fr.get("video_reup"),
                                pipeline_state=pst,
                                render_hash=render_hash,
                                segment_exists=bool(
                                    old_segment_path and old_segment_path.is_file()
                                ),
                            )
                            if bool(sync_state.get("segment_valid")) and old_segment_path:
                                segment_map[idx] = old_segment_path
                                reused_segments.append(idx)
                                current = len(segment_map)
                                total_local = len(frames_all)
                                job.message = f"Dùng lại khung {current}/{total_local}…"
                                job.progress = max(
                                    job.progress,
                                    45 + min(45, int((current / max(1, total_local)) * 45)),
                                )
                                job.progress_detail = {
                                    "phase": "tts_segment",
                                    "stage": "segment_reused",
                                    "current": current,
                                    "total_frames": total_local,
                                    **({} if not _skip_text_phase else {"skip_text": True}),
                                }
                                await self._publish(job)
                                continue

                        total_frames_local = len(frames_all)
                        tts_submitted_count += 1
                        current_done = tts_submitted_count
                        job.message = (
                            f"Đang tạo giọng đọc khung {current_done}/{total_frames_local}…"
                        )
                        new_pct = 10 + min(
                            35, int((current_done / max(1, total_frames_local)) * 35)
                        )
                        job.progress = max(job.progress, new_pct)
                        job.progress_detail = {
                            "phase": "tts",
                            "stage": "generating",
                            "current": current_done,
                            "total_frames": total_frames_local,
                            "frame_index": idx,
                        }
                        await self._publish(job)

                        # Check TRƯỚC khi submit — nếu text pipeline đã fail
                        # trong lúc chờ, bỏ qua frame này luôn.
                        if abort_requested or render_failed:
                            break

                        # ── Fire TTS ngay (POST → job_id, không chờ audio) ──
                        tts_svc = self._render_video_service.tts
                        t_before_http = time.monotonic()
                        submit_result = await tts_svc.submit_frame_job(
                            idx, narration_text, engine, voice_id
                        )
                        t_after_http = time.monotonic()

                        if abort_requested:
                            break
                        await audio_queue.put((idx, fr, pst, text, submit_result))
                        self._logger.info(
                            "tts.submit_done frame=%d job=%s http=%.3fs",
                            idx,
                            getattr(submit_result, "job_id", "?"),
                            t_after_http - t_before_http,
                        )

                        # Rate-limit: cách 1s giữa các lần submit lên server
                        await asyncio.sleep(1.0)

                    except Exception as exc:
                        self._logger.error(
                            "tts.submit_error frame=%s error=%s", idx, exc, exc_info=True
                        )
                        consumer_errors.append(exc)
                        break
                    finally:
                        frame_queue.task_done()

            async def _builder():
                """Dựng segment SONG SONG thông minh: chỉ frame audio đã submit.

                N builder chạy song song: resolve ảnh trong lúc chờ audio, poll +
                download audio, rồi dựng segment (ffmpeg giới hạn _seg_semaphore
                theo CPU). Frame nào audio chưa sẵn sàng thì builder cứ await —
                không khóa TTS submit ở phía trước.

                Retry: mỗi frame lỗi sẽ retry tối đa _BUILDER_MAX_RETRIES lần.
                Nếu hết retry → set render_failed = True → dừng pipeline.
                """
                nonlocal render_failed
                while True:
                    item = await audio_queue.get()
                    if item is None:
                        audio_queue.task_done()
                        break
                    idx, fr, pst, text, submit_result = item

                    # ── Retry loop ──
                    last_error = None
                    for attempt in range(1, _BUILDER_MAX_RETRIES + 1):
                        if render_failed:
                            break
                        try:
                            _ensure_config()

                            # Resolve ảnh sớm trong khi TTS đang chạy trên server
                            img_path, base_zoom = resolve_frame_image_path(
                                fr,
                                work_root / f"batch_{stamp}",
                                self._project_service.manager,
                            )
                            if img_path is None:
                                raise ValueError(f"Frame {idx}: không tìm thấy ảnh/video.")
                            video_path = resolve_frame_video_path(fr, self._project_service.manager)
                            zoom_center = None
                            if not draft_mode:
                                zoom_center = (
                                    _manual_zoom_center(pst) if isinstance(pst, dict) else None
                                )
                                if zoom_center is None and auto_zoom_enabled:
                                    zoom_center = _infer_auto_zoom_center(img_path)

                            # ── Await audio (poll + download, chạy trong thread) ──
                            tts_svc = self._render_video_service.tts
                            if submit_result.job_id:
                                if attempt > 1:
                                    # Retry: resubmit job MỚI thay vì poll job cũ stuck
                                    self._logger.info(
                                        "builder.resubmit frame=%d attempt=%d", idx, attempt
                                    )
                                    submit_result = await tts_svc.resubmit_frame_job(
                                        idx, text, engine, voice_id
                                    )
                                # Vbee: poll + download
                                if submit_result.job_id:
                                    tts_res = await tts_svc.await_frame_job(
                                        idx, text, engine, voice_id, submit_result.job_id
                                    )
                                else:
                                    tts_res = {
                                        "audio_path": submit_result.audio_path,
                                        "skipped": submit_result.skipped,
                                    }
                            else:
                                # Reused / non-vbee / skipped — kết quả đã có sẵn
                                tts_res = {
                                    "audio_path": submit_result.audio_path,
                                    "skipped": submit_result.skipped,
                                }

                            if tts_res.get("skipped"):
                                raise ValueError(f"Frame {idx}: TTS bỏ qua (trống).")
                            audio_rel = tts_res.get("audio_path")
                            if not audio_rel:
                                raise ValueError(f"Frame {idx}: TTS không trả về audio_path.")
                            audio_path = project_root / audio_rel
                            if not audio_path.exists():
                                raise ValueError(f"Frame {idx}: file TTS không tồn tại {audio_path}")

                            self._logger.info("builder.tts_done frame=%d", idx)

                            # ── Build segment (ffmpeg trong thread) ──
                            seg_path = work_root / f"seg_{idx:05d}.mp4"
                            async with _seg_semaphore:
                                await asyncio.to_thread(
                                    _build_segment_blur_contain,
                                    ffmpeg,
                                    img_path,
                                    audio_path,
                                    seg_path,
                                    zoom_center,
                                    frame_silence_seconds,
                                    fps,
                                    blur_luma,
                                    blur_chroma,
                                    zoom_delta_max,
                                    zoom_speed,
                                    video_path,
                                    out_w,
                                    out_h,
                                    base_zoom,
                                )

                            segment_map[idx] = seg_path
                            sync_updates.append(
                                (
                                    idx,
                                    compute_frame_sync(
                                        text=text,
                                        image_path=fr.get("image"),
                                        video_reup_path=fr.get("video_reup"),
                                        pipeline_state=pst,
                                        segment_path=_rel(seg_path, project_root),
                                        segment_exists=True,
                                        render_hash=render_hash,
                                    )
                                    | {
                                        "segment_valid": True,
                                        "video_stale": False,
                                        "image_stale": False,
                                    },
                                )
                            )

                            current = len(segment_map)
                            total_frames_local = len(frames_all)
                            pct_val = 45 + min(45, int((current / max(1, total_frames_local)) * 45))
                            image_name = ""
                            if fr:
                                raw_img = (fr.get("image") or fr.get("video_reup") or "").strip()
                                if raw_img:
                                    from pathlib import Path as _Path

                                    p = _Path(raw_img)
                                    image_name = p.name if len(p.name) <= 30 else p.name[:27] + "…"
                            job.message = f"Đang dựng khung {current}/{total_frames_local}…"
                            job.progress = max(job.progress, pct_val)
                            job.progress_detail = {
                                "phase": "tts_segment",
                                "stage": "segment_build",
                                "current": current,
                                "total_frames": total_frames_local,
                                "image_name": image_name,
                                **({} if not _skip_text_phase else {"skip_text": True}),
                            }
                            await self._publish(job)
                            last_error = None
                            break  # Thành công → thoát retry loop

                        except Exception as exc:
                            last_error = exc
                            self._logger.warning(
                                "builder.retry frame=%d attempt=%d/%d error=%s",
                                idx, attempt, _BUILDER_MAX_RETRIES, exc,
                            )
                            if attempt < _BUILDER_MAX_RETRIES:
                                await asyncio.sleep(2.0)  # Chờ 2s trước khi retry

                    # ── Sau retry loop ──
                    if last_error is not None:
                        self._logger.error(
                            "builder.FAILED frame=%d after %d retries: %s",
                            idx, _BUILDER_MAX_RETRIES, last_error,
                        )
                        consumer_errors.append(last_error)
                        render_failed = True
                        # Publish thông báo lỗi lên UI
                        job.message = (
                            f"Lỗi frame {idx} sau {_BUILDER_MAX_RETRIES} lần thử: {last_error}"
                        )
                        job.progress_detail = {
                            "phase": "tts_segment",
                            "stage": "error",
                            "frame_index": idx,
                            "error": str(last_error),
                            "retries_exhausted": True,
                        }
                        await self._publish(job)

                    audio_queue.task_done()

            # ── Text Producer (on_frame_text) ───────────────────────
            pipeline_result = None
            text_task: asyncio.Task | None = None
            # ponytail: cache frame lookup dict — avoids O(n^2) list_frames() per frame in consumer
            _frame_by_index: dict[int, dict] = {int(f.get("index", -1)): f for f in frames_all}
            # TTS submit TUẦN TỰ (1 frame/1s, không pool) — 1 task duy nhất.
            # Builder dựng segment SONG SONG thông minh: chỉ frame đã submit audio.
            submitter_task = asyncio.create_task(_tts_submitter())
            builder_tasks = [asyncio.create_task(_builder()) for _ in range(_BUILDER_CONCURRENT)]
            self._logger.info(
                "tts_submitter sequential=1 spacing=1s builders=%d seg_sem=%d",
                _BUILDER_CONCURRENT,
                _seg_semaphore._value if hasattr(_seg_semaphore, '_value') else '?',
            )

            try:
                _ensure_config()
                if run_text_pipeline:
                    # Feed các frame trước resume_start đã có text sẵn vào queue
                    for fr in frames_all:
                        fidx = int(fr.get("index", 0))
                        if fidx < resume_start:
                            txt = (fr.get("text") or "").strip()
                            if txt:
                                frame_queue.put_nowait((fidx, txt))

                    async def _run_text():
                        nonlocal pipeline_result
                        pipeline_result = await self._narration_pipeline_service.run_batch(
                            force=force_text,
                            dry_run=False,
                            start_frame_index=resume_start,
                            on_progress=self._make_progress_callback(job, 0, 45),
                            cancel_check=lambda: self._is_job_cancelled(job.id),
                            job_id=job.id,
                            on_frame_text=lambda idx, txt: frame_queue.put_nowait((idx, txt)),
                        )
                        return pipeline_result

                    text_task = asyncio.create_task(_run_text())
                    pipeline_result = await text_task

                    # Kiểm tra kết quả text pipeline
                    if isinstance(pipeline_result, dict):
                        status = pipeline_result.get("status")
                        if status in ("cancelled", "paused", "failed"):
                            # Drain queue + sentinel để worker tự thoát
                            abort_requested = True
                            try:
                                while True:
                                    frame_queue.get_nowait()
                                    frame_queue.task_done()
                            except asyncio.QueueEmpty:
                                pass
                            frame_queue.put_nowait(None)  # 1 sentinel cho submitter
                            await asyncio.gather(submitter_task, return_exceptions=True)
                            try:
                                while True:
                                    audio_queue.get_nowait()
                                    audio_queue.task_done()
                            except asyncio.QueueEmpty:
                                pass
                            for _ in range(_BUILDER_CONCURRENT):
                                audio_queue.put_nowait(None)  # sentinel sau khi submitter dừng
                            await asyncio.gather(*builder_tasks, return_exceptions=True)
                            if status == "cancelled":
                                await self._mark_cancelled(
                                    job, result=pipeline_result, message="Đã dừng ở bước text."
                                )
                            elif status == "paused":
                                await self._mark_cancelled(
                                    job,
                                    result=pipeline_result,
                                    message=str(
                                        pipeline_result.get("message")
                                        or "Tạm dừng ở bước text, có thể resume."
                                    ),
                                )
                            else:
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
                    # Resume: tất cả frame đã có text -> bỏ qua AI, feed thẳng vào queue
                    self._logger.info(
                        "job_render_full: all frames have text, skipping text pipeline"
                    )
                    pipeline_result = {"status": "completed", "skipped": True}
                    job.message = "Đang dựng video…"
                    job.progress = 10
                    job.progress_detail = {
                        "phase": "tts_segment",
                        "stage": "queued",
                        "skip_text": True,
                    }
                    await self._publish(job)
                    for f in frames_all:
                        fidx = int(f.get("index", 0))
                        if fidx < start_frame_index:
                            continue
                        txt = (f.get("text") or "").strip()
                        if txt:
                            frame_queue.put_nowait((fidx, txt))

            except asyncio.CancelledError:
                submitter_task.cancel()
                for _bt in builder_tasks:
                    _bt.cancel()
                raise

            # ── Stop workers ────────────────────────────────────────
            # Bắt buộc: chờ submitter drain xong frame_queue TRƯỚC khi thả
            # sentinel builder. Nếu thả None vào audio_queue sớm, builder có thể
            # thoát trong khi submitter vẫn còn đẩy frame → segment bị sót.
            frame_queue.put_nowait(None)  # 1 sentinel cho submitter
            submitter_result = await asyncio.gather(submitter_task, return_exceptions=True)
            for r in submitter_result:
                if isinstance(r, Exception):
                    consumer_errors.append(r)
            for _ in range(_BUILDER_CONCURRENT):
                audio_queue.put_nowait(None)  # sentinel sau khi mọi audio item đã vào queue
            builder_results = await asyncio.gather(*builder_tasks, return_exceptions=True)
            for r in builder_results:
                if isinstance(r, Exception):
                    consumer_errors.append(r)

            # Lưu project SAU KHI builders xong — tránh race condition khi
            # N builders cùng gọi save_project() song song.
            self._project_service.manager.save_project()

            if render_failed:
                # Builder retry hết → dừng pipeline, không concat
                error_msg = consumer_errors[0] if consumer_errors else ValueError("Render failed after retries")
                await self._mark_failed_result(
                    job,
                    result={
                        "rendered_frames": len(segment_map),
                        "total_frames": len(frames_all),
                        "error": str(error_msg),
                    },
                    message=f"Render thất bại: {error_msg}",
                    log_label="job_render_full",
                )
                return

            if consumer_errors:
                raise consumer_errors[0]

            if not segment_map:
                raise ValueError("Không có segment nào được tạo.")

            # ── Finalize: concat + post ─────────────────────────────
            job.message = "Đang ghép video..."
            job.progress = 90
            job.progress_detail = {
                "phase": "render_concat",
                "stage": "concat",
                "message": "Đang ghép video...",
            }
            await self._publish(job)
            _finalize_prog = self._make_progress_callback(job, 90, 99)
            result = await self._render_video_service.finalize_render(
                config,
                segment_map,
                sync_updates,
                self._project_service.list_frames(),
                on_progress=_finalize_prog,
            )

            final = {
                "pipeline": pipeline_result,
                "reused_segment_count": len(reused_segments),
                **(result if isinstance(result, dict) else {"render": result}),
            }
            self._logger.info(
                "job_render_full:completed id=%s result=%s",
                job.id,
                self._summarize_result_for_log(final),
            )
            await self._mark_completed(
                job,
                result=final,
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
