"""_context_engine.py — Narrative Context Engine vA Final Check.

ContextEngineMixin: rule-based context resolution (frame_role, tempo,
character resolution, must_include/avoid, continuity, open_threads,
salience). FinalCheckMixin: code-based validator cho text_tts.
"""

from __future__ import annotations

import re
from typing import Any

from app_backend.services.story_agent._summary import (
    classify_text_role,
    rewrite_policy_for_text_role,
)
from app_backend.services.story_agent._text_utils import (
    _safe_confidence,
    _safe_text,
)

_CJK_HANGUL_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uff00-\uffef\uac00-\ud7af]")
_TECHNICAL_TOKENS = frozenset(
    {
        "ocr",
        "khung hình",
        "trong ảnh",
        "text",
        "nhân vật chính",
        "nam chính",
        "nữ chính",
    }
)
_CONNECTOR_WORDS = frozenset(
    {
        "ngay sau đó",
        "lúc này",
        "trong khi đó",
        "sau đó",
        "bỗng nhiên",
        "đột nhiên",
    }
)
_VALID_FRAME_ROLES = frozenset(
    {
        "action",
        "dialogue",
        "reaction",
        "reveal",
        "bridge",
        "silence",
        "system",
        "transition",
    }
)
_VALID_TEMPOS = frozenset({"short", "medium", "emphasis"})
_SALIENCE_MAP: dict[str, int] = {
    "death": 10,
    "major_reveal": 9,
    "plot_dialogue": 8,
    "emotional_dialogue": 7,
    "expression_change": 6,
    "action": 5,
    "setting": 4,
    "camera_angle": 3,
    "background_detail": 2,
    "sfx": 1,
    "decorative": 1,
}


# ---------------------------------------------------------------------------
# ContextEngineMixin
# ---------------------------------------------------------------------------


class ContextEngineMixin:
    """Narrative Context Engine — rule-based context resolution.

    Quyết d?nh frame_role, tempo, character resolution, must_include/must_avoid,
    continuity_line, open_threads, salience scores. Hoàn toàn rule-based.
    """

    # -- Public API ---------------------------------------------------------

    def _build_context_packet(
        self,
        *,
        evidence_packet: dict[str, Any],
        working_memory: dict[str, Any],
        hard_memory: list[dict[str, Any]],
        uncertain_memory: list[dict[str, Any]],
        style_memory: dict[str, Any],
        retrieved_docs: list[dict[str, Any]],
        character_registry: dict[str, Any],
        frame_index: int,
        total_frames: int,
    ) -> dict[str, Any]:
        try:
            frame_role = self._resolve_frame_role(evidence_packet, working_memory)
        except Exception as exc:
            self.logger.warning("context_engine:frame_role_failed error=%s", exc)
            frame_role = "bridge"

        try:
            tempo = self._resolve_tempo(
                frame_role=frame_role,
                tension_level=int(working_memory.get("tension_level", 4)),
                tension_curve=list(working_memory.get("tension_curve", [])),
                consecutive_emphasis_count=int(working_memory.get("consecutive_emphasis_count", 0)),
            )
        except Exception as exc:
            self.logger.warning("context_engine:tempo_failed error=%s", exc)
            tempo = "short"

        try:
            resolved_characters = self._resolve_characters(
                evidence_packet=evidence_packet,
                hard_memory=hard_memory,
                uncertain_memory=uncertain_memory,
                character_registry=character_registry,
                character_reference_memory=working_memory.get("character_reference_memory", {}),
            )
        except Exception as exc:
            self.logger.warning("context_engine:resolve_characters_failed error=%s", exc)
            resolved_characters = []

        try:
            must_include = self._build_must_include(evidence_packet, salience_threshold=6)
        except Exception as exc:
            self.logger.warning("context_engine:must_include_failed error=%s", exc)
            must_include = []

        try:
            must_avoid = self._build_must_avoid(
                evidence_packet, uncertain_memory, resolved_characters
            )
        except Exception as exc:
            self.logger.warning("context_engine:must_avoid_failed error=%s", exc)
            must_avoid = []

        try:
            continuity_line = self._resolve_continuity_line(
                frame_role, working_memory, evidence_packet
            )
        except Exception as exc:
            self.logger.warning("context_engine:continuity_line_failed error=%s", exc)
            continuity_line = ""

        try:
            open_threads = self._update_open_threads(
                current_threads=list(working_memory.get("open_threads", [])),
                evidence_packet=evidence_packet,
                frame_role=frame_role,
            )
        except Exception as exc:
            self.logger.warning("context_engine:open_threads_failed error=%s", exc)
            open_threads = list(working_memory.get("open_threads", []))[:6]

        composition_mode = self._determine_composition_mode(frame_role, evidence_packet)
        target_text_shape = self._build_target_text_shape(tempo)
        story_beat = self._derive_story_beat(evidence_packet)
        main_event = _safe_text(
            evidence_packet.get("key_event") or evidence_packet.get("visual_event") or ""
        )
        tension_level = max(1, min(10, int(working_memory.get("tension_level", 4))))
        narrative_pressure = self._derive_narrative_pressure(tension_level, frame_role)
        reveal_priority = frame_role in {"reveal", "action"}
        avoid_absolute_claims = len(must_avoid) > 0
        energy_target = self._derive_energy_target(
            tension_level,
            list(working_memory.get("tension_curve", [])),
            frame_role,
        )
        focus_subject = self._derive_focus_subject(evidence_packet, resolved_characters)
        risk_flags = self._derive_risk_flags(evidence_packet, must_avoid, continuity_line)

        scene_raw = evidence_packet.get("scene", {})
        current_scene = _safe_text(
            scene_raw.get("setting", "") if isinstance(scene_raw, dict) else scene_raw
        )

        continuity_state_update = {
            "last_event": main_event,
            "active_characters": [
                c.get("character_id", "") for c in resolved_characters if c.get("character_id")
            ],
            "open_threads": open_threads,
            "current_scene": current_scene,
            "tension_level": tension_level,
            "tension_delta": 0,
        }

        packet = {
            "schema_version": "1.0",
            "frame_index": frame_index,
            "target_key": f"frame-{frame_index}",
            "frame_role": frame_role,
            "tempo": tempo,
            "story_beat": story_beat,
            "main_event": main_event,
            "continuity_line": continuity_line,
            "resolved_characters": resolved_characters,
            "character_reference_lock": {
                c["character_id"]: {
                    "display_name": c.get("display_name", ""),
                    "narrator_ref": c.get("narrator_ref", ""),
                    "pronoun": c.get("pronoun", ""),
                    "confidence": c.get("confidence", 0.0),
                    "usage_rule": c.get("usage_rule", "describe_only"),
                    "first_label": c.get("first_label", ""),
                    "short_label": c.get("short_label", ""),
                    "forbidden_refs": c.get("forbidden_refs", []),
                }
                for c in resolved_characters
                if c.get("character_id")
            },
            "must_include": must_include,
            "may_include": [],
            "must_avoid": must_avoid,
            "ocr_blocks": self._build_text_context_blocks(evidence_packet.get("ocr_blocks") or []),
            "composition_mode": composition_mode,
            "target_text_shape": target_text_shape,
            "narrative_pressure": narrative_pressure,
            "focus_subject": focus_subject,
            "reveal_priority": reveal_priority,
            "avoid_absolute_claims": avoid_absolute_claims,
            "energy_target": energy_target,
            "continuity_state_update": continuity_state_update,
            "open_threads": open_threads,
            "tension_level": tension_level,
            "risk_flags": risk_flags,
        }
        return packet

    def _build_text_context_blocks(self, ocr_blocks: list[Any]) -> list[dict[str, Any]]:
        text_blocks: list[dict[str, Any]] = []
        if not isinstance(ocr_blocks, list):
            return text_blocks
        for index, block in enumerate(ocr_blocks):
            if not isinstance(block, dict):
                continue
            text = _safe_text(block.get("translated_text") or block.get("raw_text"))
            if not text:
                continue
            enriched = dict(block)
            text_role = classify_text_role(enriched)
            enriched["text_role"] = text_role
            enriched["rewrite_policy"] = rewrite_policy_for_text_role(text_role)
            enriched["order"] = enriched.get("order", index + 1)
            if text_role == "dialogue":
                enriched["writer_hint"] = (
                    "Giữ ý thoại chính trong ngoặc kép nếu quan trọng, thêm cue cảm xúc ngắn."
                )
            elif text_role == "thought":
                enriched["writer_hint"] = (
                    "Diễn thành nội tâm mềm, không biến thành lời thoại ngoài miệng."
                )
            elif text_role == "narration":
                enriched["writer_hint"] = (
                    "Có thể viết lại như lời dẫn truyện hoặc chèn mô tả nhẹ để mượt hơn."
                )
            elif text_role == "system":
                enriched["writer_hint"] = (
                    "Cô đọng thành thông tin truyện, không bê nguyên bảng hệ thống dài."
                )
            elif text_role == "sfx":
                enriched["writer_hint"] = "Chỉ dùng làm nhịp âm thanh nếu giúp câu có lực."
            else:
                enriched["writer_hint"] = "Dùng làm ngữ cảnh, không bắt buộc đọc nguyên."
            text_blocks.append(enriched)
        return text_blocks

    # -- Frame Role ---------------------------------------------------------

    def _resolve_frame_role(
        self,
        evidence_packet: dict[str, Any],
        working_memory: dict[str, Any],
    ) -> str:
        scene_delta = evidence_packet.get("scene_delta") or {}
        if not isinstance(scene_delta, dict):
            scene_delta = {}

        if scene_delta.get("location_shift") or scene_delta.get("time_jump"):
            return "transition"

        frame_weight = _safe_text(evidence_packet.get("frame_weight", "")).lower()
        if frame_weight == "skip":
            return "silence"
        if frame_weight == "bridge":
            return "bridge"

        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        if not isinstance(ocr_blocks, list):
            ocr_blocks = []

        dialogue_count = 0
        action_indicators = 0
        system_count = 0
        for block in ocr_blocks:
            if not isinstance(block, dict):
                continue
            btype = _safe_text(block.get("type", "")).lower()
            importance = _safe_text(block.get("importance", "")).lower()
            if btype == "dialogue" and importance in ("high", "medium"):
                dialogue_count += 1
            elif btype == "system":
                system_count += 1
            if btype in ("sfx", "skill_name"):
                action_indicators += 1

        visual_event = _safe_text(
            evidence_packet.get("visual_event") or evidence_packet.get("key_event", "")
        ).lower()

        if system_count > 0 and dialogue_count == 0:
            return "system"

        if dialogue_count >= 2:
            return "dialogue"
        if dialogue_count == 1 and action_indicators == 0:
            return "dialogue"

        if action_indicators >= 2 or any(
            kw in visual_event for kw in ["tấn công", "chiến đấu", "đánh", "chạy", "lao", "nhảy"]
        ):
            return "action"

        if dialogue_count == 0 and action_indicators == 0 and not visual_event:
            return "silence"

        characters_visible = evidence_packet.get("characters_visible") or []
        if isinstance(characters_visible, list) and len(characters_visible) > 0:
            emotions = set()
            for c in characters_visible:
                if isinstance(c, dict):
                    em = _safe_text(c.get("emotion", "")).lower()
                    if em:
                        emotions.add(em)
            if emotions & {
                "shock",
                "fear",
                "sad",
                "anger",
                "surprise",
                "ngạc nhiên",
                "sợ hãi",
                "tức giận",
            }:
                return "reaction"

        if any(
            kw in visual_event for kw in ["phát hiện", "tiết lộ", "hé lộ", "lộ diện", "thực ra"]
        ):
            return "reveal"

        return "action"

    # -- Tempo --------------------------------------------------------------

    def _resolve_tempo(
        self,
        frame_role: str,
        tension_level: int,
        tension_curve: list[int],
        consecutive_emphasis_count: int,
    ) -> str:
        if frame_role == "silence":
            return "short"
        if frame_role == "bridge":
            return "short"
        if frame_role == "system":
            return "short"
        if frame_role == "transition":
            return "short"

        tension_curve = tension_curve[-10:] if len(tension_curve) > 10 else tension_curve

        if len(tension_curve) >= 5:
            flat = all(abs(v - tension_curve[0]) <= 1 for v in tension_curve[-5:])
            if flat:
                current = self._infer_current_tempo(tension_curve)
                if current == "medium":
                    return "short"
                return "emphasis"

        if tension_level >= 8:
            if consecutive_emphasis_count < 2:
                return "emphasis"
            return "medium"
        if tension_level >= 6:
            return "medium"
        if tension_level <= 3:
            if frame_role in {"reaction", "reveal"}:
                return "medium"
            return "short"

        return "medium"

    def _infer_current_tempo(self, curve: list[int]) -> str:
        if not curve:
            return "medium"
        avg = sum(curve[-3:]) / max(len(curve[-3:]), 1)
        if avg >= 7:
            return "emphasis"
        if avg <= 3:
            return "short"
        return "medium"

    # -- Character Resolution -----------------------------------------------

    def _resolve_characters(
        self,
        evidence_packet: dict[str, Any],
        hard_memory: list[dict[str, Any]],
        uncertain_memory: list[dict[str, Any]],
        character_registry: dict[str, Any],
        character_reference_memory: dict[str, str],
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        characters_visible = evidence_packet.get("characters_visible") or []
        if not isinstance(characters_visible, list):
            return results

        for char_data in characters_visible:
            if not isinstance(char_data, dict):
                continue
            resolved = self._resolve_single_character(
                char_data, character_registry, character_reference_memory
            )
            if resolved:
                results.append(resolved)

        return results

    def _resolve_single_character(
        self,
        char_data: dict[str, Any],
        character_registry: dict[str, Any],
        character_reference_memory: dict[str, str],
    ) -> dict[str, Any] | None:
        visual_id = _safe_text(char_data.get("visual_id", ""))
        matched_char_id = _safe_text(
            char_data.get("matched_character_id") or char_data.get("char_id", "")
        )
        display_hint = _safe_text(char_data.get("display_hint", ""))
        confidence = _safe_confidence(char_data.get("match_confidence", 0.0))

        if not visual_id and not matched_char_id:
            return None

        if not matched_char_id:
            return {
                "visual_id": visual_id,
                "character_id": "",
                "display_name": display_hint or "unknown",
                "narrator_ref": display_hint or "unknown",
                "pronoun": "",
                "confidence": min(confidence, 0.5),
                "usage_rule": "describe_only",
                "first_label": display_hint,
                "short_label": display_hint,
                "forbidden_refs": [],
            }

        registry_entry = self._safe_registry_lookup(matched_char_id, character_registry)

        if confidence >= 0.75:
            usage_rule = "can_name"
        elif confidence >= 0.55:
            usage_rule = "neutral_ref"
        else:
            usage_rule = "describe_only"

        display_name = (
            registry_entry.get("canonical_name", "") if registry_entry else matched_char_id
        )
        alias_safe = registry_entry.get("alias_safe", "") if registry_entry else display_hint

        stored_ref = character_reference_memory.get(matched_char_id, "")
        if stored_ref and usage_rule != "describe_only":
            narrator_ref = stored_ref
        elif usage_rule == "can_name":
            narrator_ref = display_name
        elif usage_rule == "neutral_ref":
            narrator_ref = alias_safe or display_hint
        else:
            narrator_ref = alias_safe or display_hint

        pronoun = _safe_text(registry_entry.get("pronoun", "")) if registry_entry else ""

        forbidden_refs: list[str] = []
        if registry_entry:
            forbidden_refs = [
                _safe_text(r) for r in registry_entry.get("forbidden_refs", []) if _safe_text(r)
            ]

        first_label = (
            _safe_text(registry_entry.get("first_label", ""))
            if registry_entry
            else alias_safe or display_hint
        )
        short_label = (
            _safe_text(registry_entry.get("short_label", "")) if registry_entry else narrator_ref
        )

        return {
            "visual_id": visual_id,
            "character_id": matched_char_id,
            "display_name": display_name,
            "narrator_ref": narrator_ref,
            "pronoun": pronoun,
            "confidence": confidence,
            "usage_rule": usage_rule,
            "first_label": first_label,
            "short_label": short_label,
            "forbidden_refs": forbidden_refs,
        }

    def _safe_registry_lookup(
        self,
        char_id: str,
        character_registry: dict[str, Any],
    ) -> dict[str, Any] | None:
        if not isinstance(character_registry, dict):
            return None
        direct = character_registry.get(char_id)
        if isinstance(direct, dict):
            return direct
        characters_map = character_registry.get("characters")
        if isinstance(characters_map, dict):
            entry = characters_map.get(char_id)
            if isinstance(entry, dict):
                return entry
        for key, value in character_registry.items():
            if isinstance(value, dict) and value.get("char_id") == char_id:
                return value
        return None

    # -- Must Include / Must Avoid -------------------------------------------

    def _build_must_include(
        self,
        evidence_packet: dict[str, Any],
        salience_threshold: int = 6,
    ) -> list[str]:
        must_include: list[str] = []
        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        if isinstance(ocr_blocks, list):
            for block in ocr_blocks:
                if not isinstance(block, dict):
                    continue
                importance = _safe_text(block.get("importance", "")).lower()
                salience = int(block.get("salience_score", 0))
                if salience < salience_threshold and importance != "high":
                    continue
                translated = _safe_text(block.get("translated_text", ""))
                if translated:
                    must_include.append(translated)

        visual_event = _safe_text(
            evidence_packet.get("visual_event") or evidence_packet.get("key_event", "")
        )
        if visual_event and not must_include:
            must_include.append(visual_event)

        do_not_assume = evidence_packet.get("do_not_assume") or []
        must_include = [m for m in must_include if m not in do_not_assume]
        return must_include[:6]

    def _build_must_avoid(
        self,
        evidence_packet: dict[str, Any],
        uncertain_memory: list[dict[str, Any]],
        resolved_characters: list[dict[str, Any]],
    ) -> list[str]:
        must_avoid: list[str] = []

        do_not_assume = evidence_packet.get("do_not_assume") or []
        if isinstance(do_not_assume, list):
            must_avoid.extend([_safe_text(item) for item in do_not_assume if _safe_text(item)])

        uncertainties = evidence_packet.get("uncertainties") or []
        if isinstance(uncertainties, list):
            must_avoid.extend([_safe_text(item) for item in uncertainties if _safe_text(item)])

        for mem in uncertain_memory:
            if not isinstance(mem, dict):
                continue
            if mem.get("allowed_usage") == "do_not_state_as_fact":
                content = _safe_text(mem.get("content", ""))
                if content:
                    must_avoid.append(content)

        for char_data in resolved_characters:
            if not isinstance(char_data, dict):
                continue
            usage = _safe_text(char_data.get("usage_rule", ""))
            display_name = _safe_text(char_data.get("display_name", ""))
            if usage == "describe_only" and display_name:
                must_avoid.append(display_name)
            narrator_ref = _safe_text(char_data.get("narrator_ref", ""))
            if usage == "neutral_ref" and narrator_ref:
                must_avoid.append(narrator_ref)
            forbidden = char_data.get("forbidden_refs") or []
            if isinstance(forbidden, list):
                must_avoid.extend([r for r in forbidden if _safe_text(r)])

        seen: set[str] = set()
        deduped: list[str] = []
        for item in must_avoid:
            key = item.lower().strip()
            if key and key not in seen:
                seen.add(key)
                deduped.append(item)
        return deduped

    # -- Continuity Line ----------------------------------------------------

    def _resolve_continuity_line(
        self,
        frame_role: str,
        working_memory: dict[str, Any],
        evidence_packet: dict[str, Any],
    ) -> str:
        if frame_role == "action":
            return ""

        if frame_role == "transition":
            scene = evidence_packet.get("scene", {})
            setting = _safe_text(scene.get("setting", "") if isinstance(scene, dict) else scene)
            visual_event = _safe_text(
                evidence_packet.get("visual_event") or evidence_packet.get("key_event", "")
            )
            if setting:
                return f"Khung cảnh chuyển sang {setting.lower()}"
            if visual_event:
                return f"Mạch truyện chuyển: {visual_event[:60]}"
            return "Có một sự chuyển cảnh"

        if frame_role in {"bridge", "silence"}:
            last_event = _safe_text(
                working_memory.get("last_event") or working_memory.get("last_key_event", "")
            )
            if last_event:
                return f"Sau {last_event[:40].lower()}"
            return ""

        if frame_role in {"reaction", "dialogue", "reveal"}:
            last_event = _safe_text(
                working_memory.get("last_event") or working_memory.get("last_key_event", "")
            )
            if last_event:
                return f"Ngay sau {last_event[:40].lower()}"
            main_event = _safe_text(
                evidence_packet.get("key_event") or evidence_packet.get("visual_event", "")
            )
            if main_event:
                return f"Trong khi đó, {main_event[:60].lower()}"
            return ""

        if frame_role == "system":
            return ""

        return ""

    # -- Open Threads -------------------------------------------------------

    def _update_open_threads(
        self,
        current_threads: list[str],
        evidence_packet: dict[str, Any],
        frame_role: str,
    ) -> list[str]:
        threads = list(current_threads)
        visual_event = _safe_text(
            evidence_packet.get("visual_event") or evidence_packet.get("key_event", "")
        )

        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        if isinstance(ocr_blocks, list):
            for block in ocr_blocks:
                if not isinstance(block, dict):
                    continue
                raw = _safe_text(block.get("raw_text", ""))
                translated = _safe_text(block.get("translated_text", ""))
                text = translated or raw
                if not text:
                    continue
                if "?" in text or "..." in text:
                    thread = f"{text[:60]}... (chưa được trả lời)"
                    if thread not in threads:
                        threads.append(thread)

        if frame_role == "reveal":
            resolved_topic = visual_event[:60] if visual_event else ""
            if resolved_topic:
                threads = [t for t in threads if resolved_topic.lower() not in t.lower()]

        if frame_role == "transition":
            threads.clear()

        scene_delta = evidence_packet.get("scene_delta") or {}
        if isinstance(scene_delta, dict) and scene_delta.get("changed"):
            threads = [t for t in threads if not t.startswith("khung cảnh")]
            if visual_event:
                new_thread = f"Tình huống: {visual_event[:60]}"
                if new_thread not in threads:
                    threads.append(new_thread)

        return threads[:6]

    # -- Salience -----------------------------------------------------------

    def _assign_salience_scores(
        self,
        evidence_packet: dict[str, Any],
    ) -> dict[str, Any]:
        result = dict(evidence_packet)

        visual_event = _safe_text(
            evidence_packet.get("visual_event") or evidence_packet.get("key_event", "")
        ).lower()
        event_score = self._score_visual_event(visual_event)
        result["_visual_event_salience"] = event_score

        ocr_blocks = result.get("ocr_blocks") or []
        if isinstance(ocr_blocks, list):
            scored_blocks = []
            for block in ocr_blocks:
                if not isinstance(block, dict):
                    continue
                block = dict(block)
                block["salience_score"] = self._score_ocr_block(block)
                scored_blocks.append(block)
            result["ocr_blocks"] = scored_blocks

        characters_visible = result.get("characters_visible") or []
        if isinstance(characters_visible, list):
            scored_chars = []
            for char_data in characters_visible:
                if not isinstance(char_data, dict):
                    continue
                char_data = dict(char_data)
                char_data["salience_score"] = self._score_character_evidence(char_data)
                scored_chars.append(char_data)
            result["characters_visible"] = scored_chars

        salience_scores = result.get("salience_scores") or {}
        if not isinstance(salience_scores, dict):
            salience_scores = {}
        salience_scores["_visual_event"] = event_score
        result["salience_scores"] = salience_scores

        return result

    def _score_visual_event(self, event_text: str) -> int:
        high_impact = {
            "chết",
            "hy sinh",
            "giết",
            "sát hại",
            "tiết lộ",
            "lộ diện",
            "phát hiện",
        }
        medium_impact = {
            "tấn công",
            "chiến đấu",
            "đánh nhau",
            "giận dữ",
            "khóc",
        }
        if any(kw in event_text for kw in high_impact):
            return 9
        if any(kw in event_text for kw in medium_impact):
            return 7
        if event_text:
            return 5
        return 2

    def _score_ocr_block(self, block: dict[str, Any]) -> int:
        btype = _safe_text(block.get("type", "")).lower()
        importance = _safe_text(block.get("importance", "")).lower()
        if btype == "dialogue" and importance == "high":
            return 8
        if btype == "dialogue":
            return 7
        if btype == "thought" and importance == "high":
            return 6
        if btype == "narration_box":
            return 5
        if btype == "system":
            return 4
        if btype in ("sfx", "skill_name", "sign_ui"):
            return 2
        return 3

    def _score_character_evidence(self, char_data: dict[str, Any]) -> int:
        emotion = _safe_text(char_data.get("emotion", "")).lower()
        high_emotion = {"shock", "fear", "anger", "rage", "grief"}
        if emotion in high_emotion:
            return 8
        mid_emotion = {"sad", "surprise", "determined"}
        if emotion in mid_emotion:
            return 6
        action = _safe_text(char_data.get("action", "")).lower()
        if action:
            return 5
        return 3

    # -- Composition Mode ---------------------------------------------------

    def _determine_composition_mode(
        self,
        frame_role: str,
        evidence_packet: dict[str, Any],
    ) -> str:
        mapping: dict[str, str] = {
            "dialogue": "narration_plus_quote",
            "action": "narration_only",
            "reaction": "narration_only",
            "reveal": "reveal",
            "bridge": "bridge",
            "silence": "narration_only",
            "system": "narration_only",
            "transition": "narration_only",
        }
        mode = mapping.get(frame_role, "narration_only")

        if mode == "narration_plus_quote":
            ocr_blocks = evidence_packet.get("ocr_blocks") or []
            has_dialogue = any(
                isinstance(b, dict) and _safe_text(b.get("type", "")).lower() == "dialogue"
                for b in ocr_blocks
            )
            if not has_dialogue:
                return "narration_only"

        return mode

    # -- Target Text Shape --------------------------------------------------

    def _build_target_text_shape(self, tempo: str) -> dict[str, Any]:
        shape_map = {
            "short": {
                "sentences": "1",
                "max_chars_soft": 90,
                "max_chars_hard": 240,
                "quote_policy": "optional",
            },
            "medium": {
                "sentences": "1-2",
                "max_chars_soft": 150,
                "max_chars_hard": 240,
                "quote_policy": "optional",
            },
            "emphasis": {
                "sentences": "1-2",
                "max_chars_soft": 190,
                "max_chars_hard": 240,
                "quote_policy": "include_high_importance_dialogue",
            },
        }
        return shape_map.get(tempo, shape_map["short"])

    # -- Story Beat ---------------------------------------------------------

    def _derive_story_beat(self, evidence_packet: dict[str, Any]) -> str:
        visual_event = _safe_text(
            evidence_packet.get("visual_event") or evidence_packet.get("key_event", "")
        )
        if visual_event:
            return visual_event[:80]

        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        if isinstance(ocr_blocks, list):
            for block in ocr_blocks:
                if isinstance(block, dict):
                    text = _safe_text(block.get("translated_text") or block.get("raw_text", ""))
                    if text:
                        return text[:80]

        scene = evidence_packet.get("scene", {})
        if isinstance(scene, dict):
            return _safe_text(scene.get("setting", ""))[:80]

        return ""

    # -- Narrative Pressure -------------------------------------------------

    def _derive_narrative_pressure(self, tension_level: int, frame_role: str) -> str:
        if tension_level >= 9:
            return "peak"
        if tension_level >= 7:
            return "high"
        if frame_role in {"reveal", "reaction"}:
            return "high"
        if tension_level >= 4:
            return "medium"
        return "low"

    # -- Energy Target ------------------------------------------------------

    def _derive_energy_target(
        self,
        tension_level: int,
        tension_curve: list[int],
        frame_role: str,
    ) -> str:
        if frame_role == "reveal":
            return "spike"
        if frame_role == "reaction":
            return "fall"
        if frame_role == "transition":
            return "release"
        if frame_role == "silence":
            return "release"

        curve = tension_curve[-5:] if len(tension_curve) >= 5 else tension_curve
        if len(curve) >= 3 and all(v >= 7 for v in curve[-3:]):
            return "fall"

        if tension_level >= 8:
            return "rise"
        if tension_level >= 6:
            return "hold"
        if tension_level <= 3:
            return "rise"

        return "hold"

    # -- Focus Subject ------------------------------------------------------

    def _derive_focus_subject(
        self,
        evidence_packet: dict[str, Any],
        resolved_characters: list[dict[str, Any]],
    ) -> str:
        for char_data in resolved_characters:
            if not isinstance(char_data, dict):
                continue
            if char_data.get("usage_rule") == "can_name":
                return _safe_text(char_data.get("narrator_ref", ""))

        characters_visible = evidence_packet.get("characters_visible") or []
        if isinstance(characters_visible, list):
            for char_data in characters_visible:
                if isinstance(char_data, dict):
                    hint = _safe_text(char_data.get("display_hint", ""))
                    if hint:
                        return hint

        visual_event = _safe_text(
            evidence_packet.get("visual_event") or evidence_packet.get("key_event", "")
        )
        if visual_event:
            return visual_event[:40]

        return ""

    # -- Risk Flags ---------------------------------------------------------

    def _derive_risk_flags(
        self,
        evidence_packet: dict[str, Any],
        must_avoid: list[str],
        continuity_line: str,
    ) -> list[str]:
        flags: list[str] = []
        if must_avoid:
            flags.append("HAS_MUST_AVOID")
        if not continuity_line:
            flags.append("NO_CONTINUITY")
        if evidence_packet.get("inference_level") == "weak":
            flags.append("WEAK_INFERENCE")
        if evidence_packet.get("inference_level") == "moderate":
            flags.append("MODERATE_INFERENCE")
        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        low_conf_blocks = 0
        if isinstance(ocr_blocks, list):
            for block in ocr_blocks:
                if isinstance(block, dict):
                    conf = _safe_confidence(block.get("confidence", 0.0))
                    if conf < 0.75:
                        low_conf_blocks += 1
        if low_conf_blocks > len(ocr_blocks) / 2:
            flags.append("LOW_OCR_CONFIDENCE")
        return flags

    # -- Must Include / Must Avoid ------------------------------------------

    def _build_must_include(
        self,
        evidence_packet: dict[str, Any],
        salience_threshold: int = 6,
    ) -> list[str]:
        results: list[str] = []
        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        if isinstance(ocr_blocks, list):
            for block in ocr_blocks:
                if not isinstance(block, dict):
                    continue
                score = int(block.get("salience_score") or 0)
                if score >= salience_threshold:
                    text = _safe_text(block.get("translated_text") or block.get("raw_text", ""))
                    if text:
                        results.append(text)

        visual_event = _safe_text(evidence_packet.get("visual_event", ""))
        if visual_event and salience_threshold <= 5:
            results.append(visual_event)

        return results

    def _build_must_avoid(
        self,
        evidence_packet: dict[str, Any],
        uncertain_memory: list[dict[str, Any]],
        resolved_characters: list[dict[str, Any]],
    ) -> list[str]:
        avoid: list[str] = []
        do_not_assume = evidence_packet.get("do_not_assume") or []
        if isinstance(do_not_assume, list):
            for item in do_not_assume:
                avoid.append(_safe_text(item))

        for fact in uncertain_memory:
            if isinstance(fact, dict):
                content = _safe_text(fact.get("content", ""))
                if content:
                    avoid.append(content)

        for char in resolved_characters:
            if isinstance(char, dict) and char.get("usage_rule") == "describe_only":
                name = _safe_text(char.get("display_name", ""))
                if name:
                    avoid.append(name)

        return list(set(avoid))

    # -- Continuity & Threads -----------------------------------------------

    def _resolve_continuity_line(
        self,
        frame_role: str,
        working_memory: dict[str, Any],
        evidence_packet: dict[str, Any],
    ) -> str:
        last_event = _safe_text(working_memory.get("last_event", ""))
        current_scene = _safe_text(working_memory.get("current_scene", ""))
        visual_event = _safe_text(
            evidence_packet.get("visual_event") or evidence_packet.get("key_event", "")
        )

        if not last_event:
            return f"Bối cảnh tại {current_scene}. {visual_event}"

        if frame_role == "transition":
            return f"Chuyển cảnh từ {last_event} sang {visual_event}."

        return f"Tiếp nối {last_event}, hiện tại {visual_event}."

    def _update_open_threads(
        self,
        current_threads: list[str],
        evidence_packet: dict[str, Any],
        frame_role: str,
    ) -> list[str]:
        threads = list(current_threads)
        visual_event = _safe_text(evidence_packet.get("visual_event", "")).lower()

        if (
            "?" in visual_event
            or "!" in visual_event
            or any(k in visual_event for k in ["bất ngờ", "bí ẩn", "lạ"])
        ):
            threads.append(visual_event[:60])

        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        if isinstance(ocr_blocks, list):
            for block in ocr_blocks:
                if isinstance(block, dict):
                    text = _safe_text(block.get("translated_text", "")).lower()
                    if "?" in text:
                        threads.append(text[:60])

        if frame_role == "reveal":
            if threads:
                threads.pop(0)

        # Cap at 6, unique
        seen = set()
        final_threads = []
        for t in threads:
            if t not in seen:
                seen.add(t)
                final_threads.append(t)

        return final_threads[:6]

    # -- Salience Scoring ---------------------------------------------------

    def _assign_salience_scores(self, evidence_packet: dict[str, Any]) -> dict[str, Any]:
        # Cập nhật salience scores cho ocr_blocks trong evidence_packet
        ocr_blocks = evidence_packet.get("ocr_blocks") or []
        if isinstance(ocr_blocks, list):
            for block in ocr_blocks:
                if not isinstance(block, dict):
                    continue
                btype = _safe_text(block.get("type", "")).lower()
                score = _SALIENCE_MAP.get(btype, 3)
                importance = _safe_text(block.get("importance", "")).lower()
                if importance == "high":
                    score += 2
                block["salience_score"] = min(10, score)

        return evidence_packet


# ---------------------------------------------------------------------------
# FinalCheckMixin
# ---------------------------------------------------------------------------


class FinalCheckMixin:
    """Final Check validator — code-based, không AI call.

    Kiểm tra text_tts trước khi lưu. AI repair chỉ dùng cho repair pass.
    """

    def _run_final_check(
        self,
        *,
        text_tts: str,
        context_packet: dict[str, Any],
        opener_history: list[str],
        recent_narrations: list[str],
        repetition_window: int = 8,
    ) -> dict[str, Any]:
        errors: list[str] = []
        warnings: list[str] = []
        checks_passed: list[str] = []
        checks_failed: list[str] = []

        text = _safe_text(text_tts)

        # 1. Không rỗng
        if not text:
            errors.append("text_tts_empty")
            checks_failed.append("non_empty")
        else:
            checks_passed.append("non_empty")

        # 2. Không CJK/Hangul
        if text and _CJK_HANGUL_RE.search(text):
            errors.append("contains_cjk_or_hangul")
            checks_failed.append("no_cjk_hangul")
        else:
            checks_passed.append("no_cjk_hangul")

        # 3. Không token kỹ thuật
        text_lower = text.lower()
        for token in _TECHNICAL_TOKENS:
            if token in text_lower and not self._token_in_ocr_context(token, context_packet):
                errors.append(f"contains_technical_token:{token}")
                checks_failed.append("no_technical_tokens")
                break
        else:
            checks_passed.append("no_technical_tokens")

        # 4. Không vượt 240 ký tự
        if text and len(text) > 240:
            errors.append(f"exceeds_hard_limit:{len(text)}")
            checks_failed.append("max_chars_hard")
        else:
            checks_passed.append("max_chars_hard")

        # 5. Số câu theo tempo
        tempo = _safe_text(context_packet.get("tempo", "short"))
        sentence_count = self._count_sentences(text) if text else 0
        if tempo != "emphasis" and sentence_count > 2:
            errors.append(f"too_many_sentences:{sentence_count}")
            checks_failed.append("sentence_count")
        else:
            checks_passed.append("sentence_count")

        # 6. Quote hợp lệ
        quote_valid, quote_err = self._validate_quotes(text)
        if quote_err:
            errors.append(quote_err)
            checks_failed.append("valid_quotes")
        else:
            checks_passed.append("valid_quotes")

        # 7. Không kết thúc bằng ...
        if text and re.search(r"[.…]{3,}$", text.rstrip()):
            if not self._ocr_ends_with_ellipsis(context_packet):
                errors.append("ends_with_ellipsis")
                checks_failed.append("no_ellipsis_end")
            else:
                checks_passed.append("no_ellipsis_end")
        else:
            checks_passed.append("no_ellipsis_end")

        # 8. Opener không trùng lịch sử
        if text and opener_history:
            first_four = " ".join(text.split()[:4])
            opener_lower = first_four.lower()
            recent_openers = (
                opener_history[-repetition_window:]
                if len(opener_history) > repetition_window
                else opener_history
            )
            if any(opener_lower == o.lower() for o in recent_openers):
                warnings.append("repeated_opener")
                checks_failed.append("opener_uniqueness")
            else:
                checks_passed.append("opener_uniqueness")

        # 9. Không lặp connector words
        if text and recent_narrations:
            connector_count = self._count_connectors_in_window(
                text, recent_narrations, repetition_window
            )
            for word, count in connector_count.items():
                if count > 2:
                    warnings.append(f"repeated_connector:{word}:{count}")
                    if "repeated_connectors" not in checks_failed:
                        checks_failed.append("repeated_connectors")
                    break
            else:
                checks_passed.append("repeated_connectors")

        # 10. OCR quote bắt buộc phải xuất hiện đúng nội dung chính
        missing_ocr_quotes = self._missing_required_ocr_quotes(text, context_packet)
        if missing_ocr_quotes:
            errors.append(f"missing_required_ocr_quote:{missing_ocr_quotes[0]}")
            checks_failed.append("required_ocr_quote")
        else:
            checks_passed.append("required_ocr_quote")

        # 11. must_avoid không bị vi phạm
        must_avoid = context_packet.get("must_avoid") or []
        if isinstance(must_avoid, list) and text:
            for item in must_avoid:
                safe_item = _safe_text(item).lower()
                if not safe_item:
                    continue
                if safe_item in text_lower:
                    errors.append(f"must_avoid_violation:{item}")
                    checks_failed.append("must_avoid_enforced")
                    break
            else:
                checks_passed.append("must_avoid_enforced")
        else:
            checks_passed.append("must_avoid_enforced")

        # 12. describe_only characters không bị gọi bằng canonical_name
        resolved_chars = context_packet.get("resolved_characters") or []
        if isinstance(resolved_chars, list) and text:
            for char_data in resolved_chars:
                if not isinstance(char_data, dict):
                    continue
                if char_data.get("usage_rule") == "describe_only":
                    display_name = _safe_text(char_data.get("display_name", ""))
                    if display_name and display_name.lower() in text_lower:
                        errors.append(f"describe_only_name_used:{display_name}")
                        if "describe_only_enforced" not in checks_failed:
                            checks_failed.append("describe_only_enforced")
                        break
            else:
                checks_passed.append("describe_only_enforced")
        else:
            checks_passed.append("describe_only_enforced")

        valid = len(errors) == 0
        repairable = self._is_repairable(errors)
        needs_human_review = not valid and not repairable
        quality_score = self._compute_quality_score(valid, errors, warnings, text)

        return {
            "schema_version": "1.0",
            "valid": valid,
            "errors": errors,
            "warnings": warnings,
            "repairable": repairable,
            "quality_score": quality_score,
            "needs_human_review": needs_human_review,
            "checks_passed": checks_passed,
            "checks_failed": checks_failed,
        }

    # -- Final Check helpers ------------------------------------------------

    def _count_sentences(self, text: str) -> int:
        protected = re.sub(r'"[^"]+"', ' "QUOTE" ', text)
        sentences = re.split(r"[.!?]+", protected)
        return len([s for s in sentences if s.strip()])

    def _validate_quotes(self, text: str) -> tuple[bool, str]:
        if not text:
            return True, ""
        single_open = text.count("\u201c")
        single_close = text.count("\u201d")
        if single_open != single_close:
            return False, "unmatched_curly_quotes"
        double_open = text.count('"')
        if double_open % 2 != 0:
            return False, "unmatched_double_quotes"
        open_paren = text.count("(")
        close_paren = text.count(")")
        if open_paren != close_paren:
            return False, "unmatched_parentheses"
        return True, ""

    def _ocr_ends_with_ellipsis(self, context_packet: dict[str, Any]) -> bool:
        ocr_blocks = context_packet.get("ocr_blocks") or []
        if isinstance(ocr_blocks, list):
            for block in ocr_blocks:
                if isinstance(block, dict):
                    raw = _safe_text(block.get("raw_text", ""))
                    if re.search(r"[.…]{3,}$", raw.rstrip()):
                        return True
                    translated = _safe_text(block.get("translated_text", ""))
                    if re.search(r"[.…]{3,}$", translated.rstrip()):
                        return True
        return False

    def _token_in_ocr_context(self, token: str, context_packet: dict[str, Any]) -> bool:
        ocr_blocks = context_packet.get("ocr_blocks") or []
        if isinstance(ocr_blocks, list):
            for block in ocr_blocks:
                if isinstance(block, dict):
                    raw = _safe_text(block.get("raw_text", "")).lower()
                    if token in raw:
                        return True
        return False

    def _missing_required_ocr_quotes(self, text: str, context_packet: dict[str, Any]) -> list[str]:
        if not text:
            return []
        folded_text = self._ocr_quote_key(text)
        missing: list[str] = []
        for block in context_packet.get("ocr_blocks") or []:
            if not isinstance(block, dict):
                continue
            btype = _safe_text(block.get("type", "")).lower()
            importance = _safe_text(block.get("importance", "")).lower()
            if btype != "dialogue" or importance not in {"high", "medium"}:
                continue
            quote = _safe_text(block.get("translated_text") or block.get("raw_text"))
            quote_key = self._ocr_quote_key(quote)
            if quote_key and quote_key not in folded_text:
                missing.append(quote)
        return missing

    @staticmethod
    def _ocr_quote_key(text: str) -> str:
        value = _safe_text(text).lower()
        value = re.sub(r"[“”\"'.,!?;:…\s]+", " ", value)
        return " ".join(value.split())

    def _count_connectors_in_window(
        self,
        text_tts: str,
        recent_narrations: list[str],
        window: int,
    ) -> dict[str, int]:
        counts: dict[str, int] = {}
        all_texts = (
            recent_narrations[-window:] if len(recent_narrations) > window else recent_narrations
        ) + [text_tts]
        combined = " ".join(all_texts).lower()
        for word in _CONNECTOR_WORDS:
            count = combined.count(word)
            if count > 0:
                counts[word] = count
        return counts

    def _is_repairable(self, errors: list[str]) -> bool:
        non_repairable = {"contains_cjk_or_hangul", "text_tts_empty"}
        for err in errors:
            if err in non_repairable:
                return False
        return len(errors) > 0

    def _compute_quality_score(
        self,
        valid: bool,
        errors: list[str],
        warnings: list[str],
        text: str,
    ) -> float:
        if not text:
            return 0.0
        score = 1.0
        score -= len(errors) * 0.2
        score -= len(warnings) * 0.05
        if len(text) < 10:
            score -= 0.1
        if len(text) > 240:
            score -= 0.2
        return max(0.0, min(1.0, score))


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


def _frame_role_is_valid(role: str) -> bool:
    return role in _VALID_FRAME_ROLES


def _tempo_is_valid(tempo: str) -> bool:
    return tempo in _VALID_TEMPOS
