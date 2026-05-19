"""Summary response validation for Pool_S responses."""

from __future__ import annotations

VALID_TEMPO_VALUES = ("high", "medium", "low", "pause")


def validate_summary_response(response: dict, batch_size: int) -> bool:
    """Validate a raw dict from Pool_S contains all required fields.

    Checks:
        - character_registry is a dict (if present)
        - ocr_classification is a list (if present)
        - tempo_plan is a list with length == batch_size, each entry in
          ["high", "medium", "low", "pause"]
        - arc_summary is a str (if present)

    Args:
        response: The raw response dict from Pool_S.
        batch_size: Expected number of entries in tempo_plan.

    Returns:
        True if all checks pass, False otherwise.
    """
    # character_registry must be a dict if present
    if "character_registry" in response:
        if not isinstance(response["character_registry"], dict):
            return False

    # ocr_classification must be a list if present
    if "ocr_classification" in response:
        if not isinstance(response["ocr_classification"], list):
            return False

    # tempo_plan is required: must be a list with length == batch_size
    if "tempo_plan" not in response:
        return False
    tempo_plan = response["tempo_plan"]
    if not isinstance(tempo_plan, list):
        return False
    if len(tempo_plan) != batch_size:
        return False
    for entry in tempo_plan:
        if entry not in VALID_TEMPO_VALUES:
            return False

    # arc_summary must be a str if present
    if "arc_summary" in response:
        if not isinstance(response["arc_summary"], str):
            return False

    return True
