"""Unified dataclasses for the Narrator Agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Tempo = Literal["high", "medium", "low", "pause"]
ScenePurpose = Literal[
    "setup",
    "tension_rise",
    "reveal",
    "impact",
    "aftermath",
    "transition",
    "dialogue_exchange",
    "character_intro",
]
NarrationMode = Literal["per_frame", "scene_beat", "full_script"]
NarratorStyle = Literal[
    "dramatic_recap",
    "cinematic_dark",
    "cold_observer",
    "epic_battle",
]
CriticSeverity = Literal["low", "medium", "high"]


@dataclass(slots=True)
class NarratorAgentConfig:
    story_id: str = ""
    project_uid: str = ""
    mode: NarrationMode = "scene_beat"
    style: NarratorStyle = "dramatic_recap"
    frame_start: int = 0
    frame_end: int | None = None
    batch_size: int = 15
    critic_enabled: bool = True
    critic_score_threshold: int = 6
    max_retries: int = 4
    auto_publish: bool = False


@dataclass(slots=True)
class SceneChunk:
    chunk_id: str
    frame_indices: list[int]
    purpose: ScenePurpose
    emotion: str = ""
    primary_beat_frame: int = 0
    narration_density: str = "normal"
    tempo: Tempo = "medium"
    core_message_vi: str = ""
    continuity_line: str = ""


@dataclass(slots=True)
class TempoPlanEntry:
    frame_index: int
    tempo: Tempo = "medium"
    narration_density: str = "normal"


@dataclass(slots=True)
class NarratorEvidence:
    frame_index: int
    media_path: str = ""
    image_hash: str = ""
    visual_event: str = ""
    scene: str = ""
    ocr_blocks: list[dict[str, str]] = field(default_factory=list)
    ocr_typed: list[dict[str, str]] = field(default_factory=list)
    characters_visible: list[dict[str, str]] = field(default_factory=list)
    importance_score: float = 0.5
    extraction_failed: bool = False


@dataclass(slots=True)
class NarratorOutput:
    frame_index: int
    narration_text: str = ""
    connector: str = ""
    opener: str = ""
    composition_mode: str = "narration"
    critic_score: float = 0.0
    critic_issues: list[str] = field(default_factory=list)
    prosody: dict[str, Any] = field(default_factory=dict)
    status: str = "draft"
    evidence_links: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class NarratorRunResult:
    run_id: str
    story_id: str
    project_uid: str
    frame_total: int
    narrations: list[NarratorOutput] = field(default_factory=list)
    scene_chunks: list[SceneChunk] = field(default_factory=list)
    critic_report: dict[str, Any] = field(default_factory=dict)
    overall_score: float = 0.0
    status: str = "completed"


@dataclass(slots=True)
class NarratorProgress:
    run_id: str
    phase: str = "init"
    progress: int = 0
    message: str = ""
    detail: dict[str, Any] = field(default_factory=dict)
