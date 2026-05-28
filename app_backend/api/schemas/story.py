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


class LoreDocCreate(BaseModel):
    doc_type: str = ""
    content: str
    tags: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    priority: int = 0
    source: str = ""


class StoryBibleEntryCreate(BaseModel):
    entry_type: str = Field(min_length=1, max_length=64)
    key: str = Field(min_length=1, max_length=256)
    value: dict = Field(default_factory=dict)
    locked: bool = False
    source: str = Field(default="manual", max_length=64)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class StoryBibleEntryPatch(BaseModel):
    entry_type: Optional[str] = Field(default=None, min_length=1, max_length=64)
    key: Optional[str] = Field(default=None, min_length=1, max_length=256)
    value: Optional[dict] = None
    locked: Optional[bool] = None
    source: Optional[str] = Field(default=None, max_length=64)
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)


class StoryBibleSuggestionCreate(BaseModel):
    patch: dict = Field(default_factory=dict)
    source_stage: str = Field(default="manual", min_length=1, max_length=128)
    source_frame_index: Optional[int] = None
    reason: str = Field(default="", max_length=1024)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
