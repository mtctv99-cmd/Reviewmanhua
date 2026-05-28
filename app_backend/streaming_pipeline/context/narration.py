"""NarrationContext read/write with atomic writes and write isolation.

Only Pool_W is permitted to write to narration.json.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_backend.streaming_pipeline.models import NarrationContext

CONTEXT_SUBDIR = "streaming_context"
NARRATION_FILE = "narration.json"


def _narration_path(project_dir: Path) -> Path:
    """Return the full path to narration.json within the project's streaming_context dir."""
    return project_dir / CONTEXT_SUBDIR / NARRATION_FILE


def read_narration(project_dir: Path) -> NarrationContext:
    """Read narration.json from the project's streaming_context directory.

    Returns NarrationContext with empty defaults if the file does not exist
    or cannot be parsed (corrupt JSON, wrong shape, IO error).
    """
    path = _narration_path(project_dir)
    if not path.exists():
        return NarrationContext.empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return NarrationContext.from_dict(data)
    except (json.JSONDecodeError, OSError, KeyError, TypeError, AttributeError):
        return NarrationContext.empty()


def write_narration(project_dir: Path, ctx: NarrationContext, writer: str = "pool_w") -> None:
    """Write NarrationContext to narration.json atomically and durably.

    Goes through ``atomic_write_json`` (flush+fsync+rename). Raises
    ValueError if writer is not 'pool_w' (write isolation enforcement).
    """
    if writer != "pool_w":
        raise ValueError(
            f"Only pool_w may write to {NARRATION_FILE}, got writer={writer!r}"
        )

    from app_backend.streaming_pipeline.context import atomic_write_json

    atomic_write_json(
        _narration_path(project_dir), ctx.to_dict(), prefix="narration_"
    )
