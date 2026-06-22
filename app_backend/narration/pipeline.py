"""NarrationPipeline — orchestrator for the 3-station streaming architecture.

Runs Vision (Trạm 1) → Context Builder (Trạm 2) → Scriptwriter (Trạm 3)
as parallel async tasks connected by queues. Handles persistence, events,
and cancellation.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.chapter_context import ChapterContext
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.consistency_check import ConsistencyChecker
from app_backend.narration.context_builder import ContextBuilder
from app_backend.narration.models import (
    Draft,
    Evidence,
    FrameRef,
    FrameResult,
    SceneContext,
    VisionOutput,
)
from app_backend.narration.scriptwriter import Scriptwriter
from app_backend.narration.visual_history import (
    append_visual_event,
    load_visual_history_by_budget,
    truncate_visual_history,
)
from app_backend.narration.vision_stream import VisionAnalyzer

logger = logging.getLogger("MKStudio.Narration.Pipeline")

OnProgressCallback = Callable[[str, int, dict[str, Any] | None], None]


class NarrationPipeline:
    """Main pipeline orchestrator — runs 3 stations as parallel tasks."""

    def __init__(
        self,
        router: ChatRouter,
        profiles: dict[str, CallProfile],
        character_bible: CharacterBible,
        project_service: Any = None,
        event_hub: Any = None,
        story_context_service: Any = None,
    ):
        self._router = router
        self._profiles = profiles
        self._bible = character_bible
        self._project_service = project_service
        self._event_hub = event_hub
        self._story_context_service = story_context_service

    async def run(
        self,
        frames: list[FrameRef],
        *,
        force: bool = False,
        start_frame_index: int = 0,
        cancel_check: Callable[[], bool] | None = None,
        on_progress: OnProgressCallback | None = None,
        job_id: str = "",
        persist_callback: Callable[[FrameResult], None] | None = None,
    ) -> list[FrameResult]:
        """Run the full pipeline on all frames.

        Pipeline flow:
        1. Setup Character Bible
        2. Start Vision Stream (Trạm 1) → context_queue
        3. Start Context Builder (Trạm 2) → scene_queue
        4. Per scene: Scriptwriter (Trạm 3) writes narration
        5. Optional: Consistency Check
        6. Persist results
        """
        if not frames:
            logger.warning("pipeline.run called with 0 frames")
            return []

        total = len(frames)
        logger.info(
            "pipeline.run starting job=%s frames=%d start_frame_index=%d",
            job_id,
            total,
            start_frame_index,
        )

        # ── 1. Load Character Bible ──────────────────────────────
        story_id = ""
        if self._project_service:
            try:
                manager = getattr(self._project_service, "manager", None)
                get_ctx = getattr(manager, "get_story_context", None) if manager else None
                if callable(get_ctx):
                    story_ctx = get_ctx() or {}
                    story_id = str(story_ctx.get("story_id") or "").strip()
                
                if not story_id and hasattr(self._project_service, "get_current_project_summary"):
                    summary = self._project_service.get_current_project_summary() or {}
                    story_id = str(summary.get("story", {}).get("story_id", "")).strip()
            except Exception as exc:
                logger.warning("pipeline.run failed to resolve story_id: %s", exc)

        if story_id and self._story_context_service:
            self._bible.load_from_story_brain(story_id)
        # Fallback: load legacy story_bible from project settings
        if not self._bible.all_entries():
            self._bible.load_from_project_settings(self._project_service)

        # ── 2. Load visual history ───────────────────────────────
        project_dir = None
        if self._project_service and hasattr(self._project_service, "manager"):
            try:
                fp = getattr(self._project_service.manager, "file_path", None)
                if fp:
                    from pathlib import Path
                    project_dir = str(Path(str(fp)).resolve().parent)
                    if start_frame_index == 0:
                        truncate_visual_history(project_dir, 0)
            except Exception as exc:
                logger.warning("pipeline.project_dir_error: %s", exc)

        visual_history = []
        if project_dir:
            try:
                visual_history = load_visual_history_by_budget(project_dir, 30000)
            except Exception as exc:
                logger.warning("pipeline.load_visual_history_error: %s", exc)

        # ── 3. Create ChapterContext (3-tầng memory) ──────────────
        chapter_context = ChapterContext(story_id=story_id)
        chapter_context.set_total_frames(total)
        chapter_context.set_bible(self._bible)

        # ── 4. Create queues ─────────────────────────────────────
        vision_queue: asyncio.Queue = asyncio.Queue(maxsize=32)
        scene_queue: asyncio.Queue = asyncio.Queue(maxsize=16)

        # ── 5. Start stations ────────────────────────────────────
        vision_profile = self._profiles.get("vision")
        writer_profile = self._profiles.get("writer")
        summary_profile = self._profiles.get("summary")

        analyzer = VisionAnalyzer(
            router=self._router,
            profile=vision_profile,
            character_bible=self._bible,
            chapter_context=chapter_context,
        )

        builder = ContextBuilder(
            character_bible=self._bible,
            router=self._router,
            profile=summary_profile,
            chapter_context=chapter_context,
        )

        writer = Scriptwriter(
            router=self._router,
            profile=writer_profile,
            character_bible=self._bible,
        )

        # ── Tự động nạp history_frames (bối cảnh 4 frame trước) nếu chạy lẻ hoặc chạy từ giữa chương
        initial_history_frames = []
        if frames and self._project_service and hasattr(self._project_service, "list_frames"):
            try:
                first_idx = frames[0].index
                if first_idx > 0:
                    all_project_frames = self._project_service.list_frames()
                    project_frame_refs = [
                        FrameRef(
                            index=int(f.get("index", i)),
                            image_path=str(f.get("image") or f.get("path") or ""),
                        )
                        for i, f in enumerate(all_project_frames)
                    ]
                    project_frame_refs.sort(key=lambda x: x.index)
                    prev_candidates = [f for f in project_frame_refs if f.index < first_idx]
                    initial_history_frames = prev_candidates[-4:]
                    logger.info("pipeline.run preloaded %d history frames for context", len(initial_history_frames))
            except Exception as exc:
                logger.warning("pipeline.run failed to preload history frames: %s", exc)

        # ── 5. Start streaming tasks ─────────────────────────────
        tasks: list[asyncio.Task] = []
        try:
            vision_task = asyncio.create_task(
                analyzer.stream(
                    frames,
                    vision_queue,
                    visual_history=visual_history,
                    cancel_check=cancel_check,
                    initial_history_frames=initial_history_frames,
                )
            )
            tasks.append(vision_task)

            context_task = asyncio.create_task(
                builder.consume(
                    vision_queue,
                    scene_queue,
                    cancel_check=cancel_check,
                )
            )
            tasks.append(context_task)

            # ── 6. Process scenes ────────────────────────────────
            results: list[FrameResult] = []
            scene_index = 0
            scene_context: SceneContext | None = None
            last_narration = ""

            while True:
                ctx: SceneContext | None = await scene_queue.get()
                if ctx is None:
                    break
                if cancel_check and cancel_check():
                    break

                scene_index += 1
                scene_context = ctx
                logger.info(
                    "pipeline.scene scene=%s frames=%d energy=%.2f is_end=%s",
                    ctx.scene_id,
                    len(ctx.frame_indices),
                    sum(ctx.energy_curve) / len(ctx.energy_curve) if ctx.energy_curve else 0,
                    ctx.is_scene_end,
                )

                for frame_idx, vo in zip(ctx.frame_indices, ctx.vision_outputs):
                    if cancel_check and cancel_check():
                        break

                    ev = analyzer.to_evidence(vo)

                    if self._event_hub:
                        try:
                            await self._event_hub.publish("pipeline.frame.progress", {
                                "job_id": job_id,
                                "frame_index": frame_idx,
                                "total": total,
                                "visual_event": vo.visual_event[:80],
                            })
                        except Exception:
                            pass

                    draft = await writer.write(
                        evidence=ev,
                        scene_context=scene_context,
                        chapter_context=chapter_context,
                        previous_narration=last_narration,
                        frame_duration=4.0,
                        scene_type=scene_context.boundary_type,
                    )

                    draft = await writer.self_review(draft, ev)
                    last_narration = draft.text
                    chapter_context.add_narration(draft.text)

                    result = FrameResult(
                        frame_index=frame_idx,
                        narration_text=draft.text,
                        scene_id=scene_context.scene_id,
                        scene_purpose=scene_context.boundary_type,
                        visual_event=vo.visual_event,
                        scene_description=scene_context.summary[:200],
                        emotion=vo.emotion,
                        camera_focus=vo.camera_focus,
                        importance_score=vo.importance_score,
                        scene_tension=vo.scene_tension,
                        vision_confidence=vo.confidence,
                        ocr_raw_typed=[
                            {"text": te.get("text", ""), "type": te.get("type", "?")}
                            for te in vo.text_elements
                        ],
                        characters_visible=[
                            c.get("id", "")
                            for c in vo.characters
                            if c.get("id", "")
                        ],
                    )
                    results.append(result)

                    if persist_callback:
                        persist_callback(result)

                    if project_dir and vo.visual_event:
                        char_names = ", ".join(
                            c.get("id", "") for c in vo.characters
                        )
                        try:
                            append_visual_event(
                                project_dir,
                                frame_idx,
                                vo.visual_event,
                                char_names,
                                vo.emotion,
                            )
                        except Exception as exc:
                            logger.warning("pipeline.append_visual_event_error: %s", exc)

                    if on_progress:
                        pct = int((frame_idx + 1) / total * 100) if total > 0 else 0
                        on_progress(
                            f"Frame {frame_idx + 1}/{total}",
                            pct,
                            {
                                "frame_index": frame_idx,
                                "total": total,
                                "scene_id": scene_context.scene_id,
                            },
                        )

        finally:
            # ── Cleanup: cancel background tasks on exit ────────
            for t in tasks:
                if not t.done():
                    t.cancel()
            for t in tasks:
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass

        # ── 7. Consistency check (optional) — only if profile available
        if writer_profile:
            try:
                checker = ConsistencyChecker(self._router, writer_profile)
                check_input = [
                    {
                        "frame_index": r.frame_index,
                        "visual_event": r.visual_event,
                        "narration_text": r.narration_text,
                        "characters_visible": r.characters_visible,
                    }
                    for r in results
                ]
                issues = await checker.check(check_input)
                if issues:
                    logger.info("pipeline.consistency_issues: %d found", len(issues))
            except Exception as exc:
                logger.warning("pipeline.consistency_check_error: %s", exc)

        logger.info(
            "pipeline.run done frames=%d results=%d", total, len(results)
        )
        return results
