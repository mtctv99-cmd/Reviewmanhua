"""Resolvers — structured decision layers for the narration pipeline.

Provides Character Resolver, OCR Route Resolver, and Frame Context Builder
that produce structured packets consumed by the Writer pool.
"""

from app_backend.streaming_pipeline.resolvers.character_resolver import CharacterResolver
from app_backend.streaming_pipeline.resolvers.frame_context import FrameContextBuilder
from app_backend.streaming_pipeline.resolvers.ocr_route_resolver import OcrRouteResolver

__all__ = [
    "CharacterResolver",
    "OcrRouteResolver",
    "FrameContextBuilder",
]
