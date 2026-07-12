from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.chapter_context import ChapterContext
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.models import (
    FrameRef,
    FrameResult,
    Evidence,
    LogicOutput,
    WriterOutput
)
from app_backend.narration.vision_stream import VisionAnalyzer
from app_backend.narration.logic_agent import LogicAgent
from app_backend.narration.writer_agent import WriterAgent
from app_backend.narration.qc_repair_agent import QCRepairAgent
from app_backend.narration.visual_history import (
    load_visual_history_by_budget,
    truncate_visual_history,
)

logger = logging.getLogger("MKStudio.Narration.Pipeline")

OnProgressCallback = Callable[[str, int, dict[str, Any] | None], None]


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

        chapter_context = ChapterContext(story_id=story_id)
        chapter_context.set_total_frames(total)
        chapter_context.set_bible(self._bible)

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
        logic_agent = LogicAgent(router=self._router, profile=logic_profile, character_bible=self._bible)
        writer_agent = WriterAgent(router=self._router, profile=writer_profile, character_bible=self._bible)
        qc_repair_agent = QCRepairAgent(router=self._router, qc_profile=critic_profile, repair_profile=repair_profile)

        # 3. Trạng thái Runtime (Rolling Context)
        recent_events: list[str] = []
        prev_narration = ""
        results: list[FrameResult] = []
        qc_batch: list[tuple[Evidence, WriterOutput, FrameRef]] = []

        frames_processed = 0

        # Helper lưu OCR và Result
        def _save_ocr_and_result(ev: Evidence, writer_out: WriterOutput):
            speaker_id = "unknown"
            # Tìm speaker từ LogicOutput or raw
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
            # update results
            for i, r in enumerate(results):
                if r.frame_index == ev.frame_index:
                    results[i] = temp_res
                    if persist_callback:
                        persist_callback(temp_res)
                    return
            results.append(temp_res)
            if persist_callback:
                persist_callback(temp_res)

        # Xử lý từng frame (hoặc batch)
        # Để đơn giản và an toàn, ta xử lý tuần tự: Vision -> Logic -> Writer. Sau đó 5 frames thì QC -> Repair.
        for frame in frames:
            if cancel_check and cancel_check():
                break

            # TRẠM 1: Vision
            evidences = await vision_analyzer.analyze_batch([frame])
            ev = evidences[0] if evidences else None
            if ev and ev.extraction_failed:
                logger.warning("pipeline.vision_retry frame=%s", frame.index)
                await asyncio.sleep(1)
                retry_evidences = await vision_analyzer.analyze_batch([frame])
                ev = retry_evidences[0] if retry_evidences else ev
                if ev.extraction_failed:
                    logger.warning("pipeline.vision_retry_exhausted frame=%s", frame.index)
            if not ev:
                continue

            # Mở khóa nhân vật bằng raw OCR trước
            if not ev.extraction_failed and ev.ocr_typed:
                ocr_texts = [t.get("text", "") for t in ev.ocr_typed if t.get("text")]
                if ocr_texts:
                    self._bible.try_unlock_from_ocr(ocr_texts, ev.frame_index)

            # TRẠM 2: Logic
            logic_out = await logic_agent.analyze(
                evidence=ev,
                image_path=frame.image_path,
                chapter_context=chapter_context,
                recent_events=recent_events,
            )

            # Save OCR
            if self._project_service and logic_out.ocr_translations:
                try:
                    save_fn = getattr(self._project_service, "save_generated_frame_ocr", None)
                    if callable(save_fn):
                        must_includes = [t.translated_vi for t in logic_out.ocr_translations if t.must_include]
                        if must_includes:
                            save_fn(ev.frame_index, "\\n".join(must_includes))
                except Exception as exc:
                    logger.warning(f"pipeline.save_ocr_failed frame={ev.frame_index} err={exc}")

            # Update Rolling Context
            if logic_out.event_summary:
                recent_events.append(logic_out.event_summary)
                if len(recent_events) > 5:
                    recent_events.pop(0)

            # TRẠM 3: Writer
            writer_out = await writer_agent.write(
                evidence=ev,
                logic_output=logic_out,
                chapter_context=chapter_context,
                prev_narration=prev_narration,
            )
            prev_narration = writer_out.tts_script

            # Lưu trữ draft (không save vội)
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
                        "text_done": frames_processed,
                        "text_total": total,
                    },
                )

            # TRẠM 4 & 5: QC và Repair mỗi 5 frames
            if len(qc_batch) >= 5 or frames_processed >= total:
                logger.info(f"pipeline.qc_repair_batch size={len(qc_batch)}")
                batch_for_qc = [(ev_b, w_out_b) for ev_b, w_out_b, _ in qc_batch]
                
                # TRẠM 4: QC
                qc_report = await qc_repair_agent.review_batch(batch_for_qc)
                
                # TRẠM 5: Repair
                if qc_report.status != "pass" and qc_report.issues:
                    repair_out = await qc_repair_agent.repair(batch_for_qc, qc_report)
                    
                    if repair_out and repair_out.repaired_scripts:
                        for ev_b, w_out_b, _ in qc_batch:
                            new_script = repair_out.repaired_scripts.get(ev_b.frame_index)
                            if new_script:
                                w_out_b.tts_script = new_script

                # BÂY GIỜ MỚI LƯU KẾT QUẢ FINAL VÀ TRIGGER TTS
                for ev_b, w_out_b, _ in qc_batch:
                    _save_ocr_and_result(ev_b, w_out_b)

                qc_batch.clear()

        return results
