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
from app_backend.story_brain.builder import WikiBuilder
from app_backend.story_brain.store import StoryBrainStore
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
        on_progress: Any | None = None,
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
        save_ocr_fn = getattr(self._project_service, "save_generated_frame_ocr", None)
        save_meta_fn = getattr(self._project_service, "save_generated_frame_metadata", None)

        def _persist(result: Any) -> None:
            frame_index = int(result.frame_index)
            if callable(save_fn):
                # data[i][2] = đoạn text liền mạch (vừa UI vừa TTS).
                save_fn(frame_index, result.narration_text)
            # data[i][3] (ocr cũ) — deprecated. Sau refactor 1-trường,
            # raw OCR chỉ còn ý nghĩa audit/debug và được lưu trong
            # pipeline_state.ocr_raw_typed. UI editor sẽ ẩn cột này
            # mặc định và expose qua toggle "Audit". KHÔNG ghi đè
            # field cũ ở đây để run cũ migrate dần — chỉ ghi bản raw
            # khi save_ocr_fn còn nhận signature.
            if callable(save_ocr_fn):
                # Để frontend biết cột "OCR" đã không còn là output
                # chính, set rỗng. UI sẽ đọc audit data từ
                # pipeline_state.ocr_raw_typed.
                save_ocr_fn(frame_index, "")
            if callable(save_meta_fn):
                # Snapshot evidence + critic info for audit/debug. Frontend
                # editor có thể hiển thị "score 6.5 vì <issue>" mà không cần
                # replay run.
                meta = {
                    "scene_id": getattr(result, "scene_id", "") or "",
                    "scene_purpose": getattr(result, "scene_purpose", "") or "",
                    "scene_tempo": getattr(result, "scene_tempo", "") or "",
                    "visual_event": getattr(result, "visual_event", "") or "",
                    "scene_description": getattr(result, "scene_description", "") or "",
                    "emotion": getattr(result, "emotion", "") or "",
                    "camera_focus": getattr(result, "camera_focus", "") or "",
                    "importance_score": float(getattr(result, "importance_score", 0.0) or 0.0),
                    "scene_tension": float(getattr(result, "scene_tension", 0.0) or 0.0),
                    "vision_confidence": float(getattr(result, "vision_confidence", 0.0) or 0.0),
                    # Raw OCR đã phân loại từ Vision, lưu cho audit. UI ẩn
                    # mặc định, hiện qua toggle "Audit" — không ghép vào TTS.
                    "ocr_raw_typed": list(getattr(result, "ocr_raw_typed", []) or []),
                    "characters_visible": list(getattr(result, "characters_visible", []) or []),
                    "unmatched_candidates": list(getattr(result, "unmatched_candidates", []) or []),
                    "critic_score": float(getattr(result, "critic_score", 0.0) or 0.0),
                    "critic_issues": list(getattr(result, "critic_issues", []) or []),
                    "rounds": int(getattr(result, "rounds", 0) or 0),
                    "speaker_id": getattr(result, "speaker_id", "") or "",
                    "needs_review": bool(getattr(result, "needs_review", False)),
                    "prosody": dict(getattr(result, "prosody", {}) or {}),
                }
                save_meta_fn(frame_index, meta)

        results = await agent.run(
            self._to_frame_refs(frames),
            on_frame=_persist,
            cancel_check=cancel_check,
            job_id=job_id,
            on_progress=on_progress,
        )
        narrations = [r.narration_text for r in results]
        cancelled = bool(cancel_check and cancel_check())
        status = "cancelled" if cancelled and len(results) < len(frames) else "completed"

        # Story Brain: WikiBuilder consolidate sau run (auto-extract chars + summary)
        if status == "completed" and results:
            try:
                story_ctx = getattr(self._project_service.manager, "get_story_context", lambda: {})()
                story_id = str((story_ctx or {}).get("story_id") or "").strip()
                if story_id:
                    from app_backend.core.story_context_service import StoryContextService
                    svc = StoryContextService.get_instance()
                    store = StoryBrainStore(svc)
                    router = build_chat_router(project_dir=self._get_project_dir())
                    from app_backend.narration.ai.settings_resolver import resolve_call_profiles
                    from app_backend.core.settings import Settings
                    profiles = resolve_call_profiles(Settings.load_ai_settings())
                    builder = WikiBuilder(store, router=router, profile=profiles.get("writer"))
                    project_uid = self._project_service.manager.get_project_uid()
                    consolidation = await builder.consolidate(
                        story_id=story_id,
                        project_uid=project_uid,
                        chapter_index=1,
                        frame_results=results,
                    )
                    logger.info("narration_pipeline.wiki_consolidate result=%s", consolidation)
            except Exception as exc:
                logger.warning("narration_pipeline.wiki_consolidate_failed: %s", exc)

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
            on_progress=on_progress,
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
            on_progress=on_progress,
        )
