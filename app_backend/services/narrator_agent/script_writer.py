"""Stage 2: Script Writer — generates TTS-optimized narration with anti-repeat."""

from __future__ import annotations

import json as _json
import logging
import re
from typing import Any

from app_backend.services.narrator_agent.contracts import (
    NarratorEvidence,
    NarratorOutput,
    SceneChunk,
    Tempo,
)
from app_backend.services.narrator_agent.prompts import (
    build_frame_user_message,
    build_rewrite_user_message,
    build_writer_system_prompt,
)

_logger = logging.getLogger("MKStudio.NarratorAgent.ScriptWriter")

_FORBIDDEN_TOKENS = [
    "nhân vật chính",
    "nam chính",
    "nữ chính",
    "OCR",
    "Frame",
    "khung hình",
    "trong ảnh",
]
_DISALLOWED_BRIDGE_PREFIXES = [
    "Trong tích tắc",
    "Đột ngột",
    "Bất thần",
    "Đỉnh điểm",
    "Cao trào ập tới",
    "Bóng tối siết lại",
    "Ngay lúc này",
]
_OPENER_CLASSES = {
    "sudden": {
        "tức thì",
        "tức khắc",
        "bất thần",
        "đột ngột",
        "chợt",
        "bỗng",
        "thoáng chốc",
        "trong tích tắc",
        "chớp mắt",
        "lập tức",
    },
    "peak": {"chốt hạ", "đỉnh điểm", "cao trào ập tới", "drama bắt đầu", "bùng nổ"},
}
_GEN_Z_PHRASES = [
    "cực gắt",
    "no chill",
    "cháy lắm",
    "cân cả map",
    "flex sức mạnh",
    "sốc tận óc",
    "gáy banh nóc",
    "auto thắng",
    "one-hit",
]


class ScriptWriter:
    """Generates narrations using the 180-line rules prompt.

    Supports up to 4 automatic retries with rewrite instructions,
    anti-repeat post-processing, and continuity validation.
    """

    def __init__(self, llm_adapter: Any | None = None):
        self._llm = llm_adapter

    async def write_frame(
        self,
        evidence: NarratorEvidence,
        *,
        scene_chunk: SceneChunk | None = None,
        working_memory: dict[str, Any] | None = None,
        characters_context: str = "",
        chapter_context: str = "",
        style: str = "dramatic_recap",
        max_retries: int = 4,
    ) -> NarratorOutput:
        """Generate narration for a single frame with retries."""
        tempo = scene_chunk.tempo if scene_chunk else "medium"
        frame_evidence = {
            "visual_event": evidence.visual_event,
            "scene": evidence.scene,
            "ocr_blocks": evidence.ocr_blocks,
            "ocr_typed": evidence.ocr_typed,
            "characters_visible": evidence.characters_visible,
        }
        chunk_data = None
        if scene_chunk:
            chunk_data = {
                "purpose": scene_chunk.purpose,
                "emotion": scene_chunk.emotion,
                "primary_beat_frame": scene_chunk.primary_beat_frame,
            }

        system_prompt = build_writer_system_prompt(
            style=style,
            characters_context=characters_context,
            chapter_context=chapter_context,
        )
        user_msg = build_frame_user_message(
            frame_evidence,
            scene_chunk=chunk_data,
            working_memory=working_memory,
            tempo=tempo,
        )

        narration_text = ""
        connector = ""
        opener = ""

        for attempt in range(max_retries + 1):
            try:
                if self._llm is None:
                    narration_text = frame_evidence.get("visual_event", "")[:100].strip()
                    break

                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_msg},
                ]
                raw = await self._llm.generate_narration(
                    system_prompt,
                    messages,
                    temperature=0.3,
                    max_tokens=256,
                )
                parsed = self._parse_writer_output(raw)

                narration_text = (parsed.get("narration") or "").strip()
                connector = (parsed.get("connector") or "").strip()
                opener = (parsed.get("opener") or "").strip()

                if not narration_text:
                    continue

                errors = self._validate_narration(narration_text, working_memory, tempo)
                if not errors:
                    break

                if attempt < max_retries:
                    user_msg = build_rewrite_user_message(
                        draft_text=narration_text,
                        issues=errors,
                        frame_evidence=frame_evidence,
                        working_memory=working_memory,
                    )
            except Exception as exc:
                _logger.warning("script_writer:attempt_%d_failed %s", attempt, exc)
                if attempt >= max_retries:
                    break

        if narration_text:
            narration_text = self._apply_anti_repeat(
                narration_text,
                working_memory.get("recent_narrations", []) if working_memory else [],
            )

        return NarratorOutput(
            frame_index=evidence.frame_index,
            narration_text=narration_text,
            connector=connector,
            opener=opener,
        )

    @staticmethod
    def _parse_writer_output(raw: Any) -> dict[str, str]:
        """Parse LLM output into narration dict."""
        if isinstance(raw, dict):
            return {
                "narration": str(raw.get("narration") or ""),
                "connector": str(raw.get("connector") or ""),
                "opener": str(raw.get("opener") or ""),
            }
        if isinstance(raw, str):
            text = raw.strip()
            if text.startswith("{"):
                try:
                    data = _json.loads(text)
                    if isinstance(data, dict):
                        return {
                            "narration": str(data.get("narration") or ""),
                            "connector": str(data.get("connector") or ""),
                            "opener": str(data.get("opener") or ""),
                        }
                except (_json.JSONDecodeError, ValueError):
                    pass
            return {"narration": text[:200], "connector": "", "opener": ""}
        return {"narration": str(raw)[:200], "connector": "", "opener": ""}

    @staticmethod
    def _validate_narration(
        text: str,
        working_memory: dict[str, Any] | None = None,
        tempo: Tempo = "medium",
    ) -> list[str]:
        """Validate narration against all rules. Returns list of error codes."""
        errors: list[str] = []
        if not text.strip():
            errors.append("empty_text")
            return errors

        lower = text.lower()

        if len(text) > 130:
            errors.append(f"too_long:{len(text)}>130")
        if len(text) < 30:
            errors.append(f"too_short:{len(text)}<30")

        for token in _FORBIDDEN_TOKENS:
            if token.lower() in lower:
                errors.append(f"forbidden_token:{token}")

        if re.search(r"[\u3400-\u9fff\uac00-\ud7af]", text):
            errors.append("foreign_script")

        for prefix in _DISALLOWED_BRIDGE_PREFIXES:
            if lower.startswith(prefix.lower()):
                errors.append(f"disallowed_bridge:{prefix}")

        # Check opener against equivalence classes
        if working_memory:
            opening_words = " ".join(text.split()[:4]).lower()
            used_openers = {o.lower() for o in (working_memory.get("used_openers") or []) if o}
            if used_openers:
                for _class_name, class_set in _OPENER_CLASSES.items():
                    if any(w in opening_words for w in class_set):
                        if any(w in uo for uo in used_openers for w in class_set):
                            errors.append("opener_class_collision")

        # Gen-Z overuse
        if working_memory:
            gen_z_count = sum(1 for gz in _GEN_Z_PHRASES if gz in lower)
            if gen_z_count > 0 and tempo != "high":
                errors.append("gen_z_wrong_tempo")

        return errors

    @staticmethod
    def _apply_anti_repeat(
        text: str,
        previous_narrations: list[str],
    ) -> str:
        """Deterministic anti-repeat post-processing.

        Removes duplicate comma-separated clauses, trailing OCR echoes,
        and repeated opening phrases from recent narrations.
        """
        if not text:
            return text

        parts = [p.strip() for p in text.split(",") if p.strip()]
        seen_parts: set[str] = set()
        deduped: list[str] = []
        for p in parts:
            key = p.lower()
            if key not in seen_parts:
                deduped.append(p)
                seen_parts.add(key)
        if len(deduped) < len(parts):
            text = ", ".join(deduped)
            _logger.debug("anti_repeat:deduped_clauses %d→%d", len(parts), len(deduped))

        # Remove repeated opening clause from recent narrations
        if previous_narrations and text:
            opener_words = " ".join(text.split()[:6]).lower()
            for prev in previous_narrations[-3:]:
                prev_opener = " ".join(prev.split()[:6]).lower()
                if opener_words == prev_opener and len(opener_words) > 15:
                    text = text[len(opener_words) :].strip(" ,.")
                    _logger.debug("anti_repeat:removed_duplicate_opener")
                    break

        # Collapse adjacent repeated words ("kiếm kiếm" → "kiếm")
        text = re.sub(r"\b(\w+)\s+\1\b", r"\1", text, flags=re.IGNORECASE)

        # Clip to 32 words
        words = text.split()
        if len(words) > 32:
            text = " ".join(words[:32])

        return text.strip()
