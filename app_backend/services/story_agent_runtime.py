from __future__ import annotations

import logging
import re
import time
from typing import Any

from app_backend.services.story_agent._ai_client import (
    _ai_image_profiles as shared_ai_image_profiles,
)
from app_backend.services.story_agent._ai_client import (
    _build_chat_content as shared_build_chat_content,
)
from app_backend.services.story_agent._ai_client import _chat_json as shared_chat_json
from app_backend.services.story_agent._ai_client import (
    _fallback_candidates as shared_fallback_candidates,
)
from app_backend.services.story_agent._ai_client import (
    _prepare_image_data_url as shared_prepare_image_data_url,
)
from app_backend.services.story_agent._ai_client import _tool_model as shared_tool_model
from app_backend.services.story_agent._batch_context import (
    DEFAULT_WINDOW_SIZE,
    build_window_story_context,
    update_global_story_context,
)
from app_backend.services.story_agent._cache import CacheMixin
from app_backend.services.story_agent._context_engine import ContextEngineMixin, FinalCheckMixin
from app_backend.services.story_agent._evidence import EvidenceMixin
from app_backend.services.story_agent._frame import FrameProcessor, FrameRetryRunner
from app_backend.services.story_agent._image_utils import _image_signature as shared_image_signature
from app_backend.services.story_agent._image_utils import _infer_mime_type as shared_infer_mime_type
from app_backend.services.story_agent._image_utils import _read_image_b64 as shared_read_image_b64
from app_backend.services.story_agent._memory import MemoryMixin
from app_backend.services.story_agent._narration import NarrationMixin
from app_backend.services.story_agent._registry import CharacterRegistryMixin
from app_backend.services.story_agent._retry_policy import (
    _attach_retry_metadata as shared_attach_retry_metadata,
)
from app_backend.services.story_agent._retry_policy import (
    _frame_error_should_retry as shared_frame_error_should_retry,
)
from app_backend.services.story_agent._retry_policy import (
    _is_permanent_provider_error as shared_is_permanent_provider_error,
)
from app_backend.services.story_agent._retry_policy import (
    _is_provider_blocking_error as shared_is_provider_blocking_error,
)
from app_backend.services.story_agent._retry_policy import (
    _is_temporary_provider_error as shared_is_temporary_provider_error,
)
from app_backend.services.story_agent._retry_policy import (
    _provider_blocked_message as shared_provider_blocked_message,
)
from app_backend.services.story_agent._retry_policy import (
    _result_provider_blocked as shared_result_provider_blocked,
)
from app_backend.services.story_agent._state import (
    WorkingStateMixin,
)
from app_backend.services.story_agent._state import (
    _build_chapter_script as shared_build_chapter_script,
)
from app_backend.services.story_agent._state import (
    _finalize_chapter_script as shared_finalize_chapter_script,
)
from app_backend.services.story_agent._state import _load_chapter_lines as shared_load_chapter_lines
from app_backend.services.story_agent._state import _store_chapter_line as shared_store_chapter_line
from app_backend.services.story_agent._text_utils import (
    _canonical_character_key,
    _clean_narration_text,
    _clean_story_text_value,
    _cleanup_final_vietnamese,
    _humanize_character_alias,
    _replace_case_insensitive,
    _replace_meta_protagonist_reference,
    _safe_text,
    _utc_now,
)
from app_backend.services.story_agent._tts_guard import TtsGuardMixin
from app_backend.services.story_agent._vision import VisionMixin

try:
    from PIL import Image
except Exception:  # pragma: no cover - Pillow is an optional runtime guard here.
    Image = None  # type: ignore[assignment]

from app_backend.adapters.ai.openai_compatible_adapter import (
    OpenAICompatibleClient,
)
from app_backend.core.ports.ai_ports import EmbeddingModelPort
from app_backend.core.project_manager import ProjectManager
from app_backend.core.story_context_service import StoryContextService

DISPLAY_STAGE_LABELS = {
    "vision": "Đang phân tích hình ảnh",
    "summary": "Đang phân tích hình ảnh",
    "context_engine": "Đang viết lời kể",
    "writer": "Đang viết lời kể",
    "postprocess": "Đang viết lời kể",
    "final_check": "Đang kiểm tra kết quả",
    "repair": "Đang kiểm tra kết quả",
    "save": "Đã hoàn tất frame",
}


class StoryAgentRuntime(
    WorkingStateMixin,
    CharacterRegistryMixin,
    MemoryMixin,
    VisionMixin,
    EvidenceMixin,
    NarrationMixin,
    ContextEngineMixin,
    FinalCheckMixin,
    TtsGuardMixin,
    CacheMixin,
):
    PIPELINE_VERSION = "story-agent-unified-2026-04-22"

    def __init__(
        self,
        *,
        project_manager: ProjectManager,
        story_context_service: StoryContextService,
        client: OpenAICompatibleClient,
        runtime_config: dict[str, Any],
        embedding_model: EmbeddingModelPort | None = None,
    ) -> None:
        self.project_manager = project_manager
        self.story_context = story_context_service
        self.client = client
        self.runtime = runtime_config
        self.embedding_model = embedding_model
        self.logger = logging.getLogger("MKStudio.StoryAgentRuntime")
        self._frame_processor = FrameProcessor(self)
        self._frame_retry_runner = FrameRetryRunner(self)

    def _is_fast_preset(self) -> bool:
        return str(self.runtime.get("preset") or "").strip().lower() == "fast"

    @staticmethod
    def _image_signature(image_path: str | None) -> str:
        return shared_image_signature(image_path)

    @staticmethod
    def _infer_mime_type(image_path: str) -> str:
        return shared_infer_mime_type(image_path)

    @staticmethod
    def _read_image_b64(image_path: str) -> str:
        return shared_read_image_b64(image_path)

    @staticmethod
    def _safe_runtime_int(
        value: Any,
        *,
        default: int,
        min_value: int,
        max_value: int,
    ) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = default
        return max(min_value, min(max_value, number))

    def _max_frame_error_retries(self) -> int:
        return self._safe_runtime_int(
            self.runtime.get("frame_error_retry_attempts"),
            default=5,
            min_value=0,
            max_value=5,
        )

    def _quality_retry_attempts(self) -> int:
        return self._safe_runtime_int(
            self.runtime.get("quality_retry_attempts"),
            default=2,
            min_value=1,
            max_value=3,
        )

    def _provider_retry_wait_seconds(self, *, retry_attempt: int, error: str) -> int:
        lower = _safe_text(error).lower()
        default_wait = 30 if any(token in lower for token in ("429", "rate limit", "quota")) else 10
        base_wait = self._safe_runtime_int(
            self.runtime.get("provider_retry_wait_sec"),
            default=default_wait,
            min_value=0,
            max_value=300,
        )
        max_wait = self._safe_runtime_int(
            self.runtime.get("provider_retry_max_wait_sec"),
            default=120,
            min_value=0,
            max_value=600,
        )
        if base_wait <= 0 or max_wait <= 0:
            return 0
        return min(max_wait, base_wait * max(1, retry_attempt))

    def _sleep_for_provider_retry(self, wait_seconds: int, cancel_check=None) -> bool:
        if wait_seconds <= 0:
            return False
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if callable(cancel_check) and cancel_check():
                return True
            time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))
        return bool(callable(cancel_check) and cancel_check())

    def _ai_image_profiles(self) -> list[tuple[int, int]]:
        return shared_ai_image_profiles(self.runtime, self._safe_runtime_int)

    def _prepare_image_data_url(self, image_path: str, *, max_side: int, quality: int) -> str:
        return shared_prepare_image_data_url(
            image_path,
            max_side=max_side,
            quality=quality,
            logger=self.logger,
        )

    @staticmethod
    def _take_max_sentences(text: str, max_sentences: int = 2) -> str:
        cleaned = _safe_text(text)
        if not cleaned:
            return ""
        normalized = cleaned.replace("!", ".").replace("?", ".")
        parts = [part.strip(" .") for part in normalized.split(".") if part.strip(" .")]
        if not parts:
            return cleaned
        return ". ".join(parts[: max(1, max_sentences)]).strip()

    @staticmethod
    def _contains_cjk_or_hangul(text: str) -> bool:
        return bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", str(text or "")))

    @staticmethod
    def _cleanup_final_vietnamese(text: str) -> str:
        value = _safe_text(text)
        value = re.sub(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+", "", value)
        value = _replace_meta_protagonist_reference(value)
        value = re.sub(r"\s{2,}", " ", value).strip(" ,.;")
        if value and value[-1] not in ".!?":
            value = f"{value}."
        return value

    @staticmethod
    def _clean_narration_text(text: Any) -> str:
        return _clean_narration_text(text)

    def _tool_model(self, tool_name: str) -> str:
        return shared_tool_model(self.runtime, tool_name)

    def _fallback_candidates(self, tool_name: str) -> list[str]:
        return shared_fallback_candidates(self.runtime, tool_name)

    def _build_chat_content(
        self,
        user_payload: dict[str, Any] | str,
        image_paths: list[str],
        *,
        max_side: int,
        quality: int,
    ) -> str | list[dict[str, Any]]:
        return shared_build_chat_content(
            user_payload,
            image_paths,
            max_side=max_side,
            quality=quality,
            logger=self.logger,
        )

    def _chat_json(
        self,
        *,
        tool_name: str,
        system: str,
        user_payload: dict[str, Any] | str,
        image_path: str | None = None,
        image_paths: list[str] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 900,
        allow_fallback: bool = False,
        model_override: str | None = None,
    ) -> dict[str, Any]:
        return shared_chat_json(
            runtime=self.runtime,
            client=self.client,
            logger=self.logger,
            safe_runtime_int=self._safe_runtime_int,
            tool_name=tool_name,
            system=system,
            user_payload=user_payload,
            image_path=image_path,
            image_paths=image_paths,
            temperature=temperature,
            max_tokens=max_tokens,
            allow_fallback=allow_fallback,
            model_override=model_override,
            tool_model_fn=self._tool_model,
            fallback_candidates_fn=self._fallback_candidates,
            ai_image_profiles_fn=self._ai_image_profiles,
            build_chat_content_fn=(
                lambda payload, paths, *, max_side, quality: self._build_chat_content(
                    payload, paths, max_side=max_side, quality=quality
                )
            ),
        )

    @staticmethod
    def _safe_string_list(values: Any) -> list[str]:
        if not isinstance(values, list):
            return []
        return [_safe_text(item) for item in values if _safe_text(item)]

    def _merge_unique_strings(self, *values: Any, limit: int = 8) -> list[str]:
        merged: list[str] = []
        seen: set[str] = set()
        for value in values:
            for item in self._safe_string_list(value if isinstance(value, list) else [value]):
                if item in seen:
                    continue
                seen.add(item)
                merged.append(item)
                if len(merged) >= limit:
                    return merged
        return merged

    @staticmethod
    def _truncate(value: str, limit: int = 180) -> str:
        clean = _safe_text(value)
        if len(clean) <= limit:
            return clean
        return clean[: max(0, limit - 1)].rstrip() + "…"

    def _progress_stage(self, progress_callback, *, row_index: int, total: int, stage: str) -> None:
        display_stage = DISPLAY_STAGE_LABELS.get(stage, stage)
        self._mark_frame_state(
            row_index,
            {
                "status": "running",
                "stage": stage,
                "display_stage": display_stage,
                "stage_started_at": _utc_now(),
                "updated_at": _utc_now(),
            },
        )
        if not progress_callback:
            return
        safe_total = max(1, total)
        percent = int((row_index / safe_total) * 100)
        progress_callback(
            f"frame {row_index + 1}/{safe_total} - {stage}",
            percent,
            {
                "phase": "running",
                "current": row_index + 1,
                "current_frame": row_index + 1,
                "frame_index": row_index,
                "total_frames": safe_total,
                "stage": stage,
                "display_stage": display_stage,
                "message": f"frame {row_index + 1}/{safe_total} - {stage}",
            },
        )

    def _emit_frame_completed_progress(
        self,
        progress_callback,
        *,
        row_index: int,
        total: int,
        completed: int,
        failed: int,
        skipped: int,
        cancelled: int,
        frame_result: dict[str, Any],
    ) -> None:
        if not progress_callback:
            return
        safe_total = max(1, total)
        result_status = _safe_text(frame_result.get("status")) or "completed"
        phase = "failed" if result_status in {"failed", "error"} else result_status
        progress_callback(
            f"frame {row_index + 1}/{safe_total} - {result_status}",
            int(((row_index + 1) / safe_total) * 100),
            {
                "phase": phase,
                "stage": f"frame_{result_status}",
                "current": row_index + 1,
                "current_frame": row_index + 1,
                "frame_index": row_index,
                "total_frames": safe_total,
                "completed": completed,
                "failed": failed,
                "skipped": skipped,
                "cancelled": cancelled,
                "frame_result": frame_result,
                "message": f"frame {row_index + 1}/{safe_total} {result_status}",
            },
        )

    def _resolve_character_aliases(
        self, characters: list[str], current_state: dict[str, Any]
    ) -> dict[str, str]:
        aliases: dict[str, str] = {}
        existing = current_state.get("character_aliases") if isinstance(current_state, dict) else {}
        if isinstance(existing, dict):
            aliases.update(
                {
                    _canonical_character_key(key): _safe_text(value)
                    for key, value in existing.items()
                    if _canonical_character_key(key) and _safe_text(value)
                }
            )
        for item in characters:
            clean_item = _safe_text(item)
            key = _canonical_character_key(clean_item)
            if not key or key in aliases:
                continue
            aliases[key] = _humanize_character_alias(clean_item)
        return aliases

    def _apply_character_aliases(
        self, text: str, aliases: dict[str, str], characters: list[str]
    ) -> str:
        output = _safe_text(text)
        if not output:
            return ""
        for item in characters:
            clean_item = _safe_text(item)
            key = _canonical_character_key(clean_item)
            alias = _safe_text(aliases.get(key))
            if not alias:
                continue
            output = _replace_case_insensitive(output, clean_item, alias)
        return _safe_text(output)

    def _compose_final_output(self, narration: str, story_text_vi: str) -> str:
        clean_narration = _clean_narration_text(self._take_max_sentences(narration, 2))
        clean_story_text = _clean_story_text_value(story_text_vi)
        if clean_story_text and clean_story_text.lower() in clean_narration.lower():
            clean_story_text = ""
        if clean_narration and clean_story_text:
            return _cleanup_final_vietnamese(f"{clean_narration} {clean_story_text}")
        if clean_story_text:
            return _cleanup_final_vietnamese(clean_story_text)
        return _cleanup_final_vietnamese(clean_narration)

    @staticmethod
    def _normalize_block_type(value: Any) -> str:
        allowed = {
            "speech_bubble",
            "thought_bubble",
            "narration_box",
            "system_ui",
            "sign_text",
            "sfx",
            "decorative",
            "watermark",
            "unknown",
        }
        raw = _canonical_character_key(_safe_text(value)).replace(" ", "_")
        if raw in allowed:
            return raw
        aliases = {
            "speech": "speech_bubble",
            "thought": "thought_bubble",
            "narration": "narration_box",
            "system": "system_ui",
            "sign": "sign_text",
        }
        return aliases.get(raw, "unknown")

    @staticmethod
    def _normalize_story_role(value: Any) -> str:
        allowed = {
            "dialogue",
            "thought",
            "narration",
            "system",
            "sign",
            "sfx",
            "decorative",
            "watermark",
            "unknown",
        }
        raw = _canonical_character_key(_safe_text(value)).replace(" ", "_")
        aliases = {
            "inner_monologue": "thought",
            "narration_box": "narration",
            "system_ui": "system",
            "sign_text": "sign",
            "sfx_important": "sfx",
        }
        normalized = aliases.get(raw, raw)
        return normalized if normalized in allowed else "unknown"

    @staticmethod
    def _normalize_speech_type(value: Any) -> str:
        allowed = {"quote", "thought", "narration", "system", "silence"}
        raw = _canonical_character_key(_safe_text(value)).replace(" ", "_")
        aliases = {
            "dialogue": "quote",
            "speech": "quote",
            "inner_monologue": "thought",
            "narration_box": "narration",
            "system_ui": "system",
        }
        normalized = aliases.get(raw, raw)
        return normalized if normalized in allowed else "silence"

    def _retrieve_memory(
        self,
        *,
        story_id: str,
        query_text: str,
        stage: str = "",
        frame_index: int | None = None,
        active_char_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        clean_query = _safe_text(query_text)
        memory_rag = (
            self.runtime.get("memory_rag")
            if isinstance(self.runtime.get("memory_rag"), dict)
            else {}
        )
        if not memory_rag:
            memory_rag = {
                "enabled": True,
                "mode": "story",
                "top_k": 5,
                "prefer_recent_frames": True,
            }
        if (
            not memory_rag.get("enabled", True)
            or str(memory_rag.get("mode") or "story").lower() == "off"
        ):
            return []
        if not clean_query or self.embedding_model is None or self._is_fast_preset():
            return []
        try:
            vectors = self.embedding_model.embed_texts([clean_query])
            if not vectors:
                return []
            top_k = int(memory_rag.get("top_k") or 5)
            mode = str(memory_rag.get("mode") or "story").strip().lower()
            allowed_doc_types: tuple[str, ...] | None = None
            if mode == "strict":
                allowed_doc_types = ("manual_note", "character_registry", "story_fact")
            docs = self.story_context.retrieve_story_context(
                story_id=story_id,
                query_text=clean_query,
                query_embedding=vectors[0],
                stage=stage,
                frame_index=frame_index,
                active_char_ids=active_char_ids or [],
                top_k=top_k,
                prefer_recent_frames=bool(memory_rag.get("prefer_recent_frames", True)),
                allowed_doc_types=allowed_doc_types,
            )
        except Exception as exc:
            self.logger.warning(
                "story_memory_retrieve_failed query=%s error=%s", clean_query[:100], exc
            )
            return []
        formatted: list[dict[str, Any]] = []
        for doc in docs:
            formatted.append(
                {
                    "doc_type": doc.doc_type,
                    "content_text": doc.content_text,
                    "metadata": doc.metadata,
                    "score": doc.final_score,
                    "bm25_norm": doc.bm25_norm,
                    "vector_norm": doc.vector_norm,
                }
            )
        return formatted

    def _update_working_state(
        self,
        current_state: dict[str, Any],
        *,
        row_index: int,
        frame_facts: dict[str, Any],
        frame_output: dict[str, Any],
        character_aliases: dict[str, str],
    ) -> dict[str, Any]:
        next_state = dict(self._default_working_state())
        next_state.update(current_state or {})
        update = (
            frame_output.get("working_state_update")
            if isinstance(frame_output.get("working_state_update"), dict)
            else {}
        )

        next_state["current_plot"] = _safe_text(
            update.get("current_plot")
            or frame_output.get("episodic_fact")
            or next_state.get("current_plot")
        )
        next_state["current_scene"] = _safe_text(
            update.get("current_scene")
            or frame_facts.get("scene")
            or next_state.get("current_scene")
        )
        next_state["emotional_tone"] = _safe_text(
            update.get("emotional_tone")
            or frame_facts.get("emotion")
            or next_state.get("emotional_tone")
        )
        next_state["current_conflict"] = _safe_text(
            update.get("current_conflict") or next_state.get("current_conflict")
        )
        active_characters: list[str] = []
        for item in update.get("active_characters") or frame_facts.get("characters") or []:
            clean_item = _safe_text(item)
            if not clean_item:
                continue
            alias = _safe_text(character_aliases.get(_canonical_character_key(clean_item)))
            active_characters.append(alias or clean_item)
        next_state["active_characters"] = active_characters[:6]
        next_state["character_aliases"] = dict(character_aliases)
        next_state["open_loops"] = [
            _safe_text(item)
            for item in (update.get("open_loops") or next_state.get("open_loops") or [])
            if _safe_text(item)
        ][:6]
        recent_events = [
            _safe_text(item) for item in next_state.get("recent_events", []) if _safe_text(item)
        ]
        latest_event = _safe_text(update.get("latest_event") or frame_output.get("episodic_fact"))
        if latest_event:
            recent_events.append(latest_event)
        next_state["recent_events"] = recent_events[-8:]
        next_state["last_frame_index"] = row_index + 1
        return next_state

    def _build_chapter_script(
        self,
        *,
        chapter_lines: list[dict[str, Any]],
    ) -> tuple[str, list[dict[str, Any]]]:
        return shared_build_chapter_script(
            chapter_lines=chapter_lines,
            is_fast_preset_fn=self._is_fast_preset,
            chat_json_fn=self._chat_json,
            cleanup_final_vietnamese_fn=self._cleanup_final_vietnamese,
            logger=self.logger,
        )

    def _save_episodic_fact(
        self,
        *,
        story_id: str,
        frame_id: str,
        fact_text: str,
        metadata: dict[str, Any] | None = None,
    ):
        clean_fact = self._cleanup_final_vietnamese(fact_text)
        if not clean_fact:
            return
        self.story_context.delete_memory_docs_by_frame(
            story_id=story_id, frame_id=frame_id, doc_type="story_fact"
        )
        meta = {"source": self.PIPELINE_VERSION}
        if isinstance(metadata, dict):
            meta.update(metadata)
        doc_id = self.story_context.add_story_memory_doc(
            story_id=story_id,
            doc_type="story_fact",
            content_text=clean_fact,
            metadata=meta,
            frame_id=frame_id,
        )
        if self.embedding_model is None or self._is_fast_preset():
            return
        try:
            vectors = self.embedding_model.embed_texts([clean_fact])
            if vectors:
                self.story_context.upsert_vector_for_doc(
                    story_id=story_id,
                    doc_id=doc_id,
                    chunk_text=clean_fact,
                    embedding=vectors[0],
                    chunk_meta=meta,
                )
        except Exception as exc:
            self.logger.warning("episodic_embedding_failed frame_id=%s error=%s", frame_id, exc)

    def _wait_before_character_registry_retry(
        self,
        progress_callback,
        *,
        attempt: int,
        max_attempts: int,
        error: str,
    ) -> None:
        wait_seconds = self._provider_retry_wait_seconds(retry_attempt=attempt, error=error)
        if wait_seconds <= 0:
            return
        retry_attempt = min(max(1, attempt), max(1, max_attempts - 1))
        self.logger.warning(
            "character_registry_retry_wait retry=%s/%s wait=%ss error=%s",
            retry_attempt,
            max(1, max_attempts - 1),
            wait_seconds,
            error,
        )
        if progress_callback:
            message = (
                f"stage 1/7 - chờ {wait_seconds}s rồi retry registry "
                f"{retry_attempt}/{max(1, max_attempts - 1)}"
            )
            progress_callback(
                message,
                1,
                {
                    "phase": "retry_waiting",
                    "current": 0,
                    "total_frames": 0,
                    "stage": "character_registry_retry_waiting",
                    "retry_attempt": retry_attempt,
                    "max_retry_attempts": max(1, max_attempts - 1),
                    "wait_seconds": wait_seconds,
                    "error": error,
                    "message": message,
                },
            )
        self._sleep_for_provider_retry(wait_seconds)

    def _load_chapter_lines(self) -> list[dict[str, Any]]:
        return shared_load_chapter_lines(self.project_manager)

    def _store_chapter_line(
        self, row_index: int, line_text: str, working_state: dict[str, Any], *, finalize: bool
    ) -> tuple[str, list[dict[str, Any]]]:
        return shared_store_chapter_line(
            self.project_manager,
            row_index=row_index,
            line_text=line_text,
            working_state=working_state,
            finalize=finalize,
            load_chapter_lines_fn=self._load_chapter_lines,
            build_chapter_script_fn=lambda *, chapter_lines: self._build_chapter_script(
                chapter_lines=chapter_lines
            ),
            save_working_state_fn=self._save_working_state,
        )

    def _finalize_chapter_script(
        self, working_state: dict[str, Any]
    ) -> tuple[str, list[dict[str, Any]]]:
        return shared_finalize_chapter_script(
            project_manager=self.project_manager,
            working_state=working_state,
            load_chapter_lines_fn=self._load_chapter_lines,
            build_chapter_script_fn=lambda *, chapter_lines: self._build_chapter_script(
                chapter_lines=chapter_lines
            ),
            save_working_state_fn=self._save_working_state,
        )

    def _process_single_frame(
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
        if not hasattr(self, "_frame_processor"):
            self._frame_processor = FrameProcessor(self)
        return self._frame_processor.process_single_frame(
            row_index=row_index,
            rows=rows,
            story_runtime=story_runtime,
            force=force,
            character_registry=character_registry,
            project_context=project_context,
            identity_sheet=identity_sheet,
            progress_callback=progress_callback,
            finalize_chapter=finalize_chapter,
            cancel_check=cancel_check,
            continuity_state=continuity_state,
        )

    def _emit_frame_retry_progress(
        self,
        progress_callback,
        *,
        row_index: int,
        total: int,
        retry_attempt: int,
        max_retries: int,
        attempt: int,
        max_attempts: int,
        error: str,
    ) -> None:
        if not progress_callback:
            return
        safe_total = max(1, total)
        percent = int((row_index / safe_total) * 100)
        message = f"frame {row_index + 1}/{safe_total} - retry {retry_attempt}/{max_retries}"
        progress_callback(
            message,
            percent,
            {
                "phase": "retrying",
                "current": row_index + 1,
                "current_frame": row_index + 1,
                "frame_index": row_index,
                "total_frames": safe_total,
                "stage": "retrying",
                "attempt": attempt,
                "max_attempts": max_attempts,
                "retry_attempt": retry_attempt,
                "max_retry_attempts": max_retries,
                "error": error,
                "message": message,
            },
        )

    def _emit_provider_retry_wait_progress(
        self,
        progress_callback,
        *,
        row_index: int,
        total: int,
        retry_attempt: int,
        max_retries: int,
        wait_seconds: int,
        error: str,
    ) -> None:
        if not progress_callback:
            return
        safe_total = max(1, total)
        percent = int((row_index / safe_total) * 100)
        message = (
            f"frame {row_index + 1}/{safe_total} - chờ {wait_seconds}s "
            f"rồi retry {retry_attempt}/{max_retries}"
        )
        progress_callback(
            message,
            percent,
            {
                "phase": "retry_waiting",
                "current": row_index + 1,
                "current_frame": row_index + 1,
                "frame_index": row_index,
                "total_frames": safe_total,
                "stage": "retry_waiting",
                "retry_attempt": retry_attempt,
                "max_retry_attempts": max_retries,
                "wait_seconds": wait_seconds,
                "error": error,
                "message": message,
            },
        )

    def _wait_before_provider_retry(
        self,
        *,
        progress_callback,
        row_index: int,
        total: int,
        retry_attempt: int,
        max_retries: int,
        error: str,
        cancel_check=None,
    ) -> bool:
        wait_seconds = self._provider_retry_wait_seconds(
            retry_attempt=retry_attempt,
            error=error,
        )
        if wait_seconds <= 0:
            return False
        self.logger.warning(
            "story_agent_rebuild:provider_retry_wait row=%s retry=%s/%s wait=%ss error=%s",
            row_index,
            retry_attempt,
            max_retries,
            wait_seconds,
            error,
        )
        self._mark_frame_state(
            row_index,
            {
                "status": "retrying",
                "caption": "",
                "error": error,
                "stage": "retry_waiting",
                "retry_attempt": retry_attempt,
                "max_retry_attempts": max_retries,
                "wait_seconds": wait_seconds,
                "updated_at": _utc_now(),
            },
        )
        self._emit_provider_retry_wait_progress(
            progress_callback,
            row_index=row_index,
            total=total,
            retry_attempt=retry_attempt,
            max_retries=max_retries,
            wait_seconds=wait_seconds,
            error=error,
        )
        return self._sleep_for_provider_retry(wait_seconds, cancel_check=cancel_check)

    @staticmethod
    def _frame_error_should_retry(error: str) -> bool:
        return shared_frame_error_should_retry(error)

    @staticmethod
    def _is_temporary_provider_error(error: str) -> bool:
        return shared_is_temporary_provider_error(error)

    @staticmethod
    def _is_permanent_provider_error(error: str) -> bool:
        return shared_is_permanent_provider_error(error)

    @staticmethod
    def _is_provider_blocking_error(error: str) -> bool:
        return shared_is_provider_blocking_error(error)

    @staticmethod
    def _provider_blocked_message(error: str) -> str:
        return shared_provider_blocked_message(error)

    @staticmethod
    def _result_provider_blocked(result: dict[str, Any]) -> bool:
        return shared_result_provider_blocked(result)

    def _attach_retry_metadata(
        self,
        *,
        row_index: int,
        result: dict[str, Any],
        attempt: int,
        max_attempts: int,
        max_retries: int,
        retry_errors: list[str],
    ) -> dict[str, Any]:
        return shared_attach_retry_metadata(
            mark_frame_state=self._mark_frame_state,
            row_index=row_index,
            result=result,
            attempt=attempt,
            max_attempts=max_attempts,
            max_retries=max_retries,
            retry_errors=retry_errors,
        )

    def _cancelled_frame_result(
        self,
        *,
        row_index: int,
        attempt: int,
        max_attempts: int,
        max_retries: int,
        retry_errors: list[str],
    ) -> dict[str, Any]:
        retry_attempt = max(0, attempt - 1)
        pipeline_state = {
            "status": "cancelled",
            "caption": "",
            "error": "cancelled",
            "stage": "cancelled",
            "attempt": attempt,
            "max_attempts": max_attempts,
            "retry_attempt": retry_attempt,
            "max_retry_attempts": max_retries,
            "retry_errors": retry_errors[:],
            "updated_at": _utc_now(),
        }
        self._mark_frame_state(row_index, pipeline_state)
        return {
            "row_index": row_index,
            "status": "cancelled",
            "caption": "",
            "text": "",
            "error": "cancelled",
            "pipeline_state": pipeline_state,
            "used_skills": [],
            "attempt": attempt,
            "max_attempts": max_attempts,
            "retry_attempt": retry_attempt,
            "max_retry_attempts": max_retries,
            "retry_errors": retry_errors[:],
        }

    def _process_single_frame_with_retry(
        self,
        *,
        row_index: int,
        rows: list[tuple[Any, ...]],
        story_runtime: dict[str, Any],
        force: bool,
        character_registry: dict[str, Any] | None = None,
        progress_callback=None,
        finalize_chapter: bool = False,
        cancel_check=None,
        continuity_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not hasattr(self, "_frame_retry_runner"):
            self._frame_retry_runner = FrameRetryRunner(self)
        return self._frame_retry_runner.process_single_frame_with_retry(
            row_index=row_index,
            rows=rows,
            story_runtime=story_runtime,
            force=force,
            character_registry=character_registry,
            progress_callback=progress_callback,
            finalize_chapter=finalize_chapter,
            cancel_check=cancel_check,
            continuity_state=continuity_state,
        )

    def get_error_frames(self) -> list[int]:
        rows = self.project_manager.get_project_data()
        results: list[int] = []
        for row_index in range(len(rows)):
            frame_state = self.project_manager.get_frame_pipeline_state_by_row(row_index)
            if isinstance(frame_state, dict) and _safe_text(frame_state.get("status")) == "failed":
                results.append(row_index)
        return results

    def find_continue_review_start_index(self) -> int | None:
        rows = self.project_manager.get_project_data()
        for row_index, row in enumerate(rows):
            image_path = _safe_text(row[0] if len(row) > 0 else "")
            text_value = _safe_text(row[2] if len(row) > 2 else "")
            if image_path and not text_value:
                return row_index
        return None

    def run_frame(
        self,
        *,
        frame_index: int,
        force: bool = False,
        progress_callback=None,
        cancel_check=None,
    ) -> dict[str, Any]:
        rows = self.project_manager.get_project_data()
        if frame_index < 0 or frame_index >= len(rows):
            raise ValueError("Frame index không hợp lệ.")
        if callable(cancel_check) and cancel_check():
            max_retries = self._max_frame_error_retries()
            result = self._cancelled_frame_result(
                row_index=frame_index,
                attempt=1,
                max_attempts=max_retries + 1,
                max_retries=max_retries,
                retry_errors=[],
            )
            return {
                "status": "cancelled",
                "frame_result": result,
                "agent_runtime_state": self.project_manager.get_pipeline_settings().get(
                    "agent_runtime_state", {}
                ),
            }
        story_runtime = self._ensure_story_binding()
        result = self._process_single_frame_with_retry(
            row_index=frame_index,
            rows=rows,
            story_runtime=story_runtime,
            force=force,
            progress_callback=progress_callback,
            finalize_chapter=False,
            cancel_check=cancel_check,
            continuity_state={},
        )
        self._emit_progress(progress_callback, current=frame_index + 1, total=len(rows))
        return {
            "status": result.get("status"),
            "frame_result": result,
            "agent_runtime_state": self.project_manager.get_pipeline_settings().get(
                "agent_runtime_state", {}
            ),
        }

    def run_batch(
        self,
        *,
        force: bool = False,
        progress_callback=None,
        start_frame_index: int = 0,
        cancel_check=None,
    ) -> dict[str, Any]:
        rows = self.project_manager.get_project_data()
        total = len(rows)
        start_index = max(0, start_frame_index)
        if callable(cancel_check) and cancel_check():
            runtime_payload = (
                self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
            )
            return {
                "status": "cancelled",
                "error": "",
                "provider_blocked": False,
                "results": [],
                "summary": {
                    "total": max(0, total - start_index),
                    "completed": 0,
                    "failed": 0,
                    "skipped": 0,
                    "cancelled": max(0, total - start_index),
                    "provider_blocked": False,
                    "error": "",
                },
                "agent_runtime_state": runtime_payload,
            }

        story_runtime = self._ensure_story_binding()
        processor = FrameProcessor(self)
        results: list[dict[str, Any]] = []
        evidence_by_frame: dict[int, dict[str, Any]] = {}
        global_story_context: dict[str, Any] = {}
        continuity_state: dict[str, Any] = self._load_working_state()
        completed = failed = skipped = cancelled = 0
        provider_blocked_error = ""
        batch_error = ""
        window_size = DEFAULT_WINDOW_SIZE

        def _persist_working_state(working_state: dict[str, Any]) -> None:
            if not hasattr(self.project_manager, "update_pipeline_settings"):
                return
            runtime_state = (
                self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
            )
            chapter_lines = self._load_chapter_lines()
            chapter_script = _safe_text(
                runtime_state.get("chapter_script") if isinstance(runtime_state, dict) else ""
            )
            if not chapter_script:
                chapter_script = "\n".join(
                    _safe_text(item.get("text"))
                    for item in chapter_lines
                    if _safe_text(item.get("text"))
                )
            self._save_working_state(working_state, chapter_script, chapter_lines)

        def _recent_narrations(limit: int = 8) -> list[str]:
            out: list[str] = []
            for item in results[-limit:]:
                state = item.get("pipeline_state") if isinstance(item, dict) else {}
                if isinstance(state, dict):
                    text = _safe_text(
                        state.get("text_tts") or state.get("narration_text") or state.get("caption")
                    )
                    if text:
                        out.append(text)
            return out

        def _writer_with_retry(
            row_index: int, window_story_context: dict[str, Any], next_beats: list[dict[str, Any]]
        ) -> dict[str, Any]:
            max_retries = self._max_frame_error_retries()
            max_attempts = max_retries + 1
            retry_errors: list[str] = []
            result: dict[str, Any] = {}
            for attempt in range(1, max_attempts + 1):
                if attempt > 1:
                    retry_error = retry_errors[-1] if retry_errors else "writer_retry"
                    self._mark_frame_state(
                        row_index,
                        {
                            "status": "retrying",
                            "caption": "",
                            "text_final": "",
                            "error": retry_error,
                            "stage": "writer_retrying",
                            "attempt": attempt,
                            "max_attempts": max_attempts,
                            "retry_errors": retry_errors[:],
                            "updated_at": _utc_now(),
                        },
                    )
                    self._emit_frame_retry_progress(
                        progress_callback,
                        row_index=row_index,
                        total=total,
                        retry_attempt=attempt - 1,
                        max_retries=max_retries,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        error=retry_error,
                    )
                try:
                    result = processor.run_writer_from_evidence(
                        row_index=row_index,
                        rows=rows,
                        story_runtime=story_runtime,
                        evidence_packet=evidence_by_frame[row_index],
                        window_story_context=window_story_context,
                        global_story_context=global_story_context,
                        recent_narrations=_recent_narrations(),
                        next_beats=next_beats,
                        progress_callback=progress_callback,
                        cancel_check=cancel_check,
                        continuity_state=continuity_state,
                    )
                except Exception as exc:
                    error_text = str(exc)
                    error_code = _safe_text(getattr(exc, "error_code", ""))
                    provider_blocked = self._is_provider_blocking_error(
                        f"{error_code} {error_text}".strip()
                    )
                    result = {
                        "row_index": row_index,
                        "status": "failed",
                        "caption": "",
                        "text": "",
                        "error": error_text,
                        "error_code": error_code,
                        "provider_blocked": provider_blocked,
                        "provider_blocked_message": (
                            self._provider_blocked_message(error_text) if provider_blocked else ""
                        ),
                        "pipeline_state": {
                            "status": "failed",
                            "error": error_text,
                            "error_code": error_code,
                            "provider_blocked": provider_blocked,
                            "provider_blocked_message": (
                                self._provider_blocked_message(error_text)
                                if provider_blocked
                                else ""
                            ),
                            "stage": "writer_failed",
                            "updated_at": _utc_now(),
                        },
                    }
                status = _safe_text(result.get("status"))
                state = result.get("pipeline_state") if isinstance(result, dict) else {}
                error = _safe_text(result.get("error"))
                if not error and isinstance(state, dict):
                    error = _safe_text(state.get("error"))
                retryable = status == "needs_review" and error in {
                    "empty_writer_result",
                    "final_check_failed",
                }
                if status == "completed" or not retryable:
                    return self._attach_retry_metadata(
                        row_index=row_index,
                        result=result,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        max_retries=max_retries,
                        retry_errors=retry_errors,
                    )
                retry_errors.append(error or status or "writer_quality_failed")
                if attempt >= max_attempts:
                    return self._attach_retry_metadata(
                        row_index=row_index,
                        result=result,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        max_retries=max_retries,
                        retry_errors=retry_errors,
                    )
            return result

        self.logger.info(
            "story_agent_windowed:batch_start total=%s force=%s start=%s window_size=%s",
            total,
            force,
            start_index,
            window_size,
        )

        for window_start in range(start_index, total, window_size):
            window_end = min(total, window_start + window_size)
            frame_indices = list(range(window_start, window_end))
            window_id = f"{window_start}-{window_end - 1}"
            self.logger.info("story_agent_windowed:window_vision_start window=%s", window_id)
            if progress_callback:
                progress_callback(
                    f"Đang vision window {window_id}",
                    int((window_start / max(1, total)) * 100),
                    {
                        "phase": "vision_window",
                        "stage": "window_vision_start",
                        "window_id": window_id,
                    },
                )

            for row_index in frame_indices:
                if callable(cancel_check) and cancel_check():
                    cancelled = total - row_index
                    break
                vision_result = processor.run_vision_only(
                    row_index=row_index,
                    rows=rows,
                    story_runtime=story_runtime,
                    force=force,
                    rolling_context=continuity_state,
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                )
                status = _safe_text(vision_result.get("status"))
                if status == "vision_completed":
                    evidence_by_frame[row_index] = vision_result.get("evidence_packet") or {}
                elif status.startswith("skipped"):
                    skipped += 1
                    results.append(vision_result)
                elif status == "cancelled":
                    cancelled = total - row_index
                    results.append(vision_result)
                    break
                else:
                    failed += 1
                    results.append(vision_result)
                    error_text = (
                        _safe_text(vision_result.get("error"))
                        or f"Frame {row_index + 1} vision lỗi."
                    )
                    if self._result_provider_blocked(vision_result):
                        provider_blocked_error = _safe_text(
                            vision_result.get("provider_blocked_message")
                            or error_text
                            or "Provider AI đang không khả dụng."
                        )
                    else:
                        batch_error = error_text
                    cancelled = max(0, total - row_index - 1)
                    break
            if cancelled or batch_error or provider_blocked_error:
                break

            self.logger.info("story_agent_windowed:window_vision_completed window=%s", window_id)
            window_story_context = build_window_story_context(
                window_id=window_id,
                frame_indices=[index for index in frame_indices if index in evidence_by_frame],
                evidence_by_frame=evidence_by_frame,
                previous_global_context=global_story_context,
            )
            self.logger.info("story_agent_windowed:window_context_built window=%s", window_id)
            if progress_callback:
                progress_callback(
                    f"Đã dựng context window {window_id}",
                    int((window_end / max(1, total)) * 100),
                    {
                        "phase": "context_window",
                        "stage": "window_context_built",
                        "window_id": window_id,
                    },
                )

            self.logger.info("story_agent_windowed:window_writer_start window=%s", window_id)
            for row_index in frame_indices:
                if row_index not in evidence_by_frame:
                    continue
                if callable(cancel_check) and cancel_check():
                    cancelled = total - row_index
                    break
                next_beats = [
                    beat
                    for beat in window_story_context.get("beat_map", [])
                    if isinstance(beat, dict) and int(beat.get("frame") or -1) > row_index
                ][:3]
                result = _writer_with_retry(row_index, window_story_context, next_beats)
                results.append(result)
                status = _safe_text(result.get("status"))
                if status == "completed":
                    completed += 1
                    frame_output = result.get("pipeline_state") or {}
                    evidence_packet = frame_output.get("evidence_packet") or {}
                    character_aliases = continuity_state.get("character_aliases", {})
                    continuity_state = self._update_working_state(
                        continuity_state,
                        row_index=row_index,
                        frame_facts=evidence_packet,
                        frame_output=frame_output,
                        character_aliases=character_aliases,
                    )
                    if completed % 5 == 0:
                        _persist_working_state(continuity_state)
                elif status.startswith("skipped"):
                    skipped += 1
                elif status == "needs_review":
                    completed += 1
                elif status in {"failed", "error"}:
                    failed += 1
                    error_text = _safe_text(result.get("error")) or "Frame xử lý thất bại."
                    if self._result_provider_blocked(result):
                        provider_blocked_error = _safe_text(
                            result.get("provider_blocked_message")
                            or error_text
                            or "Provider AI đang không khả dụng."
                        )
                    else:
                        batch_error = f"Frame {row_index + 1} lỗi: {error_text}"
                    cancelled = max(0, total - row_index - 1)
                    break
                elif status == "cancelled":
                    cancelled = total - row_index
                    break
                self._emit_frame_completed_progress(
                    progress_callback,
                    row_index=row_index,
                    total=total,
                    completed=completed,
                    failed=failed,
                    skipped=skipped,
                    cancelled=cancelled,
                    frame_result=result,
                )
                self._emit_progress(progress_callback, current=row_index + 1, total=total)

            global_story_context = update_global_story_context(
                global_story_context, window_story_context, last_completed_window=window_id
            )
            if cancelled or batch_error or provider_blocked_error:
                break

        if completed > 0:
            _persist_working_state(continuity_state)
        runtime_payload = (
            self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
        )
        summary = {
            "total": max(0, total - start_index),
            "completed": completed,
            "failed": failed,
            "skipped": skipped,
            "cancelled": cancelled,
            "provider_blocked": bool(provider_blocked_error),
            "error": provider_blocked_error or batch_error,
        }
        self.logger.info("story_agent_windowed:batch_completed summary=%s", summary)
        result_status = (
            "failed"
            if provider_blocked_error or batch_error
            else ("cancelled" if cancelled else "completed")
        )
        return {
            "status": result_status,
            "error": provider_blocked_error or batch_error,
            "provider_blocked": bool(provider_blocked_error),
            "results": results,
            "summary": summary,
            "agent_runtime_state": runtime_payload,
        }
