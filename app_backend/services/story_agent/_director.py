from __future__ import annotations

import re
from typing import Any

from app_backend.services.story_agent._text_utils import (
    _clean_narration_text,
    _naturalize_character_reference,
    _proper_name_translation_policy,
    _safe_text,
)


def _safe_frame_index(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


class DirectorMixin:
    """Comic storytelling director helpers for grounded batch narration."""

    @staticmethod
    def _fold_reference_text(value: Any) -> str:
        raw = _safe_text(value).lower()
        replacements = {
            "á": "a",
            "à": "a",
            "ả": "a",
            "ã": "a",
            "ạ": "a",
            "ă": "a",
            "ắ": "a",
            "ằ": "a",
            "ẳ": "a",
            "ẵ": "a",
            "ặ": "a",
            "â": "a",
            "ấ": "a",
            "ầ": "a",
            "ẩ": "a",
            "ẫ": "a",
            "ậ": "a",
            "é": "e",
            "è": "e",
            "ẻ": "e",
            "ẽ": "e",
            "ẹ": "e",
            "ê": "e",
            "ế": "e",
            "ề": "e",
            "ể": "e",
            "ễ": "e",
            "ệ": "e",
            "í": "i",
            "ì": "i",
            "ỉ": "i",
            "ĩ": "i",
            "ị": "i",
            "ó": "o",
            "ò": "o",
            "ỏ": "o",
            "õ": "o",
            "ọ": "o",
            "ô": "o",
            "ố": "o",
            "ồ": "o",
            "ổ": "o",
            "ỗ": "o",
            "ộ": "o",
            "ơ": "o",
            "ớ": "o",
            "ờ": "o",
            "ở": "o",
            "ỡ": "o",
            "ợ": "o",
            "ú": "u",
            "ù": "u",
            "ủ": "u",
            "ũ": "u",
            "ụ": "u",
            "ư": "u",
            "ứ": "u",
            "ừ": "u",
            "ử": "u",
            "ữ": "u",
            "ự": "u",
            "ý": "y",
            "ỳ": "y",
            "ỷ": "y",
            "ỹ": "y",
            "ỵ": "y",
            "đ": "d",
        }
        for src, dst in replacements.items():
            raw = raw.replace(src, dst)
        return re.sub(r"[^a-z0-9]+", " ", raw).strip()

    def _reference_labels_for_character(
        self,
        item: dict[str, Any],
        *,
        is_main: bool = False,
    ) -> dict[str, Any]:
        char_id = _safe_text(item.get("char_id") or item.get("character_id"))
        canonical_name = _safe_text(item.get("canonical_name") or item.get("name"))
        alias = _safe_text(
            item.get("alias_safe")
            or item.get("fallback_label")
            or item.get("label")
            or item.get("appearance")
            or item.get("visual_signature")
        )
        gender = _safe_text(item.get("gender") or item.get("gender_hint")).lower()
        role = _safe_text(item.get("role")).lower()
        if canonical_name:
            return {
                "char_id": char_id,
                "name": canonical_name,
                "first_label": canonical_name,
                "short_label": canonical_name,
                "pronoun": canonical_name,
                "prefer_name": True,
                "allowed_refs": [canonical_name],
                "forbidden_refs": ["nhân vật", "nhân vật chính", "nam chính", "nữ chính"],
                "role": role,
                "gender": gender or "unknown",
            }

        first_label = _naturalize_character_reference(
            alias or _safe_text(item.get("visual_signature")) or char_id
        )
        folded = self._fold_reference_text(first_label)
        short_label = first_label
        if is_main or role in {"protagonist", "main"}:
            short_label = "main nhà ta"
        elif gender == "female" or any(
            token in folded for token in ("co gai", "phu nu", "nu ", "thieu nu", "girl", "woman")
        ):
            short_label = "cô ta"
        elif any(token in folded for token in ("lao gia", "ong lao", "gia", "lao")):
            short_label = "lão ta"
        elif any(token in folded for token in ("trung nien", "dan ong", "nam nhan", "ong ta")):
            short_label = "ông ta"
        elif any(token in folded for token in ("map", "beo")):
            short_label = "gã mập"
        elif any(
            token in folded
            for token in ("thanh nien", "chang trai", "thieu nien", "kiem si", "nam")
        ):
            short_label = "hắn ta"
        elif gender == "male":
            short_label = "hắn ta"

        forbidden = {"nhân vật", "nhân vật chính", "nam chính", "nữ chính"}
        if short_label == "lão ta":
            forbidden.update({"ông ta", "hắn ta"})
        elif short_label == "ông ta":
            forbidden.update({"lão ta", "hắn ta"})
        elif short_label in {"hắn ta", "gã mập", "main nhà ta"}:
            forbidden.update({"ông ta", "lão ta"})
        elif short_label == "cô ta":
            forbidden.update({"ông ta", "hắn ta", "lão ta"})
        allowed = [first_label]
        if short_label and short_label not in allowed:
            allowed.append(short_label)
        return {
            "char_id": char_id,
            "name": "",
            "first_label": first_label,
            "short_label": short_label,
            "pronoun": short_label,
            "prefer_name": False,
            "allowed_refs": allowed,
            "forbidden_refs": sorted(forbidden),
            "role": role,
            "gender": gender or "unknown",
        }

    def _load_project_run_context(self, story_runtime: dict[str, Any]) -> dict[str, Any]:
        story_id = _safe_text(story_runtime.get("story_id"))
        story_context = (
            story_runtime.get("story_context")
            if isinstance(story_runtime.get("story_context"), dict)
            else {}
        )
        pipeline = (
            self.project_manager.get_pipeline_settings()
            if hasattr(self.project_manager, "get_pipeline_settings")
            else {}
        )
        runtime_state = (
            pipeline.get("agent_runtime_state", {}) if isinstance(pipeline, dict) else {}
        )

        profile: dict[str, Any] = {}
        characters: list[dict[str, Any]] = []
        lore_docs: list[dict[str, Any]] = []
        manual_notes: list[dict[str, Any]] = []
        try:
            adapter = getattr(self.story_context, "adapter", None)
            if adapter is not None and story_id:
                raw_profile = adapter.get_story_profile(story_id)
                profile = {
                    "summary": _safe_text(getattr(raw_profile, "summary", "")),
                    "tone": _safe_text(getattr(raw_profile, "tone", "")),
                    "style_guide": _safe_text(getattr(raw_profile, "style_guide", "")),
                    "forbidden_patterns": list(
                        getattr(raw_profile, "forbidden_patterns", []) or []
                    ),
                    "narration_notes": _safe_text(getattr(raw_profile, "narration_notes", "")),
                    "tts_notes": _safe_text(getattr(raw_profile, "tts_notes", "")),
                    "world_rules": _safe_text(getattr(raw_profile, "world_rules", "")),
                    "writing_language": _safe_text(getattr(raw_profile, "writing_language", "vi"))
                    or "vi",
                }
                characters = [
                    {
                        "character_id": _safe_text(getattr(char, "character_id", "")),
                        "canonical_name": _safe_text(getattr(char, "canonical_name", "")),
                        "aliases": [
                            _safe_text(item)
                            for item in (getattr(char, "aliases", []) or [])
                            if _safe_text(item)
                        ],
                        "role": _safe_text(getattr(char, "role", "")),
                        "gender_hint": _safe_text(getattr(char, "gender_hint", "")),
                        "appearance_summary": _safe_text(getattr(char, "appearance_summary", "")),
                        "speech_style": _safe_text(getattr(char, "speech_style", "")),
                    }
                    for char in adapter.get_characters(story_id)
                ]
                lore_docs = [
                    {
                        "doc_id": getattr(doc, "doc_id", None),
                        "doc_type": _safe_text(getattr(doc, "doc_type", "")),
                        "content": _safe_text(getattr(doc, "content", "")),
                        "tags": [
                            _safe_text(item)
                            for item in (getattr(doc, "tags", []) or [])
                            if _safe_text(item)
                        ],
                        "priority": getattr(doc, "priority", 0),
                    }
                    for doc in adapter.get_lore_docs(story_id)[:20]
                ]
        except Exception as exc:
            self.logger.warning("project_context_load_structured_failed error=%s", exc)

        try:
            if story_id:
                manual_notes = [
                    {
                        "doc_id": row.get("doc_id"),
                        "content": _safe_text(row.get("content_text")),
                        "metadata": row.get("metadata") or {},
                    }
                    for row in self.story_context.list_recent_memory_docs(
                        story_id=story_id,
                        doc_type="manual_note",
                        limit=50,
                    )
                    if _safe_text(row.get("content_text"))
                ]
        except Exception as exc:
            self.logger.warning("project_context_load_manual_notes_failed error=%s", exc)

        context = {
            "story": story_context,
            "story_profile": profile,
            "characters": characters,
            "lore_docs": lore_docs,
            "manual_notes": manual_notes,
            "session_window_size": self._load_context_window_size(),
            "memory_rag": (
                self.runtime.get("memory_rag")
                if isinstance(self.runtime.get("memory_rag"), dict)
                else {}
            ),
            "runtime_state": runtime_state,
        }
        return context

    def _build_identity_sheet(
        self,
        registry: dict[str, Any],
        project_context: dict[str, Any],
    ) -> dict[str, Any]:
        known: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add_character(
            *,
            char_id: str,
            name: str,
            alias_safe: str = "",
            aliases: list[str] | None = None,
            role: str = "",
            gender: str = "",
            appearance: str = "",
        ) -> None:
            label = _safe_text(name)
            fallback_label = _safe_text(alias_safe) or next(
                (_safe_text(item) for item in (aliases or []) if _safe_text(item)),
                "",
            )
            clean_id = _safe_text(char_id) or label or fallback_label
            key = clean_id.lower() or label.lower()
            if not key or key in seen:
                return
            seen.add(key)
            clean_aliases = [
                _safe_text(item)
                for item in (aliases or [])
                if _safe_text(item) and _safe_text(item) != label
            ]
            known.append(
                {
                    "char_id": clean_id,
                    "name": label,
                    "canonical_name": label,
                    "alias_safe": fallback_label,
                    "aliases": clean_aliases[:8],
                    "role": _safe_text(role),
                    "gender_hint": _safe_text(gender),
                    "appearance": _safe_text(appearance),
                }
            )

        for item in registry.get("characters", []) if isinstance(registry, dict) else []:
            if not isinstance(item, dict):
                continue
            add_character(
                char_id=_safe_text(item.get("char_id")),
                name=_safe_text(item.get("canonical_name")),
                alias_safe=_safe_text(item.get("alias_safe")),
                aliases=[_safe_text(item.get("alias_safe"))],
                role=_safe_text(item.get("role")),
                gender=_safe_text(item.get("gender")),
                appearance=_safe_text(item.get("visual_signature")),
            )
        for item in project_context.get("characters", []):
            if not isinstance(item, dict):
                continue
            add_character(
                char_id=_safe_text(item.get("character_id")),
                name=_safe_text(item.get("canonical_name")),
                aliases=list(item.get("aliases") or []),
                role=_safe_text(item.get("role")),
                gender=_safe_text(item.get("gender_hint")),
                appearance=_safe_text(item.get("appearance_summary")),
            )

        explicit_main = next(
            (
                item
                for item in known
                if any(
                    token in _safe_text(item.get("role")).lower()
                    for token in ("main", "protagonist", "chinh", "chính")
                )
            ),
            {},
        )
        main = explicit_main or (known[0] if known else {})
        safe_aliases = ["main", "main nhà ta", "hắn ta", "thanh niên"]
        if main:
            safe_aliases.extend(
                [
                    _safe_text(main.get("name")),
                    *[
                        _safe_text(alias)
                        for alias in (main.get("aliases") or [])
                        if _safe_text(alias)
                    ],
                ]
            )
        deduped_aliases: list[str] = []
        for alias in safe_aliases:
            if alias and alias not in deduped_aliases:
                deduped_aliases.append(alias)
        return {
            "main": main,
            "known_characters": known,
            "safe_main_aliases": deduped_aliases[:10],
            "character_reference_lock": self._build_character_reference_lock(
                {"characters": known}, main_char_id=_safe_text(explicit_main.get("char_id"))
            ),
            "avoid_aliases": ["nhân vật", "nhân vật chính"],
            "reference_policy": (
                "Giữ cách gọi ổn định theo project context; không đổi người chỉ vì góc ảnh đổi. "
                "Nếu chưa chắc tên riêng thì dùng main, main nhà ta, hắn ta, cô ta, ông ta, "
                "ông lão, đối phương hoặc kẻ đó theo ngữ cảnh. "
                "Không dùng 'trung niên' như danh từ; dùng người đàn ông/cô gái/thanh niên "
                "hoặc tên riêng nếu đã chắc. "
                "Tên tiếng Anh/Latin giữ nguyên; tên Trung/Hàn/Nhật/CJK chuyển Hán Việt sát nhất, "
                "không phiên âm kiểu Việt hóa âm đọc."
            ),
            "proper_name_policy": _proper_name_translation_policy(),
        }

    def _build_character_reference_lock(
        self,
        registry: dict[str, Any],
        *,
        main_char_id: str = "",
    ) -> dict[str, Any]:
        characters: dict[str, dict[str, Any]] = {}
        for raw in registry.get("characters", []) if isinstance(registry, dict) else []:
            if not isinstance(raw, dict):
                continue
            char_id = _safe_text(raw.get("char_id") or raw.get("character_id"))
            if not char_id:
                continue
            characters[char_id] = self._reference_labels_for_character(
                raw,
                is_main=bool(main_char_id and char_id == main_char_id),
            )
        return {
            "characters": characters,
            "global_forbidden_refs": ["nhân vật", "nhân vật chính", "nam chính", "nữ chính"],
            "rules": [
                "Nếu biết tên chắc thì dùng tên.",
                "Nếu chưa biết tên, lần đầu trong cảnh dùng first_label.",
                "Sau khi đã rõ người, dùng short_label/pronoun ổn định.",
                "Không đổi qua lại giữa ông ta, hắn ta, lão ta cho cùng một char_id.",
                "first_label phải là danh xưng tự nhiên như người đàn ông, cô gái, thanh niên.",
                "Không dùng 'trung niên' một mình để gọi người.",
                "Nếu trong frame có nhiều nam giới dễ nhầm, dùng first_label hoặc tên.",
            ],
        }

    def _select_frame_focus_reference(
        self,
        *,
        frame_card: dict[str, Any],
        evidence_packet: dict[str, Any],
        working_state: dict[str, Any],
        identity_sheet: dict[str, Any],
    ) -> dict[str, Any]:
        lock = (
            identity_sheet.get("character_reference_lock")
            if isinstance(identity_sheet.get("character_reference_lock"), dict)
            else {}
        )
        characters = lock.get("characters") if isinstance(lock.get("characters"), dict) else {}

        candidates: list[str] = []
        primary_dialogue = (
            evidence_packet.get("primary_dialogue")
            if isinstance(evidence_packet.get("primary_dialogue"), dict)
            else {}
        )
        candidates.append(_safe_text(primary_dialogue.get("speaker_char_id")))
        for item in frame_card.get("visible_characters", []) or []:
            if isinstance(item, dict):
                candidates.append(_safe_text(item.get("char_id")))
        candidates.append(_safe_text(working_state.get("last_character_speaking")))
        for char_id in candidates:
            if char_id and char_id in characters:
                ref = dict(characters[char_id])
                memory = (
                    working_state.get("character_reference_memory")
                    if isinstance(working_state.get("character_reference_memory"), dict)
                    else {}
                )
                seen_before = char_id in memory
                visible_count = sum(
                    1
                    for item in frame_card.get("visible_characters", []) or []
                    if isinstance(item, dict) and _safe_text(item.get("char_id"))
                )
                required_label = (
                    ref.get("first_label")
                    if not seen_before or visible_count > 1 and not ref.get("prefer_name")
                    else ref.get("short_label") or ref.get("first_label")
                )
                ref["required_label"] = _safe_text(required_label)
                ref["seen_before"] = seen_before
                return ref
        return {}

    def _build_batch_story_brief(
        self,
        *,
        rows: list[tuple[Any, ...]],
        start_frame_index: int,
        project_context: dict[str, Any],
        identity_sheet: dict[str, Any],
    ) -> dict[str, Any]:
        profile = project_context.get("story_profile") or {}
        story = project_context.get("story") or {}
        previous_lines: list[dict[str, Any]] = []
        upcoming_text: list[dict[str, Any]] = []
        for idx in range(max(0, start_frame_index - 8), max(0, start_frame_index)):
            text = _safe_text(rows[idx][2] if len(rows[idx]) > 2 else "")
            if text:
                previous_lines.append({"frame_index": idx, "text": text})
        for idx in range(max(0, start_frame_index), min(len(rows), start_frame_index + 12)):
            text = _safe_text(rows[idx][2] if len(rows[idx]) > 2 else "")
            if text:
                upcoming_text.append({"frame_index": idx, "text": text})

        return {
            "story_name": _safe_text(story.get("story_name") or story.get("name")),
            "project_summary": _safe_text(profile.get("summary")),
            "tone": _safe_text(profile.get("tone")),
            "style_guide": _safe_text(profile.get("style_guide")),
            "world_rules": _safe_text(profile.get("world_rules")),
            "main_reference": identity_sheet.get("main") or {},
            "safe_main_aliases": identity_sheet.get("safe_main_aliases") or [],
            "previous_lines": previous_lines[-8:],
            "upcoming_existing_text": upcoming_text[:12],
            "continuity_rule": (
                "Mỗi frame là một nhịp liền mạch của cùng cảnh/chapter. "
                "Không giới thiệu lại nếu previous_lines đã đặt bối cảnh; "
                "không lấy sự kiện frame sau để gán cho frame hiện tại."
            ),
        }

    def _build_frame_continuity_context(
        self,
        *,
        rows: list[tuple[Any, ...]],
        row_index: int,
        project_context: dict[str, Any],
    ) -> dict[str, Any]:
        batch_brief = (
            project_context.get("batch_story_brief")
            if isinstance(project_context.get("batch_story_brief"), dict)
            else {}
        )
        previous: list[dict[str, Any]] = []
        upcoming: list[dict[str, Any]] = []
        for idx in range(max(0, row_index - 5), row_index):
            text = _safe_text(rows[idx][2] if len(rows[idx]) > 2 else "")
            if text:
                previous.append({"frame_index": idx, "text": text})
        for idx in range(row_index + 1, min(len(rows), row_index + 4)):
            text = _safe_text(rows[idx][2] if len(rows[idx]) > 2 else "")
            if text:
                upcoming.append({"frame_index": idx, "text": text})
        return {
            "batch_story_brief": batch_brief,
            "previous_frame_texts": previous[-5:],
            "upcoming_known_texts": upcoming[:3],
            "continuity_focus": (
                "Viết frame này như câu kế tiếp của previous_frame_texts, "
                "nhưng sự kiện phải lấy từ ảnh/OCR frame hiện tại."
            ),
        }

    def _build_frame_card(
        self,
        *,
        row_index: int,
        page_visual_reading: dict[str, Any],
        classified_text_blocks: list[dict[str, Any]],
        evidence_packet: dict[str, Any],
        continuity_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        text_blocks: list[dict[str, Any]] = []
        must_use: list[str] = []
        forbidden_text_ids: list[str] = []
        for block in classified_text_blocks:
            if not isinstance(block, dict):
                continue
            text = _safe_text(block.get("translated_text") or block.get("raw_text"))
            block_id = _safe_text(block.get("block_id"))
            role = _safe_text(block.get("story_role") or block.get("block_type")).lower()
            tts_include = bool(block.get("tts_include"))
            weight = int(block.get("narrative_weight") or 1)
            text_blocks.append(
                {
                    "block_id": block_id,
                    "text": text,
                    "type": role or "unknown",
                    "tts_include": tts_include,
                    "narrative_weight": weight,
                    "speaker": _safe_text(block.get("speaker_char_id")),
                    "position": _safe_text(block.get("position")),
                }
            )
            if text and tts_include and (weight >= 3 or role in {"narration", "dialogue"}):
                if text not in must_use:
                    must_use.append(text)
            if role in {"sfx", "decorative", "watermark"} or not tts_include:
                if block_id:
                    forbidden_text_ids.append(block_id)

        image_event = _safe_text(
            evidence_packet.get("key_event")
            or evidence_packet.get("episodic_fact")
            or evidence_packet.get("visual_summary")
            or page_visual_reading.get("visual_summary")
            or page_visual_reading.get("visual_reading")
            or page_visual_reading.get("focus_point")
        )
        return {
            "frame_index": row_index,
            "frame_number": row_index + 1,
            "image_event": image_event,
            "scene": _safe_text(evidence_packet.get("scene") or page_visual_reading.get("setting")),
            "mood": _safe_text(evidence_packet.get("mood") or page_visual_reading.get("mood")),
            "text_blocks": text_blocks,
            "must_use": must_use[:4],
            "forbidden_text_ids": forbidden_text_ids[:12],
            "visible_characters": evidence_packet.get("characters_present")
            or page_visual_reading.get("characters_visible")
            or [],
            "do_not_add": [],
            "visual_only_action": _safe_text(evidence_packet.get("visual_only_action")),
            "continuity_context": continuity_context or {},
        }

    def _route_frame_text(
        self,
        *,
        frame_card: dict[str, Any],
        evidence_packet: dict[str, Any],
    ) -> dict[str, Any]:
        blocks = [
            block
            for block in frame_card.get("text_blocks", [])
            if isinstance(block, dict) and block.get("tts_include")
        ]
        weights = {"narration": 0, "dialogue": 0, "thought": 0, "system": 0, "sign": 0}
        counts = dict(weights)
        for block in blocks:
            role = _safe_text(block.get("type")).lower()
            if role not in weights:
                continue
            weight = int(block.get("narrative_weight") or 1)
            weights[role] += weight
            counts[role] += 1

        if not blocks:
            mode = "visual_led" if frame_card.get("visual_only_action") else "bridge"
            policy = "visual_context_only"
        elif counts["dialogue"] or counts["thought"]:
            mode = "thought_led" if counts["thought"] > counts["dialogue"] else "dialogue_led"
            policy = "quote_with_action"
        elif counts["narration"] and weights["narration"] >= max(
            weights["system"], weights["sign"], 1
        ):
            mode = "narration_led"
            policy = "preserve_verbatim"
        elif counts["system"]:
            mode = "system_led"
            policy = "system_announce"
        elif counts["sign"]:
            mode = "narration_led"
            policy = "light_tts_smoothing"
        else:
            mode = "mixed"
            policy = "light_tts_smoothing"

        must_use_ids = [
            _safe_text(block.get("block_id"))
            for block in blocks
            if _safe_text(block.get("block_id"))
            and _safe_text(block.get("text")) in set(frame_card.get("must_use", []))
        ][:4]
        return {
            "writing_mode": mode,
            "rewrite_policy": policy,
            "must_use_text_ids": must_use_ids,
            "must_use": frame_card.get("must_use", [])[:4],
            "forbidden_text_ids": frame_card.get("forbidden_text_ids", [])[:12],
            "quote_budget": 1 if mode in {"dialogue_led", "thought_led"} else 0,
            "speaker_policy": (
                "Thêm cue hành động ngắn trước quote."
                if mode in {"dialogue_led", "thought_led"}
                else "Không tự chế người nói."
            ),
            "continuity_hint": _safe_text(
                evidence_packet.get("continuity_hint") or frame_card.get("image_event")
            ),
        }

    def _composition_mode_for_route(self, text_route: dict[str, Any]) -> str:
        mode = _safe_text(text_route.get("writing_mode"))
        if mode in {"dialogue_led", "thought_led"}:
            return "narration_plus_quote"
        if mode in {"visual_led", "bridge"}:
            return "narration_only"
        if mode == "skip":
            return "silent_bridge"
        return "narration_only"

    def _validate_frame_grounding(
        self,
        *,
        narration_text: str,
        frame_card: dict[str, Any],
        text_route: dict[str, Any],
        identity_sheet: dict[str, Any],
    ) -> list[str]:
        text = _clean_narration_text(narration_text)
        errors: list[str] = []
        if not text:
            return ["empty_narration_text"]
        lower = text.lower()
        if "nhân vật" in lower:
            errors.append("forbidden_nhan_vat")
        for alias in identity_sheet.get("avoid_aliases", []):
            clean_alias = _safe_text(alias).lower()
            if clean_alias and clean_alias in lower:
                errors.append(f"forbidden_alias_{clean_alias}")
        focus_reference = (
            text_route.get("focus_reference")
            if isinstance(text_route.get("focus_reference"), dict)
            else (
                frame_card.get("focus_reference")
                if isinstance(frame_card.get("focus_reference"), dict)
                else {}
            )
        )
        required_label = _safe_text(focus_reference.get("required_label"))
        if required_label and required_label.lower() not in lower:
            errors.append("missing_locked_focus_reference")
        for forbidden in focus_reference.get("forbidden_refs", []) or []:
            clean_forbidden = _safe_text(forbidden).lower()
            if clean_forbidden and clean_forbidden in lower:
                errors.append("forbidden_locked_reference")
        must_use = [_safe_text(item) for item in text_route.get("must_use", []) if _safe_text(item)]
        if text_route.get("rewrite_policy") == "preserve_verbatim":
            for source in must_use[:2]:
                source_words = [
                    word.strip(" ,.!?:;\"'“”").lower()
                    for word in source.split()
                    if len(word.strip(" ,.!?:;\"'“”")) >= 4
                ]
                if source_words:
                    overlap = sum(1 for word in source_words if word in lower)
                    if overlap < max(1, min(3, len(source_words) // 3)):
                        errors.append("missing_required_frame_text")
                        break
        if not must_use and not _safe_text(frame_card.get("image_event")):
            errors.append("missing_frame_grounding")
        return sorted(set(errors))

    def _build_project_context_prompt(
        self,
        project_context: dict[str, Any],
        identity_sheet: dict[str, Any],
    ) -> dict[str, Any]:
        profile = project_context.get("story_profile") or {}
        manual_notes = [
            _safe_text(item.get("content"))
            for item in project_context.get("manual_notes", [])
            if isinstance(item, dict) and _safe_text(item.get("content"))
        ]
        lore_docs = [
            _safe_text(item.get("content"))
            for item in project_context.get("lore_docs", [])
            if isinstance(item, dict) and _safe_text(item.get("content"))
        ]
        return {
            "story": project_context.get("story") or {},
            "story_profile": profile,
            "manual_context": manual_notes[:12],
            "lore_context": lore_docs[:8],
            "identity_sheet": identity_sheet,
            "project_rules": [
                "Project context người dùng thiết lập là luật nền.",
                "Ảnh hiện tại và OCR là sự thật cứng của frame.",
                "RAG chỉ hỗ trợ nhớ, không được lấn át ảnh hiện tại.",
                "Không dùng từ nhân vật trong text đọc TTS.",
                _proper_name_translation_policy()["summary"],
            ],
            "proper_name_policy": _proper_name_translation_policy(),
        }

    def _frame_text_for_polish_context(self, rows: list[tuple[Any, ...]], frame_index: int) -> str:
        state = {}
        try:
            state = self.project_manager.get_frame_pipeline_state_by_row(frame_index) or {}
        except Exception:
            state = {}
        if isinstance(state, dict):
            text = _safe_text(
                state.get("final_narration_text")
                or state.get("narration_text")
                or state.get("caption")
            )
            if text:
                return text
        if 0 <= frame_index < len(rows):
            row = rows[frame_index]
            return _safe_text(row[2] if len(row) > 2 else "")
        return ""

    def _build_polish_neighbor_context(
        self,
        *,
        rows: list[tuple[Any, ...]],
        frame_index: int,
        before: int,
        after: int,
    ) -> dict[str, list[dict[str, Any]]]:
        previous: list[dict[str, Any]] = []
        next_items: list[dict[str, Any]] = []
        for idx in range(max(0, frame_index - before), frame_index):
            text = self._frame_text_for_polish_context(rows, idx)
            if text:
                previous.append({"frame_index": idx, "text": text})
        for idx in range(frame_index + 1, min(len(rows), frame_index + after + 1)):
            text = self._frame_text_for_polish_context(rows, idx)
            if text:
                next_items.append({"frame_index": idx, "text": text})
        return {"previous": previous[-before:], "next": next_items[:after]}

    @staticmethod
    def _simplify_polish_text_blocks(frame_card: dict[str, Any]) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        for block in frame_card.get("text_blocks", []) if isinstance(frame_card, dict) else []:
            if not isinstance(block, dict):
                continue
            text = _safe_text(block.get("text"))
            if not text:
                continue
            blocks.append(
                {
                    "text": text,
                    "type": _safe_text(block.get("type")),
                    "tts_include": bool(block.get("tts_include")),
                    "narrative_weight": int(block.get("narrative_weight") or 1),
                    "speaker": _safe_text(block.get("speaker")),
                }
            )
        return blocks[:8]

    def _build_polish_frame_item(
        self,
        *,
        result: dict[str, Any],
        rows: list[tuple[Any, ...]],
    ) -> dict[str, Any]:
        state = result.get("pipeline_state") or {}
        frame_card = state.get("frame_card") if isinstance(state.get("frame_card"), dict) else {}
        text_route = (
            state.get("text_story_router_decision")
            if isinstance(state.get("text_story_router_decision"), dict)
            else {}
        )
        frame_index = _safe_frame_index(result.get("row_index", -1))
        draft_text = _safe_text(
            state.get("draft_narration_text")
            or state.get("narration_text")
            or result.get("text")
            or self._frame_text_for_polish_context(rows, frame_index)
        )
        neighbor_context = self._build_polish_neighbor_context(
            rows=rows,
            frame_index=frame_index,
            before=2,
            after=2,
        )
        must_keep = [
            _safe_text(item)
            for item in (text_route.get("must_use") or frame_card.get("must_use") or [])
            if _safe_text(item)
        ][:4]
        return {
            "frame_index": frame_index,
            "frame_number": frame_index + 1,
            "draft_text": draft_text,
            "image_summary": _safe_text(frame_card.get("image_event")),
            "scene": _safe_text(frame_card.get("scene")),
            "mood": _safe_text(frame_card.get("mood")),
            "text_blocks": self._simplify_polish_text_blocks(frame_card),
            "text_route": {
                "writing_mode": _safe_text(text_route.get("writing_mode")),
                "rewrite_policy": _safe_text(text_route.get("rewrite_policy")),
                "continuity_hint": _safe_text(text_route.get("continuity_hint")),
                "quote_budget": text_route.get("quote_budget", 0),
                "focus_reference": text_route.get("focus_reference")
                or frame_card.get("focus_reference")
                or {},
                "character_reference_lock": text_route.get("character_reference_lock")
                or frame_card.get("character_reference_lock")
                or {},
            },
            "must_keep": must_keep,
            "character_reference_lock": state.get("character_reference_lock")
            or frame_card.get("character_reference_lock")
            or {},
            "focus_reference": state.get("focus_reference")
            or frame_card.get("focus_reference")
            or {},
            "forbidden_text_ids": frame_card.get("forbidden_text_ids", [])[:12],
            "visible_characters": frame_card.get("visible_characters") or [],
            "neighbor_context": neighbor_context,
            "validation_errors": state.get("validation_errors") or [],
        }

    def _polish_output_too_expanded(
        self,
        *,
        draft_text: str,
        final_text: str,
        must_keep: list[str],
    ) -> bool:
        draft = _safe_text(draft_text)
        final = _safe_text(final_text)
        if not draft or not final:
            return False
        protected = [_safe_text(item) for item in must_keep if _safe_text(item)]
        draft_desc = self._description_char_count(draft, protected) if protected else len(draft)
        final_desc = self._description_char_count(final, protected) if protected else len(final)
        allowance = max(18, int(max(1, draft_desc) * 0.35))
        if final_desc > draft_desc + allowance:
            return True
        draft_sentences = len([item for item in re.split(r"[.!?]+", draft) if _safe_text(item)])
        final_sentences = len([item for item in re.split(r"[.!?]+", final) if _safe_text(item)])
        return final_sentences > max(2, draft_sentences + 1)

    def _build_polish_chunk_context(
        self,
        *,
        frame_items: list[dict[str, Any]],
        rows: list[tuple[Any, ...]],
        project_context: dict[str, Any],
        identity_sheet: dict[str, Any],
    ) -> dict[str, Any]:
        indexes = sorted(
            index
            for index in (_safe_frame_index(item.get("frame_index", -1)) for item in frame_items)
            if index >= 0
        )
        if not indexes:
            return {}
        first_index = indexes[0]
        last_index = indexes[-1]
        previous_tail: list[dict[str, Any]] = []
        next_preview: list[dict[str, Any]] = []
        for idx in range(max(0, first_index - 6), first_index):
            text = self._frame_text_for_polish_context(rows, idx)
            if text:
                previous_tail.append({"frame_index": idx, "text": text})
        for idx in range(last_index + 1, min(len(rows), last_index + 7)):
            text = self._frame_text_for_polish_context(rows, idx)
            if text:
                next_preview.append({"frame_index": idx, "draft_text": text})

        profile = project_context.get("story_profile") or {}
        batch_brief = (
            project_context.get("batch_story_brief")
            if isinstance(project_context.get("batch_story_brief"), dict)
            else {}
        )
        scene_signals = [
            _safe_text(item.get("image_summary") or item.get("draft_text"))
            for item in frame_items
            if _safe_text(item.get("image_summary") or item.get("draft_text"))
        ][:12]
        return {
            "frame_range": {"start": first_index, "end": last_index, "count": len(frame_items)},
            "scene_brief": {
                "batch_story_brief": batch_brief,
                "scene_signals": scene_signals,
                "tone": _safe_text(profile.get("tone") or batch_brief.get("tone")),
                "style_guide": _safe_text(
                    profile.get("style_guide") or batch_brief.get("style_guide")
                ),
                "world_rules": _safe_text(
                    profile.get("world_rules") or batch_brief.get("world_rules")
                ),
            },
            "previous_tail": previous_tail[-6:],
            "next_preview": next_preview[:6],
            "naming_policy": {
                "safe_main_aliases": identity_sheet.get("safe_main_aliases") or [],
                "avoid_aliases": identity_sheet.get("avoid_aliases") or [],
                "reference_policy": identity_sheet.get("reference_policy") or "",
                "proper_name_policy": identity_sheet.get("proper_name_policy")
                or _proper_name_translation_policy(),
            },
            "tts_goal": (
                "Tao loi ke lien mach de TTS doc thanh video recap; moi frame la mot nhip ngan, "
                "dung frame hien tai va noi mem voi frame truoc/sau."
            ),
        }

    def _run_chapter_polish_editor(
        self,
        *,
        frame_items: list[dict[str, Any]],
        chunk_context: dict[str, Any],
        project_context: dict[str, Any],
        identity_sheet: dict[str, Any],
    ) -> list[dict[str, Any]]:
        if not frame_items or self._is_fast_preset():
            return []
        effective_chunk_context = dict(chunk_context or {})
        effective_chunk_context.setdefault(
            "naming_policy",
            {
                "safe_main_aliases": identity_sheet.get("safe_main_aliases") or [],
                "avoid_aliases": identity_sheet.get("avoid_aliases") or [],
                "reference_policy": identity_sheet.get("reference_policy") or "",
                "proper_name_policy": identity_sheet.get("proper_name_policy")
                or _proper_name_translation_policy(),
            },
        )
        payload = {
            "stage": "chapter_polish_editor",
            "project_context": self._build_project_context_prompt(project_context, identity_sheet),
            "chunk_context": effective_chunk_context,
            "description_budget_chars": (
                self._reviewer_description_budget_chars()
                if hasattr(self, "_reviewer_description_budget_chars")
                else 180
            ),
            "length_policy": {
                "budget_applies_to": "prompt_guidance_only_no_hard_truncate",
                "do_not_count": "must_keep / text_blocks / quoted dialogue from image",
            },
            "frames": frame_items,
            "rules": [
                "Mục tiêu cuối là final_text để TTS đọc thành video kể chuyện mượt.",
                "Chỉ làm mượt cách kể TTS, không đổi sự kiện từng frame.",
                "Không chuyển ý hoặc chi tiết của frame này sang frame khác.",
                "Không thêm tình tiết mới ngoài draft_text/frame_card/text_blocks.",
                "Độ dài chỉ là gợi ý để viết gọn, không được cắt cụt câu.",
                "Không cắt bỏ hoặc làm sai must_keep/text ảnh.",
                "Giữ nguyên frame_index trong output.",
                "Giữ keyword bắt buộc của từng frame.",
                "Chỉ copy-edit nhẹ; nếu draft đã ổn thì giữ nguyên.",
                "Không mở rộng final_text quá 35% phần lời kể do AI viết thêm.",
                "Không đổi focus_reference.required_label hoặc cách gọi đã khóa.",
                "Không dùng từ nhân vật, nhân vật chính, nam chính, nữ chính.",
                "Ưu tiên main, main nhà ta, hắn, hắn ta, thanh niên, cô ta, "
                "ông ta, ông lão, đối phương theo ngữ cảnh.",
                "Tên tiếng Anh/Latin phải giữ nguyên; không phiên âm kiểu Việt hóa âm đọc.",
                "Tên Trung/Hàn/Nhật/CJK phải chuyển Hán Việt sát nhất nếu context cho phép; "
                "dùng đúng tên Hán Việt đã có trong project/registry.",
                "Không dùng 'trung niên' như danh từ; dùng người đàn ông/cô gái/thanh niên.",
                "Mỗi final_text nên là 1 câu ngắn hoặc vừa, hợp đọc TTS.",
            ],
            "schema_output": {
                "frames": [
                    {
                        "frame_index": 0,
                        "final_text": "text đã polish nhưng vẫn đúng frame",
                    }
                ]
            },
        }
        data = self._chat_json(
            tool_name="chapter_writer",
            system=(
                "Bạn là editor lời kể truyện tranh cho video TTS. "
                "Bạn nhận một cụm frame dạng JSON và chỉnh final_text để khi đọc liên tục "
                "nghe mượt. Draft/frame_card/text_blocks là sự thật cứng của từng frame; "
                "project_context là luật nền. Độ dài chỉ là gợi ý để tránh lan man, "
                "không được cắt cụt câu hoặc cắt text ảnh bắt buộc giữ. "
                "Đây là bước copy-edit nhẹ, không phải viết lại chương. "
                "Giữ nguyên cách gọi trong focus_reference/character_reference_lock. "
                "Tuyệt đối không đổi sự kiện của từng frame, không chuyển ý giữa frame. "
                "Chỉ trả JSON duy nhất."
            ),
            user_payload=payload,
            temperature=0.18,
            max_tokens=2500,
        )
        raw_frames = data.get("frames") if isinstance(data, dict) else []
        if not isinstance(raw_frames, list):
            return []
        output: list[dict[str, Any]] = []
        allowed = {
            index
            for index in (_safe_frame_index(item.get("frame_index")) for item in frame_items)
            if index >= 0
        }
        for item in raw_frames:
            if not isinstance(item, dict):
                continue
            try:
                frame_index = int(item.get("frame_index"))
            except (TypeError, ValueError):
                continue
            raw_final_text = _safe_text(item.get("final_text"))
            final_text = _clean_narration_text(raw_final_text)
            if frame_index in allowed and final_text:
                output.append(
                    {
                        "frame_index": frame_index,
                        "final_text": final_text,
                        "raw_final_text": raw_final_text,
                    }
                )
        return output

    def _polish_batch_results(
        self,
        *,
        results: list[dict[str, Any]],
        project_context: dict[str, Any],
        identity_sheet: dict[str, Any],
        progress_callback=None,
        total_frames: int,
    ) -> list[dict[str, Any]]:
        completed = [
            result
            for result in results
            if _safe_text(result.get("status")) == "completed"
            and isinstance(result.get("pipeline_state"), dict)
        ]
        if not completed or self._is_fast_preset():
            return results

        rows = self.project_manager.get_project_data()
        by_index = {int(result.get("row_index", -1)): result for result in completed}
        chunk_size = self._safe_runtime_int(
            self.runtime.get("final_polish_chunk_size"),
            default=30,
            min_value=5,
            max_value=40,
        )
        for start in range(0, len(completed), chunk_size):
            chunk = completed[start : start + chunk_size]
            if progress_callback:
                progress_callback(
                    "Đang làm mượt lời kể theo cụm…",
                    90,
                    {
                        "phase": "running",
                        "stage": "chapter_polish_editor",
                        "current": min(start + len(chunk), len(completed)),
                        "total_frames": total_frames,
                    },
                )
            frame_items = [
                self._build_polish_frame_item(result=result, rows=rows)
                for result in chunk
                if _safe_frame_index(result.get("row_index", -1)) >= 0
            ]
            chunk_context = self._build_polish_chunk_context(
                frame_items=frame_items,
                rows=rows,
                project_context=project_context,
                identity_sheet=identity_sheet,
            )
            if not frame_items:
                continue
            try:
                polished = self._run_chapter_polish_editor(
                    frame_items=frame_items,
                    chunk_context=chunk_context,
                    project_context=project_context,
                    identity_sheet=identity_sheet,
                )
            except Exception as exc:
                self.logger.warning("chapter_polish_editor_failed error=%s", exc)
                continue

            source_by_index = {int(item["frame_index"]): item for item in frame_items}
            for item in polished:
                frame_index = int(item["frame_index"])
                result = by_index.get(frame_index)
                if not result:
                    continue
                state = result.get("pipeline_state") or {}
                source = source_by_index.get(frame_index) or {}
                final_text = _clean_narration_text(item.get("final_text"))
                raw_final_text = _safe_text(item.get("raw_final_text") or item.get("final_text"))
                draft_text = _safe_text(source.get("draft_text"))
                if not final_text or final_text == draft_text:
                    state["polish_status"] = "kept_draft_no_change"
                    self._mark_frame_state(frame_index, state)
                    continue
                if "nhân vật" in raw_final_text.lower():
                    state["polish_status"] = "kept_draft_grounding_failed"
                    state["polish_errors"] = ["forbidden_nhan_vat_raw_output"]
                    self._mark_frame_state(frame_index, state)
                    continue
                must_keep = [
                    _safe_text(item) for item in (source.get("must_keep") or []) if _safe_text(item)
                ]
                if self._polish_output_too_expanded(
                    draft_text=draft_text,
                    final_text=final_text,
                    must_keep=must_keep,
                ):
                    state["polish_status"] = "kept_draft_too_expanded"
                    state["polish_errors"] = ["polish_output_too_expanded"]
                    self._mark_frame_state(frame_index, state)
                    continue
                grounding_errors = self._validate_frame_grounding(
                    narration_text=final_text,
                    frame_card={
                        "image_event": source.get("image_summary"),
                        "must_use": source.get("must_keep") or [],
                    },
                    text_route={
                        **(source.get("text_route") or {}),
                        "must_use": source.get("must_keep") or [],
                    },
                    identity_sheet=identity_sheet,
                )
                hard_errors = [
                    error for error in grounding_errors if error != "missing_required_frame_text"
                ]
                if hard_errors:
                    state["polish_status"] = "kept_draft_grounding_failed"
                    state["polish_errors"] = hard_errors
                    self._mark_frame_state(frame_index, state)
                    continue
                state["final_narration_text"] = final_text
                state["narration_text"] = final_text
                state["caption"] = final_text
                state["polish_status"] = "polished"
                state["validation_errors"] = grounding_errors
                state["updated_at"] = _utc_now_if_available()
                self._update_row_text(frame_index, final_text)
                try:
                    self._store_chapter_line(
                        frame_index,
                        final_text,
                        state.get("working_state") or self._load_working_state(),
                        finalize=False,
                    )
                except Exception as exc:
                    self.logger.warning("chapter_line_polish_update_failed error=%s", exc)
                self._mark_frame_state(frame_index, state)
                result["text"] = final_text
                result["caption"] = final_text
                result["pipeline_state"] = state
                if progress_callback:
                    self._emit_frame_completed_progress(
                        progress_callback,
                        row_index=frame_index,
                        total=total_frames,
                        completed=len(completed),
                        failed=0,
                        skipped=0,
                        cancelled=0,
                        frame_result=result,
                    )
        return results


def _utc_now_if_available() -> str:
    try:
        from app_backend.services.story_agent._text_utils import _utc_now

        return _utc_now()
    except Exception:
        return ""
