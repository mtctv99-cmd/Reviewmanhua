from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class HybridPipelineConfig:
    """Configuration for hybrid pipeline execution."""

    vision_batch_size: int = 4
    writer_batch_size: int = 8
    writer_lookahead_frames: int = 5
    enable_batch_writer: bool = True
    enable_post_processing: bool = True
    enable_validation: bool = True
    max_repair_attempts: int = 1
    parallel_vision_batches: int = 3
    model: str = ""
    temperature: float = 0.7

    @property
    def batch_size(self) -> int:
        return self.writer_batch_size

    @classmethod
    def from_runtime(cls, runtime: dict[str, Any] | None, *, model: str = "") -> "HybridPipelineConfig":
        runtime = runtime if isinstance(runtime, dict) else {}
        return cls(
            vision_batch_size=int(runtime.get("vision_batch_size") or 4),
            writer_lookahead_frames=int(runtime.get("writer_lookahead_frames") or 5),
            model=model,
        )


@dataclass
class BatchContext:
    """Shared context for a batch of frames."""
    
    batch_start: int
    batch_end: int
    scene_boundary: int | None = None
    shared_characters: list[str] = field(default_factory=list)
    shared_setting: str = ""
    shared_mood: str = ""
    previous_texts: list[str] = field(default_factory=list)
    character_memory: dict[str, str] = field(default_factory=dict)
    story_context: dict[str, Any] = field(default_factory=dict)
    

@dataclass
class FrameContext:
    """Individual frame context within a batch."""
    
    frame_index: int
    frame_role: str = "action"
    tempo: str = "medium"
    main_event: str = ""
    must_include: list[str] = field(default_factory=list)
    must_avoid: list[str] = field(default_factory=list)
    target_length: tuple[int, int] = (50, 150)
    evidence_packet: dict[str, Any] = field(default_factory=dict)
    

@dataclass
class FrameOutput:
    """Output for a single frame."""
    
    frame_index: int
    narration: str = ""
    ocr_quotes: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    validation_passed: bool = True
    validation_issues: list[str] = field(default_factory=list)
    repair_count: int = 0
    processing_time_ms: float = 0.0
    
    def to_dict(self) -> dict[str, Any]:
        return {
            "frame_index": self.frame_index,
            "narration": self.narration,
            "ocr_quotes": self.ocr_quotes,
            "metadata": self.metadata,
            "validation_passed": self.validation_passed,
            "validation_issues": self.validation_issues,
            "repair_count": self.repair_count,
            "processing_time_ms": self.processing_time_ms,
        }


@dataclass
class PipelineResult:
    """Complete pipeline execution result."""
    
    success: bool
    frames: list[FrameOutput]
    total_frames: int
    passed_frames: int
    failed_frames: int
    repaired_frames: int
    total_time_ms: float
    stage_times: dict[str, float] = field(default_factory=dict)
    error_message: str = ""
    
    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "frames": [f.to_dict() for f in self.frames],
            "total_frames": self.total_frames,
            "passed_frames": self.passed_frames,
            "failed_frames": self.failed_frames,
            "repaired_frames": self.repaired_frames,
            "total_time_ms": self.total_time_ms,
            "stage_times": self.stage_times,
            "error_message": self.error_message,
        }
