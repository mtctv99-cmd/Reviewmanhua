from __future__ import annotations

import re
from typing import Any

from app_backend.services.story_agent._text_utils import (
    _clean_narration_text,
    _proper_name_translation_policy,
    _safe_confidence,
    _safe_text,
)


class NarrationMixin:
    """Final narration writer for the unified comic storytelling pipeline."""

    def _get_current_model_name(self) -> str:
        """Get current model name from runtime settings."""
        try:
            runtime = getattr(self, "runtime", {}) or {}
            return str(runtime.get("main_model") or "gpt-4o")
        except Exception:
            return "gpt-4o"

    @staticmethod
    def _validate_chapter_line(chapter_line: str) -> list[str]:
        """
        Validate chapter_line format.

        Args:
            chapter_line: Chapter line text to validate

        Returns:
            List of validation error messages (empty if valid)
        """
        errors = []

        if not chapter_line or not chapter_line.strip():
            errors.append("chapter_line_empty")
            return errors

        # Check word count (should be 5-40 words)
        words = chapter_line.split()
        if len(words) < 5:
            errors.append(f"chapter_line_too_short:{len(words)}_words")
        elif len(words) > 40:
            errors.append(f"chapter_line_too_long:{len(words)}_words")

        # Check punctuation (should end with . ! ?)
        if not chapter_line.rstrip().endswith((".", "!", "?")):
            errors.append("chapter_line_missing_punctuation")

        return errors

    def _reviewer_description_budget_chars(self) -> int:
        try:
            limit = int((getattr(self, "runtime", {}) or {}).get("reviewer_max_chars") or 180)
        except (TypeError, ValueError):
            limit = 180
        return max(40, min(320, int(limit)))

    @staticmethod
    def _unique_texts(values: list[Any]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for value in values:
            text = _safe_text(value)
            if not text:
                continue
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            out.append(text)
        return out

    def _required_extracted_texts(
        self,
        *,
        source: dict[str, Any] | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> list[str]:
        source = source if isinstance(source, dict) else {}
        evidence = evidence if isinstance(evidence, dict) else {}
        texts: list[Any] = []
        selected = source.get("selected_text_extracts")
        if isinstance(selected, list):
            texts.extend(selected)

        route = evidence.get("text_route") if isinstance(evidence.get("text_route"), dict) else {}
        must_use_route = route.get("must_use") if isinstance(route.get("must_use"), list) else []
        texts.extend(must_use_route)

        primary = (
            evidence.get("primary_dialogue")
            if isinstance(evidence.get("primary_dialogue"), dict)
            else {}
        )
        texts.append(primary.get("translated_text"))

        blocks = (
            evidence.get("classified_text_blocks")
            if isinstance(evidence.get("classified_text_blocks"), list)
            else []
        )
        binding = (
            evidence.get("text_binding") if isinstance(evidence.get("text_binding"), dict) else {}
        )
        must_use_ids = {
            _safe_text(item) for item in binding.get("must_use", []) if _safe_text(item)
        }
        for block in blocks:
            if not isinstance(block, dict):
                continue
            block_id = _safe_text(block.get("block_id"))
            if block_id in must_use_ids or block.get("tts_include"):
                texts.append(block.get("translated_text") or block.get("raw_text"))
        return self._unique_texts(texts)

    def _description_char_count(self, text: Any, protected_texts: list[str]) -> int:
        value = _safe_text(text)
        if not value:
            return 0
        remainder = value
        for protected in protected_texts:
            if not _safe_text(protected):
                continue
            remainder = re.sub(
                re.escape(_safe_text(protected)),
                " ",
                remainder,
                flags=re.IGNORECASE,
            )
        remainder = re.sub(r"[\"'“”‘’]+", " ", remainder)
        remainder = re.sub(r"\s+", " ", remainder).strip(" ,;:.!?")
        return len(remainder)

    def _normalize_story_narration_packet(
        self,
        packet: dict[str, Any] | None,
        enriched_evidence: dict[str, Any] | None,
    ) -> dict[str, Any]:
        source = packet if isinstance(packet, dict) else {}
        evidence = enriched_evidence if isinstance(enriched_evidence, dict) else {}
        narration = _clean_narration_text(
            source.get("narration_text")
            or source.get("text")
            or source.get("caption")
            or evidence.get("visual_only_action")
            or evidence.get("key_event")
            or evidence.get("visual_summary")
        )
        style_notes = _safe_text(source.get("style_notes"))
        protected_texts = self._required_extracted_texts(source=source, evidence=evidence)

        chapter_line = _clean_narration_text(source.get("chapter_line") or narration)
        if narration and not chapter_line:
            chapter_line = narration
        if chapter_line and chapter_line[-1] not in ".!?":
            chapter_line = f"{chapter_line}."

        episodic_fact = _clean_narration_text(
            source.get("episodic_fact") or chapter_line or narration
        )
        result = {
            "narration_text": narration,
            "composition_mode": _safe_text(
                source.get("composition_mode") or evidence.get("suggested_composition")
            )
            or "narration_only",
            "chapter_line": chapter_line,
            "episodic_fact": episodic_fact,
            "recap_intent": _safe_text(source.get("recap_intent")),
            "rhythm_actual": _safe_text(source.get("rhythm_actual")) or "short_impact",
            "selected_text_extracts": (
                source.get("selected_text_extracts")
                if isinstance(source.get("selected_text_extracts"), list)
                else protected_texts
            ),
            "character_reference_policy": _safe_text(source.get("character_reference_policy"))
            or "avoid_generic_character",
            "char_names_used": (
                source.get("char_names_used")
                if isinstance(source.get("char_names_used"), list)
                else []
            ),
            "tts_risk_flags": (
                source.get("tts_risk_flags")
                if isinstance(source.get("tts_risk_flags"), list)
                else []
            ),
            "style_notes": style_notes,
        }
        used_refs = source.get("used_character_refs")
        if isinstance(used_refs, dict):
            result["used_character_refs"] = {
                _safe_text(key): _safe_text(value)
                for key, value in used_refs.items()
                if _safe_text(key) and _safe_text(value)
            }
        for key in ("writing_mode", "rewrite_policy", "validation_errors"):
            if key in source:
                result[key] = source[key]
        return result

    def _validate_story_narration_packet(
        self,
        packet: dict[str, Any],
        story_context: dict[str, Any] | None,
        recent_narrations: list[str] | None,
    ) -> list[str]:
        errors: list[str] = []
        narration = _safe_text(packet.get("narration_text"))
        if not narration:
            errors.append("missing_narration_text")
            return errors
        if self._contains_cjk_or_hangul(narration):
            errors.append("contains_cjk_or_hangul")
        lowered = narration.lower()
        for forbidden in ("nhân vật chính", "nam chính", "nữ chính"):
            if forbidden in lowered:
                errors.append("generic_protagonist_reference")
                break
        context = story_context if isinstance(story_context, dict) else {}
        opener_blacklist = (
            context.get("opener_blacklist")
            if isinstance(context.get("opener_blacklist"), list)
            else []
        )
        for opener in opener_blacklist:
            if _safe_text(opener) and lowered.startswith(_safe_text(opener).lower()):
                errors.append("blacklisted_opener")
                break
        return errors

    @staticmethod
    def _non_human_focus_called_as_human(text: Any, enriched_evidence: dict[str, Any]) -> bool:
        value = _safe_text(text).lower()
        if not value:
            return False
        focus = enriched_evidence.get("focus_entity") if isinstance(enriched_evidence, dict) else {}
        if not isinstance(focus, dict):
            return False
        is_human = bool(focus.get("is_human_character")) or _safe_text(
            focus.get("entity_type")
        ).lower() in {"human", "person", "character"}
        if is_human:
            return False
        human_terms = ("main nhà ta", "thanh niên", "anh ta", "cô ta", "hắn ta", "ông ta")
        if not any(term in value for term in human_terms):
            return False
        label = _safe_text(focus.get("label")).lower()
        return not bool(label and label in value)

    @staticmethod
    def _only_soft_narration_style_errors(errors: list[str]) -> bool:
        soft = {"missing_story_action_beat", "soft_style_warning"}
        return all(error in soft for error in errors)

    def _validate_fidelity_by_policy(
        self,
        narration_text: str,
        enriched_evidence: dict[str, Any],
        text_route: dict[str, Any] | None = None,
    ) -> list[str]:
        errors: list[str] = []
        route = text_route if isinstance(text_route, dict) else {}
        policy = _safe_text(route.get("rewrite_policy"))
        must_use = (
            route.get("must_use_text") if isinstance(route.get("must_use_text"), list) else []
        )
        if not must_use and isinstance(route.get("must_use"), list):
            must_use = route.get("must_use") or []
        folded = _safe_text(narration_text).lower()
        if policy in {"quote_exact", "preserve"}:
            missing = [
                _safe_text(item)
                for item in must_use
                if _safe_text(item) and _safe_text(item).lower() not in folded
            ]
            if missing:
                errors.append("missing_required_text")
        if self._non_human_focus_called_as_human(narration_text, enriched_evidence):
            errors.append("non_human_focus_called_as_human")
        return errors

    def _load_recent_chapter_lines_for_prompt(self) -> list[dict[str, Any]]:
        if hasattr(self, "_load_chapter_lines"):
            try:
                lines = self._load_chapter_lines()
                if isinstance(lines, list):
                    return [item for item in lines[-5:] if isinstance(item, dict)]
            except Exception:
                return []
        return []

    def _composition_mode_for_writer(
        self, enriched_evidence: dict[str, Any], text_route: dict[str, Any]
    ) -> str:
        if hasattr(self, "_composition_mode_for_route"):
            return self._composition_mode_for_route(text_route)
        if enriched_evidence.get("primary_dialogue"):
            return "dialogue_blend"
        return "narration_only"

    def _run_story_narration_writer(
        self,
        *,
        enriched_evidence: dict[str, Any],
        story_name: str,
        frame_index: int,
        total_frames: int,
        story_context: dict[str, Any],
        working_state: dict[str, Any],
        recent_narrations: list[str],
        retrieved_docs: list[dict[str, Any]],
        project_context: dict[str, Any] | None = None,
        identity_sheet: dict[str, Any] | None = None,
        frame_card: dict[str, Any] | None = None,
        text_route: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        project_context = project_context if isinstance(project_context, dict) else {}
        identity_sheet = identity_sheet if isinstance(identity_sheet, dict) else {}
        frame_card = frame_card if isinstance(frame_card, dict) else {}
        text_route = text_route if isinstance(text_route, dict) else {}

        observer_data = (
            enriched_evidence.get("raw_observer_data")
            if isinstance(enriched_evidence.get("raw_observer_data"), dict)
            else {}
        )
        grouped_text = (
            enriched_evidence.get("classified_text_blocks")
            if isinstance(enriched_evidence.get("classified_text_blocks"), list)
            else []
        )
        writing_mode = _safe_text(text_route.get("writing_mode")) or "visual_led"
        rewrite_policy = _safe_text(text_route.get("rewrite_policy")) or "smooth_for_tts"
        composition_mode = self._composition_mode_for_writer(enriched_evidence, text_route)
        recent_chapter_lines = self._load_recent_chapter_lines_for_prompt()
        project_prompt = (
            self._build_project_context_prompt(project_context, identity_sheet)
            if hasattr(self, "_build_project_context_prompt")
            else project_context
        )
        required_text_extracts = self._required_extracted_texts(
            source={},
            evidence={**enriched_evidence, "text_route": text_route},
        )
        description_budget_chars = self._reviewer_description_budget_chars()

        payload = {
            "stage": "story_narrator",
            "frame_info": f"Frame {frame_index + 1}/{total_frames}",
            "project_context": project_prompt,
            "frame_card": frame_card,
            "character_reference_lock": frame_card.get("character_reference_lock") or {},
            "focus_reference": frame_card.get("focus_reference") or {},
            "frame_continuity": frame_card.get("continuity_context") or {},
            "text_route": text_route,
            "writing_mode": writing_mode,
            "rewrite_policy": rewrite_policy,
            "story_state": working_state if isinstance(working_state, dict) else {},
            "observer_analysis": observer_data,
            "classified_text": grouped_text,
            "visual_only_action": _safe_text(enriched_evidence.get("visual_only_action")),
            "scene_mood": _safe_text(enriched_evidence.get("mood")),
            "recent_context": recent_narrations[-5:] if recent_narrations else [],
            "chapter_lines": recent_chapter_lines,
            "chapter_script_tail": " ".join(
                _safe_text(item.get("text")) for item in recent_chapter_lines
            ),
            "lore_rag": retrieved_docs[:3] if retrieved_docs else [],
            "proper_name_policy": _proper_name_translation_policy(),
            "description_budget_chars": description_budget_chars,
            "required_text_extracts": required_text_extracts,
            "continuity_instruction": (
                "Viết câu hiện tại như nhịp nối trực tiếp sau recent_context/chapter_lines; "
                "chỉ dùng sự thật của frame_card hiện tại. Tránh tóm tắt lùi, "
                "tránh giới thiệu lại, "
                "tránh gọi chung là nhân vật; bắt buộc dùng focus_reference.required_label "
                "khi focus_reference có giá trị. Nếu character_reference_lock đã khóa "
                "cách gọi cho char_id thì không được tự đổi ông ta/hắn ta/lão ta qua lại. "
                "Không dùng 'trung niên' như danh từ; hãy dùng người đàn ông, cô gái, "
                "thanh niên, ông lão hoặc tên riêng nếu biết chắc. "
                "Tên tiếng Anh/Latin giữ nguyên, tên Trung/Hàn/Nhật/CJK "
                "chuyển Hán Việt sát nhất theo project/context, không phiên âm kiểu âm đọc. "
                "Nếu frame_continuity có previous_frame_texts thì câu mới phải nối được "
                "với các câu đó "
                "khi đọc thành video."
            ),
            "reference_rules": [
                "Nếu focus_reference.required_label có giá trị, narration_text phải dùng đúng cụm đó.",
                "Nếu biết tên chắc trong lock thì gọi tên, không thay bằng đại từ.",
                "Nếu chưa biết tên thì dùng short_label đã khóa sau lần định danh đầu.",
                "Không dùng đại từ bị liệt kê trong forbidden_refs cho cùng char_id.",
                "Không viết 'trung niên mặc áo...' mà viết 'người đàn ông áo...' hoặc 'người đàn ông mặc áo...'.",
                "Có thể dùng móc nối ngắn như 'thấy vậy', 'lúc này', 'chưa dừng lại' nếu đúng mạch.",
            ],
            "writing_strategy": {
                "narration_led": "Giữ gần nguyên văn dẫn truyện, chỉ smooth cho TTS.",
                "dialogue_led": "Thêm cue hành động và trích dẫn thoại nguyên văn.",
                "thought_led": "Viết như nội tâm và giữ quote hoặc suy nghĩ gốc.",
                "system_led": "Viết kiểu thông báo gấp gáp hoặc lạnh lùng.",
                "visual_led": "Mô tả hành động ngắn gọn từ cảnh.",
                "bridge": "Nối nhịp ngắn, không thêm sự kiện mới.",
                "mixed": "Kết hợp các loại text tự nhiên.",
            }.get(writing_mode, "Kết hợp tự nhiên theo text_route."),
            "schema_output": {
                "narration_text": "Câu kể chuyện cuối cùng, TTS-ready",
                "composition_mode": composition_mode,
                "chapter_line": "Câu này để nối chapter, thường giống narration_text",
                "episodic_fact": "fact ngắn đúng frame để lưu RAG",
                "selected_text_extracts": "Các đoạn text ảnh đã giữ trong narration_text",
                "used_character_refs": {"char_id": "cụm gọi đã dùng"},
            },
        }

        max_attempts = (
            self._quality_retry_attempts() if hasattr(self, "_quality_retry_attempts") else 1
        )
        max_attempts = max(1, min(3, int(max_attempts)))
        last_packet: dict[str, Any] | None = None
        last_errors: list[str] = []
        system = (
            "Bạn là agent kể truyện manhwa/comic cho video ngắn. "
            "Không tự phân loại lại text; tuân thủ text_route và frame_card. "
            "Độ dài trong AI settings chỉ là gợi ý để viết gọn, tuyệt đối không cắt cụt câu. "
            "Không dùng cụm 'nhân vật' để gọi người trong truyện. "
            "Nếu payload có focus_reference.required_label thì phải dùng đúng cụm đó. "
            "Không tự đổi cách gọi đã khóa trong character_reference_lock. "
            "Không dùng 'trung niên' như danh từ để gọi người. "
            "Tên tiếng Anh/Latin giữ nguyên; tên không phải tiếng Anh chuyển Hán Việt sát nhất."
        )
        for attempt in range(1, max_attempts + 1):
            attempt_payload = dict(payload)
            if last_errors:
                attempt_payload["repair_errors"] = last_errors
            raw = self._chat_json(
                tool_name="story_narration_writer",
                system=system,
                user_payload=attempt_payload,
                temperature=0.35 if attempt == 1 else 0.15,
                max_tokens=520,
                allow_fallback=True,
            )
            packet = self._normalize_story_narration_packet(raw, enriched_evidence)
            packet["writing_mode"] = writing_mode
            packet["rewrite_policy"] = rewrite_policy
            validation_errors = self._validate_story_narration_packet(
                packet, story_context, recent_narrations
            )
            validation_errors.extend(
                self._validate_fidelity_by_policy(
                    packet.get("narration_text", ""), enriched_evidence, text_route
                )
            )
            packet["validation_errors"] = validation_errors
            last_packet = packet
            last_errors = validation_errors
            if not validation_errors or self._only_soft_narration_style_errors(validation_errors):
                return packet

        if last_packet is None:
            last_packet = self._normalize_story_narration_packet({}, enriched_evidence)
            last_packet["validation_errors"] = ["empty_writer_result"]
        return last_packet

    def _run_comic_text_final_writer(
        self,
        *,
        frame_index: int,
        total_frames: int,
        vision_packet: dict[str, Any],
        previous_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ocr_blocks = (
            vision_packet.get("ocr_blocks")
            if isinstance(vision_packet.get("ocr_blocks"), list)
            else []
        )
        ocr_payload = [
            {
                "text": _safe_text(block.get("translated_text") or block.get("raw_text")),
                "raw_text": _safe_text(block.get("raw_text")),
                "type": _safe_text(block.get("type") or "other"),
                "speaker_hint": _safe_text(block.get("speaker_hint")),
                "tone": _safe_text(block.get("tone")),
                "importance": _safe_text(block.get("importance") or "medium"),
                "writer_strategy": _safe_text(block.get("writer_strategy")),
                "confidence": block.get("confidence", 0.0),
                "order": block.get("order", index + 1),
            }
            for index, block in enumerate(ocr_blocks)
            if isinstance(block, dict)
            and _safe_text(block.get("translated_text") or block.get("raw_text"))
        ]
        system = (
            "Bạn là biên tập viên lời kể video truyện manhua tiếng Việt cho TTS. "
            "Output cuối phải nghe như người kể chuyện tự nhiên, không phải log kỹ thuật. "
            "Hòa OCR vào lời kể theo vai trò text: dialogue đọc như thoại, thought như nội tâm, "
            "narration_box như mốc dẫn chuyện, system như thông báo hệ thống, sfx thành âm thanh/hành động, "
            "skill_name làm nổi bật tên chiêu, sign_ui làm bối cảnh. "
            "Giữ xưng hô nhất quán theo previous_state; tu tiên/huyền huyễn ưu tiên ta/ngươi, tiền bối, sư phụ, đạo hữu. "
            "Không viết các nhãn OCR, Kể, Nối, [F], khung hình, trong ảnh vào text_tts."
        )
        payload = {
            "frame": frame_index + 1,
            "total_frames": total_frames,
            "visual_summary": _safe_text(vision_packet.get("visual_summary")),
            "ocr_blocks_sorted": ocr_payload,
            "previous_state": previous_state if isinstance(previous_state, dict) else {},
            "writer_strategy_by_type": {
                "dialogue": "Đưa vào như lời thoại có người nói hoặc giọng vang lên.",
                "thought": "Đưa vào như nội tâm hoặc kể gián tiếp.",
                "narration_box": "Giữ nội dung chính như mốc dẫn chuyện, nối nhẹ nếu cần.",
                "system": "Đọc như thông báo hệ thống/bảng trạng thái.",
                "sfx": "Chuyển thành âm thanh/hành động, không lạm dụng quote.",
                "skill_name": "Nhấn như tên chiêu/kỹ năng.",
                "sign_ui": "Dùng làm bối cảnh, không đọc khô nếu không cần.",
            },
            "constraints": {
                "language": "vi",
                "text_tts_sentences": "2-4 câu ngắn, giàu nhịp kể",
                "must_use_important_ocr": "Dùng đủ OCR high/medium importance; tối thiểu 1 quote nếu frame có chữ.",
                "tts_style": "lời kể video truyện lôi cuốn, tự nhiên, không dài dòng",
                "forbidden_text_tts_tokens": [
                    "[F",
                    "Kể:",
                    "OCR:",
                    "Nối:",
                    "khung hình",
                    "trong ảnh",
                    "text",
                ],
            },
            "schema_output": {
                "text_tts": "Đoạn đọc TTS tự nhiên, hòa OCR vào thoại/nội tâm/hệ thống; không có nhãn kỹ thuật.",
                "used_ocr_quotes": ["Các câu OCR tiếng Việt đã dùng trong text_tts."],
                "text_roles": [
                    {
                        "text": "OCR đã dùng",
                        "type": "dialogue|thought|narration_box|system|sfx|skill_name|sign_ui|other",
                        "speaker": "speaker id/hint nếu có",
                        "rendered_as": "spoken_dialogue|inner_thought|narration_cue|system_notice|action_sound|skill_call|setting_context",
                    }
                ],
                "character_updates": [
                    {
                        "id": "character id tạm nếu có",
                        "name": "tên/cách gọi ổn định",
                        "narrator_ref_used": "cách gọi đã dùng trong text_tts",
                        "speech_style": "phong cách nói/xưng hô",
                    }
                ],
                "updated_state": {
                    "characters": {},
                    "relationships": [],
                    "setting": "",
                    "last_event": "",
                    "tension": "low|medium|high",
                    "pronoun_memory": {},
                },
                "flags": [],
            },
        }
        raw = self._chat_json(
            tool_name="story_narration_writer",
            system=system,
            user_payload=payload,
            temperature=0.3,
            max_tokens=1000,
            allow_fallback=True,
        )
        quotes = raw.get("used_ocr_quotes") or raw.get("ocr_quotes")
        normalized_quotes = self._unique_texts(quotes if isinstance(quotes, list) else [])
        if not normalized_quotes:
            normalized_quotes = self._unique_texts([item.get("text") for item in ocr_payload])
        text_tts = _clean_narration_text(
            raw.get("text_tts") or raw.get("narration") or raw.get("narration_text")
        )
        if not text_tts:
            text_tts = self._compose_comic_text_tts(
                narration=vision_packet.get("visual_summary"),
                ocr_quotes=normalized_quotes,
                text_roles=[],
            )
        flags = raw.get("flags") if isinstance(raw.get("flags"), list) else []
        text_roles = raw.get("text_roles") if isinstance(raw.get("text_roles"), list) else []
        character_updates = (
            raw.get("character_updates") if isinstance(raw.get("character_updates"), list) else []
        )
        return {
            "text_tts": text_tts,
            "used_ocr_quotes": normalized_quotes,
            "text_roles": [item for item in text_roles if isinstance(item, dict)],
            "character_updates": [item for item in character_updates if isinstance(item, dict)],
            "updated_state": (
                raw.get("updated_state") if isinstance(raw.get("updated_state"), dict) else {}
            ),
            "flags": [_safe_text(item) for item in flags if _safe_text(item)],
            "raw_response": raw,
        }

    def _compose_comic_text_tts(
        self,
        *,
        narration: Any,
        ocr_quotes: Any,
        text_roles: Any = None,
    ) -> str:
        clean_narration = (
            _clean_narration_text(narration) or "Diễn biến câu chuyện tiếp tục trở nên đáng chú ý."
        )
        quotes_source = ocr_quotes if isinstance(ocr_quotes, list) else []
        quotes = self._unique_texts([_safe_text(item) for item in quotes_source])
        if not quotes:
            quotes = ["Không đọc rõ chữ trong frame này."]
        role_items = text_roles if isinstance(text_roles, list) else []
        rendered: list[str] = []
        for index, quote in enumerate(quotes):
            role = (
                role_items[index]
                if index < len(role_items) and isinstance(role_items[index], dict)
                else {}
            )
            role_type = _safe_text(role.get("type") or "dialogue")
            speaker = _safe_text(role.get("speaker") or role.get("speaker_hint"))
            if role_type == "system":
                rendered.append(f"Một thông báo hệ thống vang lên: “{quote}”")
            elif role_type == "thought":
                rendered.append(f"Trong lòng nhân vật thoáng hiện lên ý nghĩ: “{quote}”")
            elif role_type == "sfx":
                rendered.append(f"Âm thanh “{quote}” bất ngờ vang lên, kéo căng bầu không khí")
            elif speaker:
                rendered.append(f"{speaker} cất giọng: “{quote}”")
            else:
                rendered.append(f"Một giọng nói vang lên: “{quote}”")
        return re.sub(r"\s+", " ", f"{clean_narration} {' '.join(rendered)}").strip()

    # ------------------------------------------------------------------
    # T5: Role-aware fallback composition
    # ------------------------------------------------------------------

    def _compose_text_by_role(
        self,
        *,
        frame_role: str,
        evidence_packet: dict[str, Any],
        context_packet: dict[str, Any],
        recent_narrations: list[str],
        opener_history: list[str],
    ) -> str:
        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        if not isinstance(ocr_blocks, list):
            ocr_blocks = []

        must_include = context_packet.get("must_include") or []
        if not isinstance(must_include, list):
            must_include = []

        visual_event = _safe_text(
            evidence_packet.get("visual_event")
            or evidence_packet.get("key_event", "")
        )
        scene_raw = evidence_packet.get("scene", {})
        setting = _safe_text(
            scene_raw.get("setting", "")
            if isinstance(scene_raw, dict)
            else scene_raw
        )

        if frame_role == "dialogue":
            return self._compose_dialogue_role(
                must_include, ocr_blocks, visual_event
            )
        if frame_role == "action":
            return self._compose_action_role(
                visual_event, setting, ocr_blocks
            )
        if frame_role == "bridge":
            return self._compose_bridge_role(
                visual_event, setting, recent_narrations
            )
        if frame_role == "reveal":
            return self._compose_reveal_role(visual_event, setting, ocr_blocks)
        if frame_role == "silence":
            return self._compose_silence_role(visual_event, setting)
        if frame_role == "system":
            return self._compose_system_role(ocr_blocks)
        if frame_role == "transition":
            return self._compose_transition_role(
                visual_event, setting, evidence_packet
            )
        if frame_role == "reaction":
            return self._compose_reaction_role(
                visual_event, evidence_packet, setting
            )
        return self._compose_action_role(visual_event, setting, ocr_blocks)

    def _compose_dialogue_role(
        self,
        must_include: list[str],
        ocr_blocks: list[dict[str, Any]],
        visual_event: str,
    ) -> str:
        quote = ""
        for item in must_include:
            clean = _safe_text(item)
            if clean:
                quote = clean
                break
        if not quote:
            for block in ocr_blocks:
                if not isinstance(block, dict):
                    continue
                btype = _safe_text(block.get("type", "")).lower()
                if btype == "dialogue":
                    quote = _safe_text(
                        block.get("translated_text")
                        or block.get("raw_text", "")
                    )
                    if quote:
                        break

        if not quote:
            if visual_event:
                return f"{visual_event[:100]}."
            return "Một cuộc đối thoại diễn ra."

        speaker = ""
        for block in ocr_blocks:
            if not isinstance(block, dict):
                continue
            translated = _safe_text(block.get("translated_text", ""))
            if translated == quote or _safe_text(block.get("raw_text", "")) == quote:
                speaker = _safe_text(block.get("speaker_hint", ""))
                break
        if speaker:
            action_cue = self._action_cue_by_tone(
                _safe_text(
                    next(
                        (
                            b.get("tone", "")
                            for b in ocr_blocks
                            if isinstance(b, dict)
                        ),
                        "",
                    )
                )
            )
            return f"{speaker} cất giọng: “{quote}”"
        action_cue = self._action_cue_by_tone(
            _safe_text(
                next(
                    (
                        b.get("tone", "")
                        for b in ocr_blocks
                        if isinstance(b, dict)
                    ),
                    "",
                )
            )
        )
        return f"{action_cue}“{quote}”"

    def _compose_action_role(
        self,
        visual_event: str,
        setting: str,
        ocr_blocks: list[dict[str, Any]],
    ) -> str:
        if visual_event:
            return visual_event[:150] + "."
        if setting:
            return f"{setting}: diễn biến tiếp tục."
        return "Câu chuyện tiếp tục với những diễn biến mới."

    def _compose_bridge_role(
        self,
        visual_event: str,
        setting: str,
        recent_narrations: list[str],
    ) -> str:
        if setting:
            return f"Trong khi đó, {setting.lower()}."
        if visual_event:
            return f"Sau đó, {visual_event[:80].lower()}."
        last = recent_narrations[-1] if recent_narrations else ""
        if last:
            return f"Sau đó, câu chuyện tiếp diễn."
        return "Mạch truyện chuyển sang một diễn biến mới."

    def _compose_reveal_role(
        self,
        visual_event: str,
        setting: str,
        ocr_blocks: list[dict[str, Any]],
    ) -> str:
        if visual_event:
            return f"Bất ngờ, {visual_event[:150].lower()}."
        for block in ocr_blocks:
            if not isinstance(block, dict):
                continue
            text = _safe_text(
                block.get("translated_text") or block.get("raw_text", "")
            )
            if text:
                return f"Một sự thật bất ngờ hé lộ: {text[:120]}"
        return "Một thông tin quan trọng vừa được tiết lộ."

    def _compose_silence_role(
        self, visual_event: str, setting: str
    ) -> str:
        if not visual_event and not setting:
            return ""
        if setting:
            return f"{setting}."
        return f"{visual_event[:60]}." if visual_event else ""

    def _compose_system_role(
        self, ocr_blocks: list[dict[str, Any]]
    ) -> str:
        for block in ocr_blocks:
            if not isinstance(block, dict):
                continue
            btype = _safe_text(block.get("type", "")).lower()
            if btype == "system":
                text = _safe_text(
                    block.get("translated_text") or block.get("raw_text", "")
                )
                if text:
                    return f"Hệ thống thông báo: {text[:120]}"
        return "Hệ thống hiện ra thông báo."

    def _compose_transition_role(
        self,
        visual_event: str,
        setting: str,
        evidence_packet: dict[str, Any],
    ) -> str:
        scene_delta = evidence_packet.get("scene_delta") or {}
        if isinstance(scene_delta, dict):
            if scene_delta.get("time_jump"):
                if setting:
                    return f"Thời gian trôi qua, khung cảnh chuyển sang {setting.lower()}."
                return "Một khoảng thời gian trôi qua."
            if scene_delta.get("location_shift"):
                if setting:
                    return f"Địa điểm thay đổi: {setting.lower()}."
                return "Không gian chuyển đổi."
        if setting:
            return f"Khung cảnh chuyển sang {setting.lower()}."
        return "Bối cảnh thay đổi."

    def _compose_reaction_role(
        self,
        visual_event: str,
        evidence_packet: dict[str, Any],
        setting: str,
    ) -> str:
        characters_visible = evidence_packet.get("characters_visible") or []
        if isinstance(characters_visible, list):
            for char_data in characters_visible:
                if not isinstance(char_data, dict):
                    continue
                emotion = _safe_text(char_data.get("emotion", "")).lower()
                name = _safe_text(
                    char_data.get("display_hint")
                    or char_data.get("matched_character_id", "")
                )
                if emotion and name:
                    emotion_vn = self._map_emotion(emotion)
                    return f"{name} {emotion_vn}."
                if emotion:
                    emotion_vn = self._map_emotion(emotion)
                    return f"Nhân vật {emotion_vn}."
        if visual_event:
            return f"Trước cảnh này, {visual_event[:100].lower()}."
        return "Phản ứng đầy cảm xúc."

    @staticmethod
    def _map_emotion(emotion: str) -> str:
        mapping = {
            "shock": "sốc",
            "fear": "sợ hãi",
            "anger": "tức giận",
            "rage": "phẫn nộ",
            "sad": "buồn bã",
            "grief": "đau khổ",
            "surprise": "ngạc nhiên",
            "determined": "quyết tâm",
            "happy": "vui mừng",
            "calm": "bình thản",
        }
        return mapping.get(emotion.lower(), emotion)

    @staticmethod
    def _action_cue_by_tone(tone: str) -> str:
        tone_lower = tone.lower()
        if "đe dọa" in tone_lower or "đe doa" in tone_lower:
            return "Giọng lạnh lùng cất lên: "
        if "hoảng" in tone_lower:
            return "Tiếng kêu vang lên: "
        if "bình thản" in tone_lower or "bình thân" in tone_lower:
            return "Một câu nói nhẹ nhàng: "
        if "tức" in tone_lower or "giận" in tone_lower:
            return "Giọng đầy phẫn nộ: "
        if "vui" in tone_lower:
            return "Giọng phấn khởi: "
        return "Một giọng nói cất lên: "

    # ------------------------------------------------------------------
    # T4: Context-enriched Writer call
    # ------------------------------------------------------------------

    def _run_writer_with_context(
        self,
        *,
        frame_index: int,
        total_frames: int,
        evidence_packet: dict[str, Any],
        context_packet: dict[str, Any],
        retrieved_docs: list[dict[str, Any]],
        recent_narrations: list[str],
        opener_history: list[str],
        character_registry: dict[str, Any],
    ) -> dict[str, Any]:
        frame_role = _safe_text(context_packet.get("frame_role", "action"))
        tempo = _safe_text(context_packet.get("tempo", "medium"))
        must_include = context_packet.get("must_include") or []
        must_avoid = context_packet.get("must_avoid") or []
        continuity_line = _safe_text(context_packet.get("continuity_line", ""))
        char_ref_lock = context_packet.get("character_reference_lock") or {}
        resolved_chars = context_packet.get("resolved_characters") or []
        narrative_pressure = _safe_text(
            context_packet.get("narrative_pressure", "medium")
        )
        energy_target = _safe_text(context_packet.get("energy_target", "hold"))
        target_shape = context_packet.get("target_text_shape") or {}
        composition_mode = _safe_text(
            context_packet.get("composition_mode", "narration_only")
        )
        focus_subject = _safe_text(context_packet.get("focus_subject", ""))
        avoid_absolute = context_packet.get("avoid_absolute_claims", False)

        max_chars = int(target_shape.get("max_chars_soft", 150))

        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        if not isinstance(ocr_blocks, list):
            ocr_blocks = []
        ocr_payload = [
            {
                "text": _safe_text(
                    block.get("translated_text") or block.get("raw_text")
                ),
                "raw_text": _safe_text(block.get("raw_text")),
                "type": _safe_text(block.get("type") or "other"),
                "speaker_hint": _safe_text(block.get("speaker_hint")),
                "tone": _safe_text(block.get("tone")),
                "importance": _safe_text(block.get("importance") or "medium"),
                "confidence": block.get("confidence", 0.0),
                "order": block.get("order", index + 1),
            }
            for index, block in enumerate(ocr_blocks)
            if isinstance(block, dict)
            and _safe_text(block.get("translated_text") or block.get("raw_text"))
        ]

        system = (
            "Bạn là biên tập viên lời kể video truyện tranh cho TTS. "
            "Output cuối phải nghe như người kể chuyện tự nhiên, không phải log kỹ thuật. "
            "KHÔNG viết các nhãn: OCR, Frame, [F, khung hình, trong ảnh, text, nhân vật chính, nam chính, nữ chính. "
        )

        char_ref_lock_clean = {}
        for cid, lock in char_ref_lock.items():
            if isinstance(lock, dict):
                char_ref_lock_clean[cid] = {
                    "display_name": _safe_text(lock.get("display_name")),
                    "narrator_ref": _safe_text(lock.get("narrator_ref")),
                    "pronoun": _safe_text(lock.get("pronoun")),
                    "usage_rule": _safe_text(lock.get("usage_rule", "describe_only")),
                    "first_label": _safe_text(lock.get("first_label")),
                    "short_label": _safe_text(lock.get("short_label")),
                    "forbidden_refs": [
                        _safe_text(r)
                        for r in (lock.get("forbidden_refs") or [])
                        if _safe_text(r)
                    ],
                }

        resolved_refs = []
        for c in resolved_chars:
            if not isinstance(c, dict):
                continue
            resolved_refs.append(
                {
                    "character_id": _safe_text(c.get("character_id")),
                    "narrator_ref": _safe_text(c.get("narrator_ref")),
                    "usage_rule": _safe_text(c.get("usage_rule", "describe_only")),
                    "first_label": _safe_text(c.get("first_label")),
                    "short_label": _safe_text(c.get("short_label")),
                }
            )

        pressure_instruction = ""
        if narrative_pressure == "peak":
            pressure_instruction = "Đây là cao trào: viết câu ngắn dồn dập, tối đa 210 ký tự."
        elif narrative_pressure == "high":
            pressure_instruction = "Căng thẳng đang lên cao: giữ nhịp nhanh."
        elif narrative_pressure == "low":
            pressure_instruction = "Nhịp chậm: câu nhẹ nhàng, không quá gấp."

        energy_instruction = ""
        if energy_target == "spike":
            energy_instruction = "Tạo đột biến cảm xúc với câu ngắn mạnh."
        elif energy_target == "release":
            energy_instruction = "Thả lỏng nhịp: câu ngắn, nhẹ nhàng."
        elif energy_target == "fall":
            energy_instruction = "Giảm dần cường độ, chuẩn bị cho nhịp tiếp."

        continuity_instruction = ""
        if continuity_line:
            continuity_instruction = f"Mạch nối: {continuity_line}. Hãy bám vào mạch này."

        if focus_subject:
            continuity_instruction += f" Tập trung vào {focus_subject}."

        payload = {
            "stage": "context_engine_writer",
            "frame_index": frame_index + 1,
            "total_frames": total_frames,
            "frame_role": frame_role,
            "tempo": tempo,
            "composition_mode": composition_mode,
            "max_chars": max_chars,
            "must_include": must_include[:6],
            "must_avoid": must_avoid[:6],
            "continuity_instruction": continuity_instruction,
            "narrative_pressure": narrative_pressure,
            "pressure_instruction": pressure_instruction,
            "energy_instruction": energy_instruction,
            "avoid_absolute_claims": avoid_absolute,
            "character_reference_lock": char_ref_lock_clean,
            "resolved_characters": resolved_refs[:6],
            "focus_subject": focus_subject,
            "visual_event": _safe_text(
                evidence_packet.get("visual_event")
                or evidence_packet.get("key_event", "")
            ),
            "scene": _safe_text(
                evidence_packet.get("scene", {}).get("setting", "")
                if isinstance(evidence_packet.get("scene"), dict)
                else evidence_packet.get("scene", "")
            ),
            "ocr_blocks": ocr_payload,
            "recent_narrations": recent_narrations[-5:] if recent_narrations else [],
            "opener_history": opener_history[-6:] if opener_history else [],
            "retrieved_docs": retrieved_docs[:3] if retrieved_docs else [],
            "proper_name_policy": _proper_name_translation_policy(),
            "schema_output": {
                "text_tts": "Câu TTS cuối cùng, đúng frame_role và tempo",
                "used_character_refs": {"char_id": "cụm gọi đã dùng"},
                "composition_mode": composition_mode,
                "writer_confidence": "high|medium|low",
                "reasoning_short": "Lý do ngắn",
                "flags": [],
            },
        }

        raw = self._chat_json(
            tool_name="story_narration_writer",
            system=system,
            user_payload=payload,
            temperature=0.3,
            max_tokens=800,
            allow_fallback=True,
        )

        text_tts = _clean_narration_text(
            raw.get("text_tts")
            or raw.get("narration")
            or raw.get("narration_text")
        )
        used_refs = raw.get("used_character_refs") or raw.get("character_updates")
        if isinstance(used_refs, list):
            used_refs = {
                _safe_text(item.get("id", "")): _safe_text(
                    item.get("narrator_ref_used", "")
                )
                for item in used_refs
                if isinstance(item, dict) and item.get("id")
            }

        writer_confidence = _safe_text(
            raw.get("writer_confidence", "medium")
        )

        return {
            "text_tts": text_tts,
            "used_character_refs": used_refs if isinstance(used_refs, dict) else {},
            "composition_mode": composition_mode,
            "writer_confidence": writer_confidence,
            "reasoning_short": _safe_text(raw.get("reasoning_short", "")),
            "flags": [
                _safe_text(f)
                for f in (raw.get("flags") if isinstance(raw.get("flags"), list) else [])
                if _safe_text(f)
            ],
            "raw_response": raw,
        }

    def _format_comic_debug_text(
        self,
        *,
        frame_index: int,
        text_tts: Any,
        used_ocr_quotes: Any,
    ) -> str:
        quotes = self._unique_texts(used_ocr_quotes if isinstance(used_ocr_quotes, list) else [])
        if not quotes:
            quotes = ["Không đọc rõ chữ trong frame này."]
        quote_text = " / ".join(f"“{quote}”" for quote in quotes)
        return re.sub(
            r"\s+",
            " ",
            f"[F{frame_index + 1}] TTS: {_safe_text(text_tts)} OCR_USED: {quote_text}",
        ).strip()

    def _validate_comic_text_tts(
        self, text_tts: str, used_ocr_quotes: list[str] | None = None
    ) -> list[str]:
        errors: list[str] = []
        value = _safe_text(text_tts)
        if not value:
            errors.append("missing_text_tts")
            return errors
        lowered = value.lower()
        forbidden_tokens = ("[f", "kể:", "ocr:", "nối:", "khung hình", "trong ảnh")
        for token in forbidden_tokens:
            if token in lowered:
                errors.append(f"forbidden_tts_label:{token}")
        if self._contains_cjk_or_hangul(value):
            errors.append("text_tts_contains_cjk_or_hangul")
        quotes = self._unique_texts(used_ocr_quotes or [])
        if quotes and not any(quote and quote in value for quote in quotes):
            errors.append("missing_used_ocr_quote_in_tts")
        if not quotes:
            errors.append("missing_ocr_quote")
        return errors

    def _validate_character_reference_consistency(
        self,
        narration_text: str,
        character_reference_lock: dict,
        frame_index: int,
    ) -> list[str]:
        """
        Validate character references theo lock.

        Args:
            narration_text: Narration text to validate
            character_reference_lock: Character reference lock dict
            frame_index: Frame index for context

        Returns:
            List of error messages
        """
        errors = []
        narration_lower = narration_text.lower()

        for char_id, lock in character_reference_lock.items():
            if not isinstance(lock, dict):
                continue

            # Check forbidden references
            forbidden_refs = lock.get("forbidden_refs", [])
            if isinstance(forbidden_refs, list):
                for forbidden in forbidden_refs:
                    forbidden_clean = _safe_text(forbidden).lower()
                    if forbidden_clean and forbidden_clean in narration_lower:
                        errors.append(
                            f"used_forbidden_ref:{char_id}:{forbidden} at frame {frame_index}"
                        )

            # Check if using consistent reference
            first_ref = _safe_text(lock.get("first_reference", "")).lower()
            short_ref = _safe_text(lock.get("short_reference", "")).lower()

            # If character is mentioned, should use locked references
            if first_ref and first_ref in narration_lower:
                # Good - using first reference
                continue
            elif short_ref and short_ref in narration_lower:
                # Good - using short reference
                continue

        return errors

    def _validate_narration_length(
        self,
        narration_text: str,
        max_chars: int,
        required_texts: list[str],
    ) -> list[str]:
        """
        Validate độ dài narration.

        Args:
            narration_text: Narration text to validate
            max_chars: Maximum characters allowed
            required_texts: Required texts that don't count toward limit

        Returns:
            List of error messages
        """
        errors = []

        # Calculate actual length (excluding required texts)
        actual_length = self._description_char_count(narration_text, required_texts)

        # Hard limit is 120% of max_chars
        hard_limit = int(max_chars * 1.2)

        if actual_length > hard_limit:
            errors.append(f"too_long:{actual_length}/{hard_limit} chars (excluding required texts)")

        # Check sentence structure
        sentences = [s.strip() for s in re.split(r"[.!?]+", narration_text) if s.strip()]

        if len(sentences) > 3:
            errors.append(f"too_many_sentences:{len(sentences)} (recommend max 2-3 per frame)")

        # Check for overly long sentences
        for i, sentence in enumerate(sentences):
            if len(sentence) > 150:
                errors.append(f"sentence_{i}_too_long:{len(sentence)} chars")

        return errors
