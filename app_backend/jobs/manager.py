from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.events.hub import EventHub
from app_backend.jobs.models import Job, utc_now
from app_backend.services.project_service import ProjectService


class JobManager:
    def __init__(self, event_hub: EventHub, project_service: ProjectService, pipeline_service: Any) -> None:
        self._logger = logging.getLogger("MKStudio.JobManager")
        self._jobs: dict[str, Job] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._event_hub = event_hub
        self._project_service = project_service
        self._pipeline_service = pipeline_service

    def list_jobs(self) -> list[dict]:
        return [job.to_dict() for job in self._jobs.values()]

    def get_job(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    async def enqueue_pipeline_frame(self, frame_index: int, force: bool, dry_run: bool) -> Job:
        return await self._enqueue(
            Job(
                type="pipeline.run-frame",
                payload={"frame_index": frame_index, "force": force, "dry_run": dry_run},
            ),
            self._run_pipeline_frame,
        )

    async def enqueue_pipeline_batch(self, force: bool, dry_run: bool) -> Job:
        return await self._enqueue(
            Job(
                type="pipeline.run-batch",
                payload={"force": force, "dry_run": dry_run},
            ),
            self._run_pipeline_batch,
        )

    async def enqueue_tool(self, tool_id: str, payload: dict) -> Job:
        return await self._enqueue(
            Job(type=f"tool.{tool_id}", payload=payload),
            self._simulate_tool,
        )

    async def retry(self, job_id: str) -> Job | None:
        existing = self._jobs.get(job_id)
        if existing is None:
            return None
        kind = existing.type
        payload = dict(existing.payload or {})
        if kind == "pipeline.run-frame":
            return await self.enqueue_pipeline_frame(
                frame_index=int(payload.get("frame_index", 0)),
                force=bool(payload.get("force", False)),
                dry_run=bool(payload.get("dry_run", False)),
            )
        if kind == "pipeline.run-batch":
            return await self.enqueue_pipeline_batch(
                force=bool(payload.get("force", False)),
                dry_run=bool(payload.get("dry_run", False)),
            )
        tool_id = kind.replace("tool.", "", 1)
        return await self.enqueue_tool(tool_id, payload)

    async def cancel(self, job_id: str) -> dict:
        job = self._jobs.get(job_id)
        if job is None:
            return {"cancelled": False}
        task = self._tasks.get(job_id)
        if task and not task.done():
            task.cancel()
        job.status = "cancelled"
        job.finished_at = utc_now()
        await self._publish(job)
        return {"cancelled": True, "job_id": job_id}

    async def _enqueue(self, job: Job, runner) -> Job:
        self._jobs[job.id] = job
        self._logger.info("job_enqueue id=%s type=%s payload=%s", job.id, job.type, job.payload)
        await self._publish(job)
        self._tasks[job.id] = asyncio.create_task(runner(job))
        return job

    async def _publish(self, job: Job) -> None:
        await self._event_hub.publish("job.updated", job.to_dict())

    async def _run_pipeline_frame(self, job: Job) -> None:
        try:
            self._logger.info("job_run_frame:start id=%s payload=%s", job.id, job.payload)
            job.status = "running"
            job.started_at = utc_now()
            job.message = "Initializing AI Pipeline..."
            await self._publish(job)
            
            frame_index = int(job.payload.get("frame_index", 0))
            force = bool(job.payload.get("force", False))
            loop = asyncio.get_running_loop()
            
            def on_prog(msg, val):
                job.message = msg
                job.progress = val
                asyncio.run_coroutine_threadsafe(self._publish(job), loop)

            result = await self._pipeline_service.run_frame(
                frame_index=frame_index,
                force=force,
                on_progress=on_prog
            )
            
            job.status = "completed"
            job.progress = 100
            job.finished_at = utc_now()
            job.message = "Pipeline frame completed successfully"
            job.result = result
            self._logger.info("job_run_frame:completed id=%s result=%s", job.id, result)
            await self._publish(job)
        except asyncio.CancelledError:
            job.status = "cancelled"
            job.finished_at = utc_now()
            await self._publish(job)
            raise
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
            job.finished_at = utc_now()
            self._logger.exception("job_run_frame:failed id=%s error=%s", job.id, exc)
            await self._publish(job)

    async def _run_pipeline_batch(self, job: Job) -> None:
        try:
            self._logger.info("job_run_batch:start id=%s payload=%s", job.id, job.payload)
            job.status = "running"
            job.started_at = utc_now()
            job.message = "Starting Batch processing..."
            await self._publish(job)
            
            force = bool(job.payload.get("force", False))
            loop = asyncio.get_running_loop()
            
            def on_prog(msg, val):
                job.message = msg
                job.progress = val
                asyncio.run_coroutine_threadsafe(self._publish(job), loop)

            result = await self._pipeline_service.run_batch(
                force=force,
                on_progress=on_prog
            )
            
            job.status = "completed"
            job.progress = 100
            job.finished_at = utc_now()
            job.message = f"Batch processing finished. Total: {result.get('total', 0)}"
            job.result = result
            self._logger.info("job_run_batch:completed id=%s result=%s", job.id, result)
            await self._publish(job)
        except asyncio.CancelledError:
            job.status = "cancelled"
            job.finished_at = utc_now()
            await self._publish(job)
            raise
        except Exception as exc:
            job.status = "failed"
            job.error = str(exc)
            job.finished_at = utc_now()
            self._logger.exception("job_run_batch:failed id=%s error=%s", job.id, exc)
            await self._publish(job)

    async def _simulate_tool(self, job: Job) -> None:
        try:
            job.status = "running"
            job.started_at = utc_now()
            job.progress = 20
            job.message = "Running tool job"
            await self._publish(job)
            await asyncio.sleep(0.2)
            job.progress = 100
            job.status = "completed"
            job.finished_at = utc_now()
            job.message = "Tool job completed"
            job.result = {"integration_state": "pending_real_tool_adapter"}
            await self._publish(job)
        except asyncio.CancelledError:
            job.status = "cancelled"
            job.finished_at = utc_now()
            await self._publish(job)
            raise
        except Exception as exc:  # noqa: BLE001
            job.status = "failed"
            job.error = str(exc)
            job.finished_at = utc_now()
            await self._publish(job)
