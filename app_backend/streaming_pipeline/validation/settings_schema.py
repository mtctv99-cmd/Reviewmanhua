"""Schema validation for pipeline settings (narration_engine).

Provides a standalone validation function that can be called by the settings UI
to show errors before saving, without instantiating StreamingPipelineSettings.

Requirements: 10.3, 10.6, 10.7
"""

from __future__ import annotations

BATCH_SIZE_MIN = 1
BATCH_SIZE_MAX = 50
MAX_RETRY_MIN = 0
MAX_RETRY_MAX = 3


def validate_pipeline_settings(settings_data: dict) -> list[str]:
    """Validate pipeline-related settings and return a list of error messages.

    Checks:
      - narration_engine.batch_size: must be int in [1, 50] if present
      - narration_engine.max_retry_per_call: must be int in [0, 3] if present

    Args:
        settings_data: The full settings dict (top-level keys from settings.json).

    Returns:
        A list of validation error strings. Empty list means valid.
    """
    errors: list[str] = []

    # --- narration_engine validation ---
    narration_engine = settings_data.get("narration_engine")
    if narration_engine is None:
        # Missing narration_engine is fine — defaults apply (Req 10.7)
        return errors

    if not isinstance(narration_engine, dict):
        errors.append(
            f"narration_engine must be an object, got {type(narration_engine).__name__}"
        )
        return errors

    # batch_size validation (Req 10.6)
    batch_size = narration_engine.get("batch_size")
    if batch_size is not None:
        if not isinstance(batch_size, int) or isinstance(batch_size, bool):
            errors.append(
                f"narration_engine.batch_size must be an integer, "
                f"got {type(batch_size).__name__}"
            )
        elif batch_size < BATCH_SIZE_MIN or batch_size > BATCH_SIZE_MAX:
            errors.append(
                f"narration_engine.batch_size must be between "
                f"{BATCH_SIZE_MIN} and {BATCH_SIZE_MAX}, got {batch_size}"
            )

    # max_retry_per_call validation (Req 10.6)
    max_retry = narration_engine.get("max_retry_per_call")
    if max_retry is not None:
        if not isinstance(max_retry, int) or isinstance(max_retry, bool):
            errors.append(
                f"narration_engine.max_retry_per_call must be an integer, "
                f"got {type(max_retry).__name__}"
            )
        elif max_retry < MAX_RETRY_MIN or max_retry > MAX_RETRY_MAX:
            errors.append(
                f"narration_engine.max_retry_per_call must be between "
                f"{MAX_RETRY_MIN} and {MAX_RETRY_MAX}, got {max_retry}"
            )

    return errors
