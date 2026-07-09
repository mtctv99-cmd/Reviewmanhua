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
from app_backend.narration.models import (
    Draft,
    Evidence,
    FrameRef,
    FrameResult,
    VisionOutput,
)
from app_backend.narration.reviewer import ScriptReviewer
from app_backend.narration.vision_stream import VisionAnalyzer
from app_backend.narration.visual_history import (
    append_visual_event,
    load_visual_history_by_budget,
    truncate_visual_history,
)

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

        # ── 4. Create queues ─────────────────────────────────────
        vision_queue: asyncio.Queue = asyncio.Queue(maxsize=32)
        scene_queue: asyncio.Queue = asyncio.Queue(maxsize=16)

        # ── 5. Start stations ────────────────────────────────────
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

        # ── 5. Load project frame data for OCR text ────────────────
        all_project_frames: list[dict] = []
        if self._project_service and hasattr(self._project_service, "list_frames"):
            try:
                all_project_frames = self._project_service.list_frames()
            except Exception as exc:
                logger.warning("pipeline.run failed to fetch project frames: %s", exc)

        def _get_text_reup(frame_index: int) -> str:
            """Lấy bản dịch tiếng Việt (text_reup) từ project data."""
            for raw in all_project_frames:
                try:
                    if int(raw.get("index", -1)) == frame_index:
                        vi = str(raw.get("text") or "")
                        export = str(raw.get("text_export") or "")
                        if vi and export and vi != export:
                            return vi
                        return vi or export
                except Exception:
                    continue
            return ""

        # ── 6. Start sequential execution ────────────────────────
        tasks: list[asyncio.Task] = []
        try:
            results: list[FrameResult] = []
            history_frames: list[FrameRef] = (
                list(initial_history_frames) if initial_history_frames else []
            )

            # Cấu hình batch size cho bước Self-Review
            batch_size = 15
            pending_batch: list[tuple[FrameRef, VisionOutput, Evidence]] = []

            for i, frame in enumerate(frames):
                if cancel_check and cancel_check():
                    break

                # 1. Gọi Unified AI để phân tích hình ảnh và tạo lời dẫn nháp
                processed_ocr = _get_text_reup(frame.index)
                # Retry nếu extraction_failed (tối đa 2 lần)
                output = None
                for attempt in range(3):
                    output = await analyzer.analyze_unified(
                        frame,
                        history_frames,
                        visual_history=visual_history,
                        processed_ocr=processed_ocr,
                    )
                    if not output.extraction_failed or attempt == 2:
                        break
                    logger.info(
                        "pipeline.vision_retry frame=%d attempt=%d/3 reason=extraction_failed",
                        frame.index, attempt + 1,
                    )
                    await asyncio.sleep(0.5)

                if output is None:
                    output = VisionOutput(frame_index=frame.index, extraction_failed=True)

                if cancel_check and cancel_check():
                    break

                # Tự động mở khóa tên nhân vật từ OCR thoại/dẫn truyện
                if not output.extraction_failed and output.text_elements:
                    ocr_texts = [
                        te.get("text", "") for te in output.text_elements if te.get("text")
                    ]
                    if ocr_texts:
                        self._bible.try_unlock_from_ocr(ocr_texts, frame.index)

                # Cập nhật ChapterContext tức thì với tóm tắt frame thô để duy trì Story Arc mạch truyện cho các frame sau
                if not output.extraction_failed:
                    chapter_context.update_frame_summary(output)
                chapter_context.add_narration(output.narration_text)

                ev = analyzer.to_evidence(output)
                pending_batch.append((frame, output, ev))

                # Gửi event tiến trình tạm thời cho trạm 1 (Vision) qua event_hub
                if self._event_hub:
                    try:
                        await self._event_hub.publish(
                            "pipeline.frame.progress",
                            {
                                "job_id": job_id,
                                "frame_index": frame.index,
                                "total": total,
                                "visual_event": f"[Nháp] {output.visual_event[:60]}",
                            },
                        )
                    except Exception:
                        pass

                # Lưu kịch bản nháp thô lên dự án ngay lập tức để UI cập nhật chữ chạy tức thì (Real-time feedback)
                speaker_id = ""
                for te in output.text_elements:
                    sid = te.get("speaker_id", "")
                    if sid and not sid.startswith("unknown"):
                        speaker_id = sid
                        break
                temp_result = FrameResult(
                    frame_index=frame.index,
                    narration_text=output.narration_text,
                    scene_id=f"scene_{frame.index}",
                    scene_purpose=output.frame_type,
                    visual_event=output.visual_event,
                    scene_description=output.visual_event[:200],
                    emotion=output.emotion,
                    camera_focus=output.camera_focus,
                    importance_score=output.importance_score,
                    scene_tension=output.scene_tension,
                    vision_confidence=output.confidence,
                    ocr_raw_typed=[
                        {"text": te.get("text", ""), "type": te.get("type", "?")}
                        for te in output.text_elements
                    ],
                    characters_visible=[
                        c.get("id", "") for c in output.characters if c.get("id", "")
                    ],
                    speaker_id=speaker_id,
                )
                if persist_callback:
                    persist_callback(temp_result)

                # Kiểm tra xem có nên chạy review theo cụm (Batch Self-Review) hay chưa
                is_last_frame = i == len(frames) - 1
                if len(pending_batch) >= batch_size or is_last_frame:
                    logger.info(
                        "pipeline.batch_review running batch_size=%d triggering_frame=%d",
                        len(pending_batch),
                        frame.index,
                    )

                    # Chuẩn bị drafts thô để gửi đi review
                    batch_drafts = []
                    for f, out, e_val in pending_batch:
                        speaker_id = ""
                        for te in out.text_elements:
                            sid = te.get("speaker_id", "")
                            if sid and not sid.startswith("unknown"):
                                speaker_id = sid
                                break
                        batch_drafts.append(
                            Draft(
                                frame_index=f.index,
                                text=out.narration_text,
                                speaker_id=speaker_id,
                                is_narration_heavy=out.frame_type
                                in ("narration_only", "text_heavy"),
                            )
                        )

                    # Gọi AI review toàn bộ cụm
                    reviewed_drafts = await reviewer.review_batch(
                        batch_drafts,
                        [e_val for _, _, e_val in pending_batch],
                    )

                    batch_visual_events = []

                    # Xử lý kết quả sau review cho từng frame trong cụm
                    for (f, out, e_val), draft in zip(pending_batch, reviewed_drafts):
                        # Chạy self-review nhanh bằng regex để lọc từ cấm thô
                        draft = await reviewer.self_review(draft, e_val)

                        # Cập nhật ChapterContext với lời kể đã được tinh chỉnh
                        out.narration_text = draft.text
                        if not out.extraction_failed:
                            chapter_context.update_frame_summary(out)

                        # Thay thế bản nháp thô bằng bản đã được review trong narrations history
                        idx_in_batch = pending_batch.index((f, out, e_val))
                        pos = -(len(pending_batch) - idx_in_batch)
                        if pos < 0 and abs(pos) <= len(chapter_context.narrations):
                            chapter_context.narrations[pos] = draft.text

                        # Tạo kết quả FrameResult
                        result = FrameResult(
                            frame_index=f.index,
                            narration_text=draft.text,
                            scene_id=f"scene_{f.index}",
                            scene_purpose=out.frame_type,
                            visual_event=out.visual_event,
                            scene_description=out.visual_event[:200],
                            emotion=out.emotion,
                            camera_focus=out.camera_focus,
                            importance_score=out.importance_score,
                            scene_tension=out.scene_tension,
                            vision_confidence=out.confidence,
                            ocr_raw_typed=[
                                {"text": te.get("text", ""), "type": te.get("type", "?")}
                                for te in out.text_elements
                            ],
                            characters_visible=[
                                c.get("id", "") for c in out.characters if c.get("id", "")
                            ],
                            speaker_id=draft.speaker_id or speaker_id,
                        )
                        results.append(result)

                        if persist_callback:
                            persist_callback(result)

                        # Lưu log visual event vào RAM cache và gom cụm ghi batch
                        if out.visual_event:
                            char_names = ", ".join(c.get("id", "") for c in out.characters)
                            # RAM-caching để các frame sau kế thừa trực tiếp
                            char_suffix = f" (Nhân vật: {char_names})" if char_names else ""
                            emo_suffix = f" (Cảm xúc: {out.emotion})" if out.emotion else ""
                            visual_history.append(
                                f"F{f.index}: {out.visual_event}{char_suffix}{emo_suffix}"
                            )

                            batch_visual_events.append(
                                {
                                    "frame_index": f.index,
                                    "visual_event": out.visual_event,
                                    "characters": char_names,
                                    "emotion": out.emotion,
                                }
                            )

                        # Cập nhật on_progress callback cho từng frame
                        if on_progress:
                            try:
                                idx_in_frames = frames.index(f)
                            except ValueError:
                                idx_in_frames = i
                            pct = int((idx_in_frames + 1) / total * 100) if total > 0 else 0
                            on_progress(
                                f"Frame {idx_in_frames + 1}/{total}",
                                pct,
                                {
                                    "frame_index": f.index,
                                    "total": total,
                                    "scene_id": f"scene_{f.index}",
                                },
                            )

                        # Đưa frame hiện tại vào history tham chiếu
                        history_frames.append(f)
                        if len(history_frames) > 4:
                            history_frames.pop(0)

                    # Ghi tất cả visual event của cụm này xuống CSV cùng một lúc
                    if project_dir and batch_visual_events:
                        try:
                            from app_backend.narration.visual_history import (
                                append_visual_events_batch,
                            )

                            await asyncio.to_thread(
                                append_visual_events_batch,
                                project_dir,
                                batch_visual_events,
                            )
                        except Exception as exc:
                            logger.warning("pipeline.append_visual_events_batch_error: %s", exc)

                    # Dọn dẹp batch đã hoàn thành
                    pending_batch.clear()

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

        # ── 7. Consistency check & Auto-Fix (optional) — only if profile available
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
                                    r.narration_text = str(suggested).strip()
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
