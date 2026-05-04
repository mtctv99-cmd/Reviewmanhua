from __future__ import annotations

import re
from typing import Any

from app_backend.services.story_agent._text_utils import (
    _clean_narration_text,
    _proper_name_translation_policy,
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

    def _validate_batch_size_for_model(self, batch_size: int, model: str) -> bool:
        """Check if batch size is compatible with model context window."""
        # Estimate total tokens
        # Base: system prompt (400) + story context (150) + RAG (1500) + char lock (350)
        base_tokens = 2400
        # Per frame: ~200 tokens input + ~150 tokens output
        per_frame_tokens = 350
        total_tokens = base_tokens + (batch_size * per_frame_tokens)

        # Model context window limits
        model_limits = {
            "gpt-4o": 128000,
            "gpt-4o-mini": 128000,
            "gpt-4": 8192,
            "gpt-4-32k": 32768,
            "gpt-3.5-turbo": 16385,
            "claude-3-opus": 200000,
            "claude-3-sonnet": 200000,
            "claude-3-haiku": 200000,
            "claude-sonnet-4": 200000,
            "claude-opus-4": 200000,
        }

        # Find matching model limit (case insensitive, partial match)
        model_lower = model.lower()
        limit = 128000  # Default to GPT-4o limit
        for model_key, model_limit in model_limits.items():
            if model_key in model_lower:
                limit = model_limit
                break

        # Use 90% of limit as safety margin
        safe_limit = int(limit * 0.9)

        return total_tokens <= safe_limit

    def _get_safe_batch_size_for_model(self, model: str) -> int:
        """Get maximum safe batch size for model."""
        # Try batch sizes from largest to smallest
        for batch_size in [100, 75, 50, 25, 10]:
            if self._validate_batch_size_for_model(batch_size, model):
                return batch_size
        return 10  # Minimum safe size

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
        if not chapter_line.rstrip().endswith(('.', '!', '?')):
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
            forbidden_refs = lock.get('forbidden_refs', [])
            if isinstance(forbidden_refs, list):
                for forbidden in forbidden_refs:
                    forbidden_clean = _safe_text(forbidden).lower()
                    if forbidden_clean and forbidden_clean in narration_lower:
                        errors.append(
                            f"used_forbidden_ref:{char_id}:{forbidden} at frame {frame_index}"
                        )

            # Check if using consistent reference
            first_ref = _safe_text(lock.get('first_reference', '')).lower()
            short_ref = _safe_text(lock.get('short_reference', '')).lower()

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
            errors.append(
                f"too_long:{actual_length}/{hard_limit} chars (excluding required texts)"
            )

        # Check sentence structure
        sentences = [s.strip() for s in re.split(r'[.!?]+', narration_text) if s.strip()]

        if len(sentences) > 3:
            errors.append(
                f"too_many_sentences:{len(sentences)} (recommend max 2-3 per frame)"
            )

        # Check for overly long sentences
        for i, sentence in enumerate(sentences):
            if len(sentence) > 150:
                errors.append(
                    f"sentence_{i}_too_long:{len(sentence)} chars"
                )

        return errors

    def _run_batch_narration_writer(
        self,
        *,
        frames_data: list[dict],
        chapter_rag: list[dict],
        chapter_outline: dict,
        chapter_reference_lock: dict,
        batch_size: int,
        story_name: str,
        story_context: dict,
        project_context: dict,
        identity_sheet: dict,
        working_state: dict,
    ) -> dict[str, Any]:
        """
        Write narration for N frames at once using batch processing.

        Args:
            frames_data: List of frame data dicts with vision results
            chapter_rag: RAG context for chapter
            chapter_outline: Chapter outline with scenes
            chapter_reference_lock: Character reference lock
            batch_size: Number of frames to process (25/50/75/100)
            story_name: Story name
            story_context: Story context
            project_context: Project context
            identity_sheet: Identity sheet with character info
            working_state: Working state

        Returns:
            Dict with results and missing_frames:
            {
                "results": [
                    {
                        "frame_index": 0,
                        "narration_text": "...",
                        "chapter_line": "...",
                        "episodic_fact": "...",
                        "validation_errors": [],
                    }
                ],
                "missing_frames": [5, 10],
            }
        """
        # Validate batch size compatibility with model
        model_name = self._get_current_model_name()
        if not self._validate_batch_size_for_model(batch_size, model_name):
            self.logger.warning(
                f"batch_writer:batch_size_too_large "
                f"batch_size={batch_size} model={model_name} "
                f"reducing_to_safe_size"
            )
            # Reduce to safe size based on model
            safe_batch_size = self._get_safe_batch_size_for_model(model_name)
            frames_data = frames_data[:safe_batch_size]
            batch_size = safe_batch_size

        # Build batch prompt with all frames
        frames_payload = []
        for frame_data in frames_data:
            frame_index = frame_data.get('frame_index', 0)
            page_visual = frame_data.get('page_visual_reading', {})
            classified_blocks = frame_data.get('classified_text_blocks', [])

            # Get scene info
            scene_index = -1
            is_scene_start = False
            if hasattr(self, '_get_scene_index'):
                scene_index = self._get_scene_index(frame_index, chapter_outline)
            if hasattr(self, '_is_scene_start'):
                is_scene_start = self._is_scene_start(frame_index, chapter_outline)

            scene_info = {}
            if scene_index >= 0:
                scenes = chapter_outline.get('scenes', [])
                if scene_index < len(scenes):
                    scene_info = scenes[scene_index]

            frames_payload.append({
                'frame_index': frame_index,
                'visual_summary': _safe_text(page_visual.get('visual_summary', '')),
                'setting': _safe_text(page_visual.get('setting', '')),
                'mood': _safe_text(page_visual.get('mood', '')),
                'characters_visible': page_visual.get('characters_visible', []),
                'focus_point': _safe_text(page_visual.get('focus_point', '')),
                'text_blocks': [
                    {
                        'raw': _safe_text(b.get('raw_text', '')),
                        'translated': _safe_text(b.get('translated_text', '')),
                        'role': _safe_text(b.get('story_role', '')),
                    }
                    for b in classified_blocks
                    if isinstance(b, dict)
                ],
                'is_scene_start': is_scene_start,
                'scene_setting': _safe_text(scene_info.get('setting', '')),
            })

        # Build system prompt with quality rules
        system = (
            "Bạn là AI writer chuyên viết narration cho video truyện tranh/manhwa. "
            "Nhiệm vụ: Viết narration cho NHIỀU frames cùng lúc, đảm bảo nhất quán và mượt mà.\n\n"
            "QUY TẮC QUAN TRỌNG:\n"
            "1. CHARACTER NAMING: Linh hoạt và tự nhiên theo ngữ cảnh.\n"
            "   - Nhân vật chính: Xen kẽ giữa tên (first_reference) và đại từ phù hợp (anh ta, cô ấy, nhà ta).\n"
            "   - Nhân vật phụ: Dùng mô tả vai trò (thanh niên, cô gái, ông lão) hoặc tên nếu đã giới thiệu.\n"
            "   - TRÁNH lặp cùng một cách gọi liên tục - điều này rất chán và không tự nhiên.\n"
            "   - Không dùng forbidden_refs trong character_reference_lock.\n"
            "   - Ví dụ tốt: 'Thanh niên bước vào. Anh ta nhìn quanh. Main đứng dậy chào.'\n"
            "   - Ví dụ tệ: 'Thanh niên bước vào. Thanh niên nhìn quanh. Thanh niên đứng dậy.'\n"
            "2. COHERENCE: Frame sau nối mượt với frame trước. "
            "Nếu is_scene_start=true thì thêm transition cue như 'Lúc này...', 'Cùng lúc đó...'.\n"
            "3. TEXT COVERAGE: Bắt buộc giữ nguyên văn text từ text_blocks (dialogue, thought). "
            "Không được bỏ sót hoặc thay đổi. Kể đủ hành động và chi tiết quan trọng để câu chuyện liền mạch.\n"
            "4. PROPER NAMES: Tên tiếng Anh/Latin giữ nguyên. Tên CJK chuyển Hán Việt sát nhất.\n"
            "5. TTS QUALITY: Viết câu tự nhiên, dễ đọc. Tránh câu quá dài (>25 từ). "
            "Không lặp từ liên tiếp. Dùng dấu câu đúng. Tránh viết tắt khó đọc.\n\n"
            "OUTPUT: Trả JSON array với đúng số lượng frames. "
            "Mỗi frame phải có frame_index, narration_text, chapter_line, episodic_fact."
        )

        # Build user payload
        payload = {
            'task': f'Viết narration cho {len(frames_data)} frames',
            'story_name': story_name,
            'story_context': story_context,
            'chapter_rag_context': [
                {
                    'content': _safe_text(doc.get('content_text', '')),
                    'type': _safe_text(doc.get('doc_type', '')),
                }
                for doc in chapter_rag[:10]  # Top 10 RAG docs
            ],
            'character_reference_lock': chapter_reference_lock,
            'frames': frames_payload,
            'quality_rules': {
                'character_naming': 'Dùng đúng first_reference hoặc short_reference từ lock. Không dùng forbidden_refs.',
                'coherence': 'Frame sau nối mượt với frame trước. Scene start cần transition cue.',
                'text_coverage': 'Giữ nguyên văn text từ text_blocks. Không bỏ sót.',
            },
            'output_schema': {
                'frames': [
                    {
                        'frame_index': 'int - frame index',
                        'narration_text': 'str - câu narration cuối cùng',
                        'chapter_line': 'str - câu để nối chapter',
                        'episodic_fact': 'str - fact ngắn để lưu RAG',
                        'selected_text_extracts': ['list - text blocks đã dùng'],
                    }
                ]
            },
        }

        # Call AI with retry and token limit handling
        max_retries = 3
        current_batch_size = batch_size

        for attempt in range(1, max_retries + 1):
            try:
                raw_response = self._chat_json(
                    tool_name='batch_narration_writer',
                    system=system,
                    user_payload=payload,
                    temperature=0.3 if attempt == 1 else 0.15,
                    max_tokens=current_batch_size * 150,  # ~150 tokens per frame (narration + chapter_line + episodic_fact)
                    allow_fallback=True,
                )

                # Parse response
                frames_output = raw_response.get('frames', [])
                if not isinstance(frames_output, list):
                    continue

                # Validate and collect results
                results = []
                received_indices = set()

                for frame_result in frames_output:
                    if not isinstance(frame_result, dict):
                        continue

                    frame_index = frame_result.get('frame_index')
                    if frame_index is None:
                        continue

                    narration_text = _clean_narration_text(
                        frame_result.get('narration_text', '')
                    )
                    if not narration_text:
                        continue

                    # Validate this frame
                    validation_errors = []

                    # Validate character references
                    if hasattr(self, '_validate_character_reference_consistency'):
                        char_errors = self._validate_character_reference_consistency(
                            narration_text=narration_text,
                            character_reference_lock=chapter_reference_lock,
                            frame_index=frame_index,
                        )
                        validation_errors.extend(char_errors)

                    # Validate length
                    if hasattr(self, '_validate_narration_length'):
                        required_texts = frame_result.get('selected_text_extracts', [])
                        length_errors = self._validate_narration_length(
                            narration_text=narration_text,
                            max_chars=150,
                            required_texts=required_texts,
                        )
                        validation_errors.extend(length_errors)

                    # Validate chapter_line
                    chapter_line = _clean_narration_text(
                        frame_result.get('chapter_line', narration_text)
                    )
                    chapter_line_errors = self._validate_chapter_line(chapter_line)
                    validation_errors.extend(chapter_line_errors)

                    results.append({
                        'frame_index': frame_index,
                        'narration_text': narration_text,
                        'chapter_line': chapter_line,
                        'episodic_fact': _safe_text(frame_result.get('episodic_fact', '')),
                        'selected_text_extracts': frame_result.get('selected_text_extracts', []),
                        'validation_errors': validation_errors,
                    })
                    received_indices.add(frame_index)

                # Check for missing frames
                expected_indices = {f['frame_index'] for f in frames_data}
                missing_frames = sorted(expected_indices - received_indices)

                # If we got all frames or this is last retry, return
                if not missing_frames or attempt == max_retries:
                    return {
                        'results': results,
                        'missing_frames': missing_frames,
                    }

            except Exception as exc:
                error_msg = str(exc).lower()

                # Check if this is a token limit error
                is_token_limit = any(keyword in error_msg for keyword in [
                    'token limit',
                    'context length',
                    'maximum context',
                    'too many tokens',
                    'context_length_exceeded',
                ])

                if is_token_limit and attempt < max_retries:
                    # Reduce batch size by 50% and retry
                    new_batch_size = max(10, current_batch_size // 2)
                    self.logger.warning(
                        f"batch_writer:token_limit_exceeded "
                        f"attempt={attempt} batch_size={current_batch_size} "
                        f"reducing_to={new_batch_size}"
                    )

                    # Split frames_data into smaller batch
                    frames_data = frames_data[:new_batch_size]
                    current_batch_size = new_batch_size

                    # Rebuild payload with reduced frames
                    frames_payload = []
                    for frame_data in frames_data:
                        frame_index = frame_data.get('frame_index', 0)
                        page_visual = frame_data.get('page_visual_reading', {})
                        classified_blocks = frame_data.get('classified_text_blocks', [])

                        scene_index = -1
                        is_scene_start = False
                        if hasattr(self, '_get_scene_index'):
                            scene_index = self._get_scene_index(frame_index, chapter_outline)
                        if hasattr(self, '_is_scene_start'):
                            is_scene_start = self._is_scene_start(frame_index, chapter_outline)

                        scene_info = {}
                        if scene_index >= 0:
                            scenes = chapter_outline.get('scenes', [])
                            if scene_index < len(scenes):
                                scene_info = scenes[scene_index]

                        frames_payload.append({
                            'frame_index': frame_index,
                            'visual_summary': _safe_text(page_visual.get('visual_summary', '')),
                            'text_blocks': [
                                {
                                    'raw': _safe_text(b.get('raw_text', '')),
                                    'translated': _safe_text(b.get('translated_text', '')),
                                    'role': _safe_text(b.get('story_role', '')),
                                }
                                for b in classified_blocks
                                if isinstance(b, dict)
                            ],
                            'is_scene_start': is_scene_start,
                            'scene_setting': _safe_text(scene_info.get('setting', '')),
                        })

                    payload['frames'] = frames_payload
                    payload['task'] = f'Viết narration cho {len(frames_data)} frames'

                    continue  # Retry with smaller batch

                # If not token limit error or last retry, log and continue
                self.logger.warning(
                    f"batch_writer:error attempt={attempt} error={exc}"
                )

                if attempt == max_retries:
                    # Last retry failed, return empty
                    return {
                        'results': [],
                        'missing_frames': [f['frame_index'] for f in frames_data],
                    }

                # Retry with only missing frames
                frames_data = [f for f in frames_data if f['frame_index'] in missing_frames]

            except Exception as exc:
                if hasattr(self, 'logger'):
                    self.logger.warning(
                        f"batch_writer:attempt_{attempt}_failed error={exc}"
                    )
                if attempt == max_retries:
                    return {
                        'results': [],
                        'missing_frames': [f['frame_index'] for f in frames_data],
                    }

        return {
            'results': [],
            'missing_frames': [f['frame_index'] for f in frames_data],
        }
