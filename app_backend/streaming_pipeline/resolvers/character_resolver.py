"""Character Resolver — matches Vision evidence vs Story arc registry per frame.

Produces a CharacterDecisionPacket that tells Writer exactly which names
are allowed, which are forbidden, and how to refer to each character.
"""

from __future__ import annotations

import logging
from typing import Any

from app_backend.streaming_pipeline.models import (
    CharacterDecisionPacket,
    CharacterEntry,
    CharacterMatch,
    EnrichedEvidence,
    PermanentContext,
    UncertainCharacter,
)

logger = logging.getLogger(__name__)

# Confidence threshold above which a character is considered "confident match"
_CONFIDENT_THRESHOLD = 0.75
# Minimum confidence to propose a name at all
_KNOWN_THRESHOLD = 0.65


class CharacterResolver:
    """Rule-based character resolver.

    Strategy:
    1. For each visible character ID from evidence, look up in the
       PermanentContext (which includes Story arc seeded registry).
    2. If found with can_name usage_rule and sufficient confidence -> match.
    3. If uncertain or low confidence -> uncertain entry.
    4. For unmatched characters from Vision, check OCR text for name clues.
    5. Build forbidden_names list from registry entries marked describe_only.
    """

    def __init__(self) -> None:
        self._logger = logger

    def resolve(
        self,
        frame_index: int,
        enriched: EnrichedEvidence,
        permanent_ctx: PermanentContext,
    ) -> CharacterDecisionPacket:
        """Resolve character identities for a single frame.

        Args:
            frame_index: Current frame index.
            enriched: Enriched evidence (contains characters_visible,
                      ocr_typed, unmatched_candidates, etc.).
            permanent_ctx: Permanent context with character registry
                           (Story arc seeded + runtime).

        Returns:
            CharacterDecisionPacket with matched/uncertain characters,
            allowed/forbidden names, and relationship hints.
        """
        packet = CharacterDecisionPacket(frame_index=frame_index)
        registry = permanent_ctx.character_registry or {}

        # Track which registry IDs we matched
        matched_ids: set[str] = set()

        # 1. Process characters_visible from evidence
        for char_ref in (enriched.evidence.characters_visible or []):
            ref_id = str(char_ref).strip()
            if not ref_id:
                continue
            entry = registry.get(ref_id)
            if entry is not None:
                match = self._match_registry_entry(ref_id, entry)
                if match is not None:
                    packet.matched_characters.append(match)
                    matched_ids.add(ref_id)
                    if match.canonical_name:
                        packet.allowed_names.append(match.canonical_name)
            else:
                # Character reference not in registry -> uncertain
                packet.uncertain_characters.append(
                    UncertainCharacter(
                        visual_ref=ref_id,
                        usage_rule="describe_only",
                        safe_reference="thanh niên",
                        reason="ID không có trong registry",
                    )
                )

        # 2. Process unmatched_candidates from Vision (if any)
        for candidate in (enriched.evidence.unmatched_candidates or []):
            if not isinstance(candidate, dict):
                continue
            candidate_desc = str(candidate.get("description") or candidate.get("visual_ref") or "")
            match_id = self._try_match_candidate(candidate, registry)
            if match_id and match_id not in matched_ids:
                entry = registry[match_id]
                match = self._match_registry_entry(match_id, entry)
                if match is not None:
                    packet.matched_characters.append(match)
                    matched_ids.add(match_id)
                    if match.canonical_name:
                        packet.allowed_names.append(match.canonical_name)
            else:
                candidate_id = str(candidate.get("id") or "") or candidate_desc
                packet.uncertain_characters.append(
                    UncertainCharacter(
                        visual_ref=candidate_id,
                        usage_rule="describe_only",
                        safe_reference=candidate_desc or "thanh niên",
                        reason="Không match được vào registry",
                    )
                )

        # 3. For each registry entry not visible this frame but marked
        #    describe_only, add to forbidden_names so Writer doesn't guess.
        for char_id, entry in registry.items():
            if entry.usage_rule == "describe_only" and char_id not in matched_ids:
                if entry.display_name:
                    packet.forbidden_names.append(entry.display_name)
                if entry.character_reference_lock:
                    packet.forbidden_names.append(entry.character_reference_lock)

        # 4. Try to match names from OCR text
        ocr_texts = self._collect_ocr_texts(enriched)
        if ocr_texts:
            ocr_matches = self._match_names_from_ocr(ocr_texts, registry, matched_ids)
            for ocr_match in ocr_matches:
                packet.matched_characters.append(ocr_match)
                matched_ids.add(ocr_match.character_id)
                if ocr_match.canonical_name:
                    packet.allowed_names.append(ocr_match.canonical_name)

        # 5. Build relationship hints from matched characters
        for char_id in matched_ids:
            entry = registry.get(char_id)
            if entry and entry.relationships:
                rel_texts = []
                if entry.relationships.get("relationship_notes"):
                    rel_texts.append(entry.relationships["relationship_notes"])
                if entry.relationships.get("role"):
                    rel_texts.append(f"vai trò: {entry.relationships['role']}")
                if entry.relationships.get("speech_style"):
                    rel_texts.append(f"cách nói: {entry.relationships['speech_style']}")
                if rel_texts:
                    packet.relationship_hints.append(" - ".join(rel_texts))

        # Deduplicate
        packet.allowed_names = list(dict.fromkeys(packet.allowed_names))
        packet.forbidden_names = list(dict.fromkeys(packet.forbidden_names))

        logger.debug(
            "character_resolver.resolve frame=%d matched=%d uncertain=%d allowed=%d forbidden=%d",
            frame_index,
            len(packet.matched_characters),
            len(packet.uncertain_characters),
            len(packet.allowed_names),
            len(packet.forbidden_names),
        )
        return packet

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _match_registry_entry(
        self,
        char_id: str,
        entry: CharacterEntry,
    ) -> CharacterMatch | None:
        """Build a CharacterMatch from a registry entry, or None if entry is too weak."""
        # Determine confidence from usage_rule
        if entry.usage_rule == "can_name":
            confidence = 0.90
        elif entry.usage_rule == "neutral_ref":
            confidence = 0.70
        else:
            confidence = 0.50

        evidence_pieces = list(entry.visual_descriptors[:4]) if entry.visual_descriptors else []

        # Build reference lock
        ref_lock = entry.character_reference_lock or entry.display_name

        return CharacterMatch(
            visual_ref=char_id,
            character_id=char_id,
            canonical_name=ref_lock if entry.usage_rule == "can_name" else "",
            reference_lock=ref_lock,
            usage_rule=entry.usage_rule,
            confidence=confidence,
            evidence=evidence_pieces,
        )

    def _try_match_candidate(
        self,
        candidate: dict[str, Any],
        registry: dict[str, CharacterEntry],
    ) -> str | None:
        """Try to match an unmatched candidate to the best registry entry.

        Uses visual descriptor overlap and any name hint from OCR.
        Returns character_id if a match is found, None otherwise.
        """
        candidate_desc = str(candidate.get("description") or "").lower()
        candidate_name = str(candidate.get("possible_name") or "").strip().lower()
        if not candidate_desc and not candidate_name:
            return None

        best_id: str | None = None
        best_score = 0.0

        for char_id, entry in registry.items():
            score = 0.0

            # Check descriptor overlap
            if candidate_desc and entry.visual_descriptors:
                desc_text = " ".join(d.lower() for d in entry.visual_descriptors)
                common = len(set(candidate_desc.split()) & set(desc_text.split()))
                if common > 0:
                    score += common * 0.15

            # Check name match
            if candidate_name:
                if entry.display_name.lower() == candidate_name:
                    score += 0.80
                elif entry.character_reference_lock.lower() == candidate_name:
                    score += 0.70
                elif candidate_name in entry.display_name.lower():
                    score += 0.40
                elif candidate_name in str(entry.relationships.get("aliases", "")).lower():
                    score += 0.50

            if score > best_score:
                best_score = score
                best_id = char_id

        if best_id is not None and best_score >= _KNOWN_THRESHOLD:
            return best_id
        return None

    def _collect_ocr_texts(self, enriched: EnrichedEvidence) -> list[str]:
        """Collect all text content from OCR blocks."""
        texts: list[str] = []
        for item in (enriched.evidence.ocr_typed or []):
            if isinstance(item, dict):
                text = str(item.get("text") or "").strip()
                if text:
                    texts.append(text)
        return texts

    def _match_names_from_ocr(
        self,
        ocr_texts: list[str],
        registry: dict[str, CharacterEntry],
        already_matched: set[str],
    ) -> list[CharacterMatch]:
        """Look for known character names in OCR text."""
        matches: list[CharacterMatch] = []
        combined = " ".join(ocr_texts).lower()

        for char_id, entry in registry.items():
            if char_id in already_matched:
                continue
            if entry.usage_rule != "can_name":
                continue

            name = entry.display_name.lower()
            lock = entry.character_reference_lock.lower()
            found = False
            if name and name in combined:
                found = True
            elif lock and lock in combined:
                found = True
            elif entry.relationships.get("aliases"):
                for alias in str(entry.relationships["aliases"]).split(","):
                    if alias.strip().lower() in combined:
                        found = True
                        break

            if found:
                evidence = [f"OCR alias match: {entry.display_name}"]
                matches.append(
                    CharacterMatch(
                        visual_ref=char_id,
                        character_id=char_id,
                        canonical_name=entry.display_name,
                        reference_lock=entry.character_reference_lock or entry.display_name,
                        usage_rule=entry.usage_rule,
                        confidence=0.80,
                        evidence=evidence,
                    )
                )

        return matches
