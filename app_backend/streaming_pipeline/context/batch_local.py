"""BatchLocalContext file I/O with write isolation.

Only Pool_V is permitted to write to batch_local.json.
The file lives in <project_dir>/streaming_context/batch_local.json.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_backend.streaming_pipeline.models import BatchLocalContext

CONTEXT_SUBDIR = "streaming_context"
BATCH_LOCAL_FILENAME = "batch_local.json"


def _context_path(project_dir: str | Path) -> Path:
    """Return the full path to batch_local.json."""
    return Path(project_dir) / CONTEXT_SUBDIR / BATCH_LOCAL_FILENAME


def read_batch_local(project_dir: str | Path) -> BatchLocalContext:
    """Read batch_local.json and return a BatchLocalContext.

    Returns empty defaults if the file does not exist or is invalid
    (corrupt JSON, wrong shape, IO error).
    """
    path = _context_path(project_dir)
    if not path.exists():
        return BatchLocalContext.empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return BatchLocalContext.from_dict(data)
    except (json.JSONDecodeError, OSError, KeyError, TypeError, AttributeError):
        return BatchLocalContext.empty()


def write_batch_local(
    project_dir: str | Path,
    ctx: BatchLocalContext,
    writer: str = "pool_v",
) -> None:
    """Write BatchLocalContext to batch_local.json atomically and durably.

    Goes through ``atomic_write_json`` (flush+fsync+rename). Only 'pool_v'
    is allowed to write — raises ValueError otherwise.
    """
    if writer != "pool_v":
        raise ValueError(
            f"Only pool_v may write to {BATCH_LOCAL_FILENAME}, got writer='{writer}'"
        )

    from app_backend.streaming_pipeline.context import atomic_write_json

    atomic_write_json(
        _context_path(project_dir), ctx.to_dict(), prefix="batch_local_"
    )


def reset_batch_local(project_dir: str | Path) -> None:
    """Reset batch_local.json to empty defaults.

    Called at the start of each new batch and during crash recovery.
    """
    from app_backend.streaming_pipeline.context import atomic_write_json

    atomic_write_json(
        _context_path(project_dir),
        BatchLocalContext.empty().to_dict(),
        prefix="batch_local_",
    )
