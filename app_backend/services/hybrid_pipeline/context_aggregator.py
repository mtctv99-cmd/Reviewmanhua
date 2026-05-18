from __future__ import annotations

import logging
from typing import Any

from app_backend.core.ports.ai_models import EvidencePacket
from app_backend.services.hybrid_pipeline.models import BatchContext, FrameContext
from app_backend.services.hybrid_pipeline.utils import (
    estimate_target_length,
    extract_ocr_quotes,
    merge_character_names,
)

_logger = logging.getLogger("MKStudio.HybridPipeline.ContextAggregator")


class ContextAggregator:
    """Stage 2: Analyze batch of frames and build shared context."""
    
    def __init__(self):
        pass
    
    def aggregate_batch(
        self,
        evidence_packets: list[EvidencePacket],
        batch_start: int,
        story_context: dict[str, Any],
        previous_texts: list[str],
    ) -> tuple[BatchContext, list[FrameContext]]:
        """Analyze evidence packets and create batch + frame contexts.
        
        Args:
            evidence_packets: List of evidence from vision processing
            batch_start: Starting frame index
            story_context: Story bible and character info
            previous_texts: Previously generated texts for context
            
        Returns:
            Tuple of (BatchContext, list of FrameContext)
        """
        batch_size = len(evidence_packets)
        batch_end = batch_start + batch_size - 1
        
        _logger.info(f"Aggregating context for batch {batch_start}-{batch_end}")
        
        # Extract shared elements
        shared_characters = self._extract_shared_characters(evidence_packets)
        shared_setting = self._extract_shared_setting(evidence_packets)
        shared_mood = self._extract_shared_mood(evidence_packets)
        scene_boundary = self._detect_scene_boundary(evidence_packets)
        
        # Build character memory from story context
        character_memory = self._build_character_memory(shared_characters, story_context)
        
        # Create batch context
        batch_context = BatchContext(
            batch_start=batch_start,
            batch_end=batch_end,
            scene_boundary=scene_boundary,
            shared_characters=shared_characters,
            shared_setting=shared_setting,
            shared_mood=shared_mood,
            previous_texts=previous_texts[-5:] if previous_texts else [],
            character_memory=character_memory,
            story_context=story_context,
        )
        
        # Create individual frame contexts
        frame_contexts = []
        for i, evidence in enumerate(evidence_packets):
            frame_idx = self._extract_frame_index(evidence, batch_start + i)
            frame_ctx = self._create_frame_context(
                evidence=evidence,
                frame_index=frame_idx,
                batch_context=batch_context,
                previous_texts=previous_texts,
            )
            frame_contexts.append(frame_ctx)
        
        _logger.info(
            f"Batch context: {len(shared_characters)} chars, "
            f"setting='{shared_setting[:30]}...', mood={shared_mood}"
        )
        
        return batch_context, frame_contexts
    
    def _extract_frame_index(self, evidence: EvidencePacket, fallback: int) -> int:
        metadata = getattr(evidence, "metadata", {}) or {}
        value = metadata.get("frame_index", getattr(evidence, "frame_index", fallback))
        try:
            return int(value)
        except (TypeError, ValueError):
            return fallback

    def _extract_character_names(self, evidence: EvidencePacket) -> list[str]:
        names = []
        for character in getattr(evidence, "characters_visible", []) or []:
            local_ref = str(getattr(character, "local_ref", "") or "").strip()
            role_hint = str(getattr(character, "role_hint", "") or "").strip()
            if local_ref:
                names.append(local_ref)
            elif role_hint:
                names.append(role_hint)
        if not names:
            names.extend(str(name).strip() for name in getattr(evidence, "characters", []) or [] if str(name).strip())
        return names

    def _extract_ocr_text(self, evidence: EvidencePacket) -> str:
        chunks = []
        for block in getattr(evidence, "text_blocks", []) or []:
            if isinstance(block, dict):
                text = str(block.get("translated_text") or block.get("raw_text") or "").strip()
            else:
                text = str(
                    getattr(block, "translated_text", "")
                    or getattr(block, "raw_text", "")
                    or ""
                ).strip()
            if text:
                chunks.append(text)
        if not chunks:
            text = str(getattr(evidence, "ocr_text", "") or "").strip()
            if text:
                chunks.append(text)
        return " ".join(chunks).strip()

    def _extract_shared_characters(self, evidence_packets: list[EvidencePacket]) -> list[str]:
        """Extract characters that appear in multiple frames."""
        all_characters = []
        for evidence in evidence_packets:
            all_characters.extend(self._extract_character_names(evidence))

        char_counts: dict[str, int] = {}
        for char in all_characters:
            char_lower = char.lower()
            char_counts[char_lower] = char_counts.get(char_lower, 0) + 1

        shared = [char for char, count in char_counts.items() if count >= 2]

        return merge_character_names(shared)
    
    def _extract_shared_setting(self, evidence_packets: list[EvidencePacket]) -> str:
        """Extract common setting across frames."""
        settings = []
        for evidence in evidence_packets:
            scene = str(
                (getattr(evidence, "visual_facts", {}) or {}).get("scene")
                or getattr(evidence, "scene_description", "")
                or ""
            ).strip()
            if scene:
                settings.append(scene)
        
        if not settings:
            return ""
        
        # Use first frame's setting as base
        return settings[0][:100]
    
    def _extract_shared_mood(self, evidence_packets: list[EvidencePacket]) -> str:
        """Extract dominant mood across frames."""
        moods = []
        for evidence in evidence_packets:
            mood = str(
                (getattr(evidence, "visual_facts", {}) or {}).get("emotion")
                or getattr(evidence, "mood", "")
                or ""
            ).strip()
            if mood:
                moods.append(mood.lower())
        
        if not moods:
            return "neutral"
        
        # Return most common mood
        mood_counts: dict[str, int] = {}
        for mood in moods:
            mood_counts[mood] = mood_counts.get(mood, 0) + 1
        
        return max(mood_counts.items(), key=lambda x: x[1])[0]
    
    def _detect_scene_boundary(self, evidence_packets: list[EvidencePacket]) -> int | None:
        """Detect if there's a scene change within the batch."""
        if len(evidence_packets) < 2:
            return None
        
        # Simple heuristic: check for major setting/character changes
        for i in range(1, len(evidence_packets)):
            prev = evidence_packets[i - 1]
            curr = evidence_packets[i]
            
            # Check character overlap
            prev_chars = set(self._extract_character_names(prev))
            curr_chars = set(self._extract_character_names(curr))
            
            if prev_chars and curr_chars:
                overlap = len(prev_chars & curr_chars) / max(len(prev_chars), len(curr_chars))
                if overlap < 0.3:  # Less than 30% overlap
                    return i
        
        return None
    
    def _build_character_memory(self, characters: list[str], story_context: dict[str, Any]) -> dict[str, str]:
        """Build character memory from story context."""
        memory = {}
        
        story_characters = story_context.get("characters", [])
        for char_name in characters:
            char_lower = char_name.lower()
            
            # Find matching character in story context
            for story_char in story_characters:
                if isinstance(story_char, dict):
                    canonical = story_char.get("canonical_name", "").lower()
                    aliases = [a.lower() for a in story_char.get("aliases", [])]
                    
                    if char_lower == canonical or char_lower in aliases:
                        # Build memory string
                        parts = []
                        if story_char.get("role"):
                            parts.append(f"Role: {story_char['role']}")
                        if story_char.get("appearance_summary"):
                            parts.append(f"Appearance: {story_char['appearance_summary'][:50]}")
                        if story_char.get("speech_style"):
                            parts.append(f"Speech: {story_char['speech_style'][:50]}")
                        
                        if parts:
                            memory[char_name] = "; ".join(parts)
                        break
        
        return memory
    
    def _create_frame_context(
        self,
        evidence: EvidencePacket,
        frame_index: int,
        batch_context: BatchContext,
        previous_texts: list[str],
    ) -> FrameContext:
        """Create context for individual frame."""
        # Determine frame role
        frame_role = self._determine_frame_role(evidence)
        
        # Determine tempo
        tempo = self._determine_tempo(evidence, frame_role)
        
        # Extract main event
        visual_facts = getattr(evidence, "visual_facts", {}) or {}
        main_event = str(
            visual_facts.get("actions")
            or visual_facts.get("detailed_scene_events")
            or getattr(evidence, "action_summary", "")
            or visual_facts.get("scene")
            or getattr(evidence, "scene_description", "")
            or ""
        )
        
        # Extract OCR quotes
        evidence_dict = self._evidence_to_dict(evidence)
        must_include = extract_ocr_quotes(evidence_dict)
        
        # Detect repeated openers to avoid
        must_avoid = []  # Will be populated by post_processor
        
        # Estimate target length
        target_length = estimate_target_length(evidence_dict, tempo)
        
        return FrameContext(
            frame_index=frame_index,
            frame_role=frame_role,
            tempo=tempo,
            main_event=main_event[:200],
            must_include=must_include,
            must_avoid=must_avoid,
            target_length=target_length,
            evidence_packet=evidence_dict,
        )
    
    def _determine_frame_role(self, evidence: EvidencePacket) -> str:
        """Determine frame role based on evidence."""
        ocr = self._extract_ocr_text(evidence)
        visual_facts = getattr(evidence, "visual_facts", {}) or {}
        action = str(
            visual_facts.get("actions")
            or visual_facts.get("detailed_scene_events")
            or getattr(evidence, "action_summary", "")
            or ""
        )

        if ocr:
            return "dialogue"
        if action and any(word in action.lower() for word in ["react", "response", "look", "phản ứng", "nhìn"]):
            return "reaction"
        if action and any(word in action.lower() for word in ["reveal", "show", "appear", "xuất hiện", "hé lộ"]):
            return "reveal"
        return "action"

    def _determine_tempo(self, evidence: EvidencePacket, frame_role: str) -> str:
        """Determine tempo based on evidence and role."""
        visual_facts = getattr(evidence, "visual_facts", {}) or {}
        mood = str(visual_facts.get("emotion") or getattr(evidence, "mood", "") or "").lower()

        if frame_role == "dialogue":
            return "medium"
        if mood in ["tense", "dramatic", "intense", "căng", "căng thẳng"]:
            return "emphasis"
        if mood in ["calm", "peaceful", "quiet", "bình tĩnh", "yên lặng"]:
            return "short"
        return "medium"

    def _evidence_to_dict(self, evidence: EvidencePacket) -> dict[str, Any]:
        """Convert evidence packet to dict."""
        visual_facts = getattr(evidence, "visual_facts", {}) or {}
        return {
            "frame_index": self._extract_frame_index(evidence, 0),
            "characters": self._extract_character_names(evidence),
            "ocr_text": self._extract_ocr_text(evidence),
            "scene_description": str(
                visual_facts.get("scene") or getattr(evidence, "scene_description", "") or ""
            ),
            "visual_elements": list(
                visual_facts.get("objects") or getattr(evidence, "visual_elements", []) or []
            ),
            "mood": str(visual_facts.get("emotion") or getattr(evidence, "mood", "") or ""),
            "action_summary": str(
                visual_facts.get("actions")
                or visual_facts.get("detailed_scene_events")
                or getattr(evidence, "action_summary", "")
                or ""
            ),
        }
