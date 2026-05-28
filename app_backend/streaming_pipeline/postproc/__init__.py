"""Post-processing helpers for the streaming pipeline.

Contains utilities used after the LLM call to clean / repair / enforce
narration output before it reaches the user-visible narration_text field.

Modules:
- ``constants``: ALLOWED_CONTINUITY_PHRASES, MAX_WORDS, similarity thresholds.
- ``text_normalization``: noise tokens, similarity scoring, OCR dedupe,
  classify_ocr_type heuristic.
- ``speech_verbs``: emotion → speech verb mapping for build_minimal_speech_lead.
- ``narration_renderer``: render_summary_to_narration() composer.
"""

from app_backend.streaming_pipeline.postproc.constants import (
    ALLOWED_CONTINUITY_PHRASES,
    LEVENSHTEIN_SIMILARITY_THRESHOLD,
    MAX_SAME_OPENING_WINDOW,
    MAX_WORDS,
    SIMILARITY_THRESHOLD,
)
from app_backend.streaming_pipeline.postproc.narration_renderer import (
    render_summary_to_narration,
)
from app_backend.streaming_pipeline.postproc.speech_verbs import (
    build_minimal_speech_lead,
    infer_minimal_speech_verb,
)
from app_backend.streaming_pipeline.postproc.text_normalization import (
    classify_ocr_type,
    normalize_ocr_text,
    remove_duplicate_segments,
    similarity_score,
)

__all__ = [
    "ALLOWED_CONTINUITY_PHRASES",
    "LEVENSHTEIN_SIMILARITY_THRESHOLD",
    "MAX_SAME_OPENING_WINDOW",
    "MAX_WORDS",
    "SIMILARITY_THRESHOLD",
    "build_minimal_speech_lead",
    "classify_ocr_type",
    "infer_minimal_speech_verb",
    "normalize_ocr_text",
    "remove_duplicate_segments",
    "render_summary_to_narration",
    "similarity_score",
]
