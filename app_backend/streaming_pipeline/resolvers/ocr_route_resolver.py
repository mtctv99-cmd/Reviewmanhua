"""OCR Route Resolver — classifies OCR blocks and decides route/placement per frame.

Produces an OcrRoutePacket that tells Writer exactly how to handle each
OCR block: include verbatim, rewrite, drop, placement before or after
narration, expand short labels into transitions.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app_backend.streaming_pipeline.models import EnrichedEvidence, OcrRoutePacket

logger = logging.getLogger(__name__)

# Short narration labels that should be expanded into transitions
_SHORT_LABEL_PATTERNS: list[re.Pattern] = [
    re.compile(r"^vài\s+phút\s+sau", re.IGNORECASE),
    re.compile(r"^vài\s+giây\s+sau", re.IGNORECASE),
    re.compile(r"^một\s+giờ\s+sau", re.IGNORECASE),
    re.compile(r"^một\s+ngày\s+sau", re.IGNORECASE),
    re.compile(r"^một\s+tuần\s+sau", re.IGNORECASE),
    re.compile(r"^một\s+tháng\s+sau", re.IGNORECASE),
    re.compile(r"^một\s+năm\s+sau", re.IGNORECASE),
    re.compile(r"^\d+\s+(năm|tháng|tuần|ngày|giờ|phút|giây)\s+sau", re.IGNORECASE),
    re.compile(r"^một\s+lúc\s+sau", re.IGNORECASE),
    re.compile(r"^(?:ba|hai|bốn|năm|sáu|bảy)\s+(năm|tháng|ngày|giờ)\s+sau", re.IGNORECASE),
    re.compile(r"^(?:sân|đại|tiểu)\s+", re.IGNORECASE),
    re.compile(r"^(?:hoàng|bạch|hắc|thiên)\s+", re.IGNORECASE),
    re.compile(r"^(?:tông|môn|phái|giáo|bang|hội)\s+", re.IGNORECASE),
    re.compile(r"^(?:nội|ngoại)\s+thành$", re.IGNORECASE),
    re.compile(r"^tại\s+", re.IGNORECASE),
    re.compile(r"^địa\s+điểm", re.IGNORECASE),
]


class OcrRouteResolver:
    """Rule-based OCR route resolver.

    Strategy:
    1. Prefer Pool_V's ocr_typed classification (dialogue, narration, etc.)
    2. Fall back to heuristic classification of raw OCR text.
    3. Classify each block, then determine overall route for the frame.
    4. Decide OCR placement (before/after narration, inline, expand, drop).
    """

    # Narration labels that are too short to stand alone
    _NARRATION_BOX_SHORT_MAX_CHARS = 40

    def __init__(self) -> None:
        self._logger = logger

    def resolve(
        self,
        frame_index: int,
        enriched: EnrichedEvidence,
    ) -> OcrRoutePacket:
        """Resolve OCR route for a single frame.

        Args:
            frame_index: Current frame index.
            enriched: Enriched evidence with ocr_typed and raw OCR.

        Returns:
            OcrRoutePacket with route, placement, OCR inclusion/exclusion decisions.
        """
        packet = OcrRoutePacket(frame_index=frame_index)

        # Collect classified OCR blocks
        typed_blocks = self._get_typed_blocks(enriched)
        raw_blocks = self._get_raw_ocr(enriched)

        if not typed_blocks and not raw_blocks:
            # No OCR at all — pure narration frame
            packet.route = "no_ocr"
            packet.ocr_placement = "none"
            packet.writer_instruction = (
                "Không có OCR trong frame này. Chỉ kể visual_event."
            )
            return packet

        # Analyse each typed block to classify routes
        if typed_blocks:
            packet = self._classify_typed_blocks(typed_blocks, packet)
        elif raw_blocks:
            packet = self._classify_raw_blocks(raw_blocks, packet)

        # Set writer_instruction based on final route
        if not packet.writer_instruction:
            packet.writer_instruction = self._build_instruction(packet)

        logger.debug(
            "ocr_route_resolver.resolve frame=%d route=%s placement=%s "
            "must_include=%d rewrite=%d drop=%d",
            frame_index,
            packet.route,
            packet.ocr_placement,
            len(packet.must_include_ocr),
            len(packet.rewrite_ocr),
            len(packet.drop_ocr),
        )
        return packet

    # ------------------------------------------------------------------
    # Block collection
    # ------------------------------------------------------------------

    def _get_typed_blocks(self, enriched: EnrichedEvidence) -> list[dict[str, Any]]:
        """Get OCR blocks typed by Pool_V, excluding irrelevant."""
        blocks: list[dict[str, Any]] = []
        for item in (enriched.evidence.ocr_typed or []):
            if not isinstance(item, dict):
                continue
            otype = str(item.get("type") or "").strip()
            if otype == "irrelevant":
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            blocks.append(item)
        return blocks

    def _get_raw_ocr(self, enriched: EnrichedEvidence) -> list[str]:
        """Get raw OCR blocks when typed classification is unavailable."""
        return [
            str(b).strip()
            for b in (enriched.evidence.ocr_blocks or [])
            if str(b).strip()
        ]

    # ------------------------------------------------------------------
    # Classification
    # ------------------------------------------------------------------

    def _classify_typed_blocks(
        self,
        blocks: list[dict[str, Any]],
        packet: OcrRoutePacket,
    ) -> OcrRoutePacket:
        """Classify typed OCR blocks and determine frame route."""
        dialogue_blocks: list[str] = []
        thought_blocks: list[str] = []
        narration_blocks: list[str] = []
        system_blocks: list[str] = []
        sound_blocks: list[str] = []
        other_blocks: list[str] = []

        for item in blocks:
            otype = str(item.get("type") or "").strip()
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            if otype == "dialogue":
                dialogue_blocks.append(text)
            elif otype == "inner_thought":
                thought_blocks.append(text)
            elif otype == "narration":
                narration_blocks.append(text)
            elif otype == "system":
                system_blocks.append(text)
            elif otype == "sound_effect":
                sound_blocks.append(text)
            else:
                other_blocks.append(text)

        # Determine route priority
        if sound_blocks and not dialogue_blocks and not thought_blocks:
            # Pure sound effect frame
            packet.route = "sound_effect_impact"
            packet.ocr_placement = "inline"
            packet.must_include_ocr = sound_blocks
            for eff in sound_blocks:
                if self._is_short_label(eff):
                    packet.narration_kind = "fragment"
            return packet

        if system_blocks and not dialogue_blocks:
            packet.route = "system_popup"
            packet.ocr_placement = "before_narration"
            packet.must_include_ocr = system_blocks
            packet.narration_kind = ""
            return packet

        if thought_blocks and not dialogue_blocks:
            packet.route = "inner_thought"
            packet.ocr_placement = "after_setup"
            packet.rewrite_ocr = thought_blocks
            return packet

        if dialogue_blocks:
            # Check if dialogue is punchline-style (short, dramatic)
            is_punchline = self._is_punchline_dialogue(dialogue_blocks)
            if is_punchline:
                packet.route = "dialogue_punchline"
                packet.ocr_placement = "before_narration"
            else:
                packet.route = "dialogue_contextual"
                packet.ocr_placement = "after_setup"
            packet.must_include_ocr = dialogue_blocks
            return packet

        if narration_blocks:
            return self._classify_narration(narration_blocks, packet)

        if other_blocks:
            packet.route = "no_ocr"
            packet.ocr_placement = "drop"
            packet.drop_ocr = other_blocks
            return packet

        packet.route = "no_ocr"
        packet.ocr_placement = "none"
        return packet

    def _classify_raw_blocks(
        self,
        blocks: list[str],
        packet: OcrRoutePacket,
    ) -> OcrRoutePacket:
        """Heuristic classification when Pool_V didn't type blocks."""
        all_text = " ".join(blocks).strip()

        # Check if it looks like a short narration label
        if self._is_short_label(all_text):
            packet.route = "narration_short_transition"
            packet.ocr_placement = "expand_as_transition"
            packet.rewrite_ocr = [all_text]
            packet.narration_kind = self._detect_label_kind(all_text)
            return packet

        # Check if it's long author narration prose
        if len(all_text) > self._NARRATION_BOX_SHORT_MAX_CHARS:
            packet.route = "narration_author_text"
            packet.ocr_placement = "rewrite_keep_meaning"
            packet.rewrite_ocr = blocks
            packet.narration_kind = "author_narration"
            return packet

        # Check for dialogue indicators
        if self._looks_like_dialogue(all_text):
            packet.route = "dialogue_contextual"
            packet.ocr_placement = "after_setup"
            packet.must_include_ocr = blocks
            return packet

        # Check for sound effect
        if self._looks_like_sound(all_text):
            packet.route = "sound_effect_impact"
            packet.ocr_placement = "inline"
            packet.must_include_ocr = blocks
            return packet

        # Check for system text
        if self._looks_like_system(all_text):
            packet.route = "system_popup"
            packet.ocr_placement = "before_narration"
            packet.must_include_ocr = blocks
            return packet

        # Default: treat as single block narration
        if len(all_text) < self._NARRATION_BOX_SHORT_MAX_CHARS:
            packet.route = "narration_short_transition"
            packet.ocr_placement = "expand_as_transition"
            packet.rewrite_ocr = blocks
            packet.narration_kind = "fragment"
        else:
            packet.route = "no_ocr"
            packet.ocr_placement = "drop"
            packet.drop_ocr = blocks
        return packet

    def _classify_narration(
        self,
        narration_blocks: list[str],
        packet: OcrRoutePacket,
    ) -> OcrRoutePacket:
        """Classify narration blocks as short or long."""
        # Try to find a short label match
        for block in narration_blocks:
            if self._is_short_label(block):
                packet.route = "narration_short_transition"
                packet.ocr_placement = "expand_as_transition"
                packet.rewrite_ocr = [block]
                packet.narration_kind = self._detect_label_kind(block)
                return packet

        # Check block lengths
        combined = " ".join(narration_blocks).strip()
        if len(combined) <= self._NARRATION_BOX_SHORT_MAX_CHARS:
            # Short narration box
            packet.route = "narration_short_transition"
            packet.ocr_placement = "expand_as_transition"
            packet.rewrite_ocr = narration_blocks
            packet.narration_kind = "fragment"
        else:
            packet.route = "narration_author_text"
            packet.ocr_placement = "rewrite_keep_meaning"
            packet.must_include_ocr = narration_blocks
            packet.narration_kind = "author_narration"
        return packet

    # ------------------------------------------------------------------
    # Heuristic detectors
    # ------------------------------------------------------------------

    def _is_short_label(self, text: str) -> bool:
        """Check if text is a short narration label (time/location/faction)."""
        clean = text.strip().strip(".,!?;:\"'"'“”').strip()
        if not clean:
            return False
        if len(clean) > self._NARRATION_BOX_SHORT_MAX_CHARS:
            return False
        for pattern in _SHORT_LABEL_PATTERNS:
            if pattern.search(clean):
                return True
        # Very short text (1-4 words) is likely a label
        word_count = len(clean.split())
        if 1 <= word_count <= 6:
            return True
        return False

    def _is_punchline_dialogue(self, blocks: list[str]) -> bool:
        """Check if dialogue blocks are punchline-style (short, dramatic)."""
        for text in blocks:
            clean = text.strip()
            # Short exclamation or question
            if clean.endswith(("!", "?", "!!!", "!!")):
                return True
            # Ends with dramatic punctuation
            if len(clean) <= 60 and not clean.startswith("..."):
                return True
        return False

    def _looks_like_dialogue(self, text: str) -> bool:
        """Heuristic: check if raw text looks like dialogue."""
        # Has quote marks
        if text.startswith(('"', "'", "“", "'")):
            return True
        # Ends with question/exclamation
        if text.strip().endswith(("?", "!")):
            return True
        return False

    def _looks_like_sound(self, text: str) -> bool:
        """Heuristic: check if raw text looks like a sound effect."""
        clean = text.strip().upper()
        # Common onomatopoeia patterns
        # Use == clean.upper() instead of isupper() for Vietnamese compatibility
        if clean == clean.upper() and len(clean) <= 12:
            return True
        sound_cues = ["ẦM", "ĐÙNG", "RẦM", "UỲNH", "BÙM", "CHOANG", "Rẹt"]
        for cue in sound_cues:
            if cue in clean:
                return True
        return False

    def _looks_like_system(self, text: str) -> bool:
        """Heuristic: check if raw text looks like system message."""
        clean = text.strip().lower()
        system_keywords = [
            "hệ thống", "level up", "thăng cấp", "kỹ năng", "skill",
            "nhận nhiệm vụ", "quest", "hoàn thành", "thông báo",
            "cảnh báo", "huy chương", "thành tựu", "achievement",
        ]
        for kw in system_keywords:
            if kw in clean:
                return True
        return False

    def _detect_label_kind(self, text: str) -> str:
        """Detect what kind of label this is."""
        clean = text.strip().lower()
        time_keywords = ["sau", "phút", "giây", "giờ", "ngày", "tuần", "tháng", "năm"]
        location_keywords = ["sân", "đại", "hoàng", "thành", "phòng", "cung"]
        faction_keywords = ["tông", "môn", "phái", "giáo", "bang", "hội"]

        if any(kw in clean for kw in time_keywords):
            return "time_skip"
        if any(kw in clean for kw in location_keywords):
            return "location_label"
        if any(kw in clean for kw in faction_keywords):
            return "faction_label"
        return "scene_label"

    def _build_instruction(self, packet: OcrRoutePacket) -> str:
        """Build writer instruction based on resolved route."""
        route_instructions = {
            "dialogue_punchline": (
                "OCR là lời thoại mang tính cao trào/cú chốt. "
                "Đặt OCR ở ĐẦU câu, narration ở sau."
            ),
            "dialogue_contextual": (
                "OCR là lời thoại cần bối cảnh trước. "
                "Kể hành động/người nói trước, OCR ở SAU dấu hai chấm."
            ),
            "inner_thought": (
                "OCR là suy nghĩ nội tâm. Kể từ ngoài, không nhập vai. "
                "OCR ở sau câu dẫn."
            ),
            "narration_short_transition": (
                "OCR là nhãn chuyển cảnh ngắn. KHÔNG đọc cụt. "
                "Mở rộng thành câu chuyển cảnh tự nhiên dựa trên visual_event."
            ),
            "narration_author_text": (
                "OCR là lời dẫn truyện dài. Giữ nguyên ý, rewrite nhẹ "
                "cho TTS. Có thể kết hợp với visual_event."
            ),
            "system_popup": (
                "OCR là thông báo hệ thống. Đặt OCR ở đầu câu, "
                "narration mô tả tác động ở sau."
            ),
            "sound_effect_impact": (
                "OCR là âm thanh tác động. Có thể đặt ở đầu câu "
                "hoặc lồng vào giữa câu. Nên để ở đầu nếu là cú sốc."
            ),
            "no_ocr": (
                "KHÔNG có OCR trong frame. Chỉ kể dựa trên visual_event. "
                "Không bịa OCR."
            ),
        }
        return route_instructions.get(packet.route, "")
