"""PermanentContext file I/O with atomic writes and write isolation.

Only Pool_S is permitted to write to permanent.json.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_backend.streaming_pipeline.models import PermanentContext

CONTEXT_SUBDIR = "streaming_context"
PERMANENT_FILE = "permanent.json"


def _context_dir(project_dir: Path) -> Path:
    """Return the streaming_context/ subdirectory for the given project."""
    return project_dir / CONTEXT_SUBDIR


def _permanent_path(project_dir: Path) -> Path:
    """Return the full path to permanent.json."""
    return _context_dir(project_dir) / PERMANENT_FILE


def read_permanent(project_dir: Path) -> PermanentContext:
    """Read permanent.json and return a PermanentContext.

    Returns empty defaults if the file does not exist or is unreadable
    (corrupt JSON, wrong shape, IO error).
    """
    path = _permanent_path(project_dir)
    if not path.exists():
        return PermanentContext.empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return PermanentContext.from_dict(data)
    except (json.JSONDecodeError, OSError, KeyError, TypeError, AttributeError):
        return PermanentContext.empty()


def write_permanent(
    project_dir: Path,
    ctx: PermanentContext,
    writer: str = "pool_s",
) -> None:
    """Write PermanentContext to permanent.json atomically and durably.

    Goes through ``atomic_write_json`` (flush+fsync+rename) to prevent
    corruption on crash. Raises ValueError if writer is not "pool_s".
    """
    if writer != "pool_s":
        raise ValueError(
            f"Only pool_s may write to {PERMANENT_FILE}, got writer={writer!r}"
        )

    from app_backend.streaming_pipeline.context import atomic_write_json

    atomic_write_json(
        _permanent_path(project_dir), ctx.to_dict(), prefix="permanent_"
    )
