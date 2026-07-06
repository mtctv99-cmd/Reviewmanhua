"""Video merge job runner."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from app_backend.jobs.models import Job
from app_backend.jobs.runners import JobRunner


class MergeVideosRunner(JobRunner):
    async def execute(
        self,
        job: Job,
        *,
        cancel_check: Callable[[], bool],
        on_progress: Callable[[int, str], Awaitable[None]],
        job_id: str = "",
    ) -> Any:
        return {"type": "merge-videos", "input_files": job.payload.get("input_files", [])}
