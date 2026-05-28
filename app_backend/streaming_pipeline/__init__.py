"""Streaming 3-pool narration pipeline engine.

Public API:
    StreamingPipelineService — main service registered in ServiceContainer
    StreamingPipelineSettings — configuration dataclass
    load_streaming_pipeline_settings — settings loader from settings.json
    validate_pipeline_settings — schema validation for pipeline settings
"""

from app_backend.streaming_pipeline.models import StreamingPipelineSettings
from app_backend.streaming_pipeline.service import StreamingPipelineService
from app_backend.streaming_pipeline.settings import load_streaming_pipeline_settings
from app_backend.streaming_pipeline.validation.settings_schema import (
    validate_pipeline_settings,
)

__all__ = [
    "StreamingPipelineService",
    "StreamingPipelineSettings",
    "load_streaming_pipeline_settings",
    "validate_pipeline_settings",
]
