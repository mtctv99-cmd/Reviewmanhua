"""
_registry.py — Character Registry: build, normalize, validate, persist.

Chứa các methods liên quan đến character registry từ StoryAgentRuntime:
  - _load_character_registry
  - _save_character_registry
  - _normalize_registry_character
  - _character_registry_map
  - _character_display_name
  - _validate_character_registry
  - _normalize_character_registry
  - _ensure_character_registry
  - _save_character_registry_memory
  - _wait_before_character_registry_retry
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app_backend.bootstrap import CONFIG
from app_backend.services.story_agent._text_utils import (
    _canonical_character_key,
    _naturalize_character_reference,
    _safe_confidence,
    _safe_text,
    _utc_now,
)
from app_backend.utils.media_path_resolver import resolve_media_path

if TYPE_CHECKING:
    pass


class CharacterRegistryMixin:
    """Mixin chứa toàn bộ logic character registry cho StoryAgentRuntime."""

    def _load_character_registry(self) -> dict[str, Any]:
        runtime_payload = (
            self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
        )
        registry = (
            runtime_payload.get("character_registry") if isinstance(runtime_payload, dict) else None
        )
        if not isinstance(registry, dict):
            return {
                "characters": [],
                "total_unique_characters": 0,
                "registry_confidence": 0.0,
                "notes": "",
            }
        characters = [
            item
            for item in (
                self._normalize_registry_character(raw) for raw in registry.get("characters", [])
            )
            if item
        ]
        return {
            "characters": characters,
            "total_unique_characters": len(characters),
            "registry_confidence": _safe_confidence(registry.get("registry_confidence")),
            "notes": _safe_text(registry.get("notes")),
            "updated_at": _safe_text(registry.get("updated_at")),
        }

    def _save_character_registry(
        self, registry: dict[str, Any], working_state: dict[str, Any] | None = None
    ) -> None:
        runtime_payload = dict(
            self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
        )
        runtime_payload["character_registry"] = registry
        runtime_payload["working_state"] = (
            working_state or runtime_payload.get("working_state") or self._default_working_state()
        )
        runtime_payload["updated_at"] = _utc_now()
        self.project_manager.update_pipeline_settings(
            agent_runtime_state=runtime_payload,
            record_history=False,
            emit_change=False,
        )

    def _normalize_registry_character(self, item: Any) -> dict[str, Any] | None:
        if not isinstance(item, dict):
            return None
        char_id = _safe_text(item.get("char_id") or item.get("character_id") or item.get("id"))
        alias_safe = _safe_text(
            item.get("alias_safe") or item.get("fallback_label") or item.get("label")
        )
        alias_safe = _naturalize_character_reference(alias_safe)
        canonical_name = _safe_text(item.get("canonical_name") or item.get("name"))
        if not char_id:
            seed = _canonical_character_key(
                canonical_name or alias_safe or item.get("visual_signature") or ""
            )
            char_id = f"c_{seed[:24].replace(' ', '_')}" if seed else ""
        if not char_id or not alias_safe:
            return None
        confidence = _safe_confidence(item.get("confidence"))
        name_source = _safe_text(item.get("name_source") or "unknown")
        if name_source == "visual_inference" and confidence > 0.85:
            confidence = 0.75
        if canonical_name and self._contains_cjk_or_hangul(canonical_name):
            canonical_name = ""
            name_source = "unknown"
            confidence = min(confidence, 0.7)
        gender = _safe_text(item.get("gender")).lower()
        if gender not in {"male", "female", "unknown"}:
            gender = "unknown"
        role = _safe_text(item.get("role")).lower()
        if role not in {"protagonist", "antagonist", "support", "unknown"}:
            role = "unknown"
        try:
            first_seen_frame = int(item.get("first_seen_frame") or 0)
        except (TypeError, ValueError):
            first_seen_frame = 0
        return {
            "char_id": char_id,
            "canonical_name": canonical_name,
            "alias_safe": alias_safe,
            "gender": gender,
            "role": role,
            "visual_signature": _safe_text(item.get("visual_signature")),
            "first_seen_frame": first_seen_frame,
            "confidence": confidence,
            "name_source": name_source,
        }

    def _character_registry_map(self, registry: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {
            _safe_text(item.get("char_id")): item
            for item in registry.get("characters", [])
            if isinstance(item, dict) and _safe_text(item.get("char_id"))
        }

    def _character_display_name(self, char_id: str, registry: dict[str, Any]) -> str:
        item = self._character_registry_map(registry).get(_safe_text(char_id)) or {}
        return _safe_text(item.get("canonical_name") or item.get("alias_safe") or char_id)

    def _validate_character_registry(self, registry: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        seen_ids: set[str] = set()
        for item in registry.get("characters", []):
            char_id = _safe_text(item.get("char_id"))
            if not char_id:
                errors.append("missing_char_id")
                continue
            if char_id in seen_ids:
                errors.append("duplicate_char_id")
            seen_ids.add(char_id)
            if not _safe_text(item.get("alias_safe")):
                errors.append("missing_alias_safe")
            if self._contains_cjk_or_hangul(item.get("canonical_name") or ""):
                errors.append("canonical_name_contains_source_script")
        return sorted(set(errors))

    def _normalize_character_registry(self, data: dict[str, Any]) -> dict[str, Any]:
        normalized: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for raw in data.get("characters", []):
            item = self._normalize_registry_character(raw)
            if not item:
                continue
            char_id = item["char_id"]
            if char_id in seen_ids:
                suffix = len(seen_ids) + 1
                item["char_id"] = f"{char_id}_{suffix}"
                char_id = item["char_id"]
            seen_ids.add(char_id)
            normalized.append(item)
        return {
            "characters": normalized,
            "total_unique_characters": len(normalized),
            "registry_confidence": _safe_confidence(
                data.get("registry_confidence") or data.get("confidence")
            ),
            "notes": _safe_text(data.get("notes")),
            "model": _safe_text(data.get("_model")),
            "updated_at": _utc_now(),
        }

    def _ensure_character_registry(
        self,
        *,
        rows: list[tuple[Any, ...]],
        story_runtime: dict[str, Any],
        force: bool,
        progress_callback=None,
    ) -> dict[str, Any]:
        existing = self._load_character_registry()
        if existing.get("characters") and not force:
            self._save_character_registry_memory(story_runtime=story_runtime, registry=existing)
            return existing

        image_items: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            raw_image_path = _safe_text(row[0] if len(row) > 0 else "")
            if not raw_image_path:
                continue
            project_file = getattr(getattr(self, "project_manager", None), "file_path", None)
            image_path = raw_image_path
            if project_file:
                resolved = resolve_media_path(
                    raw_image_path,
                    project_file=project_file,
                    workspace_root=CONFIG.workspace_root,
                )
                if resolved is None:
                    self.logger.info(
                        "character_registry:skip_missing_image row=%s image=%s",
                        index,
                        raw_image_path,
                    )
                    continue
                image_path = str(resolved)
            image_items.append(
                {
                    "row_index": index,
                    "frame_index": index + 1,
                    "image_path": image_path,
                }
            )
        if not image_items:
            self._save_character_registry(existing)
            return existing

        max_registry_frames = max(1, int(self.runtime.get("registry_max_frames") or 8))
        if len(image_items) > max_registry_frames:
            step = max(1, len(image_items) // max_registry_frames)
            sampled = image_items[::step][:max_registry_frames]
        else:
            sampled = image_items

        if progress_callback:
            progress_callback(
                "stage 1/7 - character registry",
                1,
                {
                    "phase": "running",
                    "current": 0,
                    "total_frames": len(rows),
                    "stage": "character_registry",
                    "message": "stage 1/7 - character registry",
                },
            )

        max_attempts = self._quality_retry_attempts()
        system = (
            "Bạn là Character Registry Builder cho pipeline recap truyện tranh/manhwa tiếng Việt. "
            "Bạn chỉ nhìn các ảnh được gửi để lập danh bạ nhân vật ổn định cho cả batch. "
            "Không được đoán tên riêng từ ngoại hình. Nếu tên chưa xuất hiện rõ trong ảnh/context, "
            "canonical_name phải để rỗng và dùng alias_safe tiếng Việt an toàn "
            "như 'người đàn ông áo xám', 'cô gái tóc bạc', 'thanh niên tóc đen'. "
            "Không dùng tuổi/tính từ như danh từ, ví dụ cấm 'trung niên mặc áo xám'; "
            "hãy viết 'người đàn ông áo xám' hoặc 'người đàn ông mặc áo xám'. "
            "char_id phải ổn định, ngắn, ASCII, không đổi giữa các frame. Trả về JSON duy nhất."
        )
        base_payload = {
            "stage": 1,
            "story_name": story_runtime["story_name"],
            "total_frames": len(rows),
            "sampled_frames": [
                {"attachment_index": pos + 1, "frame_index": item["frame_index"]}
                for pos, item in enumerate(sampled)
            ],
            "output_schema": {
                "characters": [
                    {
                        "char_id": "c_hero_01",
                        "canonical_name": "",
                        "alias_safe": "thanh niên tóc đen",
                        "gender": "male|female|unknown",
                        "role": "protagonist|antagonist|support|unknown",
                        "visual_signature": "tóc, trang phục, vũ khí, đặc điểm nhận diện",
                        "first_seen_frame": 1,
                        "confidence": 0.0,
                        "name_source": "ocr|context|visual_inference|unknown",
                    }
                ],
                "total_unique_characters": 0,
                "registry_confidence": 0.0,
                "notes": "",
            },
            "rules": [
                "Không dùng chữ Nhật/Hàn/Trung trong canonical_name hoặc alias_safe.",
                "alias_safe phải là danh xưng tự nhiên: người đàn ông, cô gái, thanh niên, ông lão, lão gia.",
                "Không dùng 'trung niên' một mình để gọi người; đổi thành 'người đàn ông' hoặc 'người phụ nữ'.",
                "Nếu name_source là visual_inference thì confidence không được quá 0.85.",
                "Gộp cùng một người qua các frame bằng visual_signature, "
                "không tạo trùng chỉ vì góc nhìn đổi.",
                "Nếu không chắc hai người là một, tách char_id và ghi notes.",
            ],
        }
        validation_errors: list[str] = []
        last_registry: dict[str, Any] | None = None
        last_attempt = 0
        for attempt in range(1, max_attempts + 1):
            last_attempt = attempt
            payload: dict[str, Any] = base_payload
            if attempt > 1:
                payload = {
                    "original_context": base_payload,
                    "previous_output": last_registry or {},
                    "validation_errors": validation_errors,
                    "repair_rules": [
                        "Chỉ sửa registry để hợp lệ hơn, không thêm dữ kiện ngoài ảnh/context.",
                        "Bỏ canonical_name nếu có chữ nguồn hoặc thiếu bằng chứng tên.",
                        "Đảm bảo char_id duy nhất và alias_safe luôn là danh xưng tiếng Việt tự nhiên.",
                        "Sửa mọi alias kiểu 'trung niên ...' thành 'người đàn ông ...' hoặc 'người phụ nữ ...'.",
                    ],
                }
            try:
                data = self._chat_json(
                    tool_name="narrator",
                    system=system,
                    user_payload=payload,
                    image_paths=[item["image_path"] for item in sampled],
                    temperature=0.1 if attempt == 1 else 0.03,
                    max_tokens=2200,
                )
            except Exception as exc:
                if exc.__class__.__name__ != "AIProviderError":
                    raise
                validation_errors = [f"registry_json_or_provider_failed: {exc}"]
                self.logger.warning(
                    "character_registry_attempt_failed attempt=%s error=%s",
                    attempt,
                    exc,
                )
                if self._is_provider_blocking_error(str(exc)):
                    break
                if not self._frame_error_should_retry(str(exc)):
                    break
                if attempt < max_attempts and self._is_temporary_provider_error(str(exc)):
                    self._wait_before_character_registry_retry(
                        progress_callback,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        error=str(exc),
                    )
                continue
            registry = self._normalize_character_registry(data)
            registry["attempt"] = attempt
            registry["sampled_frame_indexes"] = [item["frame_index"] for item in sampled]
            validation_errors = self._validate_character_registry(registry)
            if not validation_errors:
                self._save_character_registry(registry)
                self._save_character_registry_memory(story_runtime=story_runtime, registry=registry)
                return registry
            last_registry = registry

        joined_errors = " | ".join(validation_errors)
        provider_blocked = self._is_provider_blocking_error(joined_errors)
        fallback = {
            "characters": [],
            "total_unique_characters": 0,
            "registry_confidence": 0.0,
            "notes": f"Stage 1 skipped: {joined_errors}",
            "model": "",
            "updated_at": _utc_now(),
            "attempt": max(1, last_attempt),
            "sampled_frame_indexes": [item["frame_index"] for item in sampled],
            "error_code": "character_registry_skipped",
        }
        if provider_blocked:
            fallback["provider_blocked"] = True
            fallback["provider_blocked_message"] = self._provider_blocked_message(joined_errors)
        self._save_character_registry(fallback)
        self.logger.warning("character_registry_skipped errors=%s", validation_errors)
        return fallback

    def _save_character_registry_memory(
        self, *, story_runtime: dict[str, Any], registry: dict[str, Any]
    ) -> None:
        memory_rag = (
            self.runtime.get("memory_rag")
            if isinstance(self.runtime.get("memory_rag"), dict)
            else {}
        )
        if not memory_rag.get("include_character_registry", True):
            return
        characters = (
            registry.get("characters") if isinstance(registry.get("characters"), list) else []
        )
        if not characters:
            return
        lines = []
        for item in characters:
            if not isinstance(item, dict):
                continue
            display = _safe_text(item.get("canonical_name") or item.get("alias_safe"))
            signature = _safe_text(item.get("visual_signature"))
            role = _safe_text(item.get("role"))
            if display:
                lines.append(f"{display}: {signature} ({role})".strip())
        content = _safe_text("Danh bạ nhân vật: " + " | ".join(lines))
        if not content:
            return
        story_id = _safe_text(story_runtime.get("story_id"))
        project_uid = _safe_text(story_runtime.get("project_uid"))
        if not story_id:
            return
        frame_id = f"{project_uid}:character_registry" if project_uid else "character_registry"
        try:
            self.story_context.delete_memory_docs_by_frame(
                story_id=story_id,
                frame_id=frame_id,
                doc_type="character_registry",
            )
            doc_id = self.story_context.add_story_memory_doc(
                story_id=story_id,
                doc_type="character_registry",
                content_text=content,
                metadata={
                    "source": self.PIPELINE_VERSION,
                    "char_ids": [
                        _safe_text(item.get("char_id"))
                        for item in characters
                        if isinstance(item, dict) and _safe_text(item.get("char_id"))
                    ],
                },
                frame_id=frame_id,
            )
            if self.embedding_model is None or self._is_fast_preset():
                return
            vectors = self.embedding_model.embed_texts([content])
            if vectors:
                self.story_context.upsert_vector_for_doc(
                    story_id=story_id,
                    doc_id=doc_id,
                    chunk_text=content,
                    embedding=vectors[0],
                    chunk_meta={"source": self.PIPELINE_VERSION, "doc_type": "character_registry"},
                )
        except Exception as exc:
            self.logger.warning("character_registry_memory_failed error=%s", exc)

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
