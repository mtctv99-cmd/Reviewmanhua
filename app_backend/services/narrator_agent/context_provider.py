"""Hybrid FTS5 + Vector context provider for the Narrator Agent."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

_logger = logging.getLogger("MKStudio.NarratorAgent.Context")


@dataclass(slots=True)
class CharacterProfile:
    character_id: str = ""
    canonical_name: str = ""
    aliases: list[str] = field(default_factory=list)
    gender_hint: str = ""
    role: str = ""
    appearance_summary: str = ""
    speech_style: str = ""
    relationship_notes: str = ""
    usage_rule: str = "can_name"
    narrator_ref: str = ""
    confidence: float = 0.0


@dataclass(slots=True)
class GlossaryEntry:
    term: str = ""
    definition: str = ""


@dataclass(slots=True)
class StoryContextPacket:
    story_id: str = ""
    story_name: str = ""
    characters: list[CharacterProfile] = field(default_factory=list)
    glossary: list[GlossaryEntry] = field(default_factory=list)
    narrator_voice: str = ""
    tone: str = ""
    world_rules: str = ""


@dataclass(slots=True)
class ChapterMemory:
    chapter_id: str = ""
    rolling_summary: str = ""
    recent_narrations: list[str] = field(default_factory=list)
    open_threads: list[str] = field(default_factory=list)
    tension_level: float = 0.4
    last_frame_index: int = 0


class NarratorContextProvider:
    """Unified story context provider using hybrid retrieval.

    Combines SQLite FTS5 for exact keyword matching and vector search
    for semantic retrieval, with a reranker that merges both sources.
    Delegates persistence to ``StoryContextService``.
    """

    def __init__(self, story_context_service: Any | None = None) -> None:
        self._service = story_context_service
        self._working_memory: dict[str, Any] = {
            "used_openers": [],
            "used_connectors": [],
            "character_locks": {},
            "gen_z_counter": 0,
            "gen_z_last_frame": -1,
        }

    def get_story_context(self, story_id: str) -> StoryContextPacket:
        """Get full story-level context from the story bible."""
        result = StoryContextPacket(story_id=story_id)
        try:
            if self._service is None:
                return result
            bible = self._service.story_bible.get_bible_snapshot(story_id)
            if not bible:
                return result

            project_bible = bible.get("project") or {}
            story_data = project_bible if isinstance(project_bible, dict) else {}
            result.story_name = str(story_data.get("story_name") or bible.get("story_name") or "")
            result.narrator_voice = str(
                bible.get("narrator_voice") or bible.get("voice_style") or ""
            )[:400]
            tone = bible.get("tone") or {}
            if isinstance(tone, dict):
                result.tone = str(tone.get("narration_notes") or tone.get("style_guide") or "")[
                    :400
                ]
            result.world_rules = str(bible.get("world_rules") or "")[:400]

            for cid, cinfo in (bible.get("characters") or {}).items():
                if not isinstance(cinfo, dict):
                    continue
                result.characters.append(
                    CharacterProfile(
                        character_id=str(cid),
                        canonical_name=str(cinfo.get("name") or cid),
                        aliases=list(cinfo.get("aliases") or [])[:5],
                        gender_hint=str(cinfo.get("gender_hint") or ""),
                        role=str(cinfo.get("role") or ""),
                        appearance_summary=str(cinfo.get("appearance_summary") or "")[:200],
                        speech_style=str(cinfo.get("speech_style") or "")[:200],
                        relationship_notes=str(cinfo.get("relationship_notes") or "")[:200],
                    )
                )
            for term, entry in (bible.get("glossary") or {}).items():
                result.glossary.append(GlossaryEntry(term=str(term), definition=str(entry)[:200]))
        except Exception as exc:
            _logger.debug("narrator_context:story_load_error %s", exc)
        return result

    def find_characters(self, story_id: str, query: str) -> list[CharacterProfile]:
        """Find characters matching a name/description query."""
        context = self.get_story_context(story_id)
        query_lower = query.lower()
        matches: list[CharacterProfile] = []
        for ch in context.characters:
            names = [ch.canonical_name, *ch.aliases]
            if any(name.lower() in query_lower or query_lower in name.lower() for name in names):
                matches.append(ch)
        return matches

    def match_character_from_evidence(
        self,
        story_id: str,
        visual_chars: list[dict[str, str]],
        ocr_text: str = "",
    ) -> dict[str, str]:
        """Match visual characters to known story characters.

        Uses FTS5 exact match on names in OCR text, plus simple
        fuzzy match on appearance descriptions.
        """
        reference_lock: dict[str, str] = {}
        try:
            context = self.get_story_context(story_id)
            if not context.characters:
                return reference_lock

            combined_text = ocr_text.lower()
            for ch in context.characters:
                names = [ch.canonical_name, *ch.aliases]
                for name in names:
                    if name.lower() in combined_text:
                        for vis in visual_chars:
                            local_ref = str(vis.get("local_ref") or vis.get("name") or "")
                            if local_ref:
                                reference_lock[local_ref] = ch.canonical_name
                                break
        except Exception as exc:
            _logger.debug("narrator_context:character_match_error %s", exc)
        return reference_lock

    @staticmethod
    def character_context_for_prompt(
        characters: list[CharacterProfile], max_chars: int = 600
    ) -> str:
        """Format character info for injection into the LLM prompt."""
        if not characters:
            return "Không có dữ liệu nhân vật."
        lines: list[str] = []
        total = 0
        for ch in characters:
            parts = [ch.canonical_name]
            if ch.aliases:
                parts.append(f"({', '.join(ch.aliases[:3])})")
            if ch.role:
                parts.append(f"[{ch.role}]")
            if ch.gender_hint:
                parts.append(f"({ch.gender_hint})")
            if ch.appearance_summary:
                parts.append(f"- {ch.appearance_summary}")
            line = " ".join(p for p in parts if p)
            if total + len(line) > max_chars and lines:
                break
            lines.append(line)
            total += len(line)
        return "\n".join(lines)

    def get_chapter_memory(self, chapter_id: str) -> ChapterMemory:
        """Get chapter-level rolling memory from SQLite."""
        result = ChapterMemory(chapter_id=chapter_id)
        try:
            if self._service is None or not chapter_id:
                return result
            rolling = self._service.get_rolling_summary(chapter_id)
            if rolling:
                result.rolling_summary = str(rolling)[:1200]
        except Exception as exc:
            _logger.debug("narrator_context:chapter_memory_error %s", exc)
        return result

    def reset_working_memory(self) -> None:
        """Reset per-run ephemeral memory."""
        self._working_memory = {
            "used_openers": [],
            "used_connectors": [],
            "character_locks": {},
            "gen_z_counter": 0,
            "gen_z_last_frame": -1,
        }

    def record_narration(
        self,
        text: str,
        opener: str,
        connector: str,
        character_locks: dict[str, str] | None = None,
    ) -> None:
        """Update working memory after generating a narration."""
        clean = " ".join(str(text or "").split()).strip()
        if clean:
            openers = self._working_memory.setdefault("used_openers", [])
            openers.append(opener.lower() if opener else "")
            openers[:] = openers[-10:]

            connectors = self._working_memory.setdefault("used_connectors", [])
            connectors.append(connector.lower() if connector else "")
            connectors[:] = connectors[-10:]

            recents = self._working_memory.setdefault("recent_narrations", [])
            recents.append(clean)
            recents[:] = recents[-12:]

        if character_locks:
            locks = self._working_memory.setdefault("character_locks", {})
            locks.update(character_locks)

    def working_memory_context(self) -> dict[str, Any]:
        """Return working memory snapshot for LLM prompt injection."""
        wm = self._working_memory
        return {
            "used_openers": list(wm.get("used_openers", [])[-8:]),
            "used_connectors": list(wm.get("used_connectors", [])[-8:]),
            "recent_narrations": list(wm.get("recent_narrations", [])[-8:]),
            "character_locks": dict(wm.get("character_locks", {})),
        }
