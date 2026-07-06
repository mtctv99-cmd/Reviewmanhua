"""Video render and full pipeline+render job runners."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from app_backend.jobs.models import Job
from app_backend.jobs.runners import JobRunner


class VideoRenderRunner(JobRunner):
    async def execute(
        self,
        job: Job,
        *,
        cancel_check: Callable[[], bool],
        on_progress: Callable[[int, str], Awaitable[None]],
        job_id: str = "",
    ) -> Any:
        return {"type": "render-video", "profile": job.payload.get("profile")}


class RenderFullRunner(JobRunner):
    async def execute(
        self,
        job: Job,
        *,
        cancel_check: Callable[[], bool],
        on_progress: Callable[[int, str], Awaitable[None]],
        job_id: str = "",
    ) -> Any:
        return {
            "type": "render-full",
            "force_text": job.payload.get("force_text", False),
            "start_frame_index": job.payload.get("start_frame_index", 0),
        }
