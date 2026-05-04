from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.core.ports.ai_ports import EmbeddingModelPort
from app_backend.core.project_manager import ProjectManager
from app_backend.core.story_context_service import StoryContextService


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _ascii_fold(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _safe_confidence(value: Any) -> float:
    if isinstance(value, (int, float)):
        number = float(value)
        return number / 100.0 if number > 1 else max(0.0, min(1.0, number))
    raw = _safe_text(value).replace(",", ".")
    if not raw:
        return 0.0
    if raw.endswith("%"):
        raw = raw[:-1].strip()
        try:
            return max(0.0, min(1.0, float(raw) / 100.0))
        except ValueError:
            return 0.0
    match = re.search(r"-?\d+(?:\.\d+)?", raw)
    if not match:
        return 0.0
    try:
        number = float(match.group(0))
    except ValueError:
        return 0.0
    return number / 100.0 if number > 1 else max(0.0, min(1.0, number))


def _json_loads_safe(text: str, default: Any):
    try:
        return json.loads(text)
    except Exception:
        return default


def _canonical_character_key(value: str) -> str:
    folded = _ascii_fold(_safe_text(value)).lower()
    return re.sub(r"[^a-z0-9]+", " ", folded).strip()


def _replace_case_insensitive(text: str, target: str, replacement: str) -> str:
    if not text or not target:
        return text
    pattern = re.compile(re.escape(target), re.IGNORECASE)
    return pattern.sub(replacement, text)


def _strip_story_text_labels(text: Any) -> str:
    value = _safe_text(text)
    if not value:
        return ""
    label_patterns = [
        r"^(?:text|story text|text truyện|nội dung truyện|chữ trong truyện|dòng chữ|khung thoại(?: [^:]+)?|lời thoại|thoại)"
        r"(?:\s*\((?:dịch|đã dịch|dịch sang tiếng việt|tiếng việt)\))?\s*:\s*",
        r"^(?:phần chữ|phần thoại|phần dẫn truyện)\s*:\s*",
    ]
    changed = True
    while changed:
        changed = False
        for pattern in label_patterns:
            next_value = re.sub(pattern, "", value, flags=re.IGNORECASE).strip()
            if next_value != value:
                value = next_value
                changed = True
    value = value.strip(" -:;,.")
    value = re.sub(r"^['\"" "'']+|['\"" "'']+$", "", value).strip()
    return value


def _cleanup_final_vietnamese(text: str) -> str:
    """Clean up Vietnamese text by removing non-Vietnamese characters."""
    value = _safe_text(text)
    value = re.sub(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+", "", value)
    value = re.sub(r"\s{2,}", " ", value).strip(" ,.;")
    if value and value[-1] not in ".!?":
        value = f"{value}."
    return value


def _clean_story_text_value(text: Any) -> str:
    return _strip_story_text_labels(_cleanup_final_vietnamese(text))


def _clean_narration_text(text: Any) -> str:
    value = _cleanup_final_vietnamese(text)
    if not value:
        return ""
    banned_patterns = [
        r"\b(?:text|story text|text truyện|nội dung truyện|chữ trong truyện|khung thoại(?: [^:]+)?|lời thoại|thoại)"
        r"(?:\s*\((?:dịch|đã dịch|dịch sang tiếng việt|tiếng việt)\))?\s*:\s*",
        r"\b(?:khung thoại gợi|khung thoại nhắc|dòng chữ nhắc|dòng chữ hiện lên)\b",
        r"\b(?:chữ trong truyện|nội dung truyện|text truyện)\b",
    ]
    for pattern in banned_patterns:
        value = re.sub(pattern, "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s{2,}", " ", value).strip(" ,.;")
    if value and value[-1] not in ".!?":
        value = f"{value}."
    return value


def _detect_character_color(descriptor: str) -> str:
    folded = _canonical_character_key(descriptor)
    color_map = {
        "toc vang": "tóc vàng",
        "vang": "tóc vàng",
        "toc do": "tóc đỏ",
        "do": "tóc đỏ",
        "toc cam": "tóc cam",
        "cam": "tóc cam",
        "toc den": "tóc đen",
        "den": "tóc đen",
        "toc trang": "tóc trắng",
        "trang": "tóc trắng",
        "toc bac": "tóc bạc",
        "bac": "tóc bạc",
        "toc xanh": "tóc xanh",
        "xanh": "tóc xanh",
        "toc nau": "tóc nâu",
        "nau": "tóc nâu",
        "toc tim": "tóc tím",
        "tim": "tóc tím",
        "toc hong": "tóc hồng",
        "hong": "tóc hồng",
    }
    for key, label in color_map.items():
        if key in folded:
            return label
    return ""


def _humanize_character_alias(descriptor: str) -> str:
    raw = _safe_text(descriptor)
    if not raw:
        return ""
    folded = _canonical_character_key(raw)
    color = _detect_character_color(raw)
    if any(
        token in folded
        for token in ["ac quy", "quy vat", "quai vat", "monster", "demon", "beast", "evil"]
    ):
        return f"quỷ {color}" if color else "quỷ vật"
    if any(
        token in folded
        for token in ["co gai", "nu chien binh", "nu nhan", "girl", "woman", "female"]
    ):
        return f"cô gái {color}" if color else "cô gái"
    if any(
        token in folded
        for token in [
            "chien binh",
            "kiem si",
            "chang trai",
            "thieu nien",
            "nam nhan",
            "nguoi dan ong",
            "boy",
            "man",
            "warrior",
            "swordsman",
            "male",
        ]
    ):
        return f"chàng trai {color}" if color else "chàng trai"
    if color:
        return f"người {color}"
    return raw


# Active runtime facade. The implementation lives in story_agent/* mixins; this
# module keeps the historical import path stable for routes/tests.
from app_backend.services.story_agent._ai_client import (  # noqa: E402
    _ai_image_profiles as shared_ai_image_profiles,
)
from app_backend.services.story_agent._ai_client import (
    _build_chat_content as shared_build_chat_content,
)
from app_backend.services.story_agent._ai_client import _chat_json as shared_chat_json
from app_backend.services.story_agent._ai_client import (
    _fallback_candidates as shared_fallback_candidates,
)
from app_backend.services.story_agent._ai_client import _tool_model as shared_tool_model
from app_backend.services.story_agent._cache import CacheMixin  # noqa: E402
from app_backend.services.story_agent._director import DirectorMixin  # noqa: E402
from app_backend.services.story_agent._evidence import EvidenceMixin  # noqa: E402
from app_backend.services.story_agent._frame import FrameProcessor, FrameRetryRunner  # noqa: E402
from app_backend.services.story_agent._memory import MemoryMixin  # noqa: E402
from app_backend.services.story_agent._narration import NarrationMixin  # noqa: E402
from app_backend.services.story_agent._registry import CharacterRegistryMixin  # noqa: E402
from app_backend.services.story_agent._retry_policy import (  # noqa: E402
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
from app_backend.services.story_agent._state import WorkingStateMixin  # noqa: E402
from app_backend.services.story_agent._vision import VisionMixin  # noqa: E402


class StoryAgentRuntime(  # type: ignore[no-redef]
    WorkingStateMixin,
    CharacterRegistryMixin,
    MemoryMixin,
    VisionMixin,
    EvidenceMixin,
    DirectorMixin,
    NarrationMixin,
    CacheMixin,
):
    PIPELINE_VERSION = "comic-storytelling-unified-agent-2026-05-01"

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
        if not image_path:
            return ""
        try:
            stat = os.stat(image_path)
            return f"{os.path.abspath(image_path).lower()}::{stat.st_size}::{stat.st_mtime_ns}"
        except OSError:
            return os.path.abspath(image_path).lower()

    @staticmethod
    def _infer_mime_type(image_path: str) -> str:
        guessed, _ = mimetypes.guess_type(image_path)
        return guessed or "image/jpeg"

    @staticmethod
    def _read_image_b64(image_path: str) -> str:
        with open(image_path, "rb") as handle:
            return base64.b64encode(handle.read()).decode("utf-8")

    @staticmethod
    def _safe_runtime_int(value: Any, *, default: int, min_value: int, max_value: int) -> int:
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

    def _save_project_if_possible(self) -> None:
        try:
            if getattr(self.project_manager, "file_path", None):
                self.project_manager.save_project()
        except Exception as exc:
            self.logger.warning("story_agent_rebuild:autosave_failed error=%s", exc)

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
            min_value=1,
            max_value=600,
        )
        return max(0, min(max_wait, base_wait * max(1, retry_attempt)))

    @staticmethod
    def _sleep_for_provider_retry(wait_seconds: int, *, cancel_check=None) -> bool:
        deadline = time.monotonic() + max(0, wait_seconds)
        while time.monotonic() < deadline:
            if callable(cancel_check) and cancel_check():
                return True
            time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
        return False

    @staticmethod
    def _safe_string_list(value: Any) -> list[str]:
        if not isinstance(value, list):
            return []
        return [_safe_text(item) for item in value if _safe_text(item)]

    @staticmethod
    def _merge_unique_strings(*values: Any, limit: int = 12) -> list[str]:
        merged: list[str] = []
        for value in values:
            items = value if isinstance(value, list) else [value]
            for item in items:
                text = _safe_text(item)
                if text and text not in merged:
                    merged.append(text)
        return merged[: max(1, limit)]

    @staticmethod
    def _truncate(value: Any, limit: int = 160) -> str:
        text = _safe_text(value)
        return text if len(text) <= limit else text[: max(0, limit - 1)].rstrip() + "…"

    @staticmethod
    def _contains_cjk_or_hangul(text: str) -> bool:
        return bool(
            re.search(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]", text or "")
        )

    @staticmethod
    def _cleanup_final_vietnamese(text: Any) -> str:
        return _cleanup_final_vietnamese(text)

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
        aliases = {
            "speech": "speech_bubble",
            "dialogue": "speech_bubble",
            "thought": "thought_bubble",
            "narration": "narration_box",
            "system": "system_ui",
            "sign": "sign_text",
        }
        normalized = aliases.get(raw, raw)
        return normalized if normalized in allowed else "unknown"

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

    @staticmethod
    def _resolve_character_aliases(
        registry_labels: list[str],
        working_state: dict[str, Any],
    ) -> dict[str, str]:
        aliases: dict[str, str] = {}
        existing = working_state.get("character_aliases") if isinstance(working_state, dict) else {}
        if isinstance(existing, dict):
            aliases.update(
                {
                    _canonical_character_key(_safe_text(key)): _safe_text(value)
                    for key, value in existing.items()
                    if _canonical_character_key(_safe_text(key)) and _safe_text(value)
                }
            )
        for label in registry_labels:
            clean = _safe_text(label)
            key = _canonical_character_key(clean)
            if key and clean and key not in aliases:
                aliases[key] = clean
        return aliases

    def _character_display_name(self, char_id: str, registry: dict[str, Any]) -> str:
        item = self._character_registry_map(registry).get(_safe_text(char_id)) or {}
        return _safe_text(item.get("canonical_name") or item.get("alias_safe") or char_id)

    def _tool_model(self, tool_name: str) -> str:
        return shared_tool_model(self.runtime, tool_name)

    def _fallback_candidates(self, tool_name: str) -> list[str]:
        return shared_fallback_candidates(self.runtime, tool_name)

    def _ai_image_profiles(self) -> list[tuple[int, int]]:
        return shared_ai_image_profiles(self.runtime, self._safe_runtime_int)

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
            build_chat_content_fn=self._build_chat_content,
        )

    def _process_single_frame(self, **kwargs) -> dict[str, Any]:
        """
        Process a single frame (internal helper).

        NOTE: Only used by run_frame() for retry errors.
        For batch processing, use run_batch() instead.
        """
        if not hasattr(self, "_frame_processor"):
            self._frame_processor = FrameProcessor(self)
        return self._frame_processor.process_single_frame(**kwargs)

    def _process_single_frame_with_retry(self, **kwargs) -> dict[str, Any]:
        """
        Process a single frame with retry logic (internal helper).

        NOTE: Only used by run_frame() for retry errors.
        For batch processing, use run_batch() instead.
        """
        cancel_check = kwargs.get("cancel_check")
        if callable(cancel_check) and cancel_check():
            max_retries = self._max_frame_error_retries()
            result = self._cancelled_frame_result(
                row_index=int(kwargs.get("row_index") or 0),
                attempt=1,
                max_attempts=max_retries + 1,
                max_retries=max_retries,
                retry_errors=[],
            )
            pipeline_state = result.get("pipeline_state")
            if isinstance(pipeline_state, dict):
                pipeline_state["stage"] = "frame_gatekeeper"
                self._mark_frame_state(int(kwargs.get("row_index") or 0), pipeline_state)
            return result
        if not hasattr(self, "_frame_retry_runner"):
            self._frame_retry_runner = FrameRetryRunner(self)
        return self._frame_retry_runner.process_single_frame_with_retry(**kwargs)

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
        message = f"frame {row_index + 1}/{safe_total} - retry {retry_attempt}/{max_retries}"
        progress_callback(
            message,
            int((row_index / safe_total) * 100),
            {
                "phase": "retrying",
                "current": row_index + 1,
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
        message = (
            f"frame {row_index + 1}/{safe_total} - chờ {wait_seconds}s "
            f"rồi retry {retry_attempt}/{max_retries}"
        )
        progress_callback(
            message,
            int((row_index / safe_total) * 100),
            {
                "phase": "retry_waiting",
                "current": row_index + 1,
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

    @staticmethod
    def _progress_stage(progress_callback, *, row_index: int, total: int, stage: str) -> None:
        if not progress_callback:
            return
        safe_total = max(1, total)
        message = f"frame {row_index + 1}/{safe_total} - {stage}"
        progress_callback(
            message,
            int((row_index / safe_total) * 100),
            {
                "phase": "running",
                "current": row_index + 1,
                "frame_index": row_index,
                "total_frames": safe_total,
                "stage": stage,
                "message": message,
            },
        )

    @staticmethod
    def _emit_frame_completed_progress(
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
        message = f"frame {row_index + 1}/{safe_total} - completed"
        progress_callback(
            message,
            int(((row_index + 1) / safe_total) * 100),
            {
                "phase": "running",
                "stage": "frame_completed",
                "current": row_index + 1,
                "frame_index": row_index,
                "total_frames": safe_total,
                "completed": completed,
                "failed": failed,
                "skipped": skipped,
                "cancelled": cancelled,
                "frame_result": frame_result,
                "message": message,
            },
        )

    # ========================================================================
    # SINGLE FRAME PROCESSING (for retry errors or manual single frame run)
    # ========================================================================

    def run_frame(
        self,
        *,
        frame_index: int,
        force: bool = False,
        progress_callback=None,
        cancel_check=None,
    ) -> dict[str, Any]:
        """
        Process a single frame (used for retry errors or manual processing).

        NOTE: For batch processing, use run_batch() instead.
        """
        rows = self.project_manager.get_project_data()
        if frame_index < 0 or frame_index >= len(rows):
            raise ValueError("Frame index không hợp lệ.")
        story_runtime = self._ensure_story_binding()
        registry = (
            self._ensure_character_registry(
                rows=rows,
                story_runtime=story_runtime,
                force=force,
                progress_callback=progress_callback,
            )
            if hasattr(self, "client")
            else self._load_character_registry()
        )
        project_context = self._load_project_run_context(story_runtime)
        identity_sheet = self._build_identity_sheet(registry, project_context)
        project_context["batch_story_brief"] = self._build_batch_story_brief(
            rows=rows,
            start_frame_index=frame_index,
            project_context=project_context,
            identity_sheet=identity_sheet,
        )
        result = self._process_single_frame_with_retry(
            row_index=frame_index,
            rows=rows,
            story_runtime=story_runtime,
            force=force,
            character_registry=registry,
            project_context=project_context,
            identity_sheet=identity_sheet,
            progress_callback=progress_callback,
            finalize_chapter=True,
            cancel_check=cancel_check,
        )
        self._emit_progress(progress_callback, current=frame_index + 1, total=len(rows))
        return {
            "status": result.get("status"),
            "frame_result": result,
            "agent_runtime_state": self.project_manager.get_pipeline_settings().get(
                "agent_runtime_state", {}
            ),
        }

    # ========================================================================
    # BATCH PROCESSING (main pipeline entry point)
    # ========================================================================

    def run_batch(
        self,
        *,
        force: bool = False,
        progress_callback=None,
        start_frame_index: int = 0,
        cancel_check=None,
    ) -> dict[str, Any]:
        """
        Run batch processing using streaming vision + batch writer.

        Flow:
        1. Vision phase: Process all frames concurrently
        2. Writer phase: Process in batches (25/50/75/100)

        NOTE: This is the main entry point for pipeline processing.
        For single frame retry, use run_frame() instead.
        """
        rows = self.project_manager.get_project_data()
        total = len(rows)

        # Filter frames to process
        rows_to_process = rows[max(0, start_frame_index):]
        if not rows_to_process:
            return {
                "status": "completed",
                "error": "",
                "results": [],
                "summary": {"total": 0, "completed": 0, "skipped": total},
            }

        story_runtime = self._ensure_story_binding()
        registry = (
            self._ensure_character_registry(
                rows=rows,
                story_runtime=story_runtime,
                force=force,
                progress_callback=progress_callback,
            )
            if hasattr(self, "client")
            else self._load_character_registry()
        )
        project_context = self._load_project_run_context(story_runtime)
        working_state = self._load_working_state()

        try:
            # Phase 1: Vision analysis (streaming concurrent)
            import asyncio
            vision_results = asyncio.run(
                self._run_vision_phase_streaming(
                    rows=rows_to_process,
                    story_runtime=story_runtime,
                    registry=registry,
                    working_state=working_state,
                    progress_callback=progress_callback,
                )
            )

            if not vision_results:
                return {
                    "status": "failed",
                    "error": "Vision phase không trả về kết quả",
                    "results": [],
                    "summary": {"total": len(rows_to_process), "failed": len(rows_to_process)},
                }

            # Phase 2: Batch narration writer
            writer_results = asyncio.run(
                self._run_writer_phase_batch(
                    vision_results=vision_results,
                    story_runtime=story_runtime,
                    registry=registry,
                    project_context=project_context,
                    working_state=working_state,
                    progress_callback=progress_callback,
                )
            )

            # Save results to project
            completed = 0
            for result in writer_results:
                frame_index = result.get('frame_index', 0)
                if frame_index >= len(rows):
                    continue

                row = rows[frame_index]
                narration_text = result.get('narration_text', '')

                if narration_text:
                    # Update project data
                    self.project_manager.update_frame_text(frame_index, narration_text)

                    # Save episodic fact to RAG if exists
                    story_id = story_runtime.get('story_id', '')
                    episodic_fact = result.get('episodic_fact', '')
                    if story_id and episodic_fact and hasattr(self, '_save_episodic_fact'):
                        try:
                            frame_id = self._compute_frame_id(frame_index, row)
                            self._save_episodic_fact(
                                story_id=story_id,
                                frame_id=frame_id,
                                fact_text=episodic_fact,
                                metadata={'frame_index': frame_index},
                            )
                        except Exception as e:
                            self.logger.warning(f"Failed to save episodic fact: {e}")

                    completed += 1

            # Finalize
            self._finalize_chapter_script(working_state)
            self._save_project_if_possible()

            runtime_payload = (
                self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
            )

            return {
                "status": "completed",
                "error": "",
                "provider_blocked": False,
                "results": writer_results,
                "summary": {
                    "total": len(rows_to_process),
                    "completed": completed,
                    "failed": 0,
                    "skipped": max(0, start_frame_index),
                    "cancelled": 0,
                },
                "agent_runtime_state": runtime_payload,
            }

        except Exception as e:
            self.logger.error(f"run_batch:failed error={e}", exc_info=True)
            return {
                "status": "failed",
                "error": str(e),
                "provider_blocked": False,
                "results": [],
                "summary": {
                    "total": len(rows_to_process),
                    "completed": 0,
                    "failed": len(rows_to_process),
                    "skipped": max(0, start_frame_index),
                    "cancelled": 0,
                },
            }

    def get_error_frames(self) -> list[int]:
        rows = self.project_manager.get_project_data()
        return [
            row_index
            for row_index in range(len(rows))
            if isinstance(self.project_manager.get_frame_pipeline_state_by_row(row_index), dict)
            and _safe_text(
                self.project_manager.get_frame_pipeline_state_by_row(row_index).get("status")
            )
            == "failed"
        ]

    def find_continue_review_start_index(self) -> int | None:
        rows = self.project_manager.get_project_data()
        for row_index, row in enumerate(rows):
            image_path = _safe_text(row[0] if len(row) > 0 else "")
            text_value = _safe_text(row[2] if len(row) > 2 else "")
            if image_path and not text_value:
                return row_index
        return None

    async def _run_vision_phase_streaming(
        self,
        *,
        rows: list,
        story_runtime: dict,
        registry: dict,
        working_state: dict,
        progress_callback=None,
    ) -> list[dict]:
        """
        Gửi tất cả chunks liên tục với delay 500ms, không chờ response.
        Xử lý song song để tăng tốc độ.

        Args:
            rows: List of frame rows
            story_runtime: Story runtime context
            registry: Character registry
            working_state: Working state
            progress_callback: Progress callback function

        Returns:
            List of all vision results sorted by frame_index
        """
        # Prepare all frames
        frames_data = []
        for row_index, row in enumerate(rows):
            image_path = row[0] if len(row) > 0 else None
            if not image_path:
                continue
            frames_data.append({
                'frame_index': row_index,
                'image_path': image_path,
                'story_name': story_runtime.get('story_name', ''),
                'total_frames': len(rows),
            })

        if not frames_data:
            return []

        # Split into chunks of 5
        chunk_size = 5
        chunks = [
            frames_data[i:i + chunk_size]
            for i in range(0, len(frames_data), chunk_size)
        ]

        self.logger.info(
            f"vision_streaming:start total_frames={len(frames_data)} "
            f"chunks={len(chunks)}"
        )

        # Send all chunks with 500ms delay between sends
        tasks = []
        for chunk_index, chunk in enumerate(chunks):
            # Delay before sending (except first chunk)
            if chunk_index > 0:
                await asyncio.sleep(0.5)

            # Create task for this chunk
            task = asyncio.create_task(
                self._process_vision_chunk_with_retry(
                    chunk=chunk,
                    story_runtime=story_runtime,
                    registry=registry,
                    working_state=working_state,
                    max_retries=3,
                )
            )
            tasks.append(task)

            # Progress callback
            if progress_callback:
                progress_callback(
                    f"Đang gửi chunk {chunk_index + 1}/{len(chunks)}...",
                    int(((chunk_index + 1) / len(chunks)) * 30),  # 0-30% for sending
                    {
                        "phase": "vision_streaming",
                        "stage": "sending_chunks",
                        "chunk_index": chunk_index,
                        "total_chunks": len(chunks),
                    },
                )

        # Wait for all chunks to complete
        self.logger.info(f"vision_streaming:waiting chunks={len(chunks)}")

        all_chunk_results = await asyncio.gather(*tasks, return_exceptions=True)

        # Collect all results
        all_results = []
        for chunk_index, chunk_result in enumerate(all_chunk_results):
            if isinstance(chunk_result, Exception):
                self.logger.error(
                    f"vision_streaming:chunk_failed chunk={chunk_index} error={chunk_result}"
                )
                continue
            if isinstance(chunk_result, list):
                all_results.extend(chunk_result)

            # Progress callback
            if progress_callback:
                progress_callback(
                    f"Đã xử lý chunk {chunk_index + 1}/{len(chunks)}",
                    30 + int(((chunk_index + 1) / len(chunks)) * 70),  # 30-100%
                    {
                        "phase": "vision_streaming",
                        "stage": "processing_chunks",
                        "chunk_index": chunk_index,
                        "total_chunks": len(chunks),
                        "results_count": len(all_results),
                    },
                )

        # Sort by frame_index
        all_results.sort(key=lambda x: x.get('frame_index', 0))

        self.logger.info(
            f"vision_streaming:complete total_frames={len(frames_data)} "
            f"results={len(all_results)}"
        )

        return all_results

    def _build_chapter_outline(
        self,
        vision_results: list[dict],
    ) -> dict:
        """
        Build chapter outline from vision results with scene detection.

        Args:
            vision_results: List of vision results

        Returns:
            Dict with chapter outline:
            {
                "total_frames": 100,
                "total_scenes": 5,
                "scenes": [
                    {
                        "start_frame": 0,
                        "end_frame": 20,
                        "setting": "phòng khách",
                        "characters": ["char_1", "char_2"],
                        "key_events": [...],
                    }
                ]
            }
        """
        if not vision_results:
            return {
                "total_frames": 0,
                "total_scenes": 0,
                "scenes": [],
            }

        scenes = []
        current_scene = None

        for vision_data in vision_results:
            frame_index = vision_data.get('frame_index', 0)
            page_visual = vision_data.get('page_visual_reading', {})

            if not isinstance(page_visual, dict):
                continue

            setting = _safe_text(page_visual.get('setting', ''))
            mood = _safe_text(page_visual.get('mood', ''))
            visual_summary = _safe_text(page_visual.get('visual_summary', ''))
            characters_visible = page_visual.get('characters_visible', [])

            # Detect scene change
            scene_changed = False

            if current_scene is None:
                # First frame - start new scene
                scene_changed = True
            else:
                # Check if setting changed significantly
                prev_setting = current_scene.get('setting', '').lower()
                curr_setting = setting.lower()

                if prev_setting and curr_setting and prev_setting != curr_setting:
                    # Setting changed - new scene
                    scene_changed = True

            if scene_changed:
                # Close previous scene
                if current_scene is not None:
                    current_scene['end_frame'] = frame_index - 1
                    scenes.append(current_scene)

                # Start new scene
                current_scene = {
                    'start_frame': frame_index,
                    'end_frame': frame_index,
                    'setting': setting,
                    'mood': mood,
                    'characters': list(characters_visible) if isinstance(characters_visible, list) else [],
                    'key_events': [visual_summary] if visual_summary else [],
                }
            else:
                # Continue current scene
                if current_scene is not None:
                    current_scene['end_frame'] = frame_index

                    # Add new characters
                    if isinstance(characters_visible, list):
                        for char in characters_visible:
                            char_clean = _safe_text(char)
                            if char_clean and char_clean not in current_scene['characters']:
                                current_scene['characters'].append(char_clean)

                    # Add key event
                    if visual_summary and visual_summary not in current_scene['key_events']:
                        current_scene['key_events'].append(visual_summary)

        # Close last scene
        if current_scene is not None:
            scenes.append(current_scene)

        return {
            "total_frames": len(vision_results),
            "total_scenes": len(scenes),
            "scenes": scenes,
        }

    def _get_scene_index(
        self,
        frame_index: int,
        chapter_outline: dict,
    ) -> int:
        """
        Get scene index for frame.

        Args:
            frame_index: Frame index
            chapter_outline: Chapter outline

        Returns:
            Scene index (0-based), or -1 if not found
        """
        scenes = chapter_outline.get('scenes', [])

        for scene_index, scene in enumerate(scenes):
            start = scene.get('start_frame', 0)
            end = scene.get('end_frame', 0)

            if start <= frame_index <= end:
                return scene_index

        return -1

    def _is_scene_start(
        self,
        frame_index: int,
        chapter_outline: dict,
    ) -> bool:
        """
        Check if frame is scene start.

        Args:
            frame_index: Frame index
            chapter_outline: Chapter outline

        Returns:
            True if frame is scene start
        """
        scenes = chapter_outline.get('scenes', [])

        for scene in scenes:
            if scene.get('start_frame', -1) == frame_index:
                return True

        return False

    async def _run_writer_phase_batch(
        self,
        *,
        vision_results: list[dict],
        story_runtime: dict,
        registry: dict,
        project_context: dict,
        working_state: dict,
        progress_callback=None,
    ) -> list[dict]:
        """
        Writer phase với dynamic batch size.

        Args:
            vision_results: List of vision results from vision phase
            story_runtime: Story runtime context
            registry: Character registry
            project_context: Project context
            working_state: Working state
            progress_callback: Progress callback function

        Returns:
            List of writer results
        """
        if not vision_results:
            return []

        # Get batch size from settings (default 25)
        from app_backend.core.settings import Settings
        batch_size = Settings.get_writer_batch_size() if hasattr(Settings, 'get_writer_batch_size') else 25

        self.logger.info(
            f"writer_phase_batch:start total_frames={len(vision_results)} "
            f"batch_size={batch_size}"
        )

        # Build chapter outline
        chapter_outline = self._build_chapter_outline(vision_results)

        # Build character reference lock
        chapter_reference_lock = self._build_chapter_reference_lock(
            vision_results=vision_results,
            registry=registry,
        )

        # Query RAG for chapter context
        story_id = story_runtime.get('story_id', '')
        chapter_rag = self._retrieve_memory(
            story_id=story_id,
            query_text="",
            top_k=10,  # Chỉ lấy 10 docs gần nhất để không tốn nhiều token
            include_frame_vision=True,
        ) if story_id else []

        # Split into batches
        batches = [
            vision_results[i:i + batch_size]
            for i in range(0, len(vision_results), batch_size)
        ]

        self.logger.info(
            f"writer_phase_batch:batches total_batches={len(batches)} "
            f"batch_size={batch_size}"
        )

        # Process each batch
        all_results = []
        identity_sheet = self._build_identity_sheet(registry, project_context)

        for batch_index, batch_frames in enumerate(batches):
            if progress_callback:
                progress_callback(
                    f"Đang xử lý batch {batch_index + 1}/{len(batches)}...",
                    int(((batch_index) / len(batches)) * 100),
                    {
                        "phase": "writer_batch",
                        "stage": "processing_batch",
                        "batch_index": batch_index,
                        "total_batches": len(batches),
                    },
                )

            # Prepare frames data for batch
            frames_data = []
            for vision_result in batch_frames:
                frame_index = vision_result.get('frame_index', 0)
                page_visual_reading = vision_result.get('page_visual_reading', {})
                classified_text_blocks = vision_result.get('classified_text_blocks', [])

                frames_data.append({
                    'frame_index': frame_index,
                    'page_visual_reading': page_visual_reading,
                    'classified_text_blocks': classified_text_blocks,
                })

            # Run batch writer with retry
            max_retries = 3
            batch_results = []  # Accumulate results across retries

            for attempt in range(1, max_retries + 1):
                try:
                    batch_result = self._run_batch_narration_writer(
                        frames_data=frames_data,
                        chapter_rag=chapter_rag,
                        chapter_outline=chapter_outline,
                        chapter_reference_lock=chapter_reference_lock,
                        batch_size=len(frames_data),
                        story_name=story_runtime.get('story_name', ''),
                        story_context=story_runtime,
                        project_context=project_context,
                        identity_sheet=identity_sheet,
                        working_state=working_state,
                    )

                    # Accumulate successful results
                    batch_results.extend(batch_result.get('results', []))

                    # Check for missing frames
                    missing_frames = batch_result.get('missing_frames', [])
                    if missing_frames and attempt < max_retries:
                        self.logger.warning(
                            f"writer_phase_batch:missing_frames batch={batch_index} "
                            f"attempt={attempt} missing={missing_frames}"
                        )

                        # Retry only missing frames
                        frames_data = [
                            fd for fd in frames_data
                            if fd['frame_index'] in missing_frames
                        ]
                        continue

                    # Success - all frames processed
                    break

                except Exception as e:
                    self.logger.error(
                        f"writer_phase_batch:batch_failed batch={batch_index} "
                        f"attempt={attempt} error={e}"
                    )

                    if attempt >= max_retries:
                        break

            # Collect all accumulated results
            all_results.extend(batch_results)

            if progress_callback:
                progress_callback(
                    f"Đã xử lý batch {batch_index + 1}/{len(batches)}",
                    int(((batch_index + 1) / len(batches)) * 100),
                    {
                        "phase": "writer_batch",
                        "stage": "batch_completed",
                        "batch_index": batch_index,
                        "total_batches": len(batches),
                        "results_count": len(all_results),
                    },
                )

        # Sort by frame_index
        all_results.sort(key=lambda x: x.get('frame_index', 0))

        self.logger.info(
            f"writer_phase_batch:complete total_frames={len(vision_results)} "
            f"results={len(all_results)}"
        )

        return all_results
