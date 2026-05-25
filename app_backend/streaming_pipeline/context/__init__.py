"""Context layer — file I/O with write isolation for permanent, batch_local, and narration contexts.

Provides the ContextManager facade that coordinates all context file access.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from app_backend.streaming_pipeline.models import (
    BatchLocalContext,
    NarrationContext,
    PermanentContext,
    PipelineProgress,
)


def atomic_write_json(path: Path, data: dict, *, prefix: str = ".ctx_") -> None:
    """Write JSON data to *path* atomically and durably.

    Sequence:
    1. Write to a temp file in the same directory.
    2. Flush + fsync the temp file so the bytes hit the disk.
    3. ``os.replace`` to swap into place (atomic on same volume on both
       Windows and POSIX).

    Without the fsync step a power-loss right after the rename can leave
    a renamed file whose contents never reached the platter — i.e. a
    silently truncated context file. The fsync makes the durability part
    of the contract real, not just the rename.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(data, ensure_ascii=False, indent=2)

    fd, tmp_path = tempfile.mkstemp(
        dir=str(path.parent), suffix=".tmp", prefix=prefix
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            try:
                os.fsync(f.fileno())
            except (OSError, AttributeError):
                # fsync is best-effort: some filesystems / platforms
                # (e.g. certain network mounts) do not support it. The
                # rename still gives us atomicity even without the
                # durability guarantee.
                pass
        os.replace(tmp_path, str(path))
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


class ContextManager:
    """Coordinates read/write access to all context files.

    Enforces write isolation: only the designated pool can write each file.
    Provides a unified interface over the individual context modules.
    """

    def __init__(self, project_dir: Path) -> None:
        self._project_dir = Path(project_dir)

    # ------------------------------------------------------------------
    # Internal utilities
    # ------------------------------------------------------------------

    def _enforce_writer(
        self, expected: str, actual: str, file_name: str
    ) -> None:
        """Raise ValueError if *actual* writer does not match *expected*."""
        if actual != expected:
            raise ValueError(
                f"Only {expected} may write to {file_name}, got writer={actual!r}"
            )

    # ------------------------------------------------------------------
    # Permanent context (Pool_S writes)
    # ------------------------------------------------------------------

    def read_permanent(self) -> PermanentContext:
        """Read permanent.json, returning empty defaults if missing/corrupt."""
        return _permanent.read_permanent(self._project_dir)

    def write_permanent(
        self, ctx: PermanentContext, *, writer: str = "pool_s"
    ) -> None:
        """Write PermanentContext atomically. Only pool_s is permitted."""
        self._enforce_writer("pool_s", writer, _permanent.PERMANENT_FILE)
        _permanent.write_permanent(self._project_dir, ctx, writer=writer)

    # ------------------------------------------------------------------
    # Batch local context (Pool_V writes)
    # ------------------------------------------------------------------

    def read_batch_local(self) -> BatchLocalContext:
        """Read batch_local.json, returning empty defaults if missing/corrupt."""
        return _batch_local.read_batch_local(self._project_dir)

    def write_batch_local(
        self, ctx: BatchLocalContext, *, writer: str = "pool_v"
    ) -> None:
        """Write BatchLocalContext atomically. Only pool_v is permitted."""
        self._enforce_writer("pool_v", writer, _batch_local.BATCH_LOCAL_FILENAME)
        _batch_local.write_batch_local(self._project_dir, ctx, writer=writer)

    def reset_batch_local(self, *, writer: str = "pool_v") -> None:
        """Reset batch_local.json to empty defaults.

        Called at the start of each new batch (Pool_V) and during crash
        recovery (orchestrator) — both go through the pool_v writer slot
        because the file is owned by Pool_V.
        """
        self._enforce_writer("pool_v", writer, _batch_local.BATCH_LOCAL_FILENAME)
        _batch_local.reset_batch_local(self._project_dir)

    # ------------------------------------------------------------------
    # Narration context (Pool_W writes)
    # ------------------------------------------------------------------

    def read_narration(self) -> NarrationContext:
        """Read narration.json, returning empty defaults if missing/corrupt."""
        return _narration.read_narration(self._project_dir)

    def write_narration(
        self, ctx: NarrationContext, *, writer: str = "pool_w"
    ) -> None:
        """Write NarrationContext atomically. Only pool_w is permitted."""
        self._enforce_writer("pool_w", writer, _narration.NARRATION_FILE)
        _narration.write_narration(self._project_dir, ctx, writer=writer)

    def reset_narration(self, *, writer: str = "pool_w") -> None:
        """Reset narration.json to empty defaults."""
        self._enforce_writer("pool_w", writer, _narration.NARRATION_FILE)
        _narration.write_narration(self._project_dir, NarrationContext.empty(), writer=writer)

    # ------------------------------------------------------------------
    # Progress tracking (orchestrator writes — no pool restriction)
    # ------------------------------------------------------------------

    def read_progress(self) -> PipelineProgress | None:
        """Read pipeline_progress.json, returning None if missing/corrupt."""
        return _progress.read_progress(self._project_dir)

    def write_progress(self, progress: PipelineProgress) -> None:
        """Write pipeline progress state atomically."""
        _progress.write_progress(self._project_dir, progress)


# Imports placed after the helpers so submodules can ``from . import
# atomic_write_json`` without a circular reference.
from . import batch_local as _batch_local  # noqa: E402
from . import narration as _narration  # noqa: E402
from . import permanent as _permanent  # noqa: E402
from . import progress as _progress  # noqa: E402
