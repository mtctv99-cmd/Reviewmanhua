from __future__ import annotations

from dataclasses import dataclass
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
    legacy_project_path: str | None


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
