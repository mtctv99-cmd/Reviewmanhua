from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class StoryRecord:
    story_id: str
    story_name: str
    style_profile: dict[str, Any] | None
    created_at: str
    updated_at: str


@dataclass(slots=True)
class ProjectStoryBinding:
    project_uid: str
    story_id: str
    project_name: str
    project_path: str | None


@dataclass(slots=True)
class StoryMemoryHit:
    doc_id: int
    story_id: str
    doc_type: str
    content_text: str
    metadata: dict[str, Any] | None
    fts_score: float | None = None
    vector_score: float | None = None
    final_score: float | None = None

@dataclass(slots=True)
class StoryLesson:
    lesson_id: int
    story_id: str
    scope: str
    trigger: str
    rule_text: str
    confidence: float
    source: str
    created_at: str
    updated_at: str
    last_used_at: str | None = None



@dataclass
class StoryProfile:
    story_id: str
    story_name: str
    summary: str = ""
    tone: str = "neutral"
    style_guide: str = ""
    forbidden_patterns: list[str] = field(default_factory=list)
    narration_notes: str = ""
    tts_notes: str = ""
    world_rules: str = ""
    writing_language: str = "vi"
    profile_version: str = "1.0"


@dataclass
class CharacterRecord:
    character_id: str
    story_id: str
    canonical_name: str
    aliases: list[str] = field(default_factory=list)
    gender_hint: str = "unknown"
    role: str = ""
    appearance_summary: str = ""
    speech_style: str = ""
    relationship_notes: str = ""
    status_notes: str = ""
    confidence: float = 1.0
    revealed_at_chapter: int = 1
    updated_at: str = ""


@dataclass
class LoreDoc:
    story_id: str
    doc_type: str
    content: str
    doc_id: int | None = None
    tags: list[str] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)
    time_scope: str = ""
    priority: int = 0
    source: str = ""
    updated_at: str = ""


@dataclass
class ContextBundle:
    story_profile: StoryProfile
    character_registry: list[CharacterRecord]
    lore_docs: list[LoreDoc]
    rolling_summary: str
    chapter_index: int
    story_context_hash: str
