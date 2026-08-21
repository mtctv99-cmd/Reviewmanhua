from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.chapter_context import ChapterContext
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.graph import build_narration_graph, run_narration_batch
from app_backend.narration.graph_state import create_initial_state
from app_backend.narration.logic_agent import LogicAgent
from app_backend.narration.models import Evidence, FrameEvidence, FrameRef, FrameResult
from app_backend.narration.qc_repair_agent import QCRepairAgent
from app_backend.narration.vision_stream import VisionAnalyzer
from app_backend.narration.writer_agent import WriterAgent

logger = logging.getLogger("MKStudio.Narration.Pipeline")

OnProgressCallback = Callable[[str, int, dict[str, Any] | None], None]


def _resolve_speaker(ev: Evidence | None, logic_guidance: Any = None) -> str:
    """Resolve speaker_id from LogicGuidance / Evidence.

    Priority:
      1. logic_guidance.must_include_lines[].speaker — resolved by Logic
      2. evidence.ocr_typed[].speaker_id — raw from Vision
      3. "unknown"
    """
    if (
        logic_guidance
        and hasattr(logic_guidance, "must_include_lines")
        and logic_guidance.must_include_lines
    ):
        for line in logic_guidance.must_include_lines:
            s = str(line.get("speaker", "") or "").strip()
            if s and s not in ("unknown", "unknown_speaker"):
                return s
    if ev and ev.ocr_typed:
        for ocr in ev.ocr_typed:
            kind = str(ocr.get("type", "") or "").strip()
            if kind in ("dialogue", "inner_thought"):
                sid = str(ocr.get("speaker_id", "") or "").strip()
                if sid and sid not in ("unknown", "unknown_speaker"):
                    return sid
    return "unknown"


class NarrationPipeline:
    """Luồng tạo Text theo kiến trúc 5 trạm LangGraph: Vision -> Logic -> Writer -> QC -> Repair -> Memory."""

    def __init__(
        self,
        router: ChatRouter,
        profiles: dict[str, CallProfile],
        character_bible: CharacterBible | None = None,
        project_service: Any = None,
        event_hub: Any = None,
        story_context_service: Any = None,
    ):
        self._router = router
        self._profiles = profiles
        self._bible = character_bible if character_bible is not None else CharacterBible()
        self._project_service = project_service
        self._event_hub = event_hub
        self._story_context_service = story_context_service
        self._graph = build_narration_graph()

    async def run(
        self,
        frames: list[FrameRef],
        *,
        force: bool = False,
        start_frame_index: int = 0,
        chapter_index: int = 1,
        cancel_check: Callable[[], bool] | None = None,
        on_progress: OnProgressCallback | None = None,
        job_id: str = "",
        persist_callback: Callable[[FrameResult], None] | None = None,
    ) -> list[FrameResult]:
        if not frames:
            return []

        total = len(frames)
        logger.info(f"pipeline.run starting frames={total} start={start_frame_index}")

        # 1. Khởi tạo Context
        story_id = ""
        if self._project_service:
            try:
                manager = getattr(self._project_service, "manager", None)
                get_ctx = getattr(manager, "get_story_context", None) if manager else None
                if callable(get_ctx):
                    story_ctx = get_ctx() or {}
                    story_id = str(story_ctx.get("story_id") or "").strip()
            except Exception as exc:
                logger.warning(f"pipeline.story_id_err: {exc}")

        if (
            story_id
            and self._story_context_service
            and hasattr(self._bible, "load_from_story_brain")
        ):
            self._bible.load_from_story_brain(story_id)

        # Merge xung_ho_policy từ project settings
        if self._project_service and hasattr(self._bible, "load_from_project_settings"):
            self._bible.load_from_project_settings(self._project_service)

        chapter_context = ChapterContext(story_id=story_id)
        chapter_context.set_total_frames(total)
        chapter_context.set_bible(self._bible)

        # Seed context từ DB — context xuyên chapter/project
        if story_id and self._story_context_service:
            chapter_context.load_previous_context(
                self._story_context_service, story_id, chapter_index
            )

        # 2. Khởi tạo Agents
        vision_profile = self._profiles.get("vision") or CallProfile(call_site="vision")
        logic_profile = self._profiles.get("logic") or CallProfile(call_site="logic")
        writer_profile = self._profiles.get("writer") or CallProfile(call_site="writer")
        critic_profile = self._profiles.get("critic") or CallProfile(call_site="critic")
        repair_profile = self._profiles.get("repair") or CallProfile(call_site="repair")

        vision_analyzer = VisionAnalyzer(
            router=self._router,
            profile=vision_profile,
            character_bible=self._bible,
            chapter_context=chapter_context,
        )
        logic_agent = LogicAgent(
            router=self._router, profile=logic_profile, character_bible=self._bible
        )
        writer_agent = WriterAgent(
            router=self._router, profile=writer_profile, character_bible=self._bible
        )
        qc_repair_agent = QCRepairAgent(
            router=self._router, qc_profile=critic_profile, repair_profile=repair_profile
        )

        results: list[FrameResult] = []
        frames_processed = 0
        rolling_summary = ""

        # Helper lưu OCR và Result
        def _publish_frame_result(result_obj: FrameResult, message: str) -> None:
            if persist_callback:
                persist_callback(result_obj)
            if on_progress:
                completed = len(results)
                slim = {
                    "frame_index": result_obj.frame_index,
                    "narration_text": result_obj.narration_text,
                }
                if result_obj.error:
                    slim["error"] = result_obj.error
                on_progress(
                    message,
                    int(completed / total * 100),
                    {
                        "phase": "text",
                        "frame_index": result_obj.frame_index,
                        "completed": completed,
                        "total_frames": total,
                        "frame_result": slim,
                    },
                )

        BATCH_SIZE = 5
        shared_evidences: dict[int, Evidence] = {}
        ready_events: dict[int, asyncio.Event] = {f.index: asyncio.Event() for f in frames}

        # ── Background Continuous Vision Producer (Chạy trước 4-5 frame/lần liên tục) ──
        async def _continuous_vision_producer() -> None:
            """Vision Producer chạy nền liên tục 4-5 frame 1 lần, bơm dữ kiện vào buffer không dừng."""
            logger.info("pipeline.vision_producer started for %d frames", total)
            vision_history: list[str] = []
            for v_start in range(0, total, BATCH_SIZE):
                if cancel_check and cancel_check():
                    logger.info("pipeline.vision_producer cancelled")
                    break

                v_frames = frames[v_start : v_start + BATCH_SIZE]
                try:
                    ev_list = await vision_analyzer.analyze_batch(
                        v_frames, vision_history=vision_history
                    )
                except Exception as exc:
                    logger.warning("pipeline.vision_producer batch error v_start=%d: %s", v_start, exc)
                    ev_list = [
                        FrameEvidence(frame_index=f.index, extraction_failed=True)
                        for f in v_frames
                    ]

                for idx, f_ref in enumerate(v_frames):
                    ev = ev_list[idx] if idx < len(ev_list) else FrameEvidence(frame_index=f_ref.index, extraction_failed=True)
                    shared_evidences[f_ref.index] = ev
                    ready_events[f_ref.index].set()
                    if ev.visual_event:
                        vision_history.append(f"F{f_ref.index}: {ev.visual_event}")

            logger.info("pipeline.vision_producer finished scanning all %d frames", total)

        # Khởi động Vision Producer chạy nền song song
        vision_task = asyncio.create_task(_continuous_vision_producer())

        try:
            # Process frames in batches through the 4-Tier StateGraph Engine (Consumer Loop)
            for batch_start in range(0, len(frames), BATCH_SIZE):
                if cancel_check and cancel_check():
                    logger.info("pipeline.cancelled")
                    break

                batch_frames = frames[batch_start : batch_start + BATCH_SIZE]
                current_frame_ids = [f.index for f in batch_frames]
                images_paths = {f.index: f.image_path for f in batch_frames}

                # Đợi Vision Producer bơm xong dữ kiện cho batch hiện tại
                wait_events = [ready_events[fid].wait() for fid in current_frame_ids if fid in ready_events]
                if wait_events:
                    try:
                        await asyncio.wait_for(asyncio.gather(*wait_events), timeout=180)
                    except asyncio.TimeoutError:
                        logger.warning("pipeline.wait_vision_timeout batch=%s", current_frame_ids)

                # Nạp evidences của batch hiện tại và Lookahead Preview từ các frame tiếp theo
                batch_evidences: dict[int, FrameEvidence] = {}
                for fid in current_frame_ids:
                    batch_evidences[fid] = shared_evidences.get(
                        fid, FrameEvidence(frame_index=fid, extraction_failed=True)
                    )

                unlocked_set = set()
                if self._bible and hasattr(self._bible, "all_entries"):
                    unlocked_set = {
                        e.canonical_name
                        for e in self._bible.all_entries()
                        if getattr(e, "unlocked", False) and getattr(e, "canonical_name", "")
                    }

                initial_state = create_initial_state(
                    current_frame_ids=current_frame_ids,
                    images_paths=images_paths,
                    rolling_summary=rolling_summary,
                    character_bible=self._bible,
                    unlocked_characters=unlocked_set,
                    chapter_index=chapter_index,
                    story_id=story_id,
                    job_id=job_id,
                )
                initial_state["evidences"] = batch_evidences

                config = {
                    "vision_analyzer": vision_analyzer,
                    "logic_agent": logic_agent,
                    "writer_agent": writer_agent,
                    "qc_agent": qc_repair_agent,
                    "repair_agent": qc_repair_agent,
                    "chapter_context": chapter_context,
                    "lookahead_buffer": shared_evidences,
                    "configurable": {
                        "thread_id": f"{story_id or 'default'}_ch{chapter_index}_{job_id or 'run'}"
                    },
                }

                # Execute StateGraph batch (Logic Planner -> Writer -> QC -> Repair -> Memory)
                final_state = await run_narration_batch(
                    initial_state,
                    graph=self._graph,
                    config=config,
                )

                # Extract outputs
                evidences = final_state.get("evidences", batch_evidences)
                logic_guidance = final_state.get("logic_guidance", {})
                final_scripts = final_state.get("final_scripts", {})
                draft_scripts = final_state.get("draft_scripts", {})
                rolling_summary = final_state.get("rolling_summary", rolling_summary)

                for f_ref in batch_frames:
                    fid = f_ref.index
                    ev = evidences.get(fid)
                    guidance = logic_guidance.get(fid)
                    script = final_scripts.get(fid) or draft_scripts.get(fid, "")

                    error_msg = ""
                    if not ev or ev.extraction_failed:
                        error_msg = "Vision analysis failed"
                        if not script:
                            ocr_texts = (
                                [t.get("text", "") for t in ev.ocr_typed if t.get("text")]
                                if ev and ev.ocr_typed
                                else []
                            )
                            script = "; ".join(ocr_texts) if ocr_texts else ""

                    speaker_id = _resolve_speaker(ev, guidance)

                    frame_res = FrameResult(
                        frame_index=fid,
                        narration_text=script,
                        error=error_msg,
                        scene_id=f"scene_{fid}",
                        scene_purpose=ev.frame_type if ev else "action",
                        visual_event=ev.visual_event if ev else "",
                        scene_description=(ev.visual_event[:200] if ev and ev.visual_event else ""),
                        emotion=ev.emotion if ev else "",
                        camera_focus=ev.camera_focus if ev else "",
                        importance_score=ev.importance_score if ev else 0.5,
                        scene_tension=ev.scene_tension if ev else 0.0,
                        vision_confidence=ev.confidence if ev else 0.0,
                        ocr_raw_typed=[dict(t) for t in ev.ocr_typed] if ev and ev.ocr_typed else [],
                        characters_visible=ev.characters_visible if ev else [],
                        speaker_id=speaker_id,
                    )

                    # Save OCR to project service if requested
                    if self._project_service and guidance and guidance.must_include_lines:
                        try:
                            save_fn = getattr(self._project_service, "save_generated_frame_ocr", None)
                            if callable(save_fn):
                                must_includes = [
                                    line.get("text", "")
                                    for line in guidance.must_include_lines
                                    if line.get("text")
                                ]
                                if must_includes:
                                    save_fn(fid, "; ".join(must_includes))
                        except Exception:
                            pass

                    results.append(frame_res)
                    frames_processed += 1

                    # Update chapter_context
                    if ev:
                        chapter_context.update_from_evidence(
                            frame_index=fid,
                            visual_event=ev.visual_event,
                            characters_visible=ev.characters_visible,
                            ocr_typed=ev.ocr_typed,
                            emotion=ev.emotion,
                            importance_score=ev.importance_score,
                            event_summary=guidance.focus if guidance else "",
                        )
                    chapter_context.add_narration(script)

                    _publish_frame_result(
                        frame_res,
                        f"Frame {frames_processed}/{total}" + (" (vision failed)" if error_msg else ""),
                    )
        finally:
            if not vision_task.done():
                vision_task.cancel()
                try:
                    await vision_task
                except (asyncio.CancelledError, Exception):
                    pass

        return results
