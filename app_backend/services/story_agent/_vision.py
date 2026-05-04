from __future__ import annotations

import asyncio
from typing import Any

from app_backend.services.story_agent._text_utils import (
    _clean_story_text_value,
    _normalize_emotional_tone,
    _proper_name_translation_policy,
    _safe_confidence,
    _safe_text,
    _safe_weight,
)


class VisionMixin:
    def _normalize_classified_text_block(
        self, item: Any, index: int, registry: dict[str, Any]
    ) -> dict[str, Any] | None:
        if not isinstance(item, dict):
            return None
        story_role = self._normalize_story_role(item.get("story_role"))
        block_type = self._normalize_block_type(item.get("block_type"))
        translated_text = _clean_story_text_value(
            item.get("translated_text") or item.get("translated") or ""
        )
        raw_text = _safe_text(item.get("raw_text") or item.get("text"))
        if not raw_text and not translated_text:
            return None
        char_map = self._character_registry_map(registry)
        speaker_char_id = _safe_text(item.get("speaker_char_id") or item.get("speaker_id"))
        if speaker_char_id and speaker_char_id not in char_map:
            speaker_char_id = ""
        tts_include = bool(item.get("tts_include"))
        if story_role in {"dialogue", "thought", "narration"} and block_type not in {
            "sfx",
            "watermark",
            "decorative",
        }:
            tts_include = True if "tts_include" not in item else tts_include
        if story_role in {"sfx", "decorative", "watermark", "system"} or block_type in {
            "sfx",
            "watermark",
            "decorative",
        }:
            tts_include = False
        default_weight = 1
        if story_role in {"dialogue", "narration"}:
            default_weight = 3
        elif story_role == "thought":
            default_weight = 2
        elif story_role in {"system", "sign"}:
            default_weight = 2
        if item.get("is_plot_critical"):
            default_weight = 5
        narrative_weight = _safe_weight(item.get("narrative_weight"), default_weight)
        if (
            bool(item.get("keep_as_quote")) or story_role in {"dialogue", "thought"}
        ) and translated_text:
            narrative_weight = max(narrative_weight, 4 if len(translated_text) <= 90 else 3)
        return {
            "block_id": _safe_text(item.get("block_id")) or f"b{index + 1}",
            "raw_text": raw_text,
            "translated_text": translated_text,
            "block_type": block_type,
            "story_role": story_role,
            "speaker_char_id": speaker_char_id,
            "speaker_confidence": _safe_confidence(item.get("speaker_confidence")),
            "position": _safe_text(item.get("position") or item.get("bbox_hint")),
            "is_story_relevant": bool(item.get("is_story_relevant"))
            or story_role in {"dialogue", "thought", "narration", "sign"},
            "tts_include": tts_include,
            "keep_as_quote": bool(item.get("keep_as_quote"))
            or story_role in {"dialogue", "thought"},
            "narrative_weight": narrative_weight,
            "emotional_tone": _normalize_emotional_tone(
                item.get("emotional_tone") or item.get("emotion")
            ),
            "is_plot_critical": bool(item.get("is_plot_critical")) or narrative_weight >= 5,
            "confidence": _safe_confidence(item.get("confidence")),
        }

    def _normalize_classified_text_blocks(
        self, data: dict[str, Any], registry: dict[str, Any]
    ) -> list[dict[str, Any]]:
        blocks = (
            data.get("classified_text_blocks")
            or data.get("text_blocks")
            or data.get("blocks")
            or []
        )
        return [
            block
            for index, raw in enumerate(blocks if isinstance(blocks, list) else [])
            for block in [self._normalize_classified_text_block(raw, index, registry)]
            if block
        ]

    def _validate_classified_text_blocks(
        self, blocks: list[dict[str, Any]], registry: dict[str, Any]
    ) -> list[str]:
        errors: list[str] = []
        char_ids = set(self._character_registry_map(registry).keys())
        for block in blocks:
            if block.get("translated_text") and self._contains_cjk_or_hangul(
                block.get("translated_text") or ""
            ):
                errors.append("translated_text_contains_source_script")
            if block.get("speaker_char_id") and block.get("speaker_char_id") not in char_ids:
                errors.append("speaker_not_in_registry")
            if block.get("story_role") in {"sfx", "decorative", "watermark"} and block.get(
                "tts_include"
            ):
                errors.append("noise_block_marked_for_tts")
        return sorted(set(errors))

    def _normalize_visual_entity(self, item: Any, index: int = 0) -> dict[str, Any] | None:
        if not isinstance(item, dict):
            label = _safe_text(item)
            if not label:
                return None
            return {
                "entity_id": f"e{index + 1}",
                "label": label,
                "entity_type": "unknown",
                "position": "",
                "appearance": "",
                "expression": "",
                "action": "",
                "role_in_frame": "unknown",
                "is_human_character": False,
                "is_main_candidate": False,
                "confidence": 0.0,
                "do_not_call_as": [],
            }
        entity_type = _safe_text(item.get("entity_type") or item.get("type")).lower()
        allowed_types = {
            "human",
            "monster",
            "beast",
            "spirit",
            "animal",
            "object",
            "weapon",
            "magic_effect",
            "environment",
            "system_text",
            "group",
            "unknown",
        }
        if entity_type not in allowed_types:
            entity_type = "unknown"
        label = _safe_text(item.get("label") or item.get("name") or item.get("description"))
        if not label:
            return None
        is_human = bool(item.get("is_human_character")) or entity_type == "human"
        is_main = bool(item.get("is_main_candidate")) and is_human
        return {
            "entity_id": _safe_text(item.get("entity_id") or item.get("id")) or f"e{index + 1}",
            "label": label,
            "entity_type": entity_type,
            "position": _safe_text(item.get("position")),
            "appearance": _safe_text(item.get("appearance") or item.get("visual_signature")),
            "expression": _safe_text(item.get("expression")),
            "action": _safe_text(item.get("action")),
            "role_in_frame": _safe_text(item.get("role_in_frame") or item.get("role") or "unknown"),
            "is_human_character": is_human,
            "is_main_candidate": is_main,
            "confidence": _safe_confidence(item.get("confidence")),
            "do_not_call_as": self._safe_string_list(item.get("do_not_call_as"))[:6],
        }

    @staticmethod
    def _normalize_visual_effects(values: Any) -> list[dict[str, str]]:
        if not isinstance(values, list):
            return []
        effects: list[dict[str, str]] = []
        for index, item in enumerate(values):
            if isinstance(item, dict):
                description = _safe_text(
                    item.get("description") or item.get("text") or item.get("effect")
                )
                effect_type = _safe_text(
                    item.get("type") or item.get("role") or f"effect_{index + 1}"
                )
            else:
                description = _safe_text(item)
                effect_type = f"effect_{index + 1}"
            if description:
                effects.append({"type": effect_type, "description": description})
        return effects[:8]

    def _normalize_page_visual_reading(self, data: dict[str, Any]) -> dict[str, Any]:
        environment = data.get("environment") if isinstance(data.get("environment"), dict) else {}
        story_interpretation = (
            data.get("story_interpretation")
            if isinstance(data.get("story_interpretation"), dict)
            else {}
        )
        entities = [
            entity
            for index, raw in enumerate(data.get("visual_entities") or data.get("entities") or [])
            for entity in [self._normalize_visual_entity(raw, index)]
            if entity
        ]
        main_visible = bool(story_interpretation.get("main_visible"))
        reading = {
            "visual_reading": _safe_text(
                data.get("visual_reading") or data.get("detailed_description")
            ),
            "panel_walkthrough": self._safe_string_list(data.get("panel_walkthrough"))[:10],
            "environment": {
                "setting": _safe_text(environment.get("setting")),
                "mood": _safe_text(environment.get("mood")),
                "lighting": _safe_text(environment.get("lighting")),
                "weather_or_nature": _safe_text(environment.get("weather_or_nature")),
                "background_objects": self._safe_string_list(environment.get("background_objects"))[
                    :10
                ],
            },
            "visual_entities": entities,
            "sound_and_effects": self._normalize_visual_effects(data.get("sound_and_effects")),
            "important_text": [
                item
                for item in (
                    {
                        "raw_text": _safe_text(raw.get("raw_text") or raw.get("text")),
                        "meaning_vi": _clean_story_text_value(
                            raw.get("meaning_vi") or raw.get("translated_text") or ""
                        ),
                        "role": _safe_text(raw.get("role") or raw.get("type")),
                        "should_use_in_narration": bool(raw.get("should_use_in_narration")),
                    }
                    for raw in (data.get("important_text") or [])
                    if isinstance(raw, dict)
                )
                if item["raw_text"] or item["meaning_vi"]
            ][:8],
            "story_interpretation": {
                "what_is_happening": _safe_text(story_interpretation.get("what_is_happening")),
                "focus": _safe_text(story_interpretation.get("focus")),
                "main_visible": main_visible,
                "main_confidence": _safe_confidence(story_interpretation.get("main_confidence")),
                "confidence": _safe_confidence(story_interpretation.get("confidence")),
                "do_not_assume": self._safe_string_list(story_interpretation.get("do_not_assume"))[
                    :8
                ],
            },
            "model": _safe_text(data.get("_model")),
        }
        return self._stabilize_page_visual_reading(reading)

    def _stabilize_page_visual_reading(self, reading: dict[str, Any]) -> dict[str, Any]:
        story_interpretation = (
            reading.get("story_interpretation")
            if isinstance(reading.get("story_interpretation"), dict)
            else {}
        )
        if not story_interpretation.get("main_visible"):
            return reading
        entities = [item for item in reading.get("visual_entities", []) if isinstance(item, dict)]
        human_main_candidates = [
            item
            for item in entities
            if bool(item.get("is_main_candidate")) and bool(item.get("is_human_character"))
        ]
        main_confidence = _safe_confidence(story_interpretation.get("main_confidence"))
        best_candidate_confidence = max(
            (_safe_confidence(item.get("confidence")) for item in human_main_candidates),
            default=0.0,
        )
        if best_candidate_confidence > main_confidence:
            main_confidence = best_candidate_confidence
            story_interpretation["main_confidence"] = main_confidence
        warnings: list[str] = []
        if not human_main_candidates:
            warnings.append("main_visible_downgraded_no_human_entity")
        if main_confidence < 0.75:
            warnings.append("main_visible_downgraded_low_confidence")
        if warnings:
            story_interpretation["main_visible"] = False
            story_interpretation["main_confidence"] = main_confidence
            story_interpretation["do_not_assume"] = self._merge_unique_strings(
                story_interpretation.get("do_not_assume"), warnings, limit=8
            )
            reading["_validation_warnings"] = self._merge_unique_strings(
                reading.get("_validation_warnings"), warnings, limit=8
            )
        return reading

    def _validate_page_visual_reading(self, reading: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        if not _safe_text(reading.get("visual_reading")) and not reading.get("visual_entities"):
            errors.append("missing_visual_reading")
        story_interpretation = (
            reading.get("story_interpretation")
            if isinstance(reading.get("story_interpretation"), dict)
            else {}
        )
        if (
            story_interpretation.get("main_visible")
            and story_interpretation.get("main_confidence", 0.0) < 0.75
        ):
            errors.append("main_visible_without_confidence")
        if story_interpretation.get("main_visible"):
            has_main_candidate = any(
                bool(item.get("is_main_candidate")) and bool(item.get("is_human_character"))
                for item in reading.get("visual_entities", [])
                if isinstance(item, dict)
            )
            if not has_main_candidate:
                errors.append("main_visible_without_human_entity")
        return errors

    def _run_unified_vision_analyzer(
        self,
        *,
        image_path: str,
        story_name: str,
        frame_index: int,
        total_frames: int,
        story_context: dict[str, Any],
        working_state: dict[str, Any],
        registry: dict[str, Any],
        session_window: list[str],
        recent_narrations: list[str],
        recent_evidence: list[dict[str, Any]],
        retrieved_docs: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        # Hằng số phân loại text hợp lệ
        _VALID_BLOCK_TYPES = {"narration", "dialogue", "thought", "system", "sfx"}

        max_attempts = self._quality_retry_attempts()

        # Trích danh sách nhân vật đã biết từ registry để AI nhận diện
        registry_hints: list[str] = []
        for char in registry.get("characters", []):
            if isinstance(char, dict):
                label = _safe_text(char.get("canonical_name") or char.get("alias_safe"))
                sig = _safe_text(char.get("visual_signature"))
                if label:
                    registry_hints.append(f"{label}: {sig}" if sig else label)

        system = (
            "Bạn là Vision Observer chuyên phân tích trang truyện tranh/manhwa.\n"
            "Nhiệm vụ: (1) Mô tả CHI TIẾT cảnh đang diễn ra, "
            "(2) OCR toàn bộ text trong ảnh, "
            "(3) Phân loại CHÍNH XÁC từng block text.\n\n"
            "QUY TẮC PHÂN LOẠI TEXT (DỰA TRÊN HÌNH DÁNG KHUNG):\n"
            "• narration: Khung chữ nhật/vuông đơn giản, viền mỏng hoặc "
            "không viền, thường ở góc hoặc rìa panel. "
            "Nội dung mô tả bối cảnh, thời gian, sự kiện. "
            "VD: 'Một tuần sau...', 'Tại kinh thành...'.\n"
            "• dialogue: Bong bóng thoại có đuôi nhọn chỉ vào nhân vật. "
            "Nội dung là lời nói trực tiếp.\n"
            "• thought: Bong bóng dạng đám mây hoặc có bong bóng nhỏ nối "
            "đuôi (không có đuôi nhọn). Nội dung là suy nghĩ nội tâm.\n"
            "• system: Khung có thiết kế UI game/hệ thống, viền dày, "
            "màu sắc nổi bật, hoặc chứa chỉ số "
            "(Level, HP, Quest, Alert, Rank).\n"
            "• sfx: Chữ hiệu ứng âm thanh không nằm trong khung, "
            "bay tự do. VD: 'BANG!', 'CRACK!'.\n\n"
            "QUY TẮC MÔ TẢ CẢNH:\n"
            "• Mô tả nhân vật đang làm gì, biểu cảm, tư thế.\n"
            "• Cách gọi người phải tự nhiên: người đàn ông, cô gái, thanh niên, ông lão. "
            "Không dùng 'trung niên' một mình như danh từ.\n"
            "• Ghi rõ bối cảnh: trong nhà/ngoài trời, ban ngày/đêm.\n"
            "• Nếu có hành động mà KHÔNG có text → ghi visual_only_action.\n\n"
            "QUY TẮC DỊCH TÊN RIÊNG:\n"
            "• Tên tiếng Anh/Latin giữ nguyên dạng gốc, không phiên âm kiểu Việt hóa âm đọc.\n"
            "• Tên Trung/Hàn/Nhật/CJK chuyển sang Hán Việt sát nhất khi có thể.\n"
            "• Nếu project/registry đã có tên Hán Việt hoặc tên chính thức thì dùng đúng tên đó.\n\n"
            "CẢNH BÁO: Nhìn KỸ hình dáng khung. Narration box KHÁC "
            "dialogue bubble. Đừng nhầm narration thành dialogue."
        )

        base_payload: dict[str, Any] = {
            "stage": "vision_observer",
            "task": "Phân tích ảnh truyện tranh: mô tả cảnh + OCR + phân loại text",
            "frame_info": f"Frame {frame_index + 1}/{total_frames} - '{story_name}'",
            "known_characters": registry_hints[:8] if registry_hints else [],
            "proper_name_policy": _proper_name_translation_policy(),
            "schema_output": {
                "scene_context": {
                    "setting": "Bối cảnh/địa điểm cụ thể",
                    "visual_action": "Hành động chính đang diễn ra",
                    "mood": "Không khí/cảm xúc chung của cảnh",
                    "characters_visible": ["Mô tả ngắn từng nhân vật thấy trong ảnh"],
                },
                "text_blocks": [
                    {
                        "raw": "Text gốc (giữ nguyên ngôn ngữ gốc)",
                        "content": "Bản dịch tiếng Việt tự nhiên",
                        "type": "narration|dialogue|thought|system|sfx",
                        "speaker": "Mô tả người nói (dialogue/thought), rỗng nếu không",
                        "emotion_cue": "Gợi ý cảm xúc/giọng: tức giận, lo lắng, lạnh lùng...",
                        "importance": "high|medium|low",
                    }
                ],
                "focus_point": "Điểm nhấn quan trọng nhất",
                "visual_only_action": "Hành động chỉ thấy qua hình, không có text (rỗng nếu không có)",
            },
        }

        for attempt in range(1, max_attempts + 1):
            data = self._chat_json(
                tool_name="unified_vision_analyzer",
                system=system,
                user_payload=base_payload,
                image_path=image_path,
                temperature=0.2 if attempt == 1 else 0.05,
                max_tokens=2500,
            )
            if not data:
                continue

            # Parse scene_context — tương thích cả string lẫn dict
            scene = data.get("scene_context", "")
            if isinstance(scene, str):
                visual_summary = scene
                setting, mood = "", ""
                characters_visible: list[str] = []
            else:
                visual_summary = _safe_text(scene.get("visual_action", ""))
                setting = _safe_text(scene.get("setting", ""))
                mood = _safe_text(scene.get("mood", ""))
                raw_chars = scene.get("characters_visible")
                characters_visible = (
                    [_safe_text(c) for c in raw_chars if _safe_text(c)]
                    if isinstance(raw_chars, list)
                    else []
                )

            visual_only_action = _safe_text(data.get("visual_only_action", ""))

            page_visual_reading = {
                "visual_summary": visual_summary,
                "setting": setting,
                "mood": mood,
                "characters_visible": characters_visible,
                "focus_point": _safe_text(data.get("focus_point", "")),
                "visual_only_action": visual_only_action,
                "attempt": attempt,
            }

            # Phân loại text blocks — validate type thuộc set cố định
            raw_blocks = data.get("text_blocks") or data.get("classified_text_blocks") or []
            classified_blocks: list[dict[str, Any]] = []
            for i, b in enumerate(raw_blocks if isinstance(raw_blocks, list) else []):
                if not isinstance(b, dict):
                    continue
                raw_text = _safe_text(b.get("raw") or b.get("raw_text") or b.get("text"))
                translated = _safe_text(
                    b.get("content") or b.get("translated_text") or b.get("translated")
                )
                if not raw_text and not translated:
                    continue

                block_type = _safe_text(
                    b.get("type") or b.get("story_role") or b.get("block_type")
                ).lower()
                if block_type not in _VALID_BLOCK_TYPES:
                    block_type = "dialogue"

                # tts_include phụ thuộc loại text — sfx không đọc
                tts_include = block_type in {"narration", "dialogue", "thought", "system"}

                importance = _safe_text(b.get("importance")).lower()
                if importance not in {"high", "medium", "low"}:
                    importance = "medium"
                narrative_weight = {"high": 5, "medium": 3, "low": 1}[importance]

                classified_blocks.append(
                    {
                        "block_id": _safe_text(b.get("block_id")) or f"b{i + 1}",
                        "raw_text": raw_text,
                        "translated_text": translated or raw_text,
                        "story_role": block_type,
                        "speaker_char_id": _safe_text(b.get("speaker") or b.get("speaker_char_id")),
                        "emotion_cue": _safe_text(b.get("emotion_cue") or b.get("emotional_tone")),
                        "importance": importance,
                        "narrative_weight": narrative_weight,
                        "is_story_relevant": tts_include,
                        "keep_as_quote": block_type in {"dialogue", "thought"},
                        "tts_include": tts_include,
                        "model": _safe_text(data.get("_model")),
                    }
                )

            if not classified_blocks:
                fallback_raw = _safe_text(
                    data.get("raw_text")
                    or data.get("speech_and_narration")
                    or data.get("ocr_text")
                    or data.get("extracted_text")
                )
                fallback_translated = _safe_text(
                    data.get("translated_text") or data.get("translation") or fallback_raw
                )
                if fallback_raw or fallback_translated:
                    classified_blocks.append(
                        {
                            "block_id": "b1",
                            "raw_text": fallback_raw or fallback_translated,
                            "translated_text": fallback_translated or fallback_raw,
                            "story_role": "dialogue",
                            "speaker_char_id": "",
                            "emotion_cue": "",
                            "importance": "medium",
                            "narrative_weight": 3,
                            "is_story_relevant": True,
                            "keep_as_quote": True,
                            "tts_include": True,
                            "model": _safe_text(data.get("_model")),
                        }
                    )

            evidence_packet = {
                "scene": setting,
                "key_event": visual_summary,
                "episodic_fact": _safe_text(data.get("focus_point")),
                "mood": mood,
                "characters_visible": characters_visible,
                "visual_only_action": visual_only_action,
                "classified_text_blocks": classified_blocks,
                "text_blocks_summary": len(classified_blocks),
                "attempt": attempt,
                "raw_observer_data": data,
            }

            return page_visual_reading, classified_blocks, evidence_packet

        return {}, [], {}

    async def _process_vision_chunk_with_retry(
        self,
        *,
        chunk: list[dict],
        story_runtime: dict,
        registry: dict,
        working_state: dict,
        max_retries: int = 3,
    ) -> list[dict]:
        """
        Process 5 frames concurrently with auto-retry.

        Args:
            chunk: List of 5 frame dicts with {frame_index, image_path, story_name, ...}
            story_runtime: Story runtime context
            registry: Character registry
            working_state: Working state
            max_retries: Maximum retry attempts

        Returns:
            List of vision results with frame_index, page_visual_reading, classified_blocks, evidence_packet
        """
        all_results = []
        remaining_chunk = list(chunk)

        for attempt in range(1, max_retries + 1):
            if not remaining_chunk:
                break

            try:
                # Process all frames in chunk concurrently
                tasks = []
                for frame_data in remaining_chunk:
                    task = asyncio.create_task(
                        self._process_single_vision_frame(
                            frame_data=frame_data,
                            story_runtime=story_runtime,
                            registry=registry,
                            working_state=working_state,
                        )
                    )
                    tasks.append(task)

                # Wait for all tasks to complete
                chunk_results = await asyncio.gather(*tasks, return_exceptions=True)

                # Collect successful results and track failures
                successful_results = []
                failed_frames = []

                for i, result in enumerate(chunk_results):
                    if isinstance(result, Exception):
                        self.logger.warning(
                            f"vision_chunk:frame_error frame={remaining_chunk[i]['frame_index']} "
                            f"attempt={attempt} error={result}"
                        )
                        failed_frames.append(remaining_chunk[i])
                        continue
                    if result:
                        successful_results.append(result)

                # Add successful results to all_results
                all_results.extend(successful_results)

                # Check if we got all frames
                if not failed_frames:
                    return all_results

                # Retry missing frames
                if attempt < max_retries:
                    self.logger.info(
                        f"vision_chunk:retry_missing attempt={attempt + 1} "
                        f"missing={[f['frame_index'] for f in failed_frames]}"
                    )
                    remaining_chunk = failed_frames
                else:
                    # Max retries reached, return what we have
                    return all_results

            except Exception as exc:
                self.logger.error(
                    f"vision_chunk:chunk_error attempt={attempt} error={exc}"
                )
                if attempt == max_retries:
                    return all_results

        return all_results

    async def _process_single_vision_frame(
        self,
        *,
        frame_data: dict,
        story_runtime: dict,
        registry: dict,
        working_state: dict,
    ) -> dict:
        """
        Process single frame vision analysis.

        Returns:
            Dict with frame_index, page_visual_reading, classified_blocks, evidence_packet
        """
        frame_index = frame_data['frame_index']
        image_path = frame_data['image_path']
        story_name = frame_data.get('story_name', story_runtime.get('story_name', ''))
        total_frames = frame_data.get('total_frames', 0)

        # Run vision analyzer
        page_visual_reading, classified_blocks, evidence_packet = (
            self._run_unified_vision_analyzer(
                image_path=image_path,
                story_name=story_name,
                frame_index=frame_index,
                total_frames=total_frames,
                story_context=story_runtime.get('story_context', {}),
                working_state=working_state,
                registry=registry,
                session_window=[],
                recent_narrations=[],
                recent_evidence=[],
                retrieved_docs=[],
            )
        )

        return {
            'frame_index': frame_index,
            'page_visual_reading': page_visual_reading,
            'classified_text_blocks': classified_blocks,
            'evidence_packet': evidence_packet,
        }
