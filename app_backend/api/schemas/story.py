from typing import Optional

from pydantic import BaseModel, Field


class CreateStoryRequest(BaseModel):
    name: str = Field(default="", max_length=512)


class StoryProfilePatch(BaseModel):
    tone: Optional[str] = None
    style_guide: Optional[str] = None
    narration_notes: Optional[str] = None
    tts_notes: Optional[str] = None
    forbidden_patterns: Optional[list[str]] = None
    writing_language: Optional[str] = None
    summary: Optional[str] = None
    world_rules: Optional[str] = None
    profile_version: Optional[str] = None


class CharacterCreate(BaseModel):
    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    gender_hint: str = "unknown"
    role: str = ""
    appearance_summary: str = ""
    speech_style: str = ""
    relationship_notes: str = ""
    status_notes: str = ""
    confidence: float = 1.0
    revealed_at_chapter: int = 1


class CharacterPatch(BaseModel):
    canonical_name: Optional[str] = None
    aliases: Optional[list[str]] = None
    gender_hint: Optional[str] = None
    role: Optional[str] = None
    appearance_summary: Optional[str] = None
    speech_style: Optional[str] = None
    relationship_notes: Optional[str] = None
    status_notes: Optional[str] = None
    confidence: Optional[float] = None
    revealed_at_chapter: Optional[int] = None


class LoreDocCreate(BaseModel):
    doc_type: str = ""
    content: str
    tags: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    priority: int = 0
    source: str = ""



