"""AI adapter layer — re-exports for backward compatibility."""

from __future__ import annotations

from ._transport import (
    SUPPORTED_TRANSPORT_PROFILES,
    TRANSPORT_PROFILE_AUTO,
    TRANSPORT_PROFILE_GEMINI,
    TRANSPORT_PROFILE_OLLAMA,
    TRANSPORT_PROFILE_OPENAI,
    TRANSPORT_PROFILE_LABELS,
    infer_transport_profile,
    normalize_transport_profile,
    transport_profile_label,
)
from .client import OpenAICompatibleClient
from .embedding_adapter import OpenAICompatibleEmbeddingAdapter
from .summary_adapter import OpenAICompatibleSummaryAdapter
from .vision_adapter import OpenAICompatibleVisionAdapter

# Re-export standalone functions used by other modules
from .client import (
    _parse_first_json_value,
    _first_content,
    _parse_json_object_from_model_text,
    _extract_usage,
    _text_from_assistant_message,
)
from ._utils import _format_context_hint_for_prompt, _normalize_spaces
from ._parsers import VISION_SCHEMA_HINT, SUMMARY_SCHEMA_HINT

__all__ = [
    "OpenAICompatibleClient",
    "OpenAICompatibleVisionAdapter",
    "OpenAICompatibleSummaryAdapter",
    "OpenAICompatibleEmbeddingAdapter",
    "normalize_transport_profile",
    "transport_profile_label",
    "infer_transport_profile",
    "SUPPORTED_TRANSPORT_PROFILES",
    "TRANSPORT_PROFILE_AUTO",
    "TRANSPORT_PROFILE_OPENAI",
    "TRANSPORT_PROFILE_GEMINI",
    "TRANSPORT_PROFILE_OLLAMA",
    "TRANSPORT_PROFILE_LABELS",
    "_parse_first_json_value",
    "_first_content",
    "_parse_json_object_from_model_text",
    "_extract_usage",
    "_text_from_assistant_message",
    "_format_context_hint_for_prompt",
    "_normalize_spaces",
    "VISION_SCHEMA_HINT",
    "SUMMARY_SCHEMA_HINT",
]
