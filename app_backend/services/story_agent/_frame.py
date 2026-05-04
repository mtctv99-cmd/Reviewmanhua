from __future__ import annotations

from typing import Any

from app_backend.bootstrap import CONFIG
from app_backend.services.story_agent._text_utils import _safe_text, _utc_now
from app_backend.utils.media_path_resolver import resolve_media_path


class FrameProcessor:
    """Orchestrates end-to-end processing for a single frame."""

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
    ) -> dict[str, Any]:
        runtime = self.runtime
        image_path = rows[row_index][0] if len(rows[row_index]) > 0 else None
        runtime.logger.info(
            "story_agent_rebuild:frame_start row=%s image=%s force=%s", row_index, image_path, force
        )
        runtime._mark_frame_state(
            row_index, {"status": "running", "error": "", "caption": "", "updated_at": _utc_now()}
        )

        if not image_path:
            pipeline_state = {
                "status": "skipped_no_image",
                "caption": "",
                "error": "",
                "stage": "skipped_no_image",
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
                    "status": "error",
                    "caption": "",
                    "narration_text": "",
                    "error": f"image_not_found: {image_path}",
                    "stage": "missing_image",
                    "updated_at": _utc_now(),
                }
                runtime._mark_frame_state(row_index, pipeline_state)
                return {
                    "row_index": row_index,
                    "status": "error",
                    "caption": "",
                    "text": "",
                    "error": pipeline_state["error"],
                    "pipeline_state": pipeline_state,
                    "used_skills": [],
                }
            if str(resolved_image) != str(image_path):
                runtime.logger.info(
                    "story_agent_rebuild:relocated_image row=%s old=%s new=%s",
                    row_index,
                    image_path,
                    resolved_image,
                )
            image_path = str(resolved_image)

        working_state = runtime._load_working_state()
        context_window_size = runtime._load_context_window_size()
        session_window = runtime._build_session_window(rows, row_index, context_window_size)
        recent_narrations = runtime._build_recent_narrations(rows, row_index, context_window_size)
        used_skills: list[str] = []
        frame_id = f"{story_runtime['project_uid']}:frame:{row_index}"
        _, _, image_signature = runtime._load_cached_frame_agent_result(row_index, image_path)
        registry = (
            character_registry
            if character_registry is not None
            else runtime._load_character_registry()
        )
        project_context = project_context or runtime._load_project_run_context(story_runtime)
        identity_sheet = identity_sheet or runtime._build_identity_sheet(registry, project_context)

        def cancelled_result(stage: str) -> dict[str, Any]:
            pipeline_state = {
                "status": "cancelled",
                "caption": "",
                "narration_text": "",
                "error": "cancelled",
                "stage": stage,
                "used_skills": used_skills[:],
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            runtime.logger.info(
                "story_agent_rebuild:frame_cancelled row=%s stage=%s", row_index, stage
            )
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
                progress_callback, row_index=row_index, total=len(rows), stage="frame_gatekeeper"
            )
            cancelled = cancel_if_requested("frame_gatekeeper")
            if cancelled:
                return cancelled

            registry_labels = [
                _safe_text(item.get("canonical_name") or item.get("alias_safe"))
                for item in registry.get("characters", [])
                if isinstance(item, dict)
                and _safe_text(item.get("canonical_name") or item.get("alias_safe"))
            ]
            character_aliases = runtime._resolve_character_aliases(registry_labels, working_state)

            evidence_retrieval_query = " ".join(
                filter(
                    None,
                    [
                        working_state.get("current_plot", ""),
                        working_state.get("current_scene", ""),
                        " ".join(working_state.get("active_characters", [])),
                        " ".join(session_window),
                        " ".join(registry_labels),
                    ],
                )
            )
            retrieved_docs_for_evidence = runtime._retrieve_memory(
                story_id=story_runtime["story_id"],
                query_text=evidence_retrieval_query,
                stage="unified_vision_analyzer",
                frame_index=row_index,
                active_char_ids=working_state.get("active_chars") or [],
            )
            if retrieved_docs_for_evidence:
                used_skills.append("memory_retriever")

            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="unified_vision_analyzer",
            )
            cancelled = cancel_if_requested("unified_vision_analyzer")
            if cancelled:
                return cancelled

            page_visual_reading, classified_text_blocks, evidence_packet = (
                runtime._run_unified_vision_analyzer(
                    image_path=image_path,
                    story_name=story_runtime["story_name"],
                    frame_index=row_index,
                    total_frames=len(rows),
                    story_context=story_runtime["story_context"],
                    working_state=working_state,
                    registry=registry,
                    session_window=session_window,
                    recent_narrations=recent_narrations,
                    recent_evidence=runtime._recent_evidence_packets(rows, row_index),
                    retrieved_docs=retrieved_docs_for_evidence,
                )
            )
            used_skills.append("vision_observer")

            continuity_context = (
                runtime._build_frame_continuity_context(
                    rows=rows,
                    row_index=row_index,
                    project_context=project_context,
                )
                if hasattr(runtime, "_build_frame_continuity_context")
                else {}
            )
            frame_card = runtime._build_frame_card(
                row_index=row_index,
                page_visual_reading=page_visual_reading,
                classified_text_blocks=classified_text_blocks,
                evidence_packet=evidence_packet,
                continuity_context=continuity_context,
            )
            character_reference_lock = identity_sheet.get("character_reference_lock") or {}
            focus_reference = runtime._select_frame_focus_reference(
                frame_card=frame_card,
                evidence_packet=evidence_packet,
                working_state=working_state,
                identity_sheet=identity_sheet,
            )
            frame_card["character_reference_lock"] = character_reference_lock
            frame_card["focus_reference"] = focus_reference
            text_route = runtime._route_frame_text(
                frame_card=frame_card,
                evidence_packet=evidence_packet,
            )
            text_route["character_reference_lock"] = character_reference_lock
            text_route["focus_reference"] = focus_reference
            evidence_packet = dict(evidence_packet)
            evidence_packet["frame_card"] = frame_card
            evidence_packet["text_route"] = text_route
            evidence_packet["character_reference_lock"] = character_reference_lock
            evidence_packet["focus_reference"] = focus_reference
            evidence_packet["frame_writing_mode"] = text_route.get("writing_mode")
            evidence_packet["rewrite_policy"] = text_route.get("rewrite_policy")
            used_skills.append("text_story_router")

            # Derive frame facts from evidence packet for later use
            frame_facts = runtime._derive_frame_facts_from_evidence(evidence_packet, registry)
            working_state_update = runtime._derive_working_state_update_from_evidence(
                evidence_packet,
                registry,
            )
            continuity_state = runtime._update_working_state(
                working_state,
                row_index=row_index,
                frame_facts=frame_facts,
                frame_output={
                    "working_state_update": working_state_update,
                    "episodic_fact": evidence_packet.get("episodic_fact")
                    or evidence_packet.get("key_event"),
                },
                character_aliases=character_aliases,
            )

            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="story_narration_writer",
            )
            cancelled = cancel_if_requested("story_narrator")
            if cancelled:
                return cancelled

            narration_packet_raw = runtime._run_story_narration_writer(
                enriched_evidence=evidence_packet,
                story_name=story_runtime["story_name"],
                frame_index=row_index,
                total_frames=len(rows),
                story_context=story_runtime["story_context"],
                project_context=project_context,
                identity_sheet=identity_sheet,
                frame_card=frame_card,
                text_route=text_route,
                working_state=continuity_state,
                recent_narrations=recent_narrations,
                retrieved_docs=retrieved_docs_for_evidence,
            )
            used_skills.append("story_narrator")

            narration_text = narration_packet_raw.get("narration_text") or ""
            if not narration_text:
                from app_backend.adapters.ai.openai_compatible_adapter import AIProviderError

                raise AIProviderError(
                    "Narration writer không trả ra narration_text hợp lệ.",
                    error_code="empty_output",
                    retryable=False,
                )
            grounding_errors = runtime._validate_frame_grounding(
                narration_text=narration_text,
                frame_card=frame_card,
                text_route=text_route,
                identity_sheet=identity_sheet,
            )
            hard_grounding_errors = [
                item
                for item in grounding_errors
                if item
                not in {
                    "missing_required_frame_text",
                }
            ]
            if hard_grounding_errors:
                from app_backend.adapters.ai.openai_compatible_adapter import AIProviderError

                raise AIProviderError(
                    "Frame grounding lỗi: " + " | ".join(hard_grounding_errors),
                    error_code="frame_grounding_validation_failed",
                    retryable=False,
                )
            cancelled = cancel_if_requested("before_save")
            if cancelled:
                return cancelled
            narration_packet = {
                "narration_text": narration_text,
                "composition_mode": narration_packet_raw.get("composition_mode")
                or "narration_only",
                "chapter_line": narration_packet_raw.get("chapter_line") or narration_text,
                "episodic_fact": narration_packet_raw.get("episodic_fact")
                or evidence_packet.get("episodic_fact")
                or narration_text,
                "style_notes": narration_packet_raw.get("style_notes") or "",
                "references_used": narration_packet_raw.get("references_used") or {},
                "grounding_errors": grounding_errors,
                "recap_intent": narration_packet_raw.get("recap_intent") or "",
                "selected_text_extracts": narration_packet_raw.get("selected_text_extracts") or [],
                "character_reference_policy": narration_packet_raw.get("character_reference_policy")
                or "",
                "model": narration_packet_raw.get("model") or "",
            }
            frame_output = {
                "evidence_packet": evidence_packet,
                "page_visual_reading": page_visual_reading,
                "classified_text_blocks": classified_text_blocks,
                "frame_card": frame_card,
                "text_route": text_route,
                "narration_packet": narration_packet,
                "retrieved_context_count": len(retrieved_docs_for_evidence),
                "narration_text": narration_text,
                "draft_narration_text": narration_text,
                "final_narration_text": narration_text,
                "chapter_line": narration_packet.get("chapter_line") or narration_text,
                "episodic_fact": narration_packet.get("episodic_fact")
                or evidence_packet.get("episodic_fact")
                or narration_text,
                "working_state_update": working_state_update,
                "frame_writing_mode": evidence_packet.get("frame_writing_mode", "mixed"),
                "rewrite_policy": evidence_packet.get("rewrite_policy", "light_tts_smoothing"),
                "trace_metadata": evidence_packet.get("trace_metadata", {}),
                "used_character_refs": narration_packet_raw.get("used_character_refs") or {},
                "focus_reference": focus_reference,
            }

            runtime._save_cached_frame_agent_result(
                row_index,
                image_signature=image_signature,
                evidence_packet=evidence_packet,
                narration_packet=narration_packet,
            )

            runtime._update_row_text(row_index, narration_text)
            rows[row_index] = runtime.project_manager.get_project_data()[row_index]

            next_state = runtime._update_working_state(
                working_state,
                row_index=row_index,
                frame_facts=frame_facts,
                frame_output=frame_output,
                character_aliases=character_aliases,
            )

            opener_history = [
                _safe_text(item)
                for item in next_state.get("opener_history", [])
                if _safe_text(item)
            ]
            opener_used = _safe_text(narration_packet_raw.get("opener_used"))
            if opener_used:
                opener_history.append(opener_used)
            next_state["opener_history"] = opener_history[-10:]
            chapter_script, chapter_lines = runtime._store_chapter_line(
                row_index,
                frame_output.get("chapter_line") or narration_text,
                next_state,
                finalize=finalize_chapter,
            )
            if finalize_chapter:
                used_skills.append("chapter_writer")
            runtime._save_episodic_fact(
                story_id=story_runtime["story_id"],
                frame_id=frame_id,
                fact_text=frame_output.get("episodic_fact") or narration_text,
                metadata={
                    "frame_index": row_index,
                    "frame_number": row_index + 1,
                    "scene": evidence_packet.get("scene", ""),
                    "key_event": evidence_packet.get("key_event", ""),
                    "char_ids": [
                        _safe_text(item.get("char_id"))
                        for item in evidence_packet.get("characters_present", [])
                        if isinstance(item, dict) and _safe_text(item.get("char_id"))
                    ],
                    "characters": frame_facts.get("characters", []),
                    "stage_source": "story_narration_writer",
                },
            )

            pipeline_state = {
                "status": "completed",
                "caption": narration_text,
                "narration_text": narration_text,
                "error": "",
                "stage": "completed",
                "pipeline_version": runtime.PIPELINE_VERSION,
                "used_skills": used_skills,
                "character_registry_snapshot": registry,
                "project_context_snapshot": runtime._build_project_context_prompt(
                    project_context, identity_sheet
                ),
                "identity_sheet": identity_sheet,
                "character_reference_lock": character_reference_lock,
                "focus_reference": focus_reference,
                "page_visual_reading": page_visual_reading,
                "classified_text_blocks": classified_text_blocks,
                "frame_card": frame_card,
                "text_story_router_decision": text_route,
                "enriched_evidence": evidence_packet,
                "evidence_packet": evidence_packet,
                "narration_packet": narration_packet,
                "draft_narration_text": narration_text,
                "final_narration_text": narration_text,
                "polish_status": "draft",
                "validation_errors": grounding_errors,
                "tts_guard": {},
                "retrieved_context_count": frame_output["retrieved_context_count"],
                "frame_facts": frame_facts,
                "character_aliases": character_aliases,
                "working_state": next_state,
                "chapter_script": chapter_script,
                "chapter_script_line": frame_output.get("chapter_line") or narration_text,
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            runtime.logger.info(
                "story_agent_rebuild:frame_completed row=%s used_skills=%s", row_index, used_skills
            )
            return {
                "row_index": row_index,
                "status": "completed",
                "caption": narration_text,
                "text": narration_text,
                "pipeline_state": pipeline_state,
                "used_skills": used_skills,
            }
        except Exception as exc:
            runtime.logger.exception(
                "story_agent_rebuild:frame_failed row=%s error=%s", row_index, exc
            )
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
    """Handles retry/wait/cancel policy around frame processing."""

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
                runtime.logger.warning(
                    "story_agent_rebuild:frame_retry row=%s retry=%s/%s attempt=%s/%s error=%s",
                    row_index,
                    retry_attempt,
                    max_retries,
                    attempt,
                    max_attempts,
                    previous_error,
                )
                retry_state = {
                    "status": "retrying",
                    "caption": "",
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
                runtime.logger.warning(
                    "story_agent_rebuild:frame_retry_skipped row=%s error=%s",
                    row_index,
                    error,
                )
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
                retry_attempt = attempt
                cancelled = runtime._wait_before_provider_retry(
                    progress_callback=progress_callback,
                    row_index=row_index,
                    total=len(rows),
                    retry_attempt=retry_attempt,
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
