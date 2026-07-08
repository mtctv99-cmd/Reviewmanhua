from __future__ import annotations

import asyncio
import dataclasses
import logging
from typing import Any, Callable

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.chapter_context import ChapterContext
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.models import FrameRef, FrameResult, VisionOutput
from app_backend.narration.text_utils import pre_process_glossary
from app_backend.narration.v4.critic_agent import DeterministicCriticAgent
from app_backend.narration.v4.detector_agent import VisionDetectorAgent
from app_backend.narration.v4.writer_agent import NarrativeWriterAgent
from app_backend.narration.visual_history import (
    append_visual_events_batch,
    load_visual_history_by_budget,
    truncate_visual_history,
)

_TEXT_TIMEOUT = 60  # seconds per text generation call (detector + writer)
logger = logging.getLogger("MKStudio.Narration.V4.Pipeline")


OnProgressCallback = Callable[[str, int, dict[str, Any] | None], None]

# ── Retry constants ──────────────────────────────────────
_MAX_RETRIES = 2  # 2 lần retry (tổng 3 lần gọi) rồi skip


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


class MultiAgentPipelineV4:
    """Multi-Agent V4 Pipeline Orchestrator — runs 3 Agents sequentially with retry logic."""

    def __init__(
        self,
        *,
        router: ChatRouter,
        profiles: dict[str, CallProfile],
        character_bible: CharacterBible,
        project_service: Any,
        event_hub: Any,
        story_context_service: Any = None,
        project_dir: str | None = None,
        main_model: str = "",
    ) -> None:
        self._router = router
        self._profiles = profiles
        self._bible = character_bible
        self._project_service = project_service
        self._event_hub = event_hub
        self._story_context_service = story_context_service
        self._project_dir = project_dir
        self._main_model = main_model

    async def run(
        self,
        frames: list[FrameRef],
        *,
        force: bool = False,
        start_frame_index: int = 0,
        cancel_check: Callable[[], bool] | None = None,
        job_id: str = "",
        on_progress: OnProgressCallback | None = None,
        persist_callback: Callable[[FrameResult], None] | None = None,
        pipelined_render: bool = False,
        continue_on_error: bool = True,
    ) -> list[FrameResult]:
        total = len(frames)
        logger.info("pipeline_v4.run starting frames=%d force=%s", total, force)
        pipelined_tasks = []

        # 1. Load Story ID & Character Bible
        story_id = ""
        if self._project_service:
            try:
                story_ctx = getattr(self._project_service.manager, "get_story_context", lambda: {})() or {}
                story_id = str(story_ctx.get("story_id") or "").strip()
                if story_id:
                    logger.info("V4 pipeline found active story_id: %s", story_id)
            except Exception as exc:
                logger.warning("pipeline_v4.run failed to fetch story context: %s", exc)

        if story_id:
            self._bible.load_from_story_brain(story_id)

        # Luôn hợp nhất cấu hình xưng hô cũ từ project settings .mk làm dự phòng
        if self._project_service:
            self._bible.load_from_project_settings(self._project_service)

        # 2. Load visual history
        project_dir = self._project_dir
        if not project_dir and self._project_service and hasattr(self._project_service, "manager"):
            try:
                fp = getattr(self._project_service.manager, "file_path", None)
                if fp:
                    from pathlib import Path

                    project_dir = str(Path(str(fp)).resolve().parent)
                    if start_frame_index == 0:
                        await asyncio.to_thread(truncate_visual_history, project_dir, 0)
            except Exception as exc:
                logger.warning("pipeline_v4.project_dir_error: %s", exc)

        visual_history = []
        if project_dir:
            try:
                visual_history = await asyncio.to_thread(
                    load_visual_history_by_budget,
                    project_dir,
                    30000,  # max_tokens budget
                )
            except Exception as exc:
                logger.warning("pipeline_v4.visual_history_load_failed: %s", exc)

        # 3. Setup Agents & ChapterContext
        detector = VisionDetectorAgent(self._router, self._profiles.get("vision"))
        writer = NarrativeWriterAgent(self._router, self._profiles.get("writer"))
        critic = DeterministicCriticAgent(self._bible)

        chapter_index = 1
        if self._project_service:
            try:
                story_ctx = (
                    getattr(self._project_service.manager, "get_story_context", lambda: {})() or {}
                )
                chapter_index = int(story_ctx.get("chapter_index") or story_ctx.get("chapter") or 1)
            except Exception:
                chapter_index = 1

        chapter_context = ChapterContext(story_id=story_id or "")
        chapter_context.set_bible(self._bible)
        chapter_context.set_total_frames(total)
        if story_id and self._story_context_service and self._project_service:
            try:
                project_uid = self._project_service.manager.get_project_uid()
                chapter_id = self._story_context_service.ensure_chapter(
                    project_uid, story_id, chapter_index
                )
                summary = self._story_context_service.get_rolling_summary(chapter_id)
                chapter_context.chapter_summary = summary if isinstance(summary, str) else ""
            except Exception as exc:
                logger.warning("pipeline_v4.chapter_summary_load_failed: %s", exc)

        all_project_frames = []
        if self._project_service and hasattr(self._project_service, "list_frames"):
            try:
                all_project_frames = self._project_service.list_frames()
            except Exception as exc:
                logger.warning("pipeline_v4.run failed to fetch all project frames: %s", exc)

        # ── Tự động nạp history_frames (bối cảnh 10 frame trước) nếu chạy lẻ hoặc chạy từ giữa chương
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
                    initial_history_frames = prev_candidates[-10:]
            except Exception as exc:
                logger.warning("pipeline_v4.run failed to preload history frames: %s", exc)

        glossary = get_glossary_from_bible(self._bible)
        history_frames: list[FrameRef] = (
            list(initial_history_frames) if initial_history_frames else []
        )
        results: list[FrameResult] = []

        def _ocr_text(frame: FrameRef) -> str:
            for raw in all_project_frames:
                try:
                    if int(raw.get("index", -1)) == frame.index:
                        return str(raw.get("text_export") or raw.get("text") or "")
                except Exception:
                    continue
            return ""

        for ordinal, frame in enumerate(frames, start=1):
            if cancel_check and cancel_check():
                break
            if on_progress:
                on_progress(
                    "running",
                    int((ordinal - 1) / max(total, 1) * 100),
                    {"frame_index": frame.index, "stage": "v4.detector", "phase": "text"},
                )

            processed_ocr = _ocr_text(frame)
            result: FrameResult | None = None
            for attempt in range(_MAX_RETRIES + 1):
                use_main_fallback = attempt == _MAX_RETRIES and bool(self._main_model)
                vision_profile = self._profiles.get("vision")
                writer_base_profile = self._profiles.get("writer")
                detector_profile = (
                    dataclasses.replace(vision_profile, model=self._main_model)
                    if use_main_fallback and dataclasses.is_dataclass(vision_profile)
                    else None
                )
                writer_profile = (
                    dataclasses.replace(writer_base_profile, model=self._main_model)
                    if use_main_fallback and dataclasses.is_dataclass(writer_base_profile)
                    else None
                )
                try:
                    fact_json = await asyncio.wait_for(
                        detector.run(
                            frame,
                            history_frames[-10:],
                            str(self._bible.render_for_detector() or ""),
                            processed_ocr,
                            chapter_context.render_for_vision(frame.index),
                            profile_override=detector_profile,
                        ),
                        timeout=_TEXT_TIMEOUT,
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        "pipeline_v4.detector_timeout frame=%d attempt=%d/%d timeout=%ss",
                        frame.index,
                        attempt + 1,
                        _MAX_RETRIES + 1,
                        _TEXT_TIMEOUT,
                    )
                    continue
                if not fact_json:
                    continue

                try:
                    writer_json = await asyncio.wait_for(
                        writer.run(
                            frame,
                            fact_json,
                            visual_history,
                            str(self._bible.render_for_writer() or ""),
                            chapter_context.render_for_writer(frame.index),
                            profile_override=writer_profile,
                        ),
                        timeout=_TEXT_TIMEOUT,
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        "pipeline_v4.writer_timeout frame=%d attempt=%d/%d timeout=%ss",
                        frame.index,
                        attempt + 1,
                        _MAX_RETRIES + 1,
                        _TEXT_TIMEOUT,
                    )
                    continue
                narration_text = str(writer_json.get("narration_text") or "").strip()
                ok, repaired_text, issues = critic.verify_and_repair(
                    narration_text,
                    processed_ocr,
                    fact_json,
                )
                if repaired_text:
                    visible = fact_json.get("visible_characters") or []
                    ocr_mapping = fact_json.get("ocr_mapping") or []
                    characters = [
                        str(c.get("id") or "")
                        for c in visible
                        if isinstance(c, dict) and c.get("id")
                    ]
                    speaker_id = ""
                    for item in ocr_mapping:
                        if isinstance(item, dict) and item.get("speaker_id"):
                            speaker_id = str(item.get("speaker_id") or "")
                            break
                    visual_event = str(
                        fact_json.get("visual_action") or fact_json.get("visual_event") or ""
                    )
                    result = FrameResult(
                        frame_index=frame.index,
                        narration_text=pre_process_glossary(repaired_text, glossary),
                        critic_score=1.0 if ok else 0.7,
                        critic_issues=issues,
                        needs_review=not ok,
                        rounds=attempt + 1,
                        speaker_id=speaker_id,
                        scene_purpose=str(fact_json.get("scene_purpose") or "action"),
                        visual_event=visual_event,
                        emotion=str(fact_json.get("emotion") or ""),
                        camera_focus=str(fact_json.get("camera_focus") or ""),
                        importance_score=float(fact_json.get("importance_score") or 0.7),
                        scene_tension=float(fact_json.get("scene_tension") or 0.0),
                        vision_confidence=float(fact_json.get("confidence") or 0.8),
                        ocr_raw_typed=ocr_mapping if isinstance(ocr_mapping, list) else [],
                        characters_visible=characters,
                    )
                    break

            if result is None:
                logger.warning("pipeline_v4.frame_failed frame=%d", frame.index)
                result = FrameResult(
                    frame_index=frame.index,
                    error="detector_or_writer_failed",
                    critic_score=0.0,
                    critic_issues=["Detector hoặc Writer không tạo được narration sau retry"],
                    needs_review=True,
                    rounds=_MAX_RETRIES + 1,
                )
                if persist_callback:
                    persist_callback(result)
                results.append(result)
                if on_progress:
                    on_progress(
                        "running",
                        int(ordinal / max(total, 1) * 100),
                        {
                            "frame_index": frame.index,
                            "stage": "v4.failed",
                            "phase": "text",
                            "frame_result": {
                                "frame_index": frame.index,
                                "status": "failed",
                                "error": result.error,
                                "needs_review": True,
                                "pipeline_state": {
                                    "status": "failed",
                                    "stage": "writer",
                                    "error": result.error,
                                    "needs_review": True,
                                },
                            },
                        },
                    )
                if continue_on_error:
                    history_frames = (history_frames + [frame])[-10:]
                    continue
                break

            if persist_callback:
                persist_callback(result)
            results.append(result)
            chapter_context.add_narration(result.narration_text)
            chapter_context.update_frame_summary(
                VisionOutput(
                    frame_index=frame.index,
                    visual_event=result.visual_event,
                    characters=[{"id": c} for c in result.characters_visible],
                    text_elements=result.ocr_raw_typed,
                    emotion=result.emotion,
                    camera_focus=result.camera_focus,
                    importance_score=result.importance_score,
                    scene_tension=result.scene_tension,
                    confidence=result.vision_confidence,
                    narration_text=result.narration_text,
                    compressed_summary=str(writer_json.get("compressed_summary") or ""),
                )
            )
            if result.visual_event:
                visual_history.append(f"F{frame.index}: {result.visual_event}")
                if project_dir:
                    await asyncio.to_thread(
                        append_visual_events_batch,
                        project_dir,
                        [
                            {
                                "frame_index": frame.index,
                                "visual_event": result.visual_event,
                                "characters": result.characters_visible,
                                "emotion": result.emotion,
                            }
                        ],
                    )
            # Đưa frame hiện tại vào history tham chiếu
            history_frames = (history_frames + [frame])[-10:]
            if pipelined_render:
                task = asyncio.create_task(self._process_tts_and_segment_for_frame(frame.index, on_progress))
                pipelined_tasks.append(task)

            if on_progress:
                narration_text = result.narration_text
                on_progress(
                    "running",
                    int(ordinal / max(total, 1) * 100),
                    {
                        "frame_index": frame.index,
                        "stage": "v4.done",
                        "phase": "text",
                        "frame_result": {
                            "frame_index": frame.index,
                            "narration_text": narration_text,
                            "text": narration_text,
                            "status": "completed",
                            "needs_review": result.needs_review,
                            "pipeline_state": {
                                "status": "completed",
                                "stage": "writer",
                                "narration_text": narration_text,
                                "caption": narration_text,
                                "needs_review": result.needs_review,
                            },
                        },
                    },
                )

        if pipelined_tasks:
            await asyncio.gather(*pipelined_tasks, return_exceptions=True)
        return results

    async def _process_tts_and_segment_for_frame(self, frame_index: int, on_progress: OnProgressCallback | None = None) -> None:
        try:
            from pathlib import Path

            from app_backend.core.settings import Settings
            from app_backend.services.ffmpeg_builder import (
                _build_segment_blur_contain,
                _infer_auto_zoom_center,
                _manual_zoom_center,
            )
            from app_backend.services.frame_sync import compute_frame_sync, render_settings_hash
            from app_backend.services.service_container import ServiceContainer
            from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin

            container = ServiceContainer.get_instance()
            project_service = container.project_service
            tts_service = container.tts_service

            all_frames = project_service.list_frames()
            fr = next((f for f in all_frames if int(f.get("index", -1)) == frame_index), None)
            if not fr:
                return

            profile = Settings.load_render_profile()
            tts_block = profile.get("tts") or {}
            engine = str(tts_block.get("engine") or "edge")
            voice_id = str(tts_block.get("voice_id") or "").strip()

            if engine == "vbee":
                from app_backend.services.vbee_tts_client import DEFAULT_VBEE_VOICE_CODE
                voice_id = voice_id or DEFAULT_VBEE_VOICE_CODE

            if not voice_id and engine != "google":
                return

            # 1. Sinh TTS
            audio_rel = None
            async for tts_res in tts_service.run_stream(
                mode="per_frame",
                engine=engine,
                voice_id=voice_id,
                skip_existing_per_frame_files=True,
            ):
                if isinstance(tts_res, dict) and tts_res.get("frame_index") == frame_index:
                    audio_rel = tts_res.get("audio_path")

            project_file = project_service.manager.file_path
            project_root = Path(project_file).resolve().parent if project_file else None
            if not project_root:
                return

            pst = fr.get("pipeline_state") or {}
            if not audio_rel and isinstance(pst, dict):
                tts_info = pst.get("tts") or {}
                audio_rel = tts_info.get("audio_path")

            if not audio_rel:
                return

            audio_path = project_root / audio_rel
            if not audio_path.is_file():
                return

            # 2. Render Segment
            batch_dir = project_root / "render_work" / "batch_pipelined"
            batch_dir.mkdir(parents=True, exist_ok=True)
            img_path = container.render_video_service._resolve_frame_image_path(fr, batch_dir)
            if not img_path:
                return

            video_path = container.render_video_service._resolve_frame_video_path(fr)

            audio_block = profile.get("audio") or {}
            frame_silence_seconds = float(audio_block.get("frame_silence_seconds") or 0.0)
            anim_block = profile.get("animation") or {}
            auto_zoom_enabled = bool(anim_block.get("auto_zoom", True))
            fps = int(profile.get("output", {}).get("fps") or 30)
            blur_block = profile.get("background") or {}
            blur_luma = int(blur_block.get("blur_luma") or 20)
            blur_chroma = int(blur_block.get("blur_chroma") or 4)
            zoom_delta_max = float(anim_block.get("zoom_delta_max") or 0.18)
            zoom_speed = float(anim_block.get("zoom_speed") or 1.0)
            draft_mode = bool(profile.get("draft_mode", False))
            aspect_block = profile.get("aspect") or {}
            ratio = str(aspect_block.get("ratio") or "16:9").strip()

            out_w, out_h = 1280, 720
            if ratio == "9:16":
                out_w, out_h = 720, 1280
            elif ratio == "1:1":
                out_w, out_h = 720, 720

            if draft_mode:
                fps = 15
                out_w //= 2
                out_h //= 2

            zoom_center = None
            if not draft_mode:
                zoom_center = _manual_zoom_center(pst) if isinstance(pst, dict) else None
                if zoom_center is None and auto_zoom_enabled:
                    zoom_center = _infer_auto_zoom_center(img_path)

            ffmpeg_bin = resolve_ffmpeg_bin()
            seg_path = project_root / "render_work" / f"seg_{frame_index:05d}.mp4"

            render_hash = render_settings_hash(fr, profile)

            await asyncio.to_thread(
                _build_segment_blur_contain,
                ffmpeg_bin,
                img_path,
                audio_path,
                seg_path,
                zoom_center,
                frame_silence_seconds,
                fps,
                blur_luma,
                blur_chroma,
                zoom_delta_max,
                zoom_speed,
                video_path,
                out_w,
                out_h,
            )

            rel_seg_path = str(seg_path.relative_to(project_root)).replace("\\", "/")
            new_sync = compute_frame_sync(
                text=(fr.get("text") or "").strip(),
                image_path=fr.get("image"),
                video_reup_path=fr.get("video_reup"),
                pipeline_state=pst,
                segment_path=rel_seg_path,
                segment_exists=True,
                render_hash=render_hash,
            ) | {"segment_valid": True, "video_stale": False, "image_stale": False}

            project_service.manager.update_frame_pipeline_state(
                frame_index,
                {"sync": new_sync},
                record_history=False,
                emit_change=False,
            )
            project_service.manager.save_project()

            if on_progress:
                on_progress("Đang dựng phân đoạn gối đầu...", 0, {"phase": "text_pipelined"})
        except Exception as exc:
            logger.warning(
                "pipeline_v4.process_tts_and_segment_error frame=%d: %s", frame_index, exc
            )
