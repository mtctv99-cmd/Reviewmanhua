"""_frame.py — FrameProcessor với pipeline 5-stage: Vision → Context → Writer → FinalCheck → Save.

Tích hợp: vision cache (T9), RAG retrieval (T8), Context Engine (T3),
context-enriched Writer (T4), role-aware fallback (T5), FinalCheck (T3).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app_backend.bootstrap import CONFIG
from app_backend.services.story_agent._narration_postprocess import postprocess_narration
from app_backend.services.story_agent._summary import build_summary_payload
from app_backend.services.story_agent._text_utils import _safe_text, _utc_now
from app_backend.utils.media_path_resolver import resolve_media_path


class FrameProcessor:
    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime

    def run_vision_only(
        self,
        *,
        row_index: int,
        rows: list[tuple[Any, ...]],
        story_runtime: dict[str, Any],
        force: bool,
        rolling_context: dict[str, Any] | None = None,
        character_registry: dict[str, Any] | None = None,
        progress_callback=None,
        cancel_check=None,
    ) -> dict[str, Any]:
        runtime = self.runtime
        image_path = rows[row_index][0] if len(rows[row_index]) > 0 else None
        runtime._mark_frame_state(
            row_index,
            {"status": "running", "error": "", "stage": "vision", "updated_at": _utc_now()},
        )
        if not image_path:
            return self._skip_no_image(runtime, row_index)
        if callable(cancel_check) and cancel_check():
            ps = {
                "status": "cancelled",
                "caption": "",
                "text_final": "",
                "error": "cancelled",
                "stage": "vision",
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, ps)
            return {"row_index": row_index, "status": "cancelled", "pipeline_state": ps}

        try:
            project_file = getattr(getattr(runtime, "project_manager", None), "file_path", None)
            direct_image = Path(str(image_path)).expanduser()
            if direct_image.is_file():
                image_path = str(direct_image.resolve(strict=False))
            elif project_file:
                resolved_image = resolve_media_path(
                    str(image_path),
                    project_file=project_file,
                    workspace_root=CONFIG.workspace_root,
                )
                if resolved_image is None:
                    return self._fail_image_not_found(runtime, row_index, image_path)
                image_path = str(resolved_image)

            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="vision",
            )
            image_signature = runtime._image_signature(image_path)
            evidence_packet: dict[str, Any] | None = None
            if image_signature and not force:
                cached = runtime._get_vision_cache(image_signature)
                if cached:
                    evidence_packet = cached
            if evidence_packet is None:
                vision_raw = runtime._run_comic_ocr_vision(
                    image_path=image_path,
                    frame_index=row_index,
                    total_frames=len(rows),
                    working_state=rolling_context or {},
                    character_registry=character_registry or {},
                )
                evidence_packet = self._build_evidence_from_vision(
                    vision_raw, row_index, image_signature
                )
                if image_signature:
                    runtime._set_vision_cache(image_signature, evidence_packet)
            pipeline_state = {
                "status": "vision_completed",
                "caption": "",
                "text_final": "",
                "error": "",
                "stage": "vision_completed",
                "pipeline_version": runtime.PIPELINE_VERSION,
                "image_signature": image_signature or "",
                "evidence_packet": evidence_packet,
                "ocr_blocks": evidence_packet.get("ocr_blocks") or [],
                "flags": evidence_packet.get("flags") or [],
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            return {
                "row_index": row_index,
                "status": "vision_completed",
                "pipeline_state": pipeline_state,
                "evidence_packet": evidence_packet,
            }
        except Exception as exc:
            runtime.logger.exception("comic_narrate:vision_failed row=%s error=%s", row_index, exc)
            error_text = str(exc)
            error_code = _safe_text(getattr(exc, "error_code", ""))
            provider_blocking = runtime._is_provider_blocking_error(
                f"{error_code} {error_text}".strip()
            )
            pipeline_state = {
                "status": "failed",
                "caption": "",
                "text_final": "",
                "error": error_text,
                "error_code": error_code,
                "provider_blocked": provider_blocking,
                "provider_blocked_message": (
                    runtime._provider_blocked_message(error_text) if provider_blocking else ""
                ),
                "stage": "vision_failed",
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
                "provider_blocked_message": pipeline_state["provider_blocked_message"],
                "pipeline_state": pipeline_state,
            }

    def run_writer_from_evidence(
        self,
        *,
        row_index: int,
        rows: list[tuple[Any, ...]],
        story_runtime: dict[str, Any],
        evidence_packet: dict[str, Any],
        window_story_context: dict[str, Any],
        global_story_context: dict[str, Any],
        recent_narrations: list[str],
        next_beats: list[dict[str, Any]],
        progress_callback=None,
        cancel_check=None,
        continuity_state: dict[str, Any] | None = None,
        character_registry: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        runtime = self.runtime
        used_skills: list[str] = ["precomputed_vision"]
        flags: list[str] = []
        working_memory = continuity_state or {}
        character_registry_dict = character_registry or {}
        summary_payload = build_summary_payload(
            evidence_packet,
            working_state=working_memory,
            recent_narrations=recent_narrations,
        )
        context_packet = runtime._build_context_packet(
            evidence_packet=evidence_packet,
            working_memory=working_memory,
            hard_memory=[],
            uncertain_memory=[],
            style_memory={},
            retrieved_docs=[],
            character_registry=character_registry_dict,
            frame_index=row_index,
            total_frames=len(rows),
        )
        context_packet["window_story_context"] = window_story_context
        context_packet["global_story_context"] = global_story_context
        context_packet["next_beats"] = next_beats
        opener_history = self._build_opener_history(recent_narrations)
        runtime._progress_stage(
            progress_callback,
            row_index=row_index,
            total=len(rows),
            stage="writer",
        )
        if callable(cancel_check) and cancel_check():
            ps = {
                "status": "cancelled",
                "error": "cancelled",
                "stage": "writer",
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, ps)
            return {"row_index": row_index, "status": "cancelled", "pipeline_state": ps}
        writer_packet = runtime._run_writer_with_context(
            frame_index=row_index,
            total_frames=len(rows),
            evidence_packet=evidence_packet,
            context_packet=context_packet,
            retrieved_docs=[],
            recent_narrations=recent_narrations,
            opener_history=opener_history,
            character_registry=character_registry_dict,
            summary_payload=summary_payload,
        )
        used_skills.append("writer")
        text_tts = _safe_text(writer_packet.get("text_tts"))
        validation_errors = (
            writer_packet.get("validation_errors")
            if isinstance(writer_packet.get("validation_errors"), list)
            else []
        )
        if not text_tts:
            validation_errors = validation_errors or ["empty_writer_result"]
            flags.append("NEEDS_HUMAN_REVIEW")
            pipeline_state = {
                "status": "needs_review",
                "caption": "",
                "narration_text": "",
                "text_final": "",
                "text_tts": "",
                "error": _safe_text(validation_errors[0]),
                "stage": "needs_review",
                "pipeline_version": runtime.PIPELINE_VERSION,
                "used_skills": used_skills,
                "evidence_packet": evidence_packet,
                "summary_payload": summary_payload,
                "context_packet": context_packet,
                "writer_packet": writer_packet,
                "final_check": {
                    "valid": False,
                    "needs_human_review": True,
                    "errors": validation_errors,
                },
                "ocr_blocks": evidence_packet.get("ocr_blocks") or [],
                "composition_mode": context_packet.get("composition_mode", "narration_only"),
                "needs_review": True,
                "flags": flags,
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            return {
                "row_index": row_index,
                "status": "needs_review",
                "caption": "",
                "text": "",
                "error": pipeline_state["error"],
                "pipeline_state": pipeline_state,
                "used_skills": used_skills,
            }
        runtime._progress_stage(
            progress_callback,
            row_index=row_index,
            total=len(rows),
            stage="postprocess",
        )
        if callable(cancel_check) and cancel_check():
            ps = {
                "status": "cancelled",
                "error": "cancelled",
                "stage": "postprocess",
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, ps)
            return {"row_index": row_index, "status": "cancelled", "pipeline_state": ps}

        known_names = self._build_known_names(summary_payload, context_packet)
        target_text_shape = context_packet.get("target_text_shape") or {}
        max_chars = 240
        if isinstance(target_text_shape, dict):
            try:
                max_chars = int(target_text_shape.get("max_chars") or 240)
            except (TypeError, ValueError):
                max_chars = 240
        postprocess_result = postprocess_narration(
            text=text_tts,
            summary_payload=summary_payload,
            context_packet=context_packet,
            recent_narrations=recent_narrations,
            known_names=known_names,
            max_chars=max_chars,
        )
        text_tts = postprocess_result.get("text_tts") or text_tts
        if postprocess_result.get("changed"):
            flags.append("POSTPROCESS_CHANGED")

        runtime._progress_stage(
            progress_callback,
            row_index=row_index,
            total=len(rows),
            stage="final_check",
        )
        if callable(cancel_check) and cancel_check():
            ps = {
                "status": "cancelled",
                "error": "cancelled",
                "stage": "final_check",
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, ps)
            return {"row_index": row_index, "status": "cancelled", "pipeline_state": ps}

        final_check_result = runtime._run_final_check(
            text_tts=text_tts,
            context_packet=context_packet,
            opener_history=opener_history,
            recent_narrations=recent_narrations,
            repetition_window=8,
        )
        used_skills.append("final_check")
        final_check_valid = bool(
            final_check_result.get("valid", final_check_result.get("ok", False))
        )
        if not final_check_valid:
            final_check_result["needs_human_review"] = True
        if final_check_result.get("needs_human_review"):
            flags.append("NEEDS_HUMAN_REVIEW")

        if hasattr(runtime, "_update_row_text"):
            runtime._update_row_text(row_index, text_tts)

        flags = self._dedup_flags(
            flags + (evidence_packet.get("flags") or []) + (writer_packet.get("flags") or [])
        )
        pipeline_status = "completed" if final_check_valid else "needs_review"
        pipeline_state = {
            "status": pipeline_status,
            "caption": text_tts,
            "narration_text": text_tts,
            "text_final": text_tts,
            "text_tts": text_tts,
            "error": "" if final_check_valid else "final_check_failed",
            "stage": pipeline_status,
            "pipeline_version": runtime.PIPELINE_VERSION,
            "used_skills": used_skills,
            "image_signature": evidence_packet.get("image_signature") or "",
            "evidence_packet": evidence_packet,
            "summary_payload": summary_payload,
            "context_packet": context_packet,
            "writer_packet": writer_packet,
            "final_check": final_check_result,
            "postprocess_result": postprocess_result,
            "memory_updates": {"retrieved_docs_count": 0},
            "visual_summary": evidence_packet.get("visual_event")
            or evidence_packet.get("key_event", ""),
            "ocr_blocks": evidence_packet.get("ocr_blocks") or [],
            "composition_mode": context_packet.get("composition_mode", "narration_only"),
            "needs_review": final_check_result.get("needs_human_review", False),
            "flags": flags,
            "word_count": len(text_tts.split()) if text_tts else 0,
            "char_count": len(text_tts) if text_tts else 0,
            "context_distilled": False,
            "dropped_context_keys": [],
            "updated_at": _utc_now(),
        }
        runtime._mark_frame_state(row_index, pipeline_state)
        return {
            "row_index": row_index,
            "status": pipeline_status,
            "caption": text_tts,
            "text": text_tts,
            "pipeline_state": pipeline_state,
            "continuity_state": context_packet.get("continuity_state_update", {}),
            "used_skills": used_skills,
        }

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
            "comic_narrate:frame_start row=%s image=%s force=%s",
            row_index,
            image_path,
            force,
        )
        runtime._mark_frame_state(
            row_index,
            {
                "status": "running",
                "error": "",
                "stage": "starting",
                "updated_at": _utc_now(),
            },
        )

        if not image_path:
            return self._skip_no_image(runtime, row_index)

        existing_text = _safe_text(rows[row_index][2] if len(rows[row_index]) > 2 else "")
        if existing_text and not force:
            return self._skip_completed(runtime, row_index, existing_text)

        project_file = getattr(getattr(runtime, "project_manager", None), "file_path", None)
        direct_image = Path(str(image_path)).expanduser()
        if direct_image.is_file():
            image_path = str(direct_image.resolve(strict=False))
        elif project_file:
            resolved_image = resolve_media_path(
                str(image_path),
                project_file=project_file,
                workspace_root=CONFIG.workspace_root,
            )
            if resolved_image is None:
                return self._fail_image_not_found(runtime, row_index, image_path)
            image_path = str(resolved_image)

        used_skills: list[str] = []
        flags: list[str] = []
        evidence_packet: dict[str, Any] = {}
        summary_payload: dict[str, Any] = {}
        context_packet: dict[str, Any] = {}
        writer_packet: dict[str, Any] = {}
        final_check_result: dict[str, Any] = {}
        postprocess_result: dict[str, Any] = {}
        text_tts = ""

        def cancelled_result(stage: str) -> dict[str, Any]:
            ps = {
                "status": "cancelled",
                "caption": "",
                "text_final": "",
                "error": "cancelled",
                "stage": stage,
                "used_skills": used_skills[:],
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, ps)
            return {
                "row_index": row_index,
                "status": "cancelled",
                "caption": "",
                "text": "",
                "error": "cancelled",
                "pipeline_state": ps,
                "used_skills": used_skills[:],
            }

        def cancel_if_requested(stage: str) -> dict[str, Any] | None:
            if callable(cancel_check) and cancel_check():
                return cancelled_result(stage)
            return None

        try:
            # ------------------------------------------------------------------
            # Stage 1: Image Signature + Vision Cache Check (T9)
            # ------------------------------------------------------------------
            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="vision",
            )
            cancelled = cancel_if_requested("vision")
            if cancelled:
                return cancelled

            image_signature = runtime._image_signature(image_path)
            vision_cache_hit = False

            if image_signature and not force:
                cached = runtime._get_vision_cache(image_signature)
                if cached:
                    evidence_packet = cached
                    vision_cache_hit = True
                    flags.append("VISION_CACHE_HIT")
                    runtime.logger.info(
                        "vision_cache_hit row=%s sig=%s", row_index, image_signature[:12]
                    )

            working_memory = continuity_state or {}
            character_registry_dict = character_registry or {}

            if not vision_cache_hit:
                vision_raw = runtime._run_comic_ocr_vision(
                    image_path=image_path,
                    frame_index=row_index,
                    total_frames=len(rows),
                    working_state=working_memory,
                    character_registry=character_registry_dict,
                )
                used_skills.append("comic_ocr_vision")
                evidence_packet = self._build_evidence_from_vision(
                    vision_raw, row_index, image_signature
                )
                if image_signature:
                    runtime._set_vision_cache(image_signature, evidence_packet)
                flags.extend(vision_raw.get("flags") or [])

            # ------------------------------------------------------------------
            # Stage 2: RAG Retrieval (T8) + Context Engine (T3)
            # ------------------------------------------------------------------
            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="context_engine",
            )
            cancelled = cancel_if_requested("context_engine")
            if cancelled:
                return cancelled

            retrieved_docs: list[dict[str, Any]] = []
            if not runtime._is_fast_preset():
                try:
                    story_id = self._get_story_id(runtime)
                    active_char_ids = self._get_active_char_ids(evidence_packet)
                    query_text = _safe_text(
                        evidence_packet.get("key_event") or evidence_packet.get("visual_event", "")
                    )
                    retrieved_docs = runtime._retrieve_memory(
                        story_id=story_id,
                        query_text=query_text,
                        stage="frame_writer",
                        frame_index=row_index,
                        active_char_ids=active_char_ids,
                    )
                except Exception as exc:
                    runtime.logger.warning("rag_retrieve_failed row=%s error=%s", row_index, exc)

            recent_narrations = self._get_recent_narrations(runtime, row_index, rows)
            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="summary",
            )
            summary_payload = build_summary_payload(
                evidence_packet,
                working_state=working_memory,
                recent_narrations=recent_narrations,
            )

            hard_memory = [
                d for d in retrieved_docs if _safe_text(d.get("doc_type")).lower() == "story_fact"
            ]
            uncertain_memory = [
                d
                for d in retrieved_docs
                if _safe_text(d.get("doc_type")).lower() == "uncertain_fact"
            ]

            context_packet = runtime._build_context_packet(
                evidence_packet=evidence_packet,
                working_memory=working_memory,
                hard_memory=hard_memory,
                uncertain_memory=uncertain_memory,
                style_memory={},
                retrieved_docs=retrieved_docs,
                character_registry=character_registry_dict,
                frame_index=row_index,
                total_frames=len(rows),
            )
            used_skills.append("context_engine")

            # ------------------------------------------------------------------
            # Stage 3: Writer (AI Call 2) with Context Packet (T4)
            # ------------------------------------------------------------------
            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="writer",
            )
            cancelled = cancel_if_requested("writer")
            if cancelled:
                return cancelled

            opener_history = self._build_opener_history(recent_narrations)

            writer_packet = runtime._run_writer_with_context(
                frame_index=row_index,
                total_frames=len(rows),
                evidence_packet=evidence_packet,
                context_packet=context_packet,
                retrieved_docs=retrieved_docs,
                recent_narrations=recent_narrations,
                opener_history=opener_history,
                character_registry=character_registry_dict,
                summary_payload=summary_payload,
            )
            used_skills.append("writer")
            text_tts = writer_packet.get("text_tts", "")

            if not text_tts:
                writer_packet["validation_errors"] = writer_packet.get("validation_errors") or [
                    "empty_writer_result"
                ]
                flags.append("NEEDS_HUMAN_REVIEW")

            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="postprocess",
            )
            cancelled = cancel_if_requested("postprocess")
            if cancelled:
                return cancelled

            known_names = self._build_known_names(summary_payload, context_packet)
            target_text_shape = context_packet.get("target_text_shape") or {}
            max_chars = 240
            if isinstance(target_text_shape, dict):
                try:
                    max_chars = int(target_text_shape.get("max_chars") or 240)
                except (TypeError, ValueError):
                    max_chars = 240
            postprocess_result = postprocess_narration(
                text=text_tts,
                summary_payload=summary_payload,
                context_packet=context_packet,
                recent_narrations=recent_narrations,
                known_names=known_names,
                max_chars=max_chars,
            )
            text_tts = postprocess_result.get("text_tts") or text_tts
            if postprocess_result.get("changed"):
                flags.append("POSTPROCESS_CHANGED")

            # ------------------------------------------------------------------
            # Stage 4: FinalCheck (code-based, no AI)
            # ------------------------------------------------------------------
            runtime._progress_stage(
                progress_callback,
                row_index=row_index,
                total=len(rows),
                stage="final_check",
            )
            cancelled = cancel_if_requested("final_check")
            if cancelled:
                return cancelled

            final_check_result = runtime._run_final_check(
                text_tts=text_tts,
                context_packet=context_packet,
                opener_history=opener_history,
                recent_narrations=recent_narrations,
                repetition_window=8,
            )
            used_skills.append("final_check")

            # ------------------------------------------------------------------
            # Stage 5: AI Repair (AI Call 3) if repairable
            # ------------------------------------------------------------------
            if final_check_result.get("repairable") and not runtime._is_fast_preset():
                runtime.logger.info(
                    "ai_repair:triggered row=%s errors=%s",
                    row_index,
                    final_check_result.get("errors", []),
                )
                repair_packet = runtime._run_writer_with_context(
                    frame_index=row_index,
                    total_frames=len(rows),
                    evidence_packet=evidence_packet,
                    context_packet=dict(
                        context_packet,
                        must_avoid=context_packet.get("must_avoid", [])
                        + final_check_result.get("errors", []),
                    ),
                    retrieved_docs=retrieved_docs,
                    recent_narrations=recent_narrations,
                    opener_history=opener_history,
                    character_registry=character_registry_dict,
                    summary_payload=summary_payload,
                    tool_name="repair",
                )
                repair_text = repair_packet.get("text_tts", "")
                if repair_text:
                    repair_check = runtime._run_final_check(
                        text_tts=repair_text,
                        context_packet=context_packet,
                        opener_history=opener_history,
                        recent_narrations=recent_narrations,
                        repetition_window=8,
                    )
                    if repair_check.get("valid"):
                        text_tts = repair_text
                        writer_packet = repair_packet
                        final_check_result = repair_check
                        flags.append("AI_REPAIR_SUCCEEDED")
                    else:
                        flags.append("AI_REPAIR_FAILED")
                        final_check_result["needs_human_review"] = True

            final_check_valid = bool(
                final_check_result.get("valid", final_check_result.get("ok", False))
            )
            if not final_check_valid:
                final_check_result["needs_human_review"] = True
            if final_check_result.get("needs_human_review"):
                flags.append("NEEDS_HUMAN_REVIEW")

            # ------------------------------------------------------------------
            # Save
            # ------------------------------------------------------------------
            cancelled = cancel_if_requested("before_save")
            if cancelled:
                return cancelled

            runtime._update_row_text(row_index, text_tts)
            rows[row_index] = runtime.project_manager.get_project_data()[row_index]

            flags = self._dedup_flags(
                flags + evidence_packet.get("flags", []) + writer_packet.get("flags", [])
            )

            pipeline_status = "completed" if final_check_valid else "needs_review"
            pipeline_state = {
                "status": pipeline_status,
                "caption": text_tts,
                "narration_text": text_tts,
                "text_final": text_tts,
                "text_tts": text_tts,
                "error": "" if final_check_valid else "final_check_failed",
                "stage": pipeline_status,
                "pipeline_version": runtime.PIPELINE_VERSION,
                "used_skills": used_skills,
                "image_signature": image_signature or "",
                "evidence_packet": evidence_packet,
                "summary_payload": summary_payload,
                "context_packet": context_packet,
                "writer_packet": writer_packet,
                "final_check": final_check_result,
                "postprocess_result": postprocess_result,
                "memory_updates": {"retrieved_docs_count": len(retrieved_docs)},
                "visual_summary": evidence_packet.get("visual_event")
                or evidence_packet.get("key_event", ""),
                "ocr_blocks": evidence_packet.get("ocr_blocks") or [],
                "composition_mode": context_packet.get("composition_mode", "narration_only"),
                "needs_review": final_check_result.get("needs_human_review", False),
                "flags": flags,
                "word_count": len(text_tts.split()) if text_tts else 0,
                "char_count": len(text_tts) if text_tts else 0,
                "context_distilled": False,
                "dropped_context_keys": [],
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            runtime.logger.info(
                "comic_narrate:frame_completed row=%s status=%s stage=5-stage",
                row_index,
                pipeline_status,
            )
            return {
                "row_index": row_index,
                "status": pipeline_status,
                "caption": text_tts,
                "text": text_tts,
                "pipeline_state": pipeline_state,
                "continuity_state": context_packet.get("continuity_state_update", {}),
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
                "text_final": text_tts,
                "stage": "failed",
                "evidence_packet": evidence_packet,
                "summary_payload": summary_payload,
                "context_packet": context_packet,
                "writer_packet": writer_packet,
                "final_check": final_check_result,
                "postprocess_result": postprocess_result,
                "flags": flags,
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            return {
                "row_index": row_index,
                "status": "failed",
                "caption": text_tts,
                "text": text_tts,
                "error": error_text,
                "error_code": error_code,
                "provider_blocked": provider_blocking,
                "pipeline_state": pipeline_state,
                "used_skills": used_skills,
            }

    # -- Pipeline helpers ---------------------------------------------------

    def _build_evidence_from_vision(
        self,
        vision_raw: dict[str, Any],
        frame_index: int,
        image_signature: str,
    ) -> dict[str, Any]:
        # Build typed SceneContext
        scene = {
            "setting": _safe_text(vision_raw.get("setting", "")),
            "mood": _safe_text(vision_raw.get("mood", "")),
            "camera_focus": _safe_text(vision_raw.get("focus_point", "")),
        }

        # Build typed OcrBlock objects
        raw_ocr_blocks = vision_raw.get("ocr_blocks") or []
        ocr_blocks: list[dict[str, Any]] = []
        for i, block in enumerate(raw_ocr_blocks if isinstance(raw_ocr_blocks, list) else []):
            if not isinstance(block, dict):
                continue
            btype = _safe_text(block.get("type") or block.get("story_role") or "unknown").lower()
            allowed_types = {
                "dialogue",
                "thought",
                "narration_box",
                "narration",
                "system",
                "sfx",
                "skill_name",
                "sign_ui",
                "unknown",
            }
            if btype not in allowed_types:
                btype = "unknown"
            ocr_blocks.append(
                {
                    "block_id": _safe_text(block.get("block_id")) or f"b{i + 1}",
                    "raw_text": _safe_text(block.get("raw_text") or block.get("raw", "")),
                    "translated_text": _safe_text(
                        block.get("translated_text")
                        or block.get("content")
                        or block.get("translated", "")
                    ),
                    "type": btype,
                    "speaker_visual_id": _safe_text(
                        block.get("speaker_hint") or block.get("speaker", "")
                    ),
                    "speaker_character_id": "",
                    "tone": _safe_text(block.get("tone") or block.get("emotion_cue", "")),
                    "importance": _safe_text(block.get("importance") or "medium").lower()
                    or "medium",
                    "confidence": float(block.get("confidence", 0.75)),
                    "order": int(block.get("order") or i + 1),
                    "salience_score": int(block.get("salience_score", 0)),
                }
            )

        # Build typed CharacterEvidence objects from raw characters_visible
        raw_chars = vision_raw.get("characters_visible") or []
        characters_visible: list[dict[str, Any]] = []
        for i, char in enumerate(raw_chars if isinstance(raw_chars, list) else []):
            if isinstance(char, dict):
                characters_visible.append(
                    {
                        "visual_id": _safe_text(
                            char.get("visual_id") or char.get("entity_id") or f"c{i + 1}"
                        ),
                        "matched_character_id": _safe_text(
                            char.get("matched_character_id") or char.get("char_id", "")
                        ),
                        "display_hint": _safe_text(
                            char.get("display_hint") or char.get("label", "")
                        ),
                        "appearance": _safe_text(char.get("appearance", "")),
                        "action": _safe_text(char.get("action", "")),
                        "emotion": _safe_text(char.get("emotion") or char.get("expression", "")),
                        "match_confidence": float(
                            char.get("match_confidence") or char.get("confidence", 0.0)
                        ),
                        "evidence": "",
                    }
                )
            elif isinstance(char, str) and char.strip():
                characters_visible.append(
                    {
                        "visual_id": f"c{i + 1}",
                        "matched_character_id": "",
                        "display_hint": char.strip(),
                        "appearance": "",
                        "action": "",
                        "emotion": "",
                        "match_confidence": 0.0,
                        "evidence": "",
                    }
                )

        flags = vision_raw.get("flags") or []
        if isinstance(flags, list):
            flags = [str(f) for f in flags if f]
        else:
            flags = []

        visual_event = _safe_text(
            vision_raw.get("visual_summary") or vision_raw.get("key_event", "")
        )
        visual_only_action = _safe_text(vision_raw.get("visual_only_action", ""))

        return {
            "schema_version": "1.0",
            "target_key": f"frame-{frame_index}",
            "frame_index": frame_index,
            "image_signature": image_signature or "",
            "visual_event": visual_event,
            "scene": scene,
            "characters_visible": characters_visible,
            "ocr_blocks": ocr_blocks,
            "visual_only_actions": [visual_only_action] if visual_only_action else [],
            "uncertainties": [f for f in flags if f.startswith("OCR_LOW_CONF")],
            "do_not_assume": [],
            "confidence": 1.0,
            "flags": flags,
            "salience_scores": {},
            "frame_weight": "normal",
            "inference_level": "none",
            "key_event": visual_event,
        }

    def _get_story_id(self, runtime: Any) -> str:
        try:
            ctx = runtime.story_context
            if hasattr(ctx, "get_current_story_id"):
                return ctx.get_current_story_id()
            active = getattr(ctx, "_active_story_id", None)
            if active:
                return str(active)
        except Exception:
            pass
        return ""

    def _get_active_char_ids(self, evidence_packet: dict[str, Any]) -> list[str]:
        chars = evidence_packet.get("characters_visible") or []
        if not isinstance(chars, list):
            return []
        ids: list[str] = []
        for c in chars:
            if isinstance(c, dict):
                cid = _safe_text(c.get("matched_character_id") or c.get("char_id", ""))
                if cid and cid not in ids:
                    ids.append(cid)
        return ids

    def _get_recent_narrations(
        self,
        runtime: Any,
        current_index: int,
        rows: list[tuple[Any, ...]],
    ) -> list[str]:
        narrations: list[str] = []
        start = max(0, current_index - 8)
        for i in range(start, current_index):
            try:
                ps = runtime.project_manager.get_frame_pipeline_state_by_row(i)
                if isinstance(ps, dict):
                    text = _safe_text(
                        ps.get("text_tts") or ps.get("narration_text") or ps.get("caption", "")
                    )
                    if text:
                        narrations.append(text)
            except Exception:
                continue
        return narrations

    def _build_opener_history(self, recent_narrations: list[str]) -> list[str]:
        openers: list[str] = []
        for text in recent_narrations:
            words = text.split()
            if words:
                opener = " ".join(words[:4])
                openers.append(opener)
        return openers

    def _build_known_names(
        self,
        summary_payload: dict[str, Any],
        context_packet: dict[str, Any],
    ) -> list[str]:
        names: list[str] = []

        def add_name(value: Any) -> None:
            name = _safe_text(value)
            if name and name not in names:
                names.append(name)

        for ref in summary_payload.get("character_refs") or []:
            add_name(ref)
        add_name(summary_payload.get("speaker"))

        resolved = context_packet.get("resolved_characters") or []
        if isinstance(resolved, dict):
            resolved = list(resolved.values())
        if isinstance(resolved, list):
            for char in resolved:
                if isinstance(char, dict):
                    add_name(
                        char.get("display_name")
                        or char.get("name")
                        or char.get("character_name")
                        or char.get("label")
                    )
                else:
                    add_name(char)
        return names

    @staticmethod
    def _dedup_flags(flags: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for f in flags:
            clean = _safe_text(f)
            if clean and clean not in seen:
                seen.add(clean)
                result.append(clean)
        return result

    @staticmethod
    def _skip_no_image(runtime: Any, row_index: int) -> dict[str, Any]:
        ps = {
            "status": "skipped_no_image",
            "caption": "",
            "text_final": "",
            "error": "",
            "stage": "skipped_no_image",
            "flags": ["NO_IMAGE"],
            "updated_at": _utc_now(),
        }
        runtime._mark_frame_state(row_index, ps)
        return {
            "row_index": row_index,
            "status": "skipped_no_image",
            "caption": "",
            "text": "",
            "pipeline_state": ps,
            "used_skills": [],
        }

    @staticmethod
    def _skip_completed(runtime: Any, row_index: int, text: str) -> dict[str, Any]:
        ps = {
            "status": "skipped_completed",
            "caption": text,
            "text_final": text,
            "narration_text": text,
            "error": "",
            "stage": "skipped_completed",
            "updated_at": _utc_now(),
        }
        runtime._mark_frame_state(row_index, ps)
        return {
            "row_index": row_index,
            "status": "skipped_completed",
            "caption": text,
            "text": text,
            "pipeline_state": ps,
            "used_skills": [],
        }

    @staticmethod
    def _fail_image_not_found(runtime: Any, row_index: int, image_path: str) -> dict[str, Any]:
        ps = {
            "status": "failed",
            "caption": "",
            "text_final": "",
            "error": f"image_not_found: {image_path}",
            "stage": "missing_image",
            "flags": ["IMAGE_NOT_FOUND"],
            "updated_at": _utc_now(),
        }
        runtime._mark_frame_state(row_index, ps)
        return {
            "row_index": row_index,
            "status": "failed",
            "caption": "",
            "text": "",
            "error": ps["error"],
            "pipeline_state": ps,
            "used_skills": [],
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
            pipeline_state = result.get("pipeline_state")
            error = _safe_text(result.get("error"))
            if not error and isinstance(pipeline_state, dict):
                error = _safe_text(pipeline_state.get("error"))
            should_retry_quality = status == "needs_review" and error == "final_check_failed"
            if status != "failed" and not should_retry_quality:
                return runtime._attach_retry_metadata(
                    row_index=row_index,
                    result=result,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    max_retries=max_retries,
                    retry_errors=retry_errors,
                )

            retry_errors.append(error or status or "unknown_error")
            if not should_retry_quality and not runtime._frame_error_should_retry(error):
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
