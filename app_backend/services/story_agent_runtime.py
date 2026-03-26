from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import (
    AIProviderError,
    OpenAICompatibleClient,
)
from app_backend.core.project_manager import ProjectManager
from app_backend.core.story_context_service import StoryContextService
from app_backend.core.ports.ai_ports import EmbeddingModelPort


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
    value = re.sub(r"^['\"""'']+|['\"""'']+$", "", value).strip()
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
    if any(token in folded for token in ["ac quy", "quy vat", "quai vat", "monster", "demon", "beast", "evil"]):
        return f"quỷ {color}" if color else "quỷ vật"
    if any(token in folded for token in ["co gai", "nu chien binh", "nu nhan", "girl", "woman", "female"]):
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
        return f"nhân vật {color}"
    return raw


class StoryAgentRuntime:
    PIPELINE_VERSION = "story-agent-rebuild-2026-03-23"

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
        value = re.sub(r"\s{2,}", " ", value).strip(" ,.;")
        if value and value[-1] not in ".!?":
            value = f"{value}."
        return value

    def _tool_model(self, tool_name: str) -> str:
        return str(self.runtime.get("models", {}).get(tool_name) or "").strip()

    def _fallback_candidates(self, tool_name: str) -> list[str]:
        candidates: list[str] = []
        fallback_model = str(self.runtime.get("fallback_model") or "").strip()
        primary = self._tool_model(tool_name)
        if self.runtime.get("auto_fallback") and fallback_model and fallback_model != primary:
            candidates.append(fallback_model)
        narrator = self._tool_model("narrator")
        if self.runtime.get("auto_fallback") and narrator and narrator not in {primary, fallback_model}:
            candidates.append(narrator)
        return candidates

    def _chat_json(
        self,
        *,
        tool_name: str,
        system: str,
        user_payload: dict[str, Any] | str,
        image_path: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 900,
    ) -> dict[str, Any]:
        model_candidates = [self._tool_model(tool_name)] + self._fallback_candidates(tool_name)
        errors: list[str] = []
        for model_name in [item for item in model_candidates if item]:
            try:
                if image_path:
                    content: list[dict[str, Any]] = [
                        {
                            "type": "text",
                            "text": user_payload if isinstance(user_payload, str) else json.dumps(user_payload, ensure_ascii=False),
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{self._infer_mime_type(image_path)};base64,{self._read_image_b64(image_path)}"
                            },
                        },
                    ]
                else:
                    content = user_payload if isinstance(user_payload, str) else json.dumps(user_payload, ensure_ascii=False)

                response = self.client.post_json(
                    "/chat/completions",
                    {
                        "model": model_name,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": content},
                        ],
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                    },
                )
                raw_text = ""
                choices = response.get("choices") if isinstance(response, dict) else None
                if isinstance(choices, list) and choices:
                    message = choices[0].get("message") or {}
                    raw_text = str(message.get("content") or "").strip()
                parsed = _json_loads_safe(raw_text, None)
                if isinstance(parsed, dict):
                    parsed["_model"] = model_name
                    return parsed
                errors.append(f"{model_name}: invalid_json")
            except AIProviderError as exc:
                self.logger.warning("agent_tool_failed tool=%s model=%s error=%s", tool_name, model_name, exc)
                errors.append(f"{model_name}: {exc}")
        raise AIProviderError(
            f"{tool_name} failed: {' | '.join(errors) if errors else 'no_model_configured'}",
            error_code="agent_tool_failed",
            retryable=False,
        )

    def _default_working_state(self) -> dict[str, Any]:
        return {
            "current_plot": "",
            "active_characters": [],
            "character_aliases": {},
            "current_scene": "",
            "emotional_tone": "",
            "current_conflict": "",
            "open_loops": [],
            "recent_events": [],
            "last_frame_index": 0,
        }

    def _load_working_state(self) -> dict[str, Any]:
        pipeline = self.project_manager.get_pipeline_settings()
        raw = pipeline.get("agent_runtime_state", {}) if isinstance(pipeline, dict) else {}
        if isinstance(raw, dict):
            state = dict(self._default_working_state())
            state.update({k: v for k, v in raw.get("working_state", {}).items() if k in state})
            state["active_characters"] = [_safe_text(item) for item in state.get("active_characters", []) if _safe_text(item)]
            aliases = state.get("character_aliases")
            if isinstance(aliases, dict):
                state["character_aliases"] = {
                    _canonical_character_key(key): _safe_text(value)
                    for key, value in aliases.items()
                    if _canonical_character_key(key) and _safe_text(value)
                }
            else:
                state["character_aliases"] = {}
            state["open_loops"] = [_safe_text(item) for item in state.get("open_loops", []) if _safe_text(item)]
            state["recent_events"] = [_safe_text(item) for item in state.get("recent_events", []) if _safe_text(item)]
            return state
        return self._default_working_state()

    def _resolve_character_aliases(self, characters: list[str], current_state: dict[str, Any]) -> dict[str, str]:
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

    def _apply_character_aliases(self, text: str, aliases: dict[str, str], characters: list[str]) -> str:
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

    def _save_working_state(self, working_state: dict[str, Any], chapter_script: str, chapter_lines: list[dict[str, Any]]):
        self.project_manager.update_pipeline_settings(
            agent_runtime_state={
                "working_state": working_state,
                "chapter_script": chapter_script,
                "chapter_script_lines": chapter_lines,
                "updated_at": _utc_now(),
            }
        )

    def _ensure_story_binding(self) -> dict[str, Any]:
        story = dict(self.project_manager.get_story_context() or {})
        story_id = str(story.get("story_id") or "").strip()
        story_name = str(story.get("story_name") or "").strip()
        if not story_id:
            record = self.story_context.create_story(
                story_name=story_name or self.project_manager.project_name or "Untitled Story"
            )
            story_id = record.story_id
            story_name = record.story_name
            self.project_manager.set_story_context(
                {
                    "story_id": story_id,
                    "story_name": story_name,
                    "locked": True,
                    "migration_version": 2,
                }
            )

        project_uid = self.project_manager.get_project_uid()
        if self.story_context.get_project_story_binding(project_uid) is None:
            self.story_context.bind_project_to_story(
                project_uid=project_uid,
                project_name=self.project_manager.project_name or story_name or project_uid,
                story_id=story_id,
                legacy_project_path=self.project_manager.file_path,
            )

        chapter_id = self.story_context.ensure_chapter(
            project_uid=project_uid,
            story_id=story_id,
            chapter_index=1,
        )
        return {
            "story_id": story_id,
            "story_name": story_name or self.project_manager.project_name or "Untitled Story",
            "project_uid": project_uid,
            "chapter_id": chapter_id,
            "story_context": dict(self.project_manager.get_story_context() or {}),
        }

    def _build_session_window(self, rows: list[tuple[Any, ...]], idx: int, window_size: int = 4) -> list[str]:
        session_window: list[str] = []
        start = max(0, idx - max(1, window_size))
        for row_index in range(start, idx):
            row = rows[row_index]
            value = _safe_text(row[2] if len(row) > 2 else "")
            if value:
                session_window.append(value)
        return session_window[-max(1, window_size):]

    def _run_vision_facts(
        self,
        *,
        image_path: str,
        story_name: str,
        frame_index: int,
        total_frames: int,
        session_window: list[str],
        working_state: dict[str, Any],
    ) -> dict[str, Any]:
        system = (
            "Bạn là công cụ đọc fact hình ảnh cho agent review truyện. "
            "Chỉ trả fact sạch, không viết caption cuối, không kể chuyện dài. "
            "Trả JSON với các key: scene, key_event, actions, characters, emotion, confidence, uncertainty_notes."
        )
        user_payload = {
            "story_name": story_name,
            "frame_index": frame_index + 1,
            "total_frames": total_frames,
            "session_window": session_window,
            "working_state": working_state,
            "requirements": [
                "Chỉ lấy các dữ kiện nhìn thấy rõ.",
                "Không suy diễn quá ảnh.",
                "characters là nhãn nhận diện ngắn, trung tính, ổn định để runtime tự gán cách gọi; ưu tiên kiểu tóc vàng, quỷ tóc đỏ, kiếm sĩ áo đen; không viết thành câu dài.",
                "key_event phải là 1 câu rất ngắn nêu điều đáng chú ý nhất của khung hình.",
            ],
        }
        data = self._chat_json(
            tool_name="vision_facts",
            system=system,
            user_payload=user_payload,
            image_path=image_path,
            temperature=0.1,
            max_tokens=700,
        )
        return {
            "scene": _safe_text(data.get("scene")),
            "key_event": _safe_text(data.get("key_event")),
            "actions": [_safe_text(item) for item in data.get("actions", []) if _safe_text(item)],
            "characters": [_safe_text(item) for item in data.get("characters", []) if _safe_text(item)],
            "emotion": _safe_text(data.get("emotion")),
            "confidence": _safe_confidence(data.get("confidence")),
            "uncertainty_notes": _safe_text(data.get("uncertainty_notes")),
            "model": _safe_text(data.get("_model")),
        }

    def _run_story_text_filter(self, *, image_path: str, vision_facts: dict[str, Any]) -> dict[str, Any]:
        system = (
            "Bạn là công cụ trích xuất và lọc text truyện từ ảnh manga/manhwa/manhua. "
            "Chỉ giữ thoại bong bóng và hộp dẫn truyện thật. "
            "Loại logo, watermark, quảng cáo, tên thương hiệu, chữ trang trí và SFX không cần thiết. "
            "Toàn bộ output cuối cùng phải là tiếng Việt. "
            "Nếu text gốc là tiếng Trung thì dịch sang Việt với sắc thái Hán-Việt khi hợp ngữ cảnh. "
            "Nếu là tiếng Anh/Hàn/Nhật thì dịch sang Việt tự nhiên. "
            "Trả JSON với các key: story_text_vi, raw_story_text, blocks, has_story_text."
        )
        user_payload = {
            "vision_facts": vision_facts,
            "requirements": [
                "blocks là mảng object gồm block_type, raw_text, translated_text, source_lang, is_story_text.",
                "story_text_vi là chuỗi tiếng Việt cuối cùng đã lọc sạch.",
                "Nếu không có text truyện thật thì story_text_vi để rỗng.",
                "Không cho giữ nguyên ngoại ngữ ở story_text_vi.",
            ],
        }
        data = self._chat_json(
            tool_name="text_filter_translate",
            system=system,
            user_payload=user_payload,
            image_path=image_path,
            temperature=0.1,
            max_tokens=900,
        )
        story_text_vi = _clean_story_text_value(data.get("story_text_vi") or "")
        blocks = data.get("blocks") if isinstance(data.get("blocks"), list) else []
        return {
            "story_text_vi": story_text_vi,
            "raw_story_text": _safe_text(data.get("raw_story_text")),
            "has_story_text": bool(data.get("has_story_text")) and bool(story_text_vi),
            "blocks": blocks,
            "model": _safe_text(data.get("_model")),
        }

    def _run_fast_frame_analysis(
        self,
        *,
        image_path: str,
        story_name: str,
        frame_index: int,
        total_frames: int,
        session_window: list[str],
        working_state: dict[str, Any],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        system = (
            "Bạn là công cụ phân tích nhanh một frame truyện tranh cho chế độ Fast. "
            "Bạn phải làm cùng lúc hai việc trong một lần đọc ảnh: "
            "1) trích xuất fact hình ảnh sạch; "
            "2) lọc text truyện thật và dịch toàn bộ sang tiếng Việt. "
            "Loại logo, watermark, quảng cáo, chữ trang trí và SFX không cần thiết. "
            "Trả JSON với các key: scene, key_event, actions, characters, emotion, confidence, uncertainty_notes, "
            "story_text_vi, raw_story_text, blocks, has_story_text."
        )
        user_payload = {
            "story_name": story_name,
            "frame_index": frame_index + 1,
            "total_frames": total_frames,
            "session_window": session_window,
            "working_state": working_state,
            "requirements": [
                "Fact hình ảnh phải ngắn, sạch, không viết caption cuối.",
                "characters là nhãn nhận diện ngắn, trung tính, ổn định để runtime tự gán cách gọi; ưu tiên kiểu tóc vàng, quỷ tóc đỏ, kiếm sĩ áo đen; không viết thành câu dài.",
                "story_text_vi phải là tiếng Việt hoàn toàn.",
                "Nếu text gốc là tiếng Trung thì dịch thiên Hán-Việt khi hợp ngữ cảnh.",
                "Nếu là tiếng Anh/Hàn/Nhật thì dịch sang Việt tự nhiên.",
                "Nếu không có text truyện thật thì story_text_vi để rỗng.",
            ],
        }
        data = self._chat_json(
            tool_name="vision_facts",
            system=system,
            user_payload=user_payload,
            image_path=image_path,
            temperature=0.1,
            max_tokens=1100,
        )
        vision_facts = {
            "scene": _safe_text(data.get("scene")),
            "key_event": _safe_text(data.get("key_event")),
            "actions": [_safe_text(item) for item in data.get("actions", []) if _safe_text(item)],
            "characters": [_safe_text(item) for item in data.get("characters", []) if _safe_text(item)],
            "emotion": _safe_text(data.get("emotion")),
            "confidence": _safe_confidence(data.get("confidence")),
            "uncertainty_notes": _safe_text(data.get("uncertainty_notes")),
            "model": _safe_text(data.get("_model")),
        }
        story_text_vi = _clean_story_text_value(data.get("story_text_vi") or "")
        text_payload = {
            "story_text_vi": story_text_vi,
            "raw_story_text": _safe_text(data.get("raw_story_text")),
            "has_story_text": bool(data.get("has_story_text")) and bool(story_text_vi),
            "blocks": data.get("blocks") if isinstance(data.get("blocks"), list) else [],
            "model": _safe_text(data.get("_model")),
        }
        return vision_facts, text_payload

    def _retrieve_memory(
        self,
        *,
        story_id: str,
        query_text: str,
    ) -> list[dict[str, Any]]:
        clean_query = _safe_text(query_text)
        if not clean_query or self.embedding_model is None or self._is_fast_preset():
            return []
        try:
            vectors = self.embedding_model.embed_texts([clean_query])
            if not vectors:
                return []
            docs = self.story_context.hybrid_retrieve(
                story_id=story_id,
                query_text=clean_query,
                query_embedding=vectors[0],
                top_k_fts=3 if str(self.runtime.get("preset") or "") == "balanced" else 5,
                top_k_vector=3 if str(self.runtime.get("preset") or "") == "balanced" else 5,
                top_k_final=3 if str(self.runtime.get("preset") or "") == "balanced" else 5,
            )
        except Exception as exc:
            self.logger.warning("story_memory_retrieve_failed query=%s error=%s", clean_query[:100], exc)
            return []
        formatted: list[dict[str, Any]] = []
        for doc in docs:
            formatted.append(
                {
                    "doc_type": doc.doc_type,
                    "content_text": doc.content_text,
                    "metadata": doc.metadata,
                    "score": doc.final_score,
                }
            )
        return formatted

    def _run_narrator_writer(
        self,
        *,
        vision_facts: dict[str, Any],
        text_payload: dict[str, Any],
        character_aliases: dict[str, str],
        story_context: dict[str, Any],
        working_state: dict[str, Any],
        session_window: list[str],
        retrieved_docs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        system = (
            "Bạn là người kể chuyện review truyện tranh bằng tiếng Việt. "
            "Nhiệm vụ là chọn điều đáng kể nhất của frame rồi viết gọn, tự nhiên, có nhịp. "
            "Phần kể/review tối đa 2 câu. "
            "Nếu có text truyện thật thì chỉ viết narration, runtime sẽ tự ghép phần text đã dịch ở cuối. "
            "Không được để lọt ngoại ngữ ở output cuối. "
            "Không dùng mở đầu máy móc lặp đi lặp lại. "
            "Không mô tả khô kiểu OCR. "
            "Không được dùng các nhãn máy móc như 'Text truyện (dịch):', 'Nội dung truyện:', 'Chữ trong truyện:', 'Khung thoại gợi...'. "
            "Ưu tiên dùng alias nhân vật đã cấp thay vì cách gọi thô như 'người đàn ông tóc cam'. "
            "Trả JSON với các key: narration, chapter_line, episodic_fact, working_state_update."
        )
        user_payload = {
            "vision_facts": vision_facts,
            "story_text": text_payload.get("story_text_vi", ""),
            "character_aliases": character_aliases,
            "story_context": story_context,
            "working_state": working_state,
            "session_window": session_window,
            "retrieved_docs": retrieved_docs,
            "requirements": [
                "narration chỉ tối đa 2 câu.",
                "narration chỉ viết phần kể/review, không chèn nhãn giải thích hoặc tiền tố máy móc.",
                "Nếu story_text có nội dung thì runtime sẽ tự nối vào sau; narration không cần nhắc lại kiểu 'text truyện' hay 'chữ trong truyện'.",
                "Dùng alias nhân vật nếu phù hợp với khung hình.",
                "episodic_fact là fact ngắn, trung tính, dùng để lưu memory.",
                "working_state_update gồm current_plot, active_characters, current_scene, emotional_tone, current_conflict, open_loops, latest_event.",
            ],
        }
        data = self._chat_json(
            tool_name="narrator",
            system=system,
            user_payload=user_payload,
            temperature=0.35,
            max_tokens=900,
        )
        narration = self._apply_character_aliases(
            _clean_narration_text(self._take_max_sentences(data.get("narration") or "", 2)),
            character_aliases,
            vision_facts.get("characters", []),
        )
        story_text_vi = _clean_story_text_value(text_payload.get("story_text_vi") or "")
        final_output = self._compose_final_output(narration, story_text_vi)
        chapter_line = self._apply_character_aliases(
            _clean_narration_text(data.get("chapter_line") or narration),
            character_aliases,
            vision_facts.get("characters", []),
        ) or narration
        episodic_fact = self._apply_character_aliases(
            _cleanup_final_vietnamese(data.get("episodic_fact") or vision_facts.get("key_event") or narration),
            character_aliases,
            vision_facts.get("characters", []),
        )
        working_state_update = data.get("working_state_update") if isinstance(data.get("working_state_update"), dict) else {}
        return {
            "narration": narration,
            "final_output": final_output,
            "chapter_line": chapter_line,
            "episodic_fact": episodic_fact,
            "working_state_update": working_state_update,
            "model": _safe_text(data.get("_model")),
        }

    def _update_working_state(
        self,
        current_state: dict[str, Any],
        *,
        row_index: int,
        vision_facts: dict[str, Any],
        narrator_output: dict[str, Any],
        character_aliases: dict[str, str],
    ) -> dict[str, Any]:
        next_state = dict(self._default_working_state())
        next_state.update(current_state or {})
        update = narrator_output.get("working_state_update") if isinstance(narrator_output.get("working_state_update"), dict) else {}

        next_state["current_plot"] = _safe_text(update.get("current_plot") or narrator_output.get("episodic_fact") or next_state.get("current_plot"))
        next_state["current_scene"] = _safe_text(update.get("current_scene") or vision_facts.get("scene") or next_state.get("current_scene"))
        next_state["emotional_tone"] = _safe_text(update.get("emotional_tone") or vision_facts.get("emotion") or next_state.get("emotional_tone"))
        next_state["current_conflict"] = _safe_text(update.get("current_conflict") or next_state.get("current_conflict"))
        active_characters: list[str] = []
        for item in (update.get("active_characters") or vision_facts.get("characters") or []):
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
        recent_events = [_safe_text(item) for item in next_state.get("recent_events", []) if _safe_text(item)]
        latest_event = _safe_text(update.get("latest_event") or narrator_output.get("episodic_fact"))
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
        clean_lines = [item for item in chapter_lines if _safe_text(item.get("text"))]
        if not clean_lines:
            return "", []
        joined_source = "\n".join(item["text"] for item in clean_lines)
        if self._is_fast_preset():
            return joined_source, clean_lines
        try:
            data = self._chat_json(
                tool_name="chapter_writer",
                system=(
                    "Bạn là công cụ nối các dòng review truyện thành chapter script tiếng Việt mượt mà. "
                    "Không bịa thêm dữ kiện. Chỉ làm mượt nhịp kể, giữ ngắn gọn. "
                    "Trả JSON với key chapter_script."
                ),
                user_payload={
                    "lines": clean_lines,
                    "requirements": [
                        "chapter_script chỉ dùng tiếng Việt.",
                        "Không lặp mở đầu máy móc.",
                        "Không thêm dữ kiện ngoài các dòng được cung cấp.",
                    ],
                },
                temperature=0.25,
                max_tokens=1200,
            )
            chapter_script = self._cleanup_final_vietnamese(data.get("chapter_script") or "")
            if chapter_script:
                return chapter_script, clean_lines
        except Exception as exc:
            self.logger.warning("chapter_writer_failed error=%s", exc)
        return joined_source, clean_lines

    def _save_episodic_fact(self, *, story_id: str, frame_id: str, fact_text: str):
        clean_fact = self._cleanup_final_vietnamese(fact_text)
        if not clean_fact:
            return
        self.story_context.delete_memory_docs_by_frame(story_id=story_id, frame_id=frame_id, doc_type="story_fact")
        doc_id = self.story_context.add_story_memory_doc(
            story_id=story_id,
            doc_type="story_fact",
            content_text=clean_fact,
            metadata={"source": self.PIPELINE_VERSION},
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
                    chunk_meta={"source": self.PIPELINE_VERSION},
                )
        except Exception as exc:
            self.logger.warning("episodic_embedding_failed frame_id=%s error=%s", frame_id, exc)

    def _mark_frame_state(self, row_index: int, payload: dict[str, Any]) -> None:
        self.project_manager.update_frame_pipeline_state(row_index, payload)

    def _update_row_text(self, row_index: int, text: str) -> None:
        self.project_manager.update_row_data(row_index, text=text)

    @staticmethod
    def _emit_progress(progress_callback, *, current: int, total: int) -> None:
        if not progress_callback:
            return
        safe_total = max(1, total)
        percent = int((current / safe_total) * 100)
        progress_callback(f"frame {current}/{safe_total}", percent)

    def _load_cached_frame_analysis(self, row_index: int, image_path: str | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str]:
        signature = self._image_signature(image_path)
        if not signature:
            return None, None, ""
        frame_state = self.project_manager.get_frame_pipeline_state_by_row(row_index)
        if not isinstance(frame_state, dict):
            return None, None, signature
        if _safe_text(frame_state.get("image_signature")) != signature:
            return None, None, signature
        vision_facts = frame_state.get("cached_vision_facts") if isinstance(frame_state.get("cached_vision_facts"), dict) else None
        text_payload = frame_state.get("cached_text_payload") if isinstance(frame_state.get("cached_text_payload"), dict) else None
        return vision_facts, text_payload, signature

    def _save_cached_frame_analysis(
        self,
        row_index: int,
        *,
        image_signature: str,
        vision_facts: dict[str, Any],
        text_payload: dict[str, Any],
    ) -> None:
        self._mark_frame_state(
            row_index,
            {
                "image_signature": image_signature,
                "cached_vision_facts": vision_facts,
                "cached_text_payload": text_payload,
                "updated_at": _utc_now(),
            },
        )

    def _load_chapter_lines(self) -> list[dict[str, Any]]:
        runtime_payload = self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
        chapter_lines = list(runtime_payload.get("chapter_script_lines") or []) if isinstance(runtime_payload, dict) else []
        return [item for item in chapter_lines if isinstance(item, dict) and _safe_text(item.get("text"))]

    def _store_chapter_line(self, row_index: int, line_text: str, working_state: dict[str, Any], *, finalize: bool) -> tuple[str, list[dict[str, Any]]]:
        chapter_lines = [item for item in self._load_chapter_lines() if int(item.get("row_index", -1)) != row_index]
        chapter_lines.append({"row_index": row_index, "text": line_text})
        chapter_lines.sort(key=lambda item: int(item.get("row_index", 0)))
        if finalize:
            chapter_script, chapter_lines = self._build_chapter_script(chapter_lines=chapter_lines)
        else:
            chapter_script = "\n".join(_safe_text(item.get("text")) for item in chapter_lines if _safe_text(item.get("text")))
        self._save_working_state(working_state, chapter_script, chapter_lines)
        return chapter_script, chapter_lines

    def _finalize_chapter_script(self, working_state: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
        chapter_lines = self._load_chapter_lines()
        chapter_script, chapter_lines = self._build_chapter_script(chapter_lines=chapter_lines)
        self._save_working_state(working_state, chapter_script, chapter_lines)
        return chapter_script, chapter_lines

    def _process_single_frame(
        self,
        *,
        row_index: int,
        rows: list[tuple[Any, ...]],
        story_runtime: dict[str, Any],
        force: bool,
        finalize_chapter: bool = False,
    ) -> dict[str, Any]:
        image_path = rows[row_index][0] if len(rows[row_index]) > 0 else None
        self.logger.info("story_agent_rebuild:frame_start row=%s image=%s force=%s", row_index, image_path, force)
        self._mark_frame_state(row_index, {"status": "running", "error": "", "caption": "", "updated_at": _utc_now()})

        if not image_path:
            return {"row_index": row_index, "status": "skipped_no_image", "caption": "", "used_skills": []}

        existing_text = _safe_text(rows[row_index][2] if len(rows[row_index]) > 2 else "")
        if existing_text and not force:
            self._mark_frame_state(row_index, {"status": "skipped_completed", "caption": existing_text, "updated_at": _utc_now()})
            return {"row_index": row_index, "status": "skipped_completed", "caption": existing_text, "used_skills": []}

        working_state = self._load_working_state()
        session_window = self._build_session_window(rows, row_index, 4)
        used_skills: list[str] = []
        frame_id = f"{story_runtime['project_uid']}:frame:{row_index}"
        cached_vision_facts, cached_text_payload, image_signature = self._load_cached_frame_analysis(row_index, image_path)

        try:
            if cached_vision_facts and cached_text_payload:
                vision_facts = cached_vision_facts
                text_payload = cached_text_payload
                used_skills.extend(["vision_facts_cached", "text_filter_translate_cached"])
            else:
                if self._is_fast_preset():
                    vision_facts, text_payload = self._run_fast_frame_analysis(
                        image_path=image_path,
                        story_name=story_runtime["story_name"],
                        frame_index=row_index,
                        total_frames=len(rows),
                        session_window=session_window,
                        working_state=working_state,
                    )
                    used_skills.extend(["vision_facts_fast", "text_filter_translate_fast"])
                else:
                    vision_facts = self._run_vision_facts(
                        image_path=image_path,
                        story_name=story_runtime["story_name"],
                        frame_index=row_index,
                        total_frames=len(rows),
                        session_window=session_window,
                        working_state=working_state,
                    )
                    used_skills.append("vision_facts")

                    text_payload = self._run_story_text_filter(image_path=image_path, vision_facts=vision_facts)
                    used_skills.append("text_filter_translate")
                self._save_cached_frame_analysis(
                    row_index,
                    image_signature=image_signature,
                    vision_facts=vision_facts,
                    text_payload=text_payload,
                )

            retrieval_query = " ".join(
                [
                    vision_facts.get("key_event", ""),
                    vision_facts.get("scene", ""),
                    text_payload.get("story_text_vi", ""),
                    " ".join(vision_facts.get("characters", [])),
                    working_state.get("current_plot", ""),
                ]
            )
            retrieved_docs = self._retrieve_memory(story_id=story_runtime["story_id"], query_text=retrieval_query)
            if retrieved_docs:
                used_skills.append("memory_retriever")

            character_aliases = self._resolve_character_aliases(vision_facts.get("characters", []), working_state)

            narrator_output = self._run_narrator_writer(
                vision_facts=vision_facts,
                text_payload=text_payload,
                character_aliases=character_aliases,
                story_context=story_runtime["story_context"],
                working_state=working_state,
                session_window=session_window,
                retrieved_docs=retrieved_docs,
            )
            used_skills.append("narrator")

            final_output = self._compose_final_output(
                narrator_output.get("narration") or narrator_output.get("final_output") or "",
                text_payload.get("story_text_vi") or "",
            )
            if not final_output:
                raise AIProviderError("Narrator không trả ra nội dung hợp lệ.", error_code="empty_output", retryable=False)

            self._update_row_text(row_index, final_output)
            rows[row_index] = self.project_manager.get_project_data()[row_index]

            next_state = self._update_working_state(
                working_state,
                row_index=row_index,
                vision_facts=vision_facts,
                narrator_output=narrator_output,
                character_aliases=character_aliases,
            )
            chapter_script, chapter_lines = self._store_chapter_line(
                row_index,
                narrator_output.get("chapter_line") or narrator_output.get("narration") or final_output,
                next_state,
                finalize=finalize_chapter,
            )
            if finalize_chapter:
                used_skills.append("chapter_writer")
            self._save_episodic_fact(
                story_id=story_runtime["story_id"],
                frame_id=frame_id,
                fact_text=narrator_output.get("episodic_fact") or final_output,
            )

            self._mark_frame_state(
                row_index,
                {
                    "status": "completed",
                    "caption": final_output,
                    "error": "",
                    "used_skills": used_skills,
                    "vision_facts": vision_facts,
                    "text_payload": text_payload,
                    "character_aliases": character_aliases,
                    "working_state": next_state,
                    "chapter_script": chapter_script,
                    "chapter_script_line": narrator_output.get("chapter_line") or narrator_output.get("narration") or final_output,
                    "updated_at": _utc_now(),
                },
            )
            self.logger.info("story_agent_rebuild:frame_completed row=%s used_skills=%s", row_index, used_skills)
            return {"row_index": row_index, "status": "completed", "caption": final_output, "used_skills": used_skills}
        except Exception as exc:
            self.logger.exception("story_agent_rebuild:frame_failed row=%s error=%s", row_index, exc)
            self._mark_frame_state(
                row_index,
                {
                    "status": "failed",
                    "error": str(exc),
                    "caption": "",
                    "updated_at": _utc_now(),
                },
            )
            return {"row_index": row_index, "status": "failed", "caption": "", "error": str(exc), "used_skills": used_skills}

    def run_frame(self, *, frame_index: int, force: bool = False, progress_callback=None) -> dict[str, Any]:
        rows = self.project_manager.get_project_data()
        if frame_index < 0 or frame_index >= len(rows):
            raise ValueError("Frame index không hợp lệ.")
        story_runtime = self._ensure_story_binding()
        result = self._process_single_frame(
            row_index=frame_index,
            rows=rows,
            story_runtime=story_runtime,
            force=force,
            finalize_chapter=True,
        )
        self._emit_progress(progress_callback, current=frame_index + 1, total=len(rows))
        return {
            "status": result.get("status"),
            "frame_result": result,
            "chapter_output": self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}),
        }

    def run_batch(self, *, force: bool = False, progress_callback=None) -> dict[str, Any]:
        rows = self.project_manager.get_project_data()
        story_runtime = self._ensure_story_binding()
        results: list[dict[str, Any]] = []
        total = len(rows)
        self.logger.info("story_agent_rebuild:batch_start total=%s force=%s", total, force)
        for row_index in range(total):
            result = self._process_single_frame(
                row_index=row_index,
                rows=rows,
                story_runtime=story_runtime,
                force=force,
                finalize_chapter=False,
            )
            results.append(result)
            self._emit_progress(progress_callback, current=row_index + 1, total=total)
        working_state = self._load_working_state()
        self._finalize_chapter_script(working_state)
        runtime_payload = self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
        self.logger.info("story_agent_rebuild:batch_completed total=%s", total)
        return {"status": "completed", "results": results, "chapter_output": runtime_payload}
