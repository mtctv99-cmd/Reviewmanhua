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
from app_backend.narration.consistency_check import ConsistencyChecker, verify_narration_text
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
from app_backend.narration.text_utils import (
    pre_process_glossary,
    replace_numbers_in_text,
)

logger = logging.getLogger("MKStudio.Narration.Pipeline")

OnProgressCallback = Callable[[str, int, dict[str, Any] | None], None]


def get_glossary_from_bible(bible: CharacterBible) -> dict[str, str]:
    glossary = {}
    if not bible:
        return glossary
    for entry in bible.all_entries():
        if entry.canonical_name:
            if entry.aliases:
                for alias in entry.aliases:
                    if alias and alias.strip():
                        glossary[alias.strip()] = entry.canonical_name
    return glossary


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

        # ── 5. Start sequential execution ────────────────────────
        tasks: list[asyncio.Task] = []
        try:
            results: list[FrameResult] = []
            history_frames: list[FrameRef] = (
                list(initial_history_frames) if initial_history_frames else []
            )
            # Xử lý tuần tự từng frame với tiền xử lý glossary và hậu kiểm cứng
            all_project_frames = []
            if self._project_service and hasattr(self._project_service, 'list_frames'):
                try:
                    all_project_frames = self._project_service.list_frames()
                except Exception as exc:
                    logger.warning("pipeline.run failed to fetch all project frames: %s", exc)

            glossary = get_glossary_from_bible(self._bible)

            for i, frame in enumerate(frames):
                if cancel_check and cancel_check():
                    break

                # Lấy OCR gốc (text_export) của frame hiện tại
                original_ocr = ""
                if 0 <= frame.index < len(all_project_frames):
                    original_ocr = all_project_frames[frame.index].get("text_export", "") or ""

                # Tiền xử lý Glossary & Quy đổi số cho OCR gốc
                processed_ocr = original_ocr
                if original_ocr:
                    processed_ocr = pre_process_glossary(processed_ocr, glossary)
                    processed_ocr = replace_numbers_in_text(processed_ocr)

                # Gọi Unified AI để phân tích hình ảnh và tạo lời dẫn nháp (kèm cơ chế Retry)
                max_retries = 2
                attempt = 0
                output = None
                current_ocr_prompt = processed_ocr

                while attempt <= max_retries:
                    if cancel_check and cancel_check():
                        break

                    output = await analyzer.analyze_unified(
                        frame,
                        history_frames,
                        visual_history=visual_history,
                        processed_ocr=current_ocr_prompt,
                    )

                    if not output or output.extraction_failed:
                        break

                    # Hậu kiểm kịch bản đã sinh
                    is_ok, check_errors = verify_narration_text(processed_ocr, output.narration_text)
                    if is_ok:
                        break
                    
                    attempt += 1
                    logger.warning(
                        "Frame %d: Hậu kiểm thất bại (lần thử %d/%d). Lỗi: %s",
                        frame.index, attempt, max_retries + 1, check_errors
                    )
                    
                    if attempt <= max_retries:
                        error_feedback = "; ".join(check_errors)
                        current_ocr_prompt = (
                            f"{processed_ocr}\\n\\n[LƯU Ý: Lần thử trước đã vi phạm các lỗi sau: {error_feedback}. "
                            "Hãy sửa đổi narration_text để giữ nguyên các câu thoại gốc trong ngoặc kép và đúng giá trị số!]"
                        )

                # Kiểm tra xem frame có bị hỏng hoàn toàn hoặc bị cancel không
                if cancel_check and cancel_check():
                    break

                if not output or output.extraction_failed:
                    logger.error("Frame %d bị lỗi trích xuất hoặc kết nối AI. Dừng hoàn toàn pipeline.", frame.index)
                    break

                # Kiểm tra hậu kiểm lần cuối
                is_ok, check_errors = verify_narration_text(processed_ocr, output.narration_text)
                if not is_ok:
                    logger.error("Frame %d không vượt qua hậu kiểm sau %d lần thử. Lỗi: %s. Dừng hoàn toàn pipeline.", frame.index, max_retries + 1, check_errors)
                    break

                # Tự động mở khóa tên nhân vật từ OCR
                if not output.extraction_failed and output.text_elements:
                    ocr_texts = [
                        te.get("text", "") for te in output.text_elements if te.get("text")
                    ]
                    if ocr_texts:
                        self._bible.try_unlock_from_ocr(ocr_texts, frame.index)

                # Cập nhật ChapterContext
                chapter_context.update_frame_summary(output)
                chapter_context.add_narration(output.narration_text)

                ev = analyzer.to_evidence(output)

                # Gọi self-review nhanh bằng regex để lọc từ cấm thô
                speaker_id = ""
                for te in output.text_elements:
                    sid = te.get("speaker_id", "")
                    if sid and not sid.startswith("unknown"):
                        speaker_id = sid
                        break

                draft = Draft(
                    frame_index=frame.index,
                    text=output.narration_text,
                    speaker_id=speaker_id,
                    is_narration_heavy=output.frame_type in ("narration_only", "text_heavy"),
                )
                draft = await reviewer.self_review(draft, ev)
                output.narration_text = draft.text

                # Cập nhật lại ChapterContext với lời kể đã được tinh chỉnh
                if chapter_context.narrations:
                    chapter_context.narrations[-1] = draft.text

                # Tạo kết quả FrameResult cuối cùng
                result = FrameResult(
                    frame_index=frame.index,
                    narration_text=draft.text,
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
                    speaker_id=draft.speaker_id or speaker_id,
                )
                results.append(result)

                if persist_callback:
                    persist_callback(result)

                # Lưu log visual event vào visual_history
                if output.visual_event and project_dir:
                    char_names = ", ".join(c.get("id", "") for c in output.characters)
                    char_suffix = f" (Nhân vật: {char_names})" if char_names else ""
                    emo_suffix = f" (Cảm xúc: {output.emotion})" if output.emotion else ""
                    visual_history.append(
                        f"F{frame.index}: {output.visual_event}{char_suffix}{emo_suffix}"
                    )

                    try:
                        from app_backend.narration.visual_history import append_visual_events_batch
                        await asyncio.to_thread(
                            append_visual_events_batch,
                            project_dir,
                            [{
                                "frame_index": frame.index,
                                "visual_event": output.visual_event,
                                "characters": char_names,
                                "emotion": output.emotion,
                            }],
                        )
                    except Exception as exc:
                        logger.warning("pipeline.append_visual_event_error: %s", exc)

                # Cập nhật on_progress callback cho từng frame ngay lập tức để cập nhật UI mượt mà
                if on_progress:
                    pct = int((i + 1) / total * 100) if total > 0 else 0
                    on_progress(
                        f"Frame {i + 1}/{total}",
                        pct,
                        {
                            "frame_index": frame.index,
                            "total": total,
                            "scene_id": f"scene_{frame.index}",
                        },
                    )

                # Đưa frame hiện tại vào history tham chiếu
                history_frames.append(frame)
                if len(history_frames) > 4:
                    history_frames.pop(0)

        finally:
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

        logger.info("pipeline.run done frames=%d results=%d", total, len(results))
        return results
