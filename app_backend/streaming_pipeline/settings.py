"""Settings loader for the streaming 3-pool narration pipeline.

Reads the `narration_engine` key from the project's settings.json and
produces a validated StreamingPipelineSettings instance. Falls back to
defaults when the key is missing or the file does not exist.

Requirements: 10.1, 10.2, 10.6, 10.7
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from app_backend.streaming_pipeline.models import StreamingPipelineSettings


def _read_settings_json(project_dir: str | Path) -> dict:
    """Read and parse settings.json from the given project directory."""
    settings_path = os.path.join(str(project_dir), "settings.json")
    if not os.path.exists(settings_path):
        return {}
    try:
        with open(settings_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def load_streaming_pipeline_settings(
    project_dir: str | Path | None = None,
) -> StreamingPipelineSettings:
    """Load StreamingPipelineSettings from settings.json's `narration_engine` key.

    If project_dir is None, uses the workspace root (same logic as core Settings).
    If `narration_engine` key is missing, returns defaults without error (Req 10.7).

    The returned settings are validated; raises ValueError on invalid ranges.
    """
    if project_dir is None:
        # Fall back to the same base_dir logic as app_backend.core.settings.Settings
        env = os.environ.get("MK_STUDIO_WORKSPACE_ROOT")
        if env:
            base_dir = env
        else:
            # Three levels up from this file: streaming_pipeline -> app_backend -> repo root
            base_dir = os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            )
        project_dir = base_dir

    all_settings = _read_settings_json(project_dir)
    narration_engine = all_settings.get("narration_engine")

    if not isinstance(narration_engine, dict):
        # Requirement 10.7: use all defaults when key is missing
        settings = StreamingPipelineSettings()
    else:
        settings = StreamingPipelineSettings.from_dict(narration_engine)

    # pipeline_mode reading REMOVED — streaming is now the only mode

    settings.validate()
    return settings


# Attach from_settings as a classmethod on StreamingPipelineSettings for
# convenient access matching the design doc interface.
@classmethod  # type: ignore[misc]
def _from_settings(
    cls, project_dir: str | Path | None = None
) -> "StreamingPipelineSettings":
    """Read from settings.json `narration_engine` key, apply defaults and validate.

    Args:
        project_dir: Path to the directory containing settings.json.
                     If None, uses the workspace root.

    Returns:
        A validated StreamingPipelineSettings instance.

    Raises:
        ValueError: If batch_size is outside [1, 50] or max_retry_per_call
                    is outside [0, 3].
    """
    return load_streaming_pipeline_settings(project_dir)


StreamingPipelineSettings.from_settings = _from_settings  # type: ignore[attr-defined]
