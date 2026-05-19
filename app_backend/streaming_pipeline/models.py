"""Data models for the streaming 3-pool narration pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal


@dataclass
class Evidence:
    """Result of Pool_V processing a single frame."""

    frame_index: int
    visual_event: str
    ocr_blocks: list[str]
    characters_visible: list[str]
    scene: str
    # Optional Pool_V-side OCR typing. Each entry is
    # ``{"text": str, "type": str, "speaker_id": str | ""}``. Type is one of:
    # ``dialogue`` (lời thoại có người nói), ``narration`` (caption / lời dẫn
    # truyện hiện trên panel), ``system`` (system message — popup, status,
    # quest log, level up...), ``inner_thought`` (độc thoại nội tâm trong
    # bóng nói có viền nét đứt / mây), ``sound_effect`` (onomatopoeia),
    # ``irrelevant`` (UI furniture, signage không cần đọc). Empty list
    # means Pool_V did not classify (older payload or extraction_failed).
    ocr_typed: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "frame_index": self.frame_index,
            "visual_event": self.visual_event,
            "ocr_blocks": self.ocr_blocks,
            "characters_visible": self.characters_visible,
            "scene": self.scene,
            "ocr_typed": list(self.ocr_typed),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Evidence":
        return cls(
            frame_index=data["frame_index"],
            visual_event=data["visual_event"],
            ocr_blocks=data.get("ocr_blocks", []),
            characters_visible=data.get("characters_visible", []),
            scene=data.get("scene", ""),
            ocr_typed=data.get("ocr_typed", []) or [],
        )


@dataclass
class CharacterEntry:
    """A character in the permanent registry."""

    id: str
    display_name: str
    visual_descriptors: list[str]
    usage_rule: Literal["can_name", "neutral_ref", "describe_only"]
    character_reference_lock: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "visual_descriptors": self.visual_descriptors,
            "usage_rule": self.usage_rule,
            "character_reference_lock": self.character_reference_lock,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CharacterEntry":
        return cls(
            id=data["id"],
            display_name=data["display_name"],
            visual_descriptors=data.get("visual_descriptors", []),
            usage_rule=data.get("usage_rule", "describe_only"),
            character_reference_lock=data.get("character_reference_lock", ""),
        )


@dataclass
class PermanentContext:
    """Persistent context accumulating character and story knowledge across batches.

    Only Pool_S writes to this context.
    """

    character_registry: dict[str, CharacterEntry]
    chapter_arc_summary: str
    open_threads: list[str]
    current_scene: str

    @classmethod
    def empty(cls) -> "PermanentContext":
        return cls(
            character_registry={},
            chapter_arc_summary="",
            open_threads=[],
            current_scene="",
        )

    def to_dict(self) -> dict:
        return {
            "character_registry": {
                k: v.to_dict() for k, v in self.character_registry.items()
            },
            "chapter_arc_summary": self.chapter_arc_summary,
            "open_threads": self.open_threads,
            "current_scene": self.current_scene,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PermanentContext":
        registry_raw = data.get("character_registry", {})
        character_registry = {
            k: CharacterEntry.from_dict(v) for k, v in registry_raw.items()
        }
        return cls(
            character_registry=character_registry,
            chapter_arc_summary=data.get("chapter_arc_summary", ""),
            open_threads=data.get("open_threads", []),
            current_scene=data.get("current_scene", ""),
        )


@dataclass
class BatchLocalContext:
    """Per-batch scratch context accumulating vision evidence.

    Only Pool_V writes to this context. Reset at the start of each batch.
    """

    evidence_buffer: list[Evidence]
    unmatched_chars_buffer: list[dict]
    last_visual_event: str
    running_scene: str

    @classmethod
    def empty(cls) -> "BatchLocalContext":
        return cls(
            evidence_buffer=[],
            unmatched_chars_buffer=[],
            last_visual_event="",
            running_scene="",
        )

    def append_evidence(self, evidence: Evidence) -> None:
        """Append evidence and update tracking fields."""
        self.evidence_buffer.append(evidence)
        self.last_visual_event = evidence.visual_event
        self.running_scene = evidence.scene

    def to_dict(self) -> dict:
        return {
            "evidence_buffer": [e.to_dict() for e in self.evidence_buffer],
            "unmatched_chars_buffer": self.unmatched_chars_buffer,
            "last_visual_event": self.last_visual_event,
            "running_scene": self.running_scene,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "BatchLocalContext":
        evidence_buffer = [
            Evidence.from_dict(e) for e in data.get("evidence_buffer", [])
        ]
        return cls(
            evidence_buffer=evidence_buffer,
            unmatched_chars_buffer=data.get("unmatched_chars_buffer", []),
            last_visual_event=data.get("last_visual_event", ""),
            running_scene=data.get("running_scene", ""),
        )


@dataclass
class NarrationContext:
    """Narration history context tracking recent outputs and style diversity.

    Only Pool_W writes to this context.
    """

    recent_narrations: list[str]
    recently_used_connectors: list[str]
    recently_used_openers: list[str]

    MAX_NARRATIONS: int = 8
    MAX_CONNECTORS: int = 10
    MAX_OPENERS: int = 10

    @classmethod
    def empty(cls) -> "NarrationContext":
        return cls(
            recent_narrations=[],
            recently_used_connectors=[],
            recently_used_openers=[],
        )

    def add_narration(self, text: str, connector: str, opener: str) -> None:
        """Prepend narration and update connector/opener lists with bounded sizes."""
        self.recent_narrations.insert(0, text)
        self.recent_narrations = self.recent_narrations[: self.MAX_NARRATIONS]
        if connector:
            self.recently_used_connectors.insert(0, connector)
            self.recently_used_connectors = self.recently_used_connectors[
                : self.MAX_CONNECTORS
            ]
        if opener:
            self.recently_used_openers.insert(0, opener)
            self.recently_used_openers = self.recently_used_openers[: self.MAX_OPENERS]

    def to_dict(self) -> dict:
        return {
            "recent_narrations": self.recent_narrations,
            "recently_used_connectors": self.recently_used_connectors,
            "recently_used_openers": self.recently_used_openers,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "NarrationContext":
        return cls(
            recent_narrations=data.get("recent_narrations", []),
            recently_used_connectors=data.get("recently_used_connectors", []),
            recently_used_openers=data.get("recently_used_openers", []),
        )


@dataclass
class PipelineProgress:
    """Tracks pipeline execution progress for resume/crash recovery."""

    last_completed_batch_index: int
    total_batches: int
    total_frames: int
    status: Literal["running", "paused", "completed", "failed", "cancelled"]
    last_updated: str

    def to_dict(self) -> dict:
        return {
            "last_completed_batch_index": self.last_completed_batch_index,
            "total_batches": self.total_batches,
            "total_frames": self.total_frames,
            "status": self.status,
            "last_updated": self.last_updated,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PipelineProgress":
        return cls(
            last_completed_batch_index=data.get("last_completed_batch_index", -1),
            total_batches=data.get("total_batches", 0),
            total_frames=data.get("total_frames", 0),
            status=data.get("status", "running"),
            last_updated=data.get(
                "last_updated",
                datetime.now(timezone.utc).isoformat(),
            ),
        )


@dataclass
class EnrichedEvidence:
    """Evidence after Pool_S enrichment with OCR classification and tempo."""

    evidence: Evidence
    ocr_classification: list[dict]
    tempo: Literal["high", "medium", "low", "pause"]

    def to_dict(self) -> dict:
        return {
            "evidence": self.evidence.to_dict(),
            "ocr_classification": self.ocr_classification,
            "tempo": self.tempo,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "EnrichedEvidence":
        return cls(
            evidence=Evidence.from_dict(data["evidence"]),
            ocr_classification=data.get("ocr_classification", []),
            tempo=data.get("tempo", "medium"),
        )


@dataclass
class EnrichedBatch:
    """Full batch output from Pool_S."""

    batch_index: int
    enriched_evidence: list[EnrichedEvidence]
    updated_permanent_ctx: PermanentContext
    tempo_plan: list[str]

    def to_dict(self) -> dict:
        return {
            "batch_index": self.batch_index,
            "enriched_evidence": [e.to_dict() for e in self.enriched_evidence],
            "updated_permanent_ctx": self.updated_permanent_ctx.to_dict(),
            "tempo_plan": self.tempo_plan,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "EnrichedBatch":
        return cls(
            batch_index=data.get("batch_index", 0),
            enriched_evidence=[
                EnrichedEvidence.from_dict(e)
                for e in data.get("enriched_evidence", [])
            ],
            updated_permanent_ctx=PermanentContext.from_dict(
                data.get("updated_permanent_ctx", {})
            ),
            tempo_plan=data.get("tempo_plan", []),
        )


@dataclass
class PoolConfig:
    """Configuration for a single pool's browser profile and model."""

    browser_profile: str
    model: str = "copilot"

    def to_dict(self) -> dict:
        return {
            "browser_profile": self.browser_profile,
            "model": self.model,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PoolConfig":
        return cls(
            browser_profile=data.get("browser_profile", ""),
            model=data.get("model", "copilot"),
        )


@dataclass
class StreamingPipelineSettings:
    """Configuration for the streaming pipeline engine."""

    batch_size: int = 15
    pools: dict[str, PoolConfig] = field(
        default_factory=lambda: {
            "vision": PoolConfig(browser_profile="pool_v", model="copilot"),
            "summary": PoolConfig(browser_profile="pool_s", model="copilot"),
            "writer": PoolConfig(browser_profile="pool_w", model="copilot"),
        }
    )
    writer_mode: str = "per_frame"
    max_retry_per_call: int = 1

    def validate(self) -> None:
        """Raises ValueError if settings are out of valid range."""
        if not (1 <= self.batch_size <= 50):
            raise ValueError(
                f"batch_size must be 1-50, got {self.batch_size}"
            )
        if not (0 <= self.max_retry_per_call <= 3):
            raise ValueError(
                f"max_retry_per_call must be 0-3, got {self.max_retry_per_call}"
            )

    def to_dict(self) -> dict:
        return {
            "batch_size": self.batch_size,
            "pools": {k: v.to_dict() for k, v in self.pools.items()},
            "writer_mode": self.writer_mode,
            "max_retry_per_call": self.max_retry_per_call,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "StreamingPipelineSettings":
        pools_raw = data.get("pools", {})
        pools = {k: PoolConfig.from_dict(v) for k, v in pools_raw.items()}
        if not pools:
            pools = {
                "vision": PoolConfig(browser_profile="pool_v", model="copilot"),
                "summary": PoolConfig(browser_profile="pool_s", model="copilot"),
                "writer": PoolConfig(browser_profile="pool_w", model="copilot"),
            }
        return cls(
            batch_size=data.get("batch_size", 15),
            pools=pools,
            writer_mode=data.get("writer_mode", "per_frame"),
            max_retry_per_call=data.get("max_retry_per_call", 1),
        )
