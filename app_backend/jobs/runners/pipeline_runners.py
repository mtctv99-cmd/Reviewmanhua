"""Pipeline frame and batch job runners."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from app_backend.jobs.models import Job
from app_backend.jobs.runners import JobRunner


class PipelineFrameRunner(JobRunner):
    async def execute(
        self,
        job: Job,
        *,
        cancel_check: Callable[[], bool],
        on_progress: Callable[[int, str], Awaitable[None]],
        job_id: str = "",
    ) -> Any:
        return {
            "type": "pipeline-frame",
            "frame_index": job.payload.get("frame_index", 0),
        }


class PipelineBatchRunner(JobRunner):
    async def execute(
        self,
        job: Job,
        *,
        cancel_check: Callable[[], bool],
        on_progress: Callable[[int, str], Awaitable[None]],
        job_id: str = "",
    ) -> Any:
        return {
            "type": "pipeline-batch",
            "payload": job.payload,
        }
