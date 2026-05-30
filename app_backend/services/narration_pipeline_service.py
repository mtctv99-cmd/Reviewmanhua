"""NarrationPipelineService — single Run-button text generation flow.

This is the runtime service registered in ServiceContainer. It replaces the
old V->S->W streaming pipeline with the NarrationAgent v3 flow while keeping
the external Job/API method signatures stable (`run_batch`, `run_frame`,
`validate_ai_runtime_ready`).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app_backend.events.hub import EventHub
from app_backend.narration.engine_builder import build_agent, build_chat_router
from app_backend.narration.models import FrameRef

logger = logging.getLogger("MKStudio.NarrationPipelineService")


class NarrationPipelineService:
    def __init__(self, project_service: Any, event_hub: EventHub) -> None:
        self._project_service = project_service
        self._event_hub = event_hub

    def _get_project_dir(self) -> Path:
        file_path = self._project_service.manager.file_path
        if not file_path:
            raise RuntimeError("No project file path set.")
        return Path(file_path).resolve().parent

    def _get_frames(self, start_frame_index: int = 0) -> list[dict]:
        all_frames = self._project_service.list_frames()
        if start_frame_index > 0:
            all_frames = all_frames[start_frame_index:]
        return all_frames

    def validate_ai_runtime_ready(self) -> None:
        """Validate that at least one chat backend is available for the agent."""
        router = build_chat_router(project_dir=self._get_project_dir())
        if not router.available_backends():
            raise RuntimeError(
                "Narration engine chưa có backend AI khả dụng — cấu hình provider "
                "hoặc Copilot account trước khi chạy."
            )
        logger.info(
            "narration_pipeline.validate_ai_runtime_ready backends=%s",
            router.available_backends(),
        )

    def _to_frame_refs(self, frames: list[dict]) -> list[FrameRef]:
        return [
            FrameRef(
                index=int(frame.get("index", i)),
                image_path=str(frame.get("image") or frame.get("path") or ""),
            )
            for i, frame in enumerate(frames)
        ]

    async def _run_agent(
        self,
        frames: list[dict],
        *,
        force: bool,
        start_frame_index: int,
        cancel_check: Any | None,
        job_id: str | None,
    ) -> dict:
        full_rerun_from_start = force and start_frame_index == 0
        if full_rerun_from_start and hasattr(
            self._project_service, "clear_generated_frame_texts"
        ):
            self._project_service.clear_generated_frame_texts(0)

        agent = build_agent(
            project_service=self._project_service,
            event_hub=self._event_hub,
            project_dir=self._get_project_dir(),
        )
        save_fn = getattr(self._project_service, "save_generated_frame_text", None)

        def _persist(result: Any) -> None:
            if callable(save_fn):
                save_fn(int(result.frame_index), result.narration_text)

        results = await agent.run(
            self._to_frame_refs(frames),
            on_frame=_persist,
            cancel_check=cancel_check,
            job_id=job_id,
        )
        narrations = [r.narration_text for r in results]
        cancelled = bool(cancel_check and cancel_check())
        status = "cancelled" if cancelled and len(results) < len(frames) else "completed"
        return {"status": status, "total_frames": len(frames), "narrations": narrations}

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
        frames = self._get_frames(start_frame_index)
        if not frames:
            return {"status": "completed", "total_frames": 0, "narrations": []}
        if dry_run:
            return {"status": "dry_run", "total_frames": len(frames), "narrations": []}
        return await self._run_agent(
            frames,
            force=force,
            start_frame_index=start_frame_index,
            cancel_check=cancel_check,
            job_id=job_id,
        )

    async def run_frame(
        self,
        frame_index: int,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Any | None = None,
        cancel_check: Any | None = None,
        job_id: str | None = None,
    ) -> dict:
        frames = self._get_frames(0)
        frame = next((f for f in frames if int(f.get("index", -1)) == frame_index), None)
        if frame is None and 0 <= frame_index < len(frames):
            frame = frames[frame_index]
        if frame is None:
            return {"status": "completed", "total_frames": 0, "narrations": []}
        if dry_run:
            return {"status": "dry_run", "total_frames": 1, "narrations": []}
        return await self._run_agent(
            [frame],
            force=force,
            start_frame_index=0,
            cancel_check=cancel_check,
            job_id=job_id,
        )
