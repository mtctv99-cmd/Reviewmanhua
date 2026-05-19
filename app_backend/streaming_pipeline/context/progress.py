"""PipelineProgress read/write — tracks pipeline execution state for resume/crash recovery.

No writer enforcement: any component (orchestrator, service) can write progress.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_backend.streaming_pipeline.models import PipelineProgress

CONTEXT_DIR = "streaming_context"
PROGRESS_FILE = "pipeline_progress.json"


def _context_path(project_dir: Path) -> Path:
    """Return the streaming_context directory path for the project."""
    return project_dir / CONTEXT_DIR


def read_progress(project_dir: Path) -> PipelineProgress | None:
    """Read pipeline_progress.json from the project's streaming_context directory.

    Returns PipelineProgress if the file exists and is valid, None
    otherwise (missing, corrupt JSON, wrong shape, IO error).
    """
    path = _context_path(project_dir) / PROGRESS_FILE
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return PipelineProgress.from_dict(data)
    except (json.JSONDecodeError, OSError, KeyError, TypeError, AttributeError):
        return None


def write_progress(project_dir: Path, progress: PipelineProgress) -> None:
    """Write pipeline progress state atomically and durably.

    Goes through ``atomic_write_json`` (flush+fsync+rename) so crash
    recovery sees a fully written checkpoint, never a half-written one.
    """
    from app_backend.streaming_pipeline.context import atomic_write_json

    atomic_write_json(
        _context_path(project_dir) / PROGRESS_FILE,
        progress.to_dict(),
        prefix=".progress_",
    )
