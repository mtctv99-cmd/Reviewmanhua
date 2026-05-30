"""Bridge project Story Memory into NarrationAgent registry/RAG context.

This replaces the old streaming_pipeline.story_context_bridge dependency.
The agent only needs two things:
- story_id for RAG retrieval
- a dict character registry for CharacterTool/VisionTool prompts

No legacy PermanentContext/CharacterEntry dataclasses are used here, so the
legacy V->S->W package can be deleted.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app_backend.core.domain.story_context_models import CharacterRecord, LoreDoc, StoryProfile
from app_backend.core.story_context_service import StoryContextService

logger = logging.getLogger("MKStudio.Narration.StoryContextBridge")

_MAX_STORY_PROFILE_CHARS = 900
_MAX_NOTE_CHARS = 260
_MAX_MEMORY_ITEMS = 8
_MAX_LORE_ITEMS = 6


@dataclass(slots=True)
class StoryContextSeed:
    story_id: str = ""
    story_name: str = ""
    story_profile: str = ""
    characters: dict[str, dict[str, Any]] = field(default_factory=dict)
    story_memory: list[str] = field(default_factory=list)
    story_lore: list[str] = field(default_factory=list)


def _clip(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _profile_to_text(profile: StoryProfile) -> str:
    parts = [
        f"Story: {profile.story_name}",
        f"Tone: {profile.tone}",
        f"Summary: {profile.summary}",
        f"Style guide: {profile.style_guide}",
        f"Narration notes: {profile.narration_notes}",
        f"TTS notes: {profile.tts_notes}",
        f"World rules: {profile.world_rules}",
    ]
    return _clip(
        "\n".join(part for part in parts if part.split(": ", 1)[-1].strip()),
        _MAX_STORY_PROFILE_CHARS,
    )


def _character_to_registry_entry(character: CharacterRecord) -> dict[str, Any]:
    descriptors: list[str] = []
    if character.appearance_summary:
        descriptors.append(f"ngoai_hinh: {character.appearance_summary}")
    if character.role:
        descriptors.append(f"vai_tro: {character.role}")
    if character.gender_hint and character.gender_hint != "unknown":
        descriptors.append(f"gioi_tinh: {character.gender_hint}")
    if character.aliases:
        descriptors.append("alias: " + ", ".join(character.aliases[:5]))
    if character.status_notes:
        descriptors.append(f"trang_thai: {character.status_notes}")

    usage_rule = "can_name" if float(character.confidence or 0.0) >= 0.75 else "neutral_ref"
    relationships: dict[str, str] = {}
    if character.relationship_notes:
        relationships["relationship_notes"] = character.relationship_notes
    if character.speech_style:
        relationships["speech_style"] = character.speech_style
    if character.role:
        relationships["role"] = character.role
    if character.aliases:
        relationships["aliases"] = ", ".join(character.aliases[:8])

    return {
        "display_name": character.canonical_name,
        "visual_descriptors": descriptors,
        "usage_rule": usage_rule,
        "character_reference_lock": character.canonical_name if usage_rule == "can_name" else "",
        "relationships": relationships,
    }


def _lore_to_text(doc: LoreDoc) -> str:
    prefix = f"[{doc.doc_type}]" if doc.doc_type else "[lore]"
    tags = f" tags={', '.join(doc.tags[:5])}" if doc.tags else ""
    return _clip(f"{prefix}{tags} {doc.content}", _MAX_NOTE_CHARS)


def load_story_context_seed(
    project_service: Any,
    story_context_service: StoryContextService | None = None,
) -> StoryContextSeed | None:
    """Load the current project's reusable story arc memory, if configured."""
    manager = getattr(project_service, "manager", None)
    get_story_context = getattr(manager, "get_story_context", None)
    if not callable(get_story_context):
        return None
    story = get_story_context()
    story_id = str((story or {}).get("story_id") or "").strip()
    if not story_id:
        return None

    svc = story_context_service or StoryContextService.get_instance()
    try:
        profile = svc.adapter.get_story_profile(story_id)
        characters = svc.adapter.get_characters(story_id)
        lore_docs = svc.adapter.get_lore_docs(story_id)
        manual_docs = svc.list_recent_memory_docs(
            story_id=story_id,
            doc_type="manual_note",
            limit=_MAX_MEMORY_ITEMS,
        )
    except Exception:
        logger.exception("narration.story_context_seed.load_failed story_id=%s", story_id)
        return None

    return StoryContextSeed(
        story_id=story_id,
        story_name=profile.story_name or str((story or {}).get("story_name") or ""),
        story_profile=_profile_to_text(profile),
        characters={c.character_id: _character_to_registry_entry(c) for c in characters},
        story_memory=[
            _clip(row.get("content_text"), _MAX_NOTE_CHARS)
            for row in manual_docs
            if str(row.get("content_text") or "").strip()
        ][:_MAX_MEMORY_ITEMS],
        story_lore=[_lore_to_text(doc) for doc in lore_docs if doc.content][:_MAX_LORE_ITEMS],
    )
