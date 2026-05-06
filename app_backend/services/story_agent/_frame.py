from __future__ import annotations

from typing import Any

from app_backend.bootstrap import CONFIG
from app_backend.services.story_agent._text_utils import _safe_text, _utc_now
from app_backend.utils.media_path_resolver import resolve_media_path


class FrameProcessor:
    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime

    def process_single_frame(
        self,
        *,
        row_index: int,
        rows: list[tuple[Any, ...]],
        story_runtime: dict[str, Any],
        force: bool,
        character_registry: dict[str, Any] | None = None,
        project_context: dict[str, Any] | None = None,
        identity_sheet: dict[str, Any] | None = None,
        progress_callback=None,
        finalize_chapter: bool = False,
        cancel_check=None,
        continuity_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        runtime = self.runtime
        image_path = rows[row_index][0] if len(rows[row_index]) > 0 else None
        runtime.logger.info(
            "comic_narrate:frame_start row=%s image=%s force=%s", row_index, image_path, force
        )
        runtime._mark_frame_state(
            row_index,
            {"status": "running", "error": "", "stage": "starting", "updated_at": _utc_now()},
        )

        if not image_path:
            pipeline_state = {
                "status": "skipped_no_image",
                "caption": "",
                "text_final": "",
                "error": "",
                "stage": "skipped_no_image",
                "flags": ["NO_IMAGE"],
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            return {
                "row_index": row_index,
                "status": "skipped_no_image",
                "caption": "",
                "text": "",
                "pipeline_state": pipeline_state,
                "used_skills": [],
            }

        existing_text = _safe_text(rows[row_index][2] if len(rows[row_index]) > 2 else "")
        if existing_text and not force:
            pipeline_state = {
                "status": "skipped_completed",
                "caption": existing_text,
                "text_final": existing_text,
                "narration_text": existing_text,
                "error": "",
                "stage": "skipped_completed",
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            return {
                "row_index": row_index,
                "status": "skipped_completed",
                "caption": existing_text,
                "text": existing_text,
                "pipeline_state": pipeline_state,
                "used_skills": [],
            }

        project_file = getattr(getattr(runtime, "project_manager", None), "file_path", None)
        if project_file:
            resolved_image = resolve_media_path(
                str(image_path),
                project_file=project_file,
                workspace_root=CONFIG.workspace_root,
            )
            if resolved_image is None:
                pipeline_state = {
                    "status": "failed",
                    "caption": "",
                    "text_final": "",
                    "error": f"image_not_found: {image_path}",
                    "stage": "missing_image",
                    "flags": ["IMAGE_NOT_FOUND"],
                    "updated_at": _utc_now(),
                }
                runtime._mark_frame_state(row_index, pipeline_state)
                return {
                    "row_index": row_index,
                    "status": "failed",
                    "caption": "",
                    "text": "",
                    "error": pipeline_state["error"],
                    "pipeline_state": pipeline_state,
                    "used_skills": [],
                }
            image_path = str(resolved_image)

        used_skills: list[str] = []

        def cancelled_result(stage: str) -> dict[str, Any]:
            pipeline_state = {
                "status": "cancelled",
                "caption": "",
                "text_final": "",
                "error": "cancelled",
                "stage": stage,
                "used_skills": used_skills[:],
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            return {
                "row_index": row_index,
                "status": "cancelled",
                "caption": "",
                "text": "",
                "error": "cancelled",
                "pipeline_state": pipeline_state,
                "used_skills": used_skills[:],
            }

        def cancel_if_requested(stage: str) -> dict[str, Any] | None:
            if callable(cancel_check) and cancel_check():
                return cancelled_result(stage)
            return None

        try:
            runtime._progress_stage(
                progress_callback, row_index=row_index, total=len(rows), stage="comic_ocr_vision"
            )
            cancelled = cancel_if_requested("comic_ocr_vision")
            if cancelled:
                return cancelled

            vision_packet = runtime._run_comic_ocr_vision(
                image_path=image_path,
                frame_index=row_index,
                total_frames=len(rows),
            )
            used_skills.append("comic_ocr_vision")

            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="comic_text_final_writer",
            )
            cancelled = cancel_if_requested("comic_text_final_writer")
            if cancelled:
                return cancelled

            text_packet = runtime._run_comic_text_final_writer(
                frame_index=row_index,
                total_frames=len(rows),
                vision_packet=vision_packet,
                previous_state=continuity_state or {},
            )
            used_skills.append("comic_text_final_writer")

            used_ocr_quotes = (
                text_packet.get("used_ocr_quotes") or vision_packet.get("ocr_quotes") or []
            )
            text_tts = runtime._compose_comic_text_tts(
                narration=text_packet.get("text_tts"),
                ocr_quotes=used_ocr_quotes,
                text_roles=text_packet.get("text_roles"),
            )
            debug_text = runtime._format_comic_debug_text(
                frame_index=row_index,
                text_tts=text_tts,
                used_ocr_quotes=used_ocr_quotes,
            )
            validation_errors = runtime._validate_comic_text_tts(text_tts, used_ocr_quotes)
            if validation_errors:
                from app_backend.adapters.ai.openai_compatible_adapter import AIProviderError

                raise AIProviderError(
                    "Text final không hợp lệ: " + " | ".join(validation_errors),
                    error_code="text_final_validation_failed",
                    retryable=False,
                )

            cancelled = cancel_if_requested("before_save")
            if cancelled:
                return cancelled

            runtime._update_row_text(row_index, text_tts)
            rows[row_index] = runtime.project_manager.get_project_data()[row_index]

            updated_state = (
                text_packet.get("updated_state")
                if isinstance(text_packet.get("updated_state"), dict)
                else {}
            )
            flags = []
            for value in [*(vision_packet.get("flags") or []), *(text_packet.get("flags") or [])]:
                clean = _safe_text(value)
                if clean and clean not in flags:
                    flags.append(clean)

            pipeline_state = {
                "status": "completed",
                "caption": text_tts,
                "narration_text": text_tts,
                "text_final": text_tts,
                "text_tts": text_tts,
                "debug_text": debug_text,
                "error": "",
                "stage": "completed",
                "pipeline_version": runtime.PIPELINE_VERSION,
                "used_skills": used_skills,
                "visual_summary": vision_packet.get("visual_summary") or "",
                "ocr_blocks": vision_packet.get("ocr_blocks") or [],
                "ocr_quotes": used_ocr_quotes,
                "text_roles": text_packet.get("text_roles") or [],
                "character_updates": text_packet.get("character_updates") or [],
                "continuity_state": updated_state,
                "flags": flags,
                "word_count": len(text_tts.split()),
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            runtime.logger.info("comic_narrate:frame_completed row=%s", row_index)
            return {
                "row_index": row_index,
                "status": "completed",
                "caption": text_tts,
                "text": text_tts,
                "pipeline_state": pipeline_state,
                "continuity_state": updated_state,
                "used_skills": used_skills,
            }
        except Exception as exc:
            runtime.logger.exception("comic_narrate:frame_failed row=%s error=%s", row_index, exc)
            error_text = str(exc)
            error_code = _safe_text(getattr(exc, "error_code", ""))
            provider_blocking = runtime._is_provider_blocking_error(
                f"{error_code} {error_text}".strip()
            )
            pipeline_state = {
                "status": "failed",
                "error": error_text,
                "error_code": error_code,
                "provider_blocked": provider_blocking,
                "caption": "",
                "text_final": "",
                "stage": "failed",
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            return {
                "row_index": row_index,
                "status": "failed",
                "caption": "",
                "text": "",
                "error": error_text,
                "error_code": error_code,
                "provider_blocked": provider_blocking,
                "pipeline_state": pipeline_state,
                "used_skills": used_skills,
            }


class FrameRetryRunner:
    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self.processor = FrameProcessor(runtime)

    def process_single_frame_with_retry(
        self,
        *,
        row_index: int,
        rows: list[tuple[Any, ...]],
        story_runtime: dict[str, Any],
        force: bool,
        character_registry: dict[str, Any] | None = None,
        project_context: dict[str, Any] | None = None,
        identity_sheet: dict[str, Any] | None = None,
        progress_callback=None,
        finalize_chapter: bool = False,
        cancel_check=None,
        continuity_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        runtime = self.runtime
        max_retries = runtime._max_frame_error_retries()
        max_attempts = max_retries + 1
        retry_errors: list[str] = []
        last_result: dict[str, Any] | None = None

        for attempt in range(1, max_attempts + 1):
            if attempt > 1:
                retry_attempt = attempt - 1
                previous_error = retry_errors[-1] if retry_errors else "unknown_error"
                retry_state = {
                    "status": "retrying",
                    "caption": "",
                    "text_final": "",
                    "error": previous_error,
                    "stage": "retrying",
                    "attempt": attempt,
                    "max_attempts": max_attempts,
                    "retry_attempt": retry_attempt,
                    "max_retry_attempts": max_retries,
                    "retry_errors": retry_errors[:],
                    "updated_at": _utc_now(),
                }
                runtime._mark_frame_state(row_index, retry_state)
                runtime._emit_frame_retry_progress(
                    progress_callback,
                    row_index=row_index,
                    total=len(rows),
                    retry_attempt=retry_attempt,
                    max_retries=max_retries,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    error=previous_error,
                )

            if attempt > 1 and callable(cancel_check) and cancel_check():
                return runtime._cancelled_frame_result(
                    row_index=row_index,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    max_retries=max_retries,
                    retry_errors=retry_errors,
                )

            result = runtime._process_single_frame(
                row_index=row_index,
                rows=rows,
                story_runtime=story_runtime,
                force=force if attempt == 1 else True,
                character_registry=character_registry,
                project_context=project_context,
                identity_sheet=identity_sheet,
                progress_callback=progress_callback,
                finalize_chapter=finalize_chapter,
                cancel_check=cancel_check,
                continuity_state=continuity_state,
            )
            last_result = result
            status = _safe_text(result.get("status"))
            if status != "failed":
                return runtime._attach_retry_metadata(
                    row_index=row_index,
                    result=result,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    max_retries=max_retries,
                    retry_errors=retry_errors,
                )

            pipeline_state = result.get("pipeline_state")
            error = _safe_text(result.get("error"))
            if not error and isinstance(pipeline_state, dict):
                error = _safe_text(pipeline_state.get("error"))
            retry_errors.append(error or "unknown_error")
            if not runtime._frame_error_should_retry(error):
                result["provider_blocked"] = runtime._is_provider_blocking_error(error)
                result["provider_blocked_message"] = runtime._provider_blocked_message(error)
                if isinstance(pipeline_state, dict):
                    pipeline_state["provider_blocked"] = result["provider_blocked"]
                    pipeline_state["provider_blocked_message"] = result["provider_blocked_message"]
                return runtime._attach_retry_metadata(
                    row_index=row_index,
                    result=result,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    max_retries=max_retries,
                    retry_errors=retry_errors,
                )

            if attempt >= max_attempts:
                if runtime._is_provider_blocking_error(error):
                    result["provider_blocked"] = True
                    result["provider_blocked_message"] = runtime._provider_blocked_message(error)
                    if isinstance(pipeline_state, dict):
                        pipeline_state["provider_blocked"] = True
                        pipeline_state["provider_blocked_message"] = result[
                            "provider_blocked_message"
                        ]
                return runtime._attach_retry_metadata(
                    row_index=row_index,
                    result=result,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    max_retries=max_retries,
                    retry_errors=retry_errors,
                )
            if runtime._is_temporary_provider_error(error):
                cancelled = runtime._wait_before_provider_retry(
                    progress_callback=progress_callback,
                    row_index=row_index,
                    total=len(rows),
                    retry_attempt=attempt,
                    max_retries=max_retries,
                    error=error,
                    cancel_check=cancel_check,
                )
                if cancelled:
                    return runtime._cancelled_frame_result(
                        row_index=row_index,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        max_retries=max_retries,
                        retry_errors=retry_errors,
                    )

        if last_result is not None:
            return runtime._attach_retry_metadata(
                row_index=row_index,
                result=last_result,
                attempt=max_attempts,
                max_attempts=max_attempts,
                max_retries=max_retries,
                retry_errors=retry_errors,
            )
        return runtime._cancelled_frame_result(
            row_index=row_index,
            attempt=1,
            max_attempts=max_attempts,
            max_retries=max_retries,
            retry_errors=retry_errors,
        )
