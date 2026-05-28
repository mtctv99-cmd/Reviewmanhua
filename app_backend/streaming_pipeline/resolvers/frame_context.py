"""Frame Context Builder — merges all context sources into a single packet for Writer.

Combines story memory slice + frame evidence + character decision +
OCR route into one structured FrameContextPacket.
"""

from __future__ import annotations

import logging
from typing import Any

from app_backend.streaming_pipeline.models import (
    CharacterDecisionPacket,
    EnrichedEvidence,
    FrameContextPacket,
    NarrationContext,
    OcrRoutePacket,
    PermanentContext,
)

logger = logging.getLogger(__name__)

# Maximum number of recent narrations to include in context
_MAX_RECENT_NARRATIONS = 4


class FrameContextBuilder:
    """Builds a FrameContextPacket for each frame.

    The packet combines:
    - Story memory slice (profile, manual notes, lore)
    - Frame evidence (visual_event, scene, OCR)
    - Character decision packet
    - OCR route packet
    - Recent context (previous narrations, scene continuity)
    - Writer constraints (max chars, TTS-friendliness)
    """

    def __init__(self) -> None:
        self._logger = logger

    def build(
        self,
        frame_index: int,
        enriched: EnrichedEvidence,
        permanent_ctx: PermanentContext,
        character_decision: CharacterDecisionPacket,
        ocr_route: OcrRoutePacket,
        narration_ctx: NarrationContext,
    ) -> FrameContextPacket:
        """Build a complete FrameContextPacket.

        Args:
            frame_index: Current frame index.
            enriched: Enriched evidence from Pool_S.
            permanent_ctx: Permanent context (story seeded + runtime).
            character_decision: CharacterDecisionPacket from Character Resolver.
            ocr_route: OcrRoutePacket from OCR Route Resolver.
            narration_ctx: NarrationContext (recent narrations, etc.).

        Returns:
            FrameContextPacket with all context merged.
        """
        # Story memory slice
        story_slice: dict[str, object] = {}
        if permanent_ctx.story_name:
            story_slice["story_name"] = permanent_ctx.story_name
        if permanent_ctx.story_profile:
            story_slice["tone"] = self._extract_tone(permanent_ctx.story_profile)
            story_slice["story_profile"] = permanent_ctx.story_profile
        if permanent_ctx.story_memory:
            story_slice["manual_notes"] = list(permanent_ctx.story_memory[:_MAX_RECENT_NARRATIONS])
        if permanent_ctx.story_lore:
            story_slice["lore"] = list(permanent_ctx.story_lore[:4])

        # Frame evidence
        evidence_dict: dict[str, object] = {
            "visual_event": enriched.evidence.visual_event,
            "scene": enriched.evidence.scene,
            "ocr_typed": [
                dict(item) if isinstance(item, dict) else {"text": str(item)}
                for item in (enriched.evidence.ocr_typed or [])
            ],
            "ocr_blocks": list(enriched.evidence.ocr_blocks),
            "characters_visible": list(enriched.evidence.characters_visible),
            "tempo": enriched.tempo,
            "core_message_vi": enriched.core_message_vi,
            "speech_type": enriched.speech_type,
            "continuity_type": enriched.continuity_type,
            "continuity_line": enriched.continuity_line,
            "emotion": enriched.emotion,
            "importance_score": float(enriched.evidence.importance_score),
        }

        # Recent context
        recent_ctx: dict[str, object] = {
            "previous_narrations": list(
                narration_ctx.recent_narrations[:_MAX_RECENT_NARRATIONS]
            ),
            "previous_openers": list(
                narration_ctx.recently_used_openers[:5]
            ),
            "previous_connectors": list(
                narration_ctx.recently_used_connectors[:5]
            ),
            "current_scene": permanent_ctx.current_scene,
            "chapter_arc_summary": permanent_ctx.chapter_arc_summary,
        }

        # Writer constraints
        constraints: dict[str, object] = {
            "min_chars": 60,
            "max_chars": 180,
            "max_sentence_count": 1,
            "tts_friendly": True,
        }

        # Override constraints for specific scenarios
        if enriched.tempo == "high":
            constraints["min_chars"] = 40
            constraints["max_chars"] = 160
        elif enriched.tempo in ("low", "pause"):
            constraints["min_chars"] = 40
            constraints["max_chars"] = 120
            constraints["max_sentence_count"] = 1
            if enriched.tempo == "pause":
                constraints["max_chars"] = 100

        return FrameContextPacket(
            frame_index=frame_index,
            story_memory_slice=story_slice,
            frame_evidence=evidence_dict,
            character_decision=character_decision.to_dict(),
            ocr_route=ocr_route.to_dict(),
            recent_context=recent_ctx,
            writer_constraints=constraints,
        )

    def _extract_tone(self, profile: str) -> str:
        """Extract tone hint from story profile text."""
        lines = profile.lower().split("\n")
        for line in lines:
            if line.startswith("tone:") or line.startswith("tone :"):
                return line.split(":", 1)[-1].strip()
        return ""
