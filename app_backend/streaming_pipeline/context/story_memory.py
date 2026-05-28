"""buildSlimStoryMemory port — assembles story-arc / chapter / RAG context.

Pool_S and Pool_W both consume StoryMemory.to_prompt_block() so the
LLM has consistent identity, lore, and continuity hints across calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app_backend.streaming_pipeline.models import (
    BatchLocalContext,
    NarrationContext,
    PermanentContext,
)


@dataclass
class StoryMemory:
    """Slim story-memory snapshot for a single Pool_S / Pool_W call."""

    main_character: str = ""
    known_characters: list[dict] = field(default_factory=list)
    top_characters: list[dict] = field(default_factory=list)

    previous_panel: dict | None = None
    previous_scene: str = ""
    recent_panel_summaries: list[dict] = field(default_factory=list)
    recent_scene_timeline: list[dict] = field(default_factory=list)

    current_chapter_memory: str = ""
    previous_chapter_memory: str = ""

    story_rag_context: dict[str, Any] = field(
        default_factory=lambda: {
            "retrievedPages": [],
            "recentPages": [],
            "identityAnchors": [],
        }
    )

    manual_identity_corrections: dict[str, str] = field(default_factory=dict)

    character_identity_profiles: list[dict] = field(default_factory=list)
    character_reference_notes: list[dict] = field(default_factory=list)
    alias_map: dict[str, str] = field(default_factory=dict)

    reference_studio_lock: dict[str, bool] = field(
        default_factory=lambda: {
            "manual_name_locked": False,
            "manual_role_locked": False,
            "crop_verified": False,
            "relationship_confirmed": False,
        }
    )
    naming_guardrails: dict[str, bool] = field(
        default_factory=lambda: {
            "no_descriptor_as_name": True,
            "require_name_tag_for_new_name": True,
            "prefer_registry_over_visual": True,
            "fallback_to_thanh_nien": True,
            "lock_manual_corrections": True,
        }
    )
    continuity_guardrails: dict[str, bool] = field(
        default_factory=lambda: {
            "track_scene_transitions": True,
            "resolve_threads_on_close": True,
            "re_entry_requires_note": True,
        }
    )

    def to_prompt_block(self) -> str:
        """Render a compact text block for prompt injection."""
        lines: list[str] = ["=== STORY MEMORY ==="]
        if self.main_character:
            lines.append(f"Main character: {self.main_character}")

        if self.known_characters:
            names = ", ".join(
                str(c.get("name") or c.get("display_name") or c.get("id") or "?")
                for c in self.known_characters[:5]
            )
            lines.append(f"Known characters: {names}")

        if self.previous_panel:
            summary = str(self.previous_panel.get("summary") or "").strip()
            if summary:
                lines.append(f"Previous panel: {summary[:160]}")

        if self.previous_scene:
            lines.append(f"Previous scene: {self.previous_scene}")

        if self.recent_panel_summaries:
            lines.append("Recent panels:")
            for entry in self.recent_panel_summaries[-3:]:
                summary = str(entry.get("summary") or "").strip()
                if summary:
                    lines.append(f"  [{entry.get('index', '?')}] {summary[:120]}")

        if self.current_chapter_memory:
            lines.append(f"Current chapter: {self.current_chapter_memory[:240]}")
        if self.previous_chapter_memory:
            lines.append(f"Previous chapter: {self.previous_chapter_memory[:240]}")

        anchors = self.story_rag_context.get("identityAnchors") if self.story_rag_context else None
        if isinstance(anchors, list) and anchors:
            lines.append("Identity anchors:")
            for a in anchors[:3]:
                if isinstance(a, dict):
                    char = a.get("character_id") or a.get("id") or "?"
                    locked = a.get("locked_identity") or a.get("name") or ""
                    lines.append(f"  - {char}: {locked}")

        if self.manual_identity_corrections:
            lines.append("Manual identity corrections (USER LOCKED):")
            for old, new in self.manual_identity_corrections.items():
                lines.append(f"  {old} → {new}")

        active_locks = [name for name, locked in self.reference_studio_lock.items() if locked]
        if active_locks:
            lines.append("Reference studio locks: " + ", ".join(active_locks))

        return "\n".join(lines)


def build_story_memory(
    permanent_ctx: PermanentContext | None,
    batch_local_ctx: BatchLocalContext | None = None,
    narration_ctx: NarrationContext | None = None,
    project_service: Any | None = None,
    current_frame_index: int = 0,
) -> StoryMemory:
    """Assemble a StoryMemory from the available pipeline contexts.

    All inputs are optional — missing ones simply leave their slice empty.
    Pool_S can call this with ``batch_local_ctx=None`` (it has no batch
    buffer yet); Pool_W passes everything it has.
    """
    memory = StoryMemory()

    if permanent_ctx is not None:
        # Pull main_character + known_characters from the registry.
        for char_id, entry in (permanent_ctx.character_registry or {}).items():
            display = (entry.display_name or "").strip()
            lock = (entry.character_reference_lock or "").strip()
            descriptors = list(entry.visual_descriptors or [])
            char_dict = {
                "id": char_id,
                "name": display or lock,
                "display_name": display,
                "lock": lock,
                "usage_rule": entry.usage_rule,
                "descriptors": descriptors,
            }
            memory.known_characters.append(char_dict)
            if entry.usage_rule == "can_name" and not memory.main_character and display:
                memory.main_character = display

        if not memory.main_character and memory.known_characters:
            memory.main_character = (
                memory.known_characters[0].get("name")
                or memory.known_characters[0].get("display_name")
                or ""
            )

        memory.top_characters = memory.known_characters[:5]
        memory.previous_scene = permanent_ctx.current_scene or ""
        memory.current_chapter_memory = permanent_ctx.chapter_arc_summary or ""
        memory.character_reference_notes = [
            {
                "id": char_id,
                "lock": entry.character_reference_lock,
                "usage_rule": entry.usage_rule,
                "display_name": entry.display_name,
            }
            for char_id, entry in (permanent_ctx.character_registry or {}).items()
            if entry.character_reference_lock
        ]
        memory.alias_map = {
            entry.display_name: entry.character_reference_lock
            for entry in (permanent_ctx.character_registry or {}).values()
            if entry.display_name and entry.character_reference_lock
        }

    if batch_local_ctx is not None and batch_local_ctx.evidence_buffer:
        previous = None
        for evidence in reversed(batch_local_ctx.evidence_buffer):
            if evidence.frame_index == current_frame_index:
                continue
            previous = evidence
            break

        if previous is not None:
            memory.previous_panel = {
                "index": previous.frame_index,
                "summary": (previous.visual_event or "")[:200],
                "scene": previous.scene,
            }

        memory.recent_panel_summaries = [
            {
                "index": e.frame_index,
                "summary": (e.visual_event or "")[:200],
            }
            for e in batch_local_ctx.evidence_buffer[-5:]
            if e.visual_event
        ]
        memory.recent_scene_timeline = [
            {"index": e.frame_index, "scene": e.scene}
            for e in batch_local_ctx.evidence_buffer[-5:]
            if e.scene
        ]

    if narration_ctx is not None and narration_ctx.recent_narrations:
        memory.story_rag_context["recentPages"] = [
            {"summary": txt} for txt in narration_ctx.recent_narrations[:5] if txt
        ]

    return memory
