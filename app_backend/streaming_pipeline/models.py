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
    unmatched_candidates: list[dict] = field(default_factory=list)
    # Optional Pool_V-side OCR typing. Each entry is
    # ``{"text": str, "type": str, "speaker_id": str | ""}``. Type is one of:
    # ``dialogue`` (lời thoại có người nói), ``narration`` (caption / lời dẫn
    # truyện hiện trên panel), ``system`` (system message — popup, status,
    # quest log, level up...), ``inner_thought`` (độc thoại nội tâm trong
    # bóng nói có viền nét đứt / mây), ``sound_effect`` (onomatopoeia),
    # ``irrelevant`` (UI furniture, signage không cần đọc). Empty list
    # means Pool_V did not classify (older payload or extraction_failed).
    ocr_typed: list[dict] = field(default_factory=list)
    # Phase 6: importance score 0.0..1.0. Frames Pool_V judges as
    # duplicate poses / pure transitions get low scores so Pool_S can
    # avoid making them primary_beat_frame; reaction shots / reveals
    # / first-time character entrances get high scores. Default 0.5
    # so legacy/missing payloads don't bias either way.
    importance_score: float = 0.5

    def to_dict(self) -> dict:
        return {
            "frame_index": self.frame_index,
            "visual_event": self.visual_event,
            "ocr_blocks": self.ocr_blocks,
            "characters_visible": self.characters_visible,
            "scene": self.scene,
            "unmatched_candidates": list(self.unmatched_candidates),
            "ocr_typed": list(self.ocr_typed),
            "importance_score": float(self.importance_score),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Evidence":
        score = data.get("importance_score", 0.5)
        try:
            score_f = float(score)
        except (TypeError, ValueError):
            score_f = 0.5
        score_f = max(0.0, min(1.0, score_f))
        return cls(
            frame_index=data["frame_index"],
            visual_event=data["visual_event"],
            ocr_blocks=data.get("ocr_blocks", []),
            characters_visible=data.get("characters_visible", []),
            scene=data.get("scene", ""),
            unmatched_candidates=data.get("unmatched_candidates", []) or [],
            ocr_typed=data.get("ocr_typed", []) or [],
            importance_score=score_f,
        )


@dataclass
class CharacterEntry:
    """A character in the permanent registry."""

    id: str
    display_name: str
    visual_descriptors: list[str]
    usage_rule: Literal["can_name", "neutral_ref", "describe_only"]
    character_reference_lock: str
    # Phase 6: emotion memory. Pool_S updates these per batch based on
    # what the character did. Pool_W reads them to keep the narrator's
    # voice continuous (e.g. a character just betrayed → narration carries
    # distrust). All optional; missing fields fall back to no info.
    current_emotion: str = ""
    relationships: dict[str, str] = field(default_factory=dict)
    recent_actions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "visual_descriptors": self.visual_descriptors,
            "usage_rule": self.usage_rule,
            "character_reference_lock": self.character_reference_lock,
            "current_emotion": self.current_emotion,
            "relationships": dict(self.relationships),
            "recent_actions": list(self.recent_actions),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CharacterEntry":
        rels = data.get("relationships", {}) or {}
        if not isinstance(rels, dict):
            rels = {}
        actions = data.get("recent_actions", []) or []
        if not isinstance(actions, list):
            actions = []
        return cls(
            id=data["id"],
            display_name=data["display_name"],
            visual_descriptors=data.get("visual_descriptors", []),
            usage_rule=data.get("usage_rule", "describe_only"),
            character_reference_lock=data.get("character_reference_lock", ""),
            current_emotion=str(data.get("current_emotion", "") or ""),
            relationships={str(k): str(v) for k, v in rels.items()},
            recent_actions=[str(a) for a in actions][:5],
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
class SceneChunk:
    """A scene chunk groups consecutive frames into one narrative beat.

    Phase 1 of the storytelling refactor: instead of generating one
    narration per frame (which produces 40 robotic captions for a
    40-frame project), Pool_S groups frames into beats and only the
    ``primary_beat_frame`` of each chunk gets a full narration. The
    other frames in the chunk inherit a verbatim caption (if Pool_V
    found one) or stay empty so TTS gets natural rhythm — long
    narration on the beat, silence/short caption on the buildup.
    """

    frame_indices: list[int]
    purpose: Literal[
        "setup",
        "tension_rise",
        "reveal",
        "impact",
        "aftermath",
        "transition",
        "dialogue_exchange",
        "character_intro",
    ]
    emotion: str  # free-form: unease, fear, shock, awe, dread, calm, ...
    primary_beat_frame: int
    narration_density: Literal["sparse", "normal", "dense"] = "normal"

    def to_dict(self) -> dict:
        return {
            "frame_indices": list(self.frame_indices),
            "purpose": self.purpose,
            "emotion": self.emotion,
            "primary_beat_frame": self.primary_beat_frame,
            "narration_density": self.narration_density,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SceneChunk":
        return cls(
            frame_indices=list(data.get("frame_indices", []) or []),
            purpose=data.get("purpose", "transition"),
            emotion=str(data.get("emotion", "") or ""),
            primary_beat_frame=int(data.get("primary_beat_frame", 0) or 0),
            narration_density=data.get("narration_density", "normal"),
        )


@dataclass
class EnrichedEvidence:
    """Evidence after Pool_S enrichment with OCR classification and tempo.

    Phase 7 — per-frame structured handoff (mirrors NẮC 1's summary
    schema). Pool_S nén toàn bộ ý nghĩa của frame thành 4 trường ngắn
    nên Pool_W không phải tự đoán từ ``visual_event`` raw nữa:

    - ``core_message_vi``: 1 câu Tiếng Việt ≤ 18 từ, ý CHÍNH của frame
      (tổng hợp từ visual_event + ocr_typed). Pool_W phải xoay quanh
      câu này khi viết narration.
    - ``speech_type``: ``quote | thought | reaction | silence | none``
      — quyết định khi nào Pool_W ngoặc kép, khi nào chỉ kể.
    - ``continuity_type``: ``none | direct_reaction | speaker_switch |
      focus_switch | consequence | atmosphere_shift | thought_followup``
      — gợi ý mối liên kết với frame trước.
    - ``continuity_line``: cụm mở (whitelist) Pool_S đề xuất, hoặc rỗng.

    Tất cả đều optional — Pool_W vẫn fallback về evidence raw nếu
    Pool_S chưa emit (giúp giữ tương thích với batch_local cũ).
    """

    evidence: Evidence
    ocr_classification: list[dict]
    tempo: Literal["high", "medium", "low", "pause"]
    core_message_vi: str = ""
    speech_type: Literal[
        "quote", "thought", "reaction", "silence", "none", ""
    ] = ""
    continuity_type: Literal[
        "none",
        "direct_reaction",
        "speaker_switch",
        "focus_switch",
        "consequence",
        "atmosphere_shift",
        "thought_followup",
        "",
    ] = ""
    continuity_line: str = ""
    emotion: str = ""

    def to_dict(self) -> dict:
        return {
            "evidence": self.evidence.to_dict(),
            "ocr_classification": self.ocr_classification,
            "tempo": self.tempo,
            "core_message_vi": self.core_message_vi,
            "speech_type": self.speech_type,
            "continuity_type": self.continuity_type,
            "continuity_line": self.continuity_line,
            "emotion": self.emotion,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "EnrichedEvidence":
        return cls(
            evidence=Evidence.from_dict(data["evidence"]),
            ocr_classification=data.get("ocr_classification", []),
            tempo=data.get("tempo", "medium"),
            core_message_vi=str(data.get("core_message_vi", "") or ""),
            speech_type=str(data.get("speech_type", "") or ""),
            continuity_type=str(data.get("continuity_type", "") or ""),
            continuity_line=str(data.get("continuity_line", "") or ""),
            emotion=str(data.get("emotion", "") or ""),
        )


@dataclass
class EnrichedBatch:
    """Full batch output from Pool_S."""

    batch_index: int
    enriched_evidence: list[EnrichedEvidence]
    updated_permanent_ctx: PermanentContext
    tempo_plan: list[str]
    scene_chunks: list[SceneChunk] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "batch_index": self.batch_index,
            "enriched_evidence": [e.to_dict() for e in self.enriched_evidence],
            "updated_permanent_ctx": self.updated_permanent_ctx.to_dict(),
            "tempo_plan": self.tempo_plan,
            "scene_chunks": [c.to_dict() for c in self.scene_chunks],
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
            scene_chunks=[
                SceneChunk.from_dict(c) for c in (data.get("scene_chunks", []) or [])
            ],
        )

    def chunk_for_frame(self, frame_index: int) -> "SceneChunk | None":
        """Return the scene chunk that contains ``frame_index``, or None.

        Pool_W consults this to decide whether the current frame is the
        primary beat of its chunk (full narration) or a non-primary
        frame (verbatim caption fallback / empty).
        """
        for chunk in self.scene_chunks:
            if frame_index in chunk.frame_indices:
                return chunk
        return None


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
            "critic": PoolConfig(browser_profile="pool_c", model="copilot"),
        }
    )
    writer_mode: str = "per_frame"
    # Narration mode controls how Pool_W decides which frames get a full
    # narration. ``per_frame`` (legacy) generates a sentence for every
    # frame; ``scene_beat`` only narrates the primary_beat_frame of each
    # scene chunk Pool_S identifies, keeping non-primary frames empty
    # (or filled with verbatim caption) for natural TTS rhythm.
    narration_mode: Literal["per_frame", "scene_beat"] = "scene_beat"
    # Style bible for narrator persona; consumed by Pool_W. One of the
    # built-in IDs below or "" for the default tone.
    narrator_style: str = ""
    # Genre profile influences narration density and tone bias.
    genre: str = ""
    # Critic loop on/off. When enabled, Pool_C reviews each batch's
    # narrations and can ask Pool_W to rewrite low-scoring frames.
    critic_enabled: bool = True
    critic_score_threshold: int = 6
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
        if self.narration_mode not in ("per_frame", "scene_beat"):
            raise ValueError(
                f"narration_mode must be per_frame|scene_beat, got {self.narration_mode}"
            )
        if not (0 <= self.critic_score_threshold <= 10):
            raise ValueError(
                f"critic_score_threshold must be 0-10, got {self.critic_score_threshold}"
            )

    def to_dict(self) -> dict:
        return {
            "batch_size": self.batch_size,
            "pools": {k: v.to_dict() for k, v in self.pools.items()},
            "writer_mode": self.writer_mode,
            "narration_mode": self.narration_mode,
            "narrator_style": self.narrator_style,
            "genre": self.genre,
            "critic_enabled": self.critic_enabled,
            "critic_score_threshold": self.critic_score_threshold,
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
                "critic": PoolConfig(browser_profile="pool_c", model="copilot"),
            }
        # Always ensure critic profile exists for projects predating the
        # critic pool; falls back to writer profile if user hasn't set one.
        if "critic" not in pools:
            pools["critic"] = PoolConfig(
                browser_profile=pools.get(
                    "writer", PoolConfig(browser_profile="pool_w")
                ).browser_profile,
                model="copilot",
            )
        return cls(
            batch_size=data.get("batch_size", 15),
            pools=pools,
            writer_mode=data.get("writer_mode", "per_frame"),
            narration_mode=data.get("narration_mode", "scene_beat"),
            narrator_style=data.get("narrator_style", ""),
            genre=data.get("genre", ""),
            critic_enabled=data.get("critic_enabled", True),
            critic_score_threshold=data.get("critic_score_threshold", 6),
            max_retry_per_call=data.get("max_retry_per_call", 1),
        )
