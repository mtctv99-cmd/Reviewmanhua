"""Hybrid Pipeline - Fast batch text generation system.

Combines AI batch processing with deterministic post-processing
for 5-8x faster narration generation with higher quality.
"""

from app_backend.services.hybrid_pipeline.engine import HybridPipelineEngine
from app_backend.services.hybrid_pipeline.models import (
    BatchContext,
    FrameContext,
    FrameOutput,
    HybridPipelineConfig,
    PipelineResult,
)

__all__ = [
    "HybridPipelineEngine",
    "BatchContext",
    "FrameContext",
    "FrameOutput",
    "HybridPipelineConfig",
    "PipelineResult",
]
