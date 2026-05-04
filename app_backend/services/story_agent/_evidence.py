from __future__ import annotations

from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import AIProviderError
from app_backend.services.story_agent._text_utils import (
    _clean_story_text_value,
    _safe_confidence,
    _safe_text,
    _safe_weight,
)


class EvidenceMixin:
    def _recent_evidence_packets(
        self, rows: list[tuple[Any, ...]], idx: int, limit: int = 3
    ) -> list[dict[str, Any]]:
        packets: list[dict[str, Any]] = []
        start = max(0, idx - max(1, limit * 2))
        for row_index in range(start, idx):
            frame_state = self.project_manager.get_frame_pipeline_state_by_row(row_index)
            if not isinstance(frame_state, dict):
                continue
            packet = frame_state.get("evidence_packet")
            if isinstance(packet, dict):
                packets.append(
                    {
                        "frame_index": row_index + 1,
                        "scene": _safe_text(packet.get("scene")),
                        "key_event": _safe_text(packet.get("key_event")),
                        "focus_entity": (
                            _safe_text((packet.get("focus_entity") or {}).get("label"))
                            if isinstance(packet.get("focus_entity"), dict)
                            else ""
                        ),
                        "episodic_fact": _safe_text(packet.get("episodic_fact")),
                    }
                )
        return packets[-max(1, limit) :]

    def _derive_frame_facts_from_evidence(
        self,
        evidence_packet: dict[str, Any],
        registry: dict[str, Any],
    ) -> dict[str, Any]:
        characters_present = [
            item
            for item in evidence_packet.get("characters_present", [])
            if isinstance(item, dict) and _safe_text(item.get("char_id"))
        ]
        actions = [
            _safe_text(item.get("action"))
            for item in characters_present
            if _safe_text(item.get("action"))
        ]
        characters = [
            self._character_display_name(_safe_text(item.get("char_id")), registry)
            for item in characters_present
            if _safe_text(item.get("char_id"))
        ]
        emotion = _safe_text(
            next(
                (
                    item.get("emotion")
                    for item in characters_present
                    if _safe_text(item.get("emotion"))
                ),
                "",
            )
        )
        return {
            "scene": _safe_text(evidence_packet.get("scene")),
            "key_event": _safe_text(evidence_packet.get("key_event")),
            "actions": actions,
            "characters": characters,
            "emotion": emotion,
            "confidence": _safe_confidence(evidence_packet.get("confidence")),
            "uncertainty_notes": "; ".join(
                self._safe_string_list(evidence_packet.get("uncertainty_notes"))
            ),
            "model": _safe_text(evidence_packet.get("model")),
        }

    def _derive_story_payload_from_evidence(
        self, evidence_packet: dict[str, Any]
    ) -> dict[str, Any]:
        primary_dialogue = (
            evidence_packet.get("primary_dialogue")
            if isinstance(evidence_packet.get("primary_dialogue"), dict)
            else {}
        )
        classified_blocks = [
            item
            for item in evidence_packet.get("classified_text_blocks", [])
            if isinstance(item, dict)
        ]
        story_text_vi = _clean_story_text_value(primary_dialogue.get("translated_text") or "")
        if not story_text_vi:
            story_text_vi = _clean_story_text_value(
                " ".join(
                    _safe_text(block.get("translated_text"))
                    for block in classified_blocks
                    if block.get("tts_include") or block.get("keep_as_quote")
                )
            )
        return {
            "story_text_vi": story_text_vi,
            "raw_story_text": " ".join(
                _safe_text(block.get("raw_text"))
                for block in classified_blocks
                if _safe_text(block.get("raw_text"))
            ),
            "has_story_text": bool(story_text_vi),
            "blocks": classified_blocks,
            "model": _safe_text(evidence_packet.get("model")),
        }

    def _derive_working_state_update_from_evidence(
        self,
        evidence_packet: dict[str, Any],
        registry: dict[str, Any],
    ) -> dict[str, Any]:
        active_characters = [
            self._character_display_name(_safe_text(item.get("char_id")), registry)
            for item in evidence_packet.get("characters_present", [])
            if isinstance(item, dict) and _safe_text(item.get("char_id"))
        ]
        return {
            "current_plot": _safe_text(
                evidence_packet.get("episodic_fact")
                or evidence_packet.get("key_event")
                or evidence_packet.get("visual_summary")
            ),
            "active_characters": active_characters[:6],
            "current_scene": _safe_text(evidence_packet.get("scene")),
            "emotional_tone": _safe_text(evidence_packet.get("emotion")),
            "current_conflict": "",
            "open_loops": [],
            "latest_event": _safe_text(
                evidence_packet.get("episodic_fact") or evidence_packet.get("key_event")
            ),
        }

    def _normalize_character_presence(
        self, item: Any, registry: dict[str, Any]
    ) -> dict[str, Any] | None:
        if not isinstance(item, dict):
            return None
        char_id = _safe_text(item.get("char_id") or item.get("character_id"))
        if char_id and char_id not in self._character_registry_map(registry):
            return None
        if not char_id:
            return None
        return {
            "char_id": char_id,
            "match_confidence": _safe_confidence(
                item.get("match_confidence") or item.get("confidence")
            ),
            "emotion": _safe_text(item.get("emotion")),
            "action": _safe_text(item.get("action")),
            "position": _safe_text(item.get("position")),
        }

    def _normalize_text_binding(
        self,
        raw_binding: Any,
        classified_text_blocks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        block_ids = {
            _safe_text(block.get("block_id"))
            for block in classified_text_blocks
            if isinstance(block, dict) and _safe_text(block.get("block_id"))
        }
        binding = raw_binding if isinstance(raw_binding, dict) else {}

        def _valid_ids(values: Any) -> list[str]:
            out: list[str] = []
            for value in values if isinstance(values, list) else []:
                text_id = _safe_text(value)
                if text_id and text_id in block_ids and text_id not in out:
                    out.append(text_id)
            return out[:4]

        must_use = _valid_ids(binding.get("must_use"))
        optional = _valid_ids(binding.get("optional"))
        for block in classified_text_blocks:
            if not isinstance(block, dict):
                continue
            block_id = _safe_text(block.get("block_id"))
            translated = _safe_text(block.get("translated_text"))
            if not block_id or not translated:
                continue
            weight = _safe_weight(block.get("narrative_weight"), 1)
            if weight >= 4 and block.get("is_story_relevant") and block_id not in must_use:
                must_use.append(block_id)
            elif weight >= 2 and block_id not in optional and block_id not in must_use:
                optional.append(block_id)
        return {"must_use": must_use[:4], "optional": optional[:6]}

    def _normalize_text_usage_strategy(
        self,
        raw_strategy: Any,
        text_binding: dict[str, Any],
        classified_text_blocks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        strategy = raw_strategy if isinstance(raw_strategy, dict) else {}
        by_id = {
            _safe_text(block.get("block_id")): block
            for block in classified_text_blocks
            if isinstance(block, dict) and _safe_text(block.get("block_id"))
        }
        must_blocks = [
            by_id[text_id] for text_id in text_binding.get("must_use", []) if text_id in by_id
        ]
        force_quote = any(
            bool(block.get("keep_as_quote")) and len(_safe_text(block.get("translated_text"))) <= 90
            for block in must_blocks
        )
        mode = _safe_text(strategy.get("mode")).lower()
        if mode not in {"quote", "paraphrase", "mix"}:
            mode = "mix" if must_blocks else "paraphrase"
        max_quotes = _safe_weight(strategy.get("max_quotes"), 1)
        return {
            "mode": mode,
            "max_quotes": min(2, max_quotes),
            "force_quote": bool(strategy.get("force_quote")) or force_quote,
            "allow_paraphrase": (
                True
                if "allow_paraphrase" not in strategy
                else bool(strategy.get("allow_paraphrase"))
            ),
        }

    def _determine_frame_writing_mode(
        self,
        classified_text_blocks: list[dict[str, Any]],
        primary_dialogue: dict[str, Any],
    ) -> dict[str, Any]:
        narration_weight = 0
        dialogue_weight = 0
        narration_count = 0
        dialogue_count = 0

        for block in classified_text_blocks:
            if not isinstance(block, dict):
                continue
            role = block.get("story_role", "")
            weight = block.get("narrative_weight", 1)
            tts_include = block.get("tts_include", False)
            if not tts_include:
                continue
            if role == "narration":
                narration_weight += weight
                narration_count += 1
            elif role in ("dialogue", "thought"):
                dialogue_weight += weight
                dialogue_count += 1

        if narration_count == 0 and dialogue_count == 0:
            mode = "visual_led"
            policy = "visual_context_only"
        elif narration_count == 0:
            mode = "dialogue_led"
            policy = "light_tts_smoothing"
        elif dialogue_count == 0:
            mode = "narration_led"
            policy = "preserve_nearly_verbatim"
        elif narration_weight > dialogue_weight:
            mode = "narration_led"
            policy = "preserve_nearly_verbatim"
        elif dialogue_weight > narration_weight:
            mode = "dialogue_led"
            policy = "light_tts_smoothing"
        else:
            mode = "mixed"
            policy = "preserve_nearly_verbatim"

        return {
            "mode": mode,
            "policy": policy,
            "narration_weight": narration_weight,
            "dialogue_weight": dialogue_weight,
            "narration_count": narration_count,
            "dialogue_count": dialogue_count,
        }

    def _normalize_frame_evidence_packet(
        self,
        data: dict[str, Any],
        *,
        registry: dict[str, Any],
        classified_text_blocks: list[dict[str, Any]],
        page_visual_reading: dict[str, Any],
    ) -> dict[str, Any]:
        scene_delta = data.get("scene_delta") if isinstance(data.get("scene_delta"), dict) else {}
        primary_dialogue = (
            data.get("primary_dialogue") if isinstance(data.get("primary_dialogue"), dict) else {}
        )
        focus_entity = self._normalize_visual_entity(data.get("focus_entity"), 0)
        visual_entities = [
            entity
            for index, raw in enumerate(data.get("visual_entities") or [])
            for entity in [self._normalize_visual_entity(raw, index)]
            if entity
        ]
        if not visual_entities:
            visual_entities = [
                item
                for item in page_visual_reading.get("visual_entities", [])
                if isinstance(item, dict)
            ]
        if focus_entity is None and visual_entities:
            focus_label = _safe_text(
                (page_visual_reading.get("story_interpretation") or {}).get("focus")
                if isinstance(page_visual_reading.get("story_interpretation"), dict)
                else ""
            ).lower()
            focus_entity = next(
                (
                    item
                    for item in visual_entities
                    if focus_label and focus_label in _safe_text(item.get("label")).lower()
                ),
                visual_entities[0],
            )
        frame_weight = _safe_text(data.get("frame_weight")).lower()
        if frame_weight not in {"critical", "normal", "bridge", "skip"}:
            frame_weight = "normal"
        try:
            tension_delta = int(scene_delta.get("tension_delta") or 0)
        except (TypeError, ValueError):
            tension_delta = 0
        text_binding = self._normalize_text_binding(
            data.get("text_binding"), classified_text_blocks
        )
        text_usage_strategy = self._normalize_text_usage_strategy(
            data.get("text_usage_strategy"),
            text_binding,
            classified_text_blocks,
        )
        writing_mode = self._determine_frame_writing_mode(
            classified_text_blocks, primary_dialogue or {}
        )
        packet = {
            "visual_summary": _safe_text(data.get("visual_summary")),
            "scene": _safe_text(data.get("scene")),
            "key_event": _safe_text(data.get("key_event")),
            "page_visual_reading": page_visual_reading,
            "visual_entities": visual_entities,
            "focus_entity": focus_entity or {},
            "non_human_entities": [
                item
                for item in visual_entities
                if isinstance(item, dict) and item.get("entity_type") != "human"
            ],
            "characters_present": [
                item
                for raw in (data.get("characters_present") or [])
                for item in [self._normalize_character_presence(raw, registry)]
                if item
            ],
            "classified_text_blocks": classified_text_blocks,
            "unregistered_chars": self._safe_string_list(data.get("unregistered_chars"))[:6],
            "primary_dialogue": {
                "block_id": _safe_text(primary_dialogue.get("block_id")),
                "speaker_char_id": _safe_text(primary_dialogue.get("speaker_char_id")),
                "translated_text": _clean_story_text_value(
                    primary_dialogue.get("translated_text") or ""
                ),
                "role": self._normalize_story_role(primary_dialogue.get("role")),
            },
            "secondary_texts": [
                _clean_story_text_value(item)
                for item in (data.get("secondary_texts") or [])
                if _clean_story_text_value(item)
            ][:5],
            "scene_delta": {
                "changed": bool(scene_delta.get("changed")),
                "time_jump": bool(scene_delta.get("time_jump")),
                "location_shift": bool(scene_delta.get("location_shift")),
                "tension_delta": tension_delta,
            },
            "continuity_hint": _safe_text(data.get("continuity_hint")),
            "episodic_fact": _safe_text(data.get("episodic_fact")),
            "text_binding": text_binding,
            "text_usage_strategy": text_usage_strategy,
            "inference_level": (
                _safe_text(data.get("inference_level")).lower()
                if _safe_text(data.get("inference_level")).lower() in {"none", "weak", "moderate"}
                else "none"
            ),
            "frame_weight": frame_weight,
            "confidence": _safe_confidence(data.get("confidence")),
            "uncertainty_notes": self._safe_string_list(data.get("uncertainty_notes")),
            "do_not_assume": sorted(
                set(
                    self._safe_string_list(data.get("do_not_assume"))
                    + self._safe_string_list(
                        (page_visual_reading.get("story_interpretation") or {}).get("do_not_assume")
                        if isinstance(page_visual_reading.get("story_interpretation"), dict)
                        else []
                    )
                )
            ),
            "new_char_flags": self._safe_string_list(data.get("new_char_flags")),
            "context_grounding": (
                data.get("context_grounding")
                if isinstance(data.get("context_grounding"), dict)
                else {}
            ),
            "model": _safe_text(data.get("_model")),
            "frame_writing_mode": writing_mode["mode"],
            "rewrite_policy": writing_mode["policy"],
            "trace_metadata": {
                "narration_weight": writing_mode["narration_weight"],
                "dialogue_weight": writing_mode["dialogue_weight"],
                "narration_count": writing_mode["narration_count"],
                "dialogue_count": writing_mode["dialogue_count"],
            },
        }
        speaker_char_id = packet["primary_dialogue"]["speaker_char_id"]
        if speaker_char_id and speaker_char_id not in self._character_registry_map(registry):
            packet["primary_dialogue"]["speaker_char_id"] = ""
        if not packet["primary_dialogue"]["translated_text"]:
            by_id = {
                _safe_text(block.get("block_id")): block
                for block in classified_text_blocks
                if isinstance(block, dict) and _safe_text(block.get("block_id"))
            }
            for text_id in packet["text_binding"].get("must_use", []):
                block = by_id.get(text_id)
                if block and _safe_text(block.get("translated_text")):
                    packet["primary_dialogue"] = {
                        "block_id": text_id,
                        "speaker_char_id": _safe_text(block.get("speaker_char_id")),
                        "translated_text": _clean_story_text_value(block.get("translated_text")),
                        "role": self._normalize_story_role(block.get("story_role")),
                    }
                    break
        if not packet["visual_summary"]:
            packet["visual_summary"] = self._truncate(
                " ".join([packet["scene"], packet["key_event"]]), 220
            )
        if not packet["episodic_fact"]:
            packet["episodic_fact"] = _safe_text(packet["key_event"] or packet["visual_summary"])
        return packet

    def _validate_frame_evidence_packet(
        self, packet: dict[str, Any], registry: dict[str, Any]
    ) -> list[str]:
        errors: list[str] = []
        if not packet.get("visual_summary") and not packet.get("key_event"):
            errors.append("missing_visual_core")
        focus_entity = (
            packet.get("focus_entity") if isinstance(packet.get("focus_entity"), dict) else {}
        )
        if focus_entity.get("entity_type") != "human" and focus_entity.get("is_main_candidate"):
            errors.append("non_human_focus_marked_as_main")
        char_ids = set(self._character_registry_map(registry).keys())
        for item in packet.get("characters_present", []):
            if item.get("char_id") not in char_ids:
                errors.append("character_not_in_registry")
        dialogue = packet.get("primary_dialogue") or {}
        if dialogue.get("translated_text") and self._contains_cjk_or_hangul(
            dialogue.get("translated_text") or ""
        ):
            errors.append("dialogue_contains_source_script")
        if packet.get("confidence", 0.0) < 0.65 and not packet.get("do_not_assume"):
            errors.append("missing_do_not_assume_for_low_confidence")
        if packet.get("frame_weight") not in {"critical", "normal", "bridge", "skip"}:
            errors.append("invalid_frame_weight")
        return sorted(set(errors))

    def _build_narration_plan(
        self,
        *,
        evidence: dict[str, Any],
        tension_level: int,
        rhythm_suggestion: str,
        suggested_composition: str,
    ) -> dict[str, Any]:
        text_binding = (
            evidence.get("text_binding") if isinstance(evidence.get("text_binding"), dict) else {}
        )
        must_use = [
            _safe_text(item) for item in text_binding.get("must_use", []) if _safe_text(item)
        ]
        optional = [
            _safe_text(item) for item in text_binding.get("optional", []) if _safe_text(item)
        ]
        blocks_by_id = {
            _safe_text(block.get("block_id")): block
            for block in evidence.get("classified_text_blocks", [])
            if isinstance(block, dict) and _safe_text(block.get("block_id"))
        }
        primary_text_id = must_use[0] if must_use else optional[0] if optional else ""
        primary_block = blocks_by_id.get(primary_text_id, {})
        primary_weight = (
            _safe_weight(primary_block.get("narrative_weight"), 1) if primary_block else 1
        )
        primary_role = _safe_text(primary_block.get("story_role"))
        placement = "mid_action"
        if primary_role in {"narration", "system", "sign"}:
            placement = "pre_action"
        if primary_weight >= 5 or _safe_text(primary_block.get("emotional_tone")) in {
            "shocked",
            "fear",
        }:
            placement = "delayed"
        structure: list[dict[str, str]] = []
        focus_entity = (
            evidence.get("focus_entity") if isinstance(evidence.get("focus_entity"), dict) else {}
        )
        focus_label = _safe_text(focus_entity.get("label") or evidence.get("scene"))
        key_event = _safe_text(evidence.get("key_event"))
        if _safe_text(evidence.get("scene")) or focus_label:
            structure.append(
                {
                    "step": "setup",
                    "source": "visual",
                    "focus": self._truncate(focus_label or _safe_text(evidence.get("scene")), 80),
                }
            )
        if key_event:
            structure.append(
                {"step": "action", "source": "visual", "focus": self._truncate(key_event, 120)}
            )
        if primary_text_id:
            structure.append(
                {
                    "step": "text_insert",
                    "source": "text",
                    "text_id": primary_text_id,
                    "placement": placement,
                    "style": "quote" if primary_block.get("keep_as_quote") else "paraphrase",
                }
            )
        if _safe_text(evidence.get("episodic_fact")) and rhythm_suggestion != "short_impact":
            structure.append(
                {
                    "step": "consequence",
                    "source": "visual",
                    "focus": self._truncate(_safe_text(evidence.get("episodic_fact")), 120),
                }
            )
        if not structure:
            structure.append(
                {"step": "setup", "source": "visual", "focus": "diễn biến trong khung hình"}
            )
        pacing = (
            "fast"
            if rhythm_suggestion == "short_impact"
            else "slow" if rhythm_suggestion == "bridge" else "medium"
        )
        energy_curve = (
            "spike"
            if primary_weight >= 5 or tension_level >= 8
            else "rise" if tension_level >= 6 else "flat"
        )
        return {
            "structure": structure[:5],
            "pacing": pacing,
            "sentence_count": 1 if suggested_composition != "silent_bridge" else 1,
            "energy_curve": energy_curve,
            "text_strategy": (
                evidence.get("text_usage_strategy")
                if isinstance(evidence.get("text_usage_strategy"), dict)
                else {
                    "mode": "paraphrase",
                    "max_quotes": 1,
                    "force_quote": False,
                    "allow_paraphrase": True,
                }
            ),
            "must_use_text_ids": must_use[:4],
            "optional_text_ids": optional[:6],
        }

    def _run_frame_evidence_extractor(
        self,
        *,
        image_path: str,
        story_name: str,
        frame_index: int,
        total_frames: int,
        story_context: dict[str, Any],
        working_state: dict[str, Any],
        registry: dict[str, Any],
        classified_text_blocks: list[dict[str, Any]],
        recent_evidence: list[dict[str, Any]],
        retrieved_docs: list[dict[str, Any]],
        page_visual_reading: dict[str, Any],
    ) -> dict[str, Any]:
        max_attempts = self._quality_retry_attempts()
        system = (
            "Bạn là Frame Evidence Extractor. Nguồn sự thật là ảnh hiện tại và classified_text_blocks. "
            "Bạn phải rút evidence từ page_visual_reading chi tiết, text đã phân loại và context gần. "
            "Không viết narration_text. Không suy diễn plot ngoài evidence. Nếu mơ hồ, ghi do_not_assume. "
            "Không ép quái thú/vật thể/hiệu ứng thành nhân vật hoặc main."
        )
        base_payload = {
            "stage": 3,
            "story_name": story_name,
            "frame_index": frame_index + 1,
            "total_frames": total_frames,
            "story_context": story_context,
            "story_state": working_state,
            "character_registry": registry,
            "page_visual_reading": page_visual_reading,
            "classified_text_blocks": classified_text_blocks,
            "recent_evidence": recent_evidence,
            "retrieved_docs": retrieved_docs,
            "output_schema": {
                "visual_summary": "",
                "scene": "",
                "key_event": "",
                "visual_entities": [],
                "focus_entity": {
                    "entity_id": "",
                    "label": "",
                    "entity_type": "human|monster|beast|spirit|animal|object|weapon|magic_effect|environment|system_text|group|unknown",
                    "position": "",
                    "appearance": "",
                    "expression": "",
                    "action": "",
                    "role_in_frame": "",
                    "is_human_character": False,
                    "is_main_candidate": False,
                    "confidence": 0.0,
                    "do_not_call_as": [],
                },
                "characters_present": [
                    {
                        "char_id": "",
                        "match_confidence": 0.0,
                        "emotion": "",
                        "action": "",
                        "position": "",
                    }
                ],
                "unregistered_chars": [],
                "primary_dialogue": {
                    "block_id": "",
                    "speaker_char_id": "",
                    "translated_text": "",
                    "role": "dialogue|thought|narration|unknown",
                },
                "secondary_texts": [],
                "text_binding": {"must_use": [], "optional": []},
                "text_usage_strategy": {
                    "mode": "quote|paraphrase|mix",
                    "max_quotes": 1,
                    "force_quote": False,
                    "allow_paraphrase": True,
                },
                "inference_level": "none|weak|moderate",
                "scene_delta": {
                    "changed": False,
                    "time_jump": False,
                    "location_shift": False,
                    "tension_delta": 0,
                },
                "continuity_hint": "",
                "episodic_fact": "",
                "frame_weight": "critical|normal|bridge|skip",
                "confidence": 0.0,
                "uncertainty_notes": [],
                "do_not_assume": [],
                "new_char_flags": [],
                "context_grounding": {
                    "recent_context_used": [],
                    "rag_facts_used": [],
                    "current_frame_overrides_context": [],
                },
            },
            "rules": [
                "Ảnh hiện tại/page_visual_reading quyết định thứ đang xuất hiện; context chỉ giải thích vì sao nó quan trọng.",
                "characters_present chỉ dùng char_id trong registry khi thực thể là người/human và match đủ chắc.",
                "Nếu focus_entity là monster/beast/object/magic_effect thì không được đánh dấu is_main_candidate.",
                "unregistered_chars chỉ ghi mô tả an toàn khi thấy người mới không có trong registry.",
                "primary_dialogue lấy từ classified_text_blocks, không tự chế lời thoại.",
                "Nếu classified_text_blocks có narrative_weight >=4 hoặc is_plot_critical=true thì block_id đó phải nằm trong text_binding.must_use.",
                "text_usage_strategy quyết định cách Writer dùng text: quote cho câu ngắn có lực, paraphrase cho text dài, mix cho cảnh vừa hành động vừa có câu nhấn.",
                "Cho phép suy luận nhẹ khi ảnh và text cùng chỉ về một hướng, nhưng phải đánh dấu inference_level=weak/moderate; không suy luận plot mới.",
                "frame_weight=skip chỉ khi không có nội dung truyện đáng đọc/kể.",
                "Nếu context nói main đang ở gần nhưng ảnh chỉ thấy quái/vật thể, ghi trong context_grounding và không gọi quái là main.",
            ],
        }
        validation_errors: list[str] = []
        last_packet: dict[str, Any] | None = None
        for attempt in range(1, max_attempts + 1):
            payload: dict[str, Any] = base_payload
            if attempt > 1:
                payload = {
                    "original_context": base_payload,
                    "previous_output": last_packet or {},
                    "validation_errors": validation_errors,
                    "repair_rules": [
                        "Không thêm dữ kiện mới, chỉ sửa JSON theo ảnh và classified_text_blocks.",
                        "Nếu speaker/character không chắc, bỏ char_id và ghi uncertainty_notes.",
                        "Nếu focus là quái/vật thể/hiệu ứng, sửa entity_type và bỏ is_main_candidate.",
                        "Nếu confidence thấp, bắt buộc ghi do_not_assume.",
                    ],
                }
            data = self._chat_json(
                tool_name="narrator",
                system=system,
                user_payload=payload,
                image_path=image_path,
                temperature=0.15 if attempt == 1 else 0.05,
                max_tokens=1900,
            )
            packet = self._normalize_frame_evidence_packet(
                data,
                registry=registry,
                classified_text_blocks=classified_text_blocks,
                page_visual_reading=page_visual_reading,
            )
            packet["attempt"] = attempt
            validation_errors = self._validate_frame_evidence_packet(packet, registry)
            if not validation_errors:
                return packet
            last_packet = packet
        raise AIProviderError(
            f"frame_evidence_extractor_failed: {' | '.join(validation_errors)}",
            error_code="frame_evidence_validation_failed",
            retryable=False,
        )

    def _run_continuity_resolver(
        self,
        *,
        evidence: dict[str, Any],
        working_state: dict[str, Any],
        registry: dict[str, Any],
        recent_narrations: list[str],
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        scene_delta = (
            evidence.get("scene_delta") if isinstance(evidence.get("scene_delta"), dict) else {}
        )
        try:
            tension_delta = int(scene_delta.get("tension_delta") or 0)
        except (TypeError, ValueError):
            tension_delta = 0
        tension_level = max(
            1, min(10, int(working_state.get("tension_level") or 4) + tension_delta)
        )
        active_chars = [
            _safe_text(item.get("char_id"))
            for item in evidence.get("characters_present", [])
            if _safe_text(item.get("char_id"))
        ][:6]
        resolved_names = {
            char_id: self._character_display_name(char_id, registry) for char_id in active_chars
        }
        primary_dialogue = evidence.get("primary_dialogue") or {}
        if evidence.get("frame_weight") == "skip":
            suggested_composition = "silent_bridge"
        elif _safe_text(primary_dialogue.get("translated_text")):
            suggested_composition = (
                "narration_plus_quote" if evidence.get("key_event") else "quote_only"
            )
        elif evidence.get("frame_weight") == "bridge":
            suggested_composition = "silent_bridge"
        else:
            suggested_composition = "narration_only"
        rhythm_suggestion = (
            "short_impact"
            if tension_level >= 8
            else "bridge" if evidence.get("frame_weight") == "bridge" else "normal"
        )
        opener_blacklist = self._build_recent_openers(recent_narrations, limit=8)
        narration_plan = self._build_narration_plan(
            evidence=evidence,
            tension_level=tension_level,
            rhythm_suggestion=rhythm_suggestion,
            suggested_composition=suggested_composition,
        )
        enriched = dict(evidence)
        story_interpretation = (
            evidence.get("page_visual_reading", {}).get("story_interpretation")
            if isinstance(evidence.get("page_visual_reading"), dict)
            and isinstance(
                evidence.get("page_visual_reading", {}).get("story_interpretation"), dict
            )
            else {}
        )
        enriched.update(
            {
                "resolved_char_names": resolved_names,
                "suggested_composition": suggested_composition,
                "rhythm_suggestion": rhythm_suggestion,
                "narration_plan": narration_plan,
                "opener_blacklist": opener_blacklist,
                "visual_grounding_contract": {
                    "current_frame_is_truth": True,
                    "recent_frames_explain_why": True,
                    "rag_only_names_when_visual_match": True,
                    "main_visible": bool(story_interpretation.get("main_visible")),
                    "main_confidence": _safe_confidence(
                        story_interpretation.get("main_confidence")
                    ),
                },
                "tension_context": {
                    "level": tension_level,
                    "delta": tension_delta,
                    "chapter_mood": _safe_text(working_state.get("chapter_mood") or "building"),
                },
            }
        )
        next_state = dict(working_state)
        next_state["current_arc"] = _safe_text(
            evidence.get("continuity_hint") or working_state.get("current_arc")
        )
        next_state["active_chars"] = active_chars
        next_state["tension_level"] = tension_level
        next_state["last_key_event"] = _safe_text(
            evidence.get("key_event") or working_state.get("last_key_event")
        )
        if _safe_text(primary_dialogue.get("translated_text")):
            next_state["frames_since_dialogue"] = 0
        else:
            next_state["frames_since_dialogue"] = (
                int(working_state.get("frames_since_dialogue") or 0) + 1
            )
        next_state["last_character_speaking"] = _safe_text(
            primary_dialogue.get("speaker_char_id") or working_state.get("last_character_speaking")
        )
        next_state["rhythm_pattern"] = (working_state.get("rhythm_pattern") or [])[-9:] + [
            rhythm_suggestion
        ]
        return enriched, next_state
