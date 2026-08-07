"""NarrationPipelineService — single Run-button text generation flow.

Uses NarrationPipeline (V3 unified) to process vision + narration in one pass.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app_backend.events.hub import EventHub
from app_backend.narration.engine_builder import build_chat_router, build_v3_pipeline
from app_backend.narration.models import FrameRef
from app_backend.story_brain.builder import WikiBuilder
from app_backend.story_brain.store import StoryBrainStore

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
        on_frame_text: Any | None = None,
    ) -> dict:
        full_rerun_from_start = force and start_frame_index == 0
        if full_rerun_from_start and hasattr(self._project_service, "clear_generated_frame_texts"):
            self._project_service.clear_generated_frame_texts(0)

        pipeline = build_v3_pipeline(
            project_service=self._project_service,
            event_hub=self._event_hub,
            project_dir=self._get_project_dir(),
        )
        save_fn = getattr(self._project_service, "save_generated_frame_text", None)
        save_ocr_fn = getattr(self._project_service, "save_generated_frame_ocr", None)
        save_meta_fn = getattr(self._project_service, "save_generated_frame_metadata", None)

        # Lấy chapter_index từ story context
        chapter_index = 1
        try:
            ctx = getattr(self._project_service.manager, "get_story_context", lambda: {})() or {}
            raw = ctx.get("chapter_index") or ctx.get("chapter") or 1
            chapter_index = int(raw)
        except (TypeError, ValueError, AttributeError):
            pass

        def _persist(result: Any) -> None:
            frame_index = int(result.frame_index)
            # Không ghi đè save_generated_frame_ocr — pipeline Trạm 2 (Context Builder)
            # đã lưu OCR đã dịch (tiếng Việt) qua save_generated_frame_ocr ở trên.
            # Raw OCR được lưu trong metadata.ocr_raw_typed bên dưới.
            if callable(save_meta_fn):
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
                    "ocr_raw_typed": list(getattr(result, "ocr_raw_typed", []) or []),
                    "characters_visible": list(getattr(result, "characters_visible", []) or []),
                    "unmatched_candidates": list(getattr(result, "unmatched_candidates", []) or []),
                    "critic_score": float(getattr(result, "critic_score", 0.0) or 0.0),
                    "critic_issues": list(getattr(result, "critic_issues", []) or []),
                    "rounds": int(getattr(result, "rounds", 0) or 0),
                    "speaker_id": getattr(result, "speaker_id", "") or "",
                    "needs_review": bool(getattr(result, "needs_review", False)),
                    "prosody": dict(getattr(result, "prosody", {}) or {}),
                    "error": getattr(result, "error", "") or "",
                }
                save_meta_fn(frame_index, meta)
            if callable(save_fn):
                save_fn(frame_index, result.narration_text)
            if callable(on_frame_text):
                on_frame_text(frame_index, result.narration_text)

        results = await pipeline.run(
            self._to_frame_refs(frames),
            force=force,
            start_frame_index=start_frame_index,
            chapter_index=chapter_index,
            cancel_check=cancel_check,
            job_id=job_id or "",
            on_progress=on_progress,
            persist_callback=_persist,
        )
        narrations = [r.narration_text for r in results]
        cancelled = bool(cancel_check and cancel_check())
        has_errors = any(getattr(r, "error", "") for r in results)
        status = (
            "cancelled"
            if cancelled and len(results) < len(frames)
            else ("completed_with_errors" if has_errors else "completed")
        )

        # Story Brain: WikiBuilder consolidate sau run
        wiki_error = None
        if status == "completed" and results:
            try:
                story_ctx = getattr(
                    self._project_service.manager, "get_story_context", lambda: {}
                )()
                story_id = str((story_ctx or {}).get("story_id") or "").strip()
                if story_id:
                    from app_backend.core.story_context_service import StoryContextService

                    svc = StoryContextService.get_instance()
                    store = StoryBrainStore(svc)
                    router = build_chat_router(project_dir=self._get_project_dir())
                    from app_backend.core.settings import Settings
                    from app_backend.narration.ai.settings_resolver import resolve_call_profiles

                    profiles = resolve_call_profiles(Settings.load_ai_settings())
                    builder = WikiBuilder(store, router=router, profile=profiles.get("writer"))
                    project_uid = self._project_service.manager.get_project_uid()
                    story_ctx = (
                        getattr(self._project_service.manager, "get_story_context", lambda: {})()
                        or {}
                    )
                    try:
                        chapter_index = int(
                            story_ctx.get("chapter_index") or story_ctx.get("chapter") or 1
                        )
                    except Exception:
                        chapter_index = 1
                    consolidation = await builder.consolidate(
                        story_id=story_id,
                        project_uid=project_uid,
                        chapter_index=chapter_index,
                        frame_results=results,
                    )
                    logger.info("narration_pipeline.wiki_consolidate result=%s", consolidation)
            except Exception as exc:
                logger.warning("narration_pipeline.wiki_consolidate_failed: %s", exc)
                wiki_error = str(exc)

        return {
            "status": status,
            "total_frames": len(frames),
            "narrations": narrations,
            "wiki_error": wiki_error,
        }

    async def run_batch(
        self,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Any | None = None,
        cancel_check: Any | None = None,
        start_frame_index: int = 0,
        continue_review: bool = False,
        job_id: str | None = None,
        on_frame_text: Any | None = None,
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
            on_frame_text=on_frame_text,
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
