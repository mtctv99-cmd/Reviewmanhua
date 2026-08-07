from __future__ import annotations

import asyncio
import dataclasses
import logging
from dataclasses import asdict
from typing import Any, Callable

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.chapter_context import ChapterContext
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.logic_agent import LogicAgent
from app_backend.narration.models import Evidence, FrameRef, FrameResult, LogicOutput, WriterOutput
from app_backend.narration.qc_repair_agent import QCRepairAgent
from app_backend.narration.vision_stream import VisionAnalyzer
from app_backend.narration.visual_history import (
    load_visual_history_by_budget,
    truncate_visual_history,
)
from app_backend.narration.writer_agent import WriterAgent

logger = logging.getLogger("MKStudio.Narration.Pipeline")

OnProgressCallback = Callable[[str, int, dict[str, Any] | None], None]


def _resolve_speaker(ev: Evidence, logic_out: LogicOutput | None) -> str:
    """Resolve speaker_id từ Evidence + LogicOutput.

    Priority:
      1. logic_out.ocr_translations[].speaker — đã resolve qua LogicAgent
      2. evidence.ocr_typed[].speaker_id — raw từ VisionAnalyzer
      3. \"unknown\"
    """
    if logic_out and logic_out.ocr_translations:
        for ot in logic_out.ocr_translations:
            if ot.type in ("dialogue", "inner_thought"):
                s = (ot.speaker or "").strip()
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
    """Luồng tạo Text theo kiến trúc 5 trạm: Vision -> Logic -> Writer -> QC -> Repair"""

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

        if story_id and self._story_context_service:
            self._bible.load_from_story_brain(story_id)

        # Merge xung_ho_policy từ project settings
        if self._project_service:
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
        vision_profile = self._profiles.get("vision")
        logic_profile = self._profiles.get("logic")
        writer_profile = self._profiles.get("writer")
        critic_profile = self._profiles.get("critic")
        repair_profile = self._profiles.get("repair")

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

        # 3. Trạng thái Runtime (Rolling Context)
        recent_events: list[str] = []
        prev_narration = ""
        results: list[FrameResult] = []
        qc_batch: list[tuple[Evidence, WriterOutput, FrameRef]] = []

        frames_processed = 0

        # Helper lưu OCR và Result
        # ponytail: ocr_raw_typed stripped from SSE payload — too fat for EventSource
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

        def _save_ocr_and_result(ev: Evidence, writer_out: WriterOutput):
            speaker_id = _resolve_speaker(ev, logic_out)
            temp_res = FrameResult(
                frame_index=ev.frame_index,
                narration_text=writer_out.tts_script,
                scene_id=f"scene_{ev.frame_index}",
                scene_purpose=ev.frame_type,
                visual_event=ev.visual_event,
                scene_description=ev.visual_event[:200],
                emotion=ev.emotion,
                camera_focus=ev.camera_focus,
                importance_score=ev.importance_score,
                scene_tension=ev.scene_tension,
                vision_confidence=ev.confidence,
                ocr_raw_typed=[dict(t) for t in ev.ocr_typed],
                characters_visible=ev.characters_visible,
                speaker_id=speaker_id,
            )
            for i, r in enumerate(results):
                if r.frame_index == ev.frame_index:
                    results[i] = temp_res
                    if persist_callback:
                        persist_callback(temp_res)
                    return
            results.append(temp_res)
            if persist_callback:
                persist_callback(temp_res)

        MAX_RECENT_CHARS = 5000
        VISION_BATCH = 3

        # ── Vision cache rolling batch ──────────────────────────
        vision_cache: dict[int, Evidence] = {}
        next_cache_start = VISION_BATCH
        _refill_tasks: list[asyncio.Task] = []  # track for cleanup

        def _needs_cache_refill() -> bool:
            return len(vision_cache) <= 1 and next_cache_start < len(frames)

        async def _refill_vision_cache() -> None:
            nonlocal next_cache_start
            end = min(next_cache_start + VISION_BATCH, len(frames))
            batch = frames[next_cache_start:end]
            if not batch:
                return
            evs = await vision_analyzer.analyze_batch(batch)
            for f_ref, ev in zip(batch, evs):
                if ev and not ev.extraction_failed:
                    vision_cache[f_ref.index] = ev
            next_cache_start = end

        # Pre-batch 3 frame đầu
        if len(frames) >= VISION_BATCH:
            batch = frames[:VISION_BATCH]
            evs = await vision_analyzer.analyze_batch(batch)
            for f_ref, ev in zip(batch, evs):
                if ev and not ev.extraction_failed:
                    vision_cache[f_ref.index] = ev
            next_cache_start = VISION_BATCH

        # Per-frame loop: Vision -> Logic -> Writer + context update
        for frame in frames:
            if cancel_check and cancel_check():
                break

            # TRẠM 1: Vision — ưu tiên cache
            ev = vision_cache.pop(frame.index, None)
            if not ev:
                evs = await vision_analyzer.analyze_batch([frame])
                ev = evs[0] if evs else None
            elif _needs_cache_refill():
                # Cache hit & sắp hết → batch tiếp background
                t = asyncio.ensure_future(_refill_vision_cache())
                _refill_tasks.append(t)
            if ev and ev.extraction_failed:
                logger.warning("pipeline.vision_retry frame=%s", frame.index)
                await asyncio.sleep(1)
                retry = await vision_analyzer.analyze_batch([frame])
                ev = retry[0] if retry else ev
                if ev.extraction_failed:
                    logger.warning("pipeline.vision_retry_exhausted frame=%s", frame.index)
            if not ev or ev.extraction_failed:
                logger.warning("pipeline.skip_no_vision frame=%s", frame.index)
                ocr_texts = []
                if ev and ev.ocr_typed:
                    ocr_texts = [t.get("text", "") for t in ev.ocr_typed if t.get("text")]
                fallback_text = "; ".join(ocr_texts) if ocr_texts else ""
                temp_res = FrameResult(
                    frame_index=frame.index,
                    narration_text=fallback_text,
                    error="Vision analysis failed",
                    scene_id=f"scene_{frame.index}",
                    scene_purpose="vision_failed",
                    visual_event=fallback_text,
                )
                results.append(temp_res)
                _publish_frame_result(temp_res, f"Frame vision failed, fallback used")
                continue

            # OCR unlock
            if not ev.extraction_failed and ev.ocr_typed:
                ocr_texts = [t.get("text", "") for t in ev.ocr_typed if t.get("text")]
                if ocr_texts:
                    self._bible.try_unlock_from_ocr(ocr_texts, ev.frame_index)

            # Preview frames từ vision_cache (trạm 1 đã phân tích trước)
            preview_ev = sorted(vision_cache.values(), key=lambda x: x.frame_index)

            # TRẠM 2: Logic
            logic_out = await logic_agent.analyze(
                evidence=ev,
                image_path=frame.image_path,
                chapter_context=chapter_context,
                recent_events=recent_events,
                preview_evidences=preview_ev,
            )

            # ── Fix speaker_id từ character_resolutions ──────────────
            # LogicAgent có ảnh gốc + recent events + chapter context → resolve chính xác hơn Vision.
            # Dùng character_resolutions (temp_id → Bible ID) để gán đúng speaker cho ocr_typed
            # và cập nhật characters_visible (resolve unknown → đúng ID).
            if logic_out and logic_out.character_resolutions:
                res_map = {
                    r.temp_id.lower(): r.resolved_character_id
                    for r in logic_out.character_resolutions
                    if r.resolved_character_id and not r.resolved_character_id.startswith("unknown")
                }
                if res_map:
                    for ocr in ev.ocr_typed:
                        raw = str(ocr.get("speaker_id", "") or "").strip().lower()
                        if raw in res_map:
                            ocr["speaker_id"] = res_map[raw]
                    ev.characters_visible = [
                        res_map.get(c.lower(), c) for c in ev.characters_visible
                    ]

            # Save OCR
            if self._project_service and logic_out.ocr_translations:
                try:
                    save_fn = getattr(self._project_service, "save_generated_frame_ocr", None)
                    if callable(save_fn):
                        must_includes = [
                            t.translated_vi for t in logic_out.ocr_translations if t.must_include
                        ]
                        if must_includes:
                            save_fn(ev.frame_index, "\\n".join(must_includes))
                except Exception as exc:
                    logger.warning(f"pipeline.save_ocr_failed frame={ev.frame_index} err={exc}")

            # Update Rolling Context (5000 ký tự)
            if logic_out.event_summary:
                sid = _resolve_speaker(ev, logic_out)
                if sid and sid != "unknown":
                    recent_events.append(f"F{ev.frame_index}: [{sid}] {logic_out.event_summary}")
                else:
                    recent_events.append(f"F{ev.frame_index}: {logic_out.event_summary}")
                total_recent = sum(len(e) + 1 for e in recent_events)
                while total_recent > MAX_RECENT_CHARS and len(recent_events) > 1:
                    recent_events.pop(0)
                    total_recent = sum(len(e) + 1 for e in recent_events)

            # Update ChapterContext TRƯỚC Writer — để Writer có frame store + history
            chapter_context.update_from_evidence(
                frame_index=ev.frame_index,
                visual_event=ev.visual_event,
                characters_visible=ev.characters_visible,
                ocr_typed=ev.ocr_typed,
                emotion=ev.emotion,
                importance_score=ev.importance_score,
                event_summary=logic_out.event_summary if logic_out else "",
            )

            # TRẠM 3: Writer — với rolling context, bible, chapter context đã update
            writer_out = await writer_agent.write(
                evidence=ev,
                logic_output=logic_out,
                chapter_context=chapter_context,
                prev_narration=prev_narration,
                recent_events=recent_events,
                bible=self._bible,
                preview_evidences=preview_ev,
            )
            # Self-review: dọn leaked ID, CJK, chưa unlock, "Người này"
            if writer_out.tts_script:
                from app_backend.narration.reviewer import self_review_text

                writer_out = dataclasses.replace(
                    writer_out,
                    tts_script=self_review_text(
                        text=writer_out.tts_script,
                        bible=self._bible,
                        characters_visible=ev.characters_visible,
                    ),
                )
            prev_narration = writer_out.tts_script
            chapter_context.add_narration(prev_narration)

            # Lưu narration ngay, không chờ QC batch
            _save_ocr_and_result(ev, writer_out)

            qc_batch.append((ev, writer_out, frame))
            frames_processed += 1
            if on_progress:
                pct = int(frames_processed / total * 100)
                on_progress(
                    f"Frame {frames_processed}/{total}",
                    pct,
                    {
                        "phase": "text",
                        "frame_index": ev.frame_index,
                        "completed": frames_processed,
                        "total_frames": total,
                        "frame_result": asdict(results[-1]) if results else None,
                        "text_done": frames_processed,
                        "text_total": total,
                    },
                )

            # TRẠM 4 & 5: QC + Repair mỗi 5 frames
            if len(qc_batch) >= 5 or frames_processed >= total:
                logger.info(f"pipeline.qc_repair_batch size={len(qc_batch)}")
                batch_for_qc = [(ev_b, w_out_b) for ev_b, w_out_b, _ in qc_batch]
                qc_report = await qc_repair_agent.review_batch(batch_for_qc)
                if qc_report.status != "pass" and qc_report.issues:
                    repair_out = await qc_repair_agent.repair(batch_for_qc, qc_report)
                    if repair_out and repair_out.repaired_scripts:
                        for ev_b, w_out_b, _ in qc_batch:
                            new_script = repair_out.repaired_scripts.get(ev_b.frame_index)
                            if new_script:
                                w_out_b.tts_script = new_script
                                # Cập nhật lại FrameResult + persist sau repair
                                for i, r in enumerate(results):
                                    if r.frame_index == ev_b.frame_index:
                                        results[i] = dataclasses.replace(
                                            r, narration_text=new_script
                                        )
                                        if persist_callback:
                                            persist_callback(results[i])
                                        break
                qc_batch.clear()

        # Cancel orphan cache refills — no point consuming RAM after pipeline ends
        for t in _refill_tasks:
            if not t.done():
                t.cancel()

        return results
