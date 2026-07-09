"""NarrationPipeline — orchestrator for the 4-station architecture.

Runs Vision (Trạm 1, batch 3 frames) → Context Builder (Trạm 2)
→ Writer (Trạm 3) → QC (Trạm 4). Handles persistence, events,
and cancellation.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.chapter_context import ChapterContext
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.consistency_check import ConsistencyChecker
from app_backend.narration.models import (
    Draft,
    Evidence,
    FrameRef,
    FrameResult,
)
from app_backend.narration.reviewer import ScriptReviewer
from app_backend.narration.vision_stream import VisionAnalyzer
from app_backend.narration.visual_history import (
    load_visual_history_by_budget,
    truncate_visual_history,
)

logger = logging.getLogger("MKStudio.Narration.Pipeline")

OnProgressCallback = Callable[[str, int, dict[str, Any] | None], None]


# Helpers ────────────────────────────────────────────────────────

def _merge_preserve_quotes(old_text: str, new_text: str) -> str:
    """Giữ nguyên nội dung trong "" từ bản cũ nếu bản mới xóa/sửa mất.
    """
    import re
    old_quotes = re.findall(r'"([^"]*)"', old_text)
    new_quotes = re.findall(r'"([^"]*)"', new_text)
    if not old_quotes:
        return new_text
    # Tìm quote cũ bị thiếu trong bản mới
    missing = [q for q in old_quotes if len(q) > 8 and q not in new_quotes]
    if not missing:
        return new_text
    # Append quote bị thiếu vào cuối câu
    suffix = new_text.rstrip(".!?,;:。！？，；： ")
    for q in missing:
        suffix += f' "{q}"'
    return suffix + "." if not suffix.endswith((".", "!", "?", "。")) else suffix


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
        2. Load visual history
        3. Create ChapterContext
        4. VisionAnalyzer + ScriptReviewer + ContextBuilder
        5. For each batch of 3 frames: Vision (Trạm 1) → per-frame Context (Trạm 2) + Writer (Trạm 3)
        6. QC batch review (Trạm 4) every 5-8 frames
        7. Optional: Consistency Check & Auto-fix
        8. Persist results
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
                        await asyncio.to_thread(truncate_visual_history, project_dir, 0)
            except Exception as exc:
                logger.warning("pipeline.project_dir_error: %s", exc)

        visual_history = []
        if project_dir:
            try:
                visual_history = await asyncio.to_thread(
                    load_visual_history_by_budget, project_dir, 30000
                )
            except Exception as exc:
                logger.warning("pipeline.load_visual_history_error: %s", exc)

        # ── 3. Create ChapterContext (3-tầng memory) ──────────────
        chapter_context = ChapterContext(story_id=story_id)
        chapter_context.set_total_frames(total)
        chapter_context.set_bible(self._bible)

        # ── 4. Start stations ────────────────────────────────────
        vision_profile = self._profiles.get("vision")
        writer_profile = self._profiles.get("writer")

        analyzer = VisionAnalyzer(
            router=self._router,
            profile=vision_profile,
            character_bible=self._bible,
            chapter_context=chapter_context,
        )

        reviewer = ScriptReviewer(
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
                    logger.info(
                        "pipeline.run preloaded %d history frames for context",
                        len(initial_history_frames),
                    )
            except Exception as exc:
                logger.warning("pipeline.run failed to preload history frames: %s", exc)

        # ── 5. Initialize ContextBuilder (Trạm 2) ──────────────
        from app_backend.narration.agent_context import ContextBuilder

        context_builder = ContextBuilder(
            router=self._router,
            profile=writer_profile,
            character_bible=self._bible,
        )

        # ── 6. Start 4-trạm execution (Vision streaming) ──────
        tasks: list[asyncio.Task] = []
        try:
            results: list[FrameResult] = []
            history_frames: list[FrameRef] = (
                list(initial_history_frames) if initial_history_frames else []
            )
            VISION_BATCH_SIZE = 3
            qc_batch: list[tuple[FrameRef, Draft, Evidence]] = []
            evidence_queue: asyncio.Queue = asyncio.Queue(maxsize=32)

            # Vision chạy riêng (background), bơm Evidence vào queue
            async def _vision_worker():
                for batch_start in range(0, len(frames), VISION_BATCH_SIZE):
                    if cancel_check and cancel_check():
                        break
                    batch = frames[batch_start : batch_start + VISION_BATCH_SIZE]
                    logger.info("pipeline.vision_batch frames=%s", [f.index for f in batch])
                    evidences = await analyzer.analyze_batch(batch)
                    for i, ev in enumerate(evidences):
                        frame = batch[i] if i < len(batch) else None
                        await evidence_queue.put((ev, frame, batch_start + i))
                # Signal end
                await evidence_queue.put(None)

            vision_task = asyncio.create_task(_vision_worker())
            tasks.append(vision_task)
            frames_processed = 0

            # Consumer: nhận Evidence từ queue và xử lý Context + Writer
            while frames_processed < len(frames):
                if cancel_check and cancel_check():
                    break

                item = await evidence_queue.get()
                if item is None:
                    break
                ev, frame, _batch_idx = item

                # Retry nếu extraction_failed (cần giữ image_path để vision có ảnh)
                if ev.extraction_failed and frame and frame.image_path:
                    logger.info("pipeline.retry_single frame=%d", ev.frame_index)
                    retry = await analyzer.analyze_batch([FrameRef(index=ev.frame_index, image_path=frame.image_path)])
                    if retry and not retry[0].extraction_failed:
                        ev = retry[0]

                # Mở khóa tên nhân vật từ OCR
                if not ev.extraction_failed and ev.ocr_typed:
                    ocr_texts = [t.get("text", "") for t in ev.ocr_typed if t.get("text")]
                    if ocr_texts:
                        self._bible.try_unlock_from_ocr(ocr_texts, ev.frame_index)

                # TRẠM 2: Context Builder
                plan = await context_builder.build(
                    ev, frame.image_path if frame else "",
                    chapter_context=chapter_context,
                    recent_narrations=chapter_context.narrations if hasattr(chapter_context, "narrations") else None,
                )
                if plan.must_keep_ocr and self._project_service:
                    try:
                        save_fn = getattr(self._project_service, "save_generated_frame_ocr", None)
                        if callable(save_fn):
                            save_fn(ev.frame_index, "\n".join(plan.must_keep_ocr))
                    except Exception as exc:
                        logger.warning("pipeline.save_ocr_failed frame=%d err=%s", ev.frame_index, exc)

                # TRẠM 3: Writer
                prev_narration = chapter_context.narrations[-1] if chapter_context.narrations else ""
                draft = await reviewer.write(
                    ev, plan,
                    chapter_context=chapter_context,
                    character_bible=self._bible,
                    prev_narration=prev_narration,
                )
                draft = await reviewer.self_review(draft, ev)

                # Cập nhật ChapterContext
                fi = ev.frame_index
                if not ev.extraction_failed:
                    from app_backend.narration.models import VisionOutput
                    temp_out = VisionOutput(
                        frame_index=fi,
                        frame_type=ev.frame_type,
                        visual_event=ev.visual_event,
                        characters=[{"id": c} for c in ev.characters_visible],
                        text_elements=ev.ocr_typed,
                        emotion=ev.emotion,
                        camera_focus=ev.camera_focus,
                        importance_score=ev.importance_score,
                        scene_tension=ev.scene_tension,
                        confidence=ev.confidence,
                        narration_text=draft.text,
                    )
                    chapter_context.update_frame_summary(temp_out)
                chapter_context.add_narration(draft.text)

                # Tạo FrameResult
                speaker_id = draft.speaker_id or ""
                if not speaker_id and ev.ocr_typed:
                    for ocr in ev.ocr_typed:
                        sid = ocr.get("speaker_id", "")
                        if sid and not sid.startswith("unknown"):
                            speaker_id = sid
                            break

                temp_result = FrameResult(
                    frame_index=fi,
                    narration_text=draft.text,
                    scene_id=f"scene_{fi}",
                    scene_purpose=ev.frame_type,
                    visual_event=ev.visual_event,
                    scene_description=ev.visual_event[:200],
                    emotion=ev.emotion,
                    camera_focus=ev.camera_focus,
                    importance_score=ev.importance_score,
                    scene_tension=ev.scene_tension,
                    vision_confidence=ev.confidence,
                    ocr_raw_typed=[{"text": t.get("text", ""), "type": t.get("type", "?")} for t in ev.ocr_typed],
                    characters_visible=ev.characters_visible,
                    speaker_id=speaker_id,
                )
                results.append(temp_result)
                if persist_callback:
                    persist_callback(temp_result)

                # Cập nhật visual_history
                if ev.visual_event:
                    emo_suffix = f" (Cảm xúc: {ev.emotion})" if ev.emotion else ""
                    visual_history.append(f"F{fi}: {ev.visual_event}{emo_suffix}")

                # Gom batch cho QC
                qc_batch.append((fi, draft, ev))
                frames_processed += 1

                # Progress
                if on_progress:
                    pct = int(frames_processed / total * 100) if total > 0 else 0
                    on_progress(f"Frame {frames_processed}/{total}", pct, {"frame_index": fi, "total": total})

                # Lưu frame vào history
                if frame:
                    history_frames.append(frame)
                    if len(history_frames) > 4:
                        history_frames.pop(0)

                # ── TRẠM 4: QC batch mỗi 5-8 frame ────────────
                if len(qc_batch) >= 5 or (frames_processed >= total and qc_batch):
                    logger.info("pipeline.qc_batch running batch_size=%d", len(qc_batch))
                    qc_drafts = [Draft(frame_index=fi, text=d.text) for fi, d, _ in qc_batch]
                    qc_evidences = [ev for _, _, ev in qc_batch]
                    reviewed = await reviewer.review_batch(qc_drafts, qc_evidences)

                    for (fi, d, ev), rd in zip(qc_batch, reviewed):
                        rd = await reviewer.self_review(rd, ev)
                        for r in results:
                            if r.frame_index == fi:
                                r.narration_text = rd.text
                                if persist_callback:
                                    persist_callback(r)
                                break

                    # Ghi visual events batch
                    if project_dir:
                        try:
                            from app_backend.narration.visual_history import append_visual_events_batch
                            batch_visual = [
                                {"frame_index": fi, "visual_event": ev.visual_event,
                                 "characters": ", ".join(ev.characters_visible), "emotion": ev.emotion}
                                for fi, _, ev in qc_batch if ev.visual_event
                            ]
                            await asyncio.to_thread(append_visual_events_batch, project_dir, batch_visual)
                        except Exception as exc:
                            logger.warning("pipeline.write_visual_history_error: %s", exc)

                    qc_batch.clear()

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

        # ── 8. Consistency check & Auto-Fix (optional) — only if profile available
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
                    logger.info("pipeline.consistency_issues: %d found. Starting auto-fix...", len(issues))
                    # Tạo map index -> result để truy xuất nhanh
                    result_map = {r.frame_index: r for r in results}

                    fixed_count = 0
                    for issue in issues:
                        if not isinstance(issue, dict):
                            continue
                        f_idx = issue.get("frame_index")
                        suggested = issue.get("suggested_text")

                        if f_idx is not None and suggested:
                            try:
                                f_idx_int = int(f_idx)
                                r = result_map.get(f_idx_int)
                                if r:
                                    old_text = r.narration_text
                                    suggested_clean = str(suggested).strip()
                                    # Bảo vệ nội dung trong ngoặc kép: nếu consistency checker sửa/xóa
                                    # nội dung trong quotes, khôi phục từ bản gốc
                                    r.narration_text = _merge_preserve_quotes(
                                        old_text, suggested_clean
                                    )
                                    # Gọi persist_callback để ghi đè kết quả đã sửa xuống project DB/file
                                    if persist_callback:
                                        persist_callback(r)
                                    logger.info(
                                        "pipeline.auto_fix: fixed frame %d | old: '%s' -> new: '%s'",
                                        f_idx_int, old_text, r.narration_text
                                    )
                                    fixed_count += 1
                            except Exception as e:
                                logger.warning("pipeline.auto_fix_failed_for_frame %s: %s", f_idx, e)

                    logger.info("pipeline.auto_fix done: auto-fixed %d/%d issues", fixed_count, len(issues))
            except Exception as exc:
                logger.warning("pipeline.consistency_check_and_fix_error: %s", exc)

        logger.info("pipeline.run done frames=%d results=%d", total, len(results))
        return results
