"""
Project State Manager – JSON-based state tracking for pipeline resume/progress.

Tracks per-frame, per-phase status so the pipeline can:
  • Skip frames already processed (smart resume)
  • Report progress to the UI
  • Track cost and processing time
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

PhaseStatus = Literal["pending", "processing", "completed", "failed", "skipped"]
PhaseName = Literal["vision", "writer", "zoom", "tts"]
RenderStatus = Literal["pending", "running", "completed", "failed", "cancelled"]

_ALL_PHASES: tuple[PhaseName, ...] = ("vision", "writer", "zoom", "tts")

logger = logging.getLogger("MKStudio.ProjectStateManager")


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProjectStateManager:
    """Manage per-frame phase state and pipeline progress for a project."""

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def __init__(self, project_dir: str | Path) -> None:
        self.project_dir = Path(project_dir)
        self.state_file = self.project_dir / ".project_state.json"
        self.progress_file = self.project_dir / ".pipeline_progress.json"
        self.render_state_file = self.project_dir / ".render_state.json"
        # In-memory cache to avoid re-reading from disk on every call
        self._state_cache: dict | None = None
        self._cache_mtime: float = 0.0

    # ------------------------------------------------------------------
    # Project State – load / save
    # ------------------------------------------------------------------

    def load_state(self) -> dict:
        """Load project state from JSON file (with in-memory cache)."""
        if not self.state_file.exists():
            state = self._create_empty_state()
            self._state_cache = state
            return state

        try:
            mtime = self.state_file.stat().st_mtime
            if self._state_cache is not None and mtime == self._cache_mtime:
                return self._state_cache

            with open(self.state_file, "r", encoding="utf-8") as f:
                state = json.load(f)
            self._state_cache = state
            self._cache_mtime = mtime
            return state
        except Exception as exc:
            logger.warning("load_state:failed error=%s", exc)
            state = self._create_empty_state()
            self._state_cache = state
            return state

    def save_state(self, state: dict) -> None:
        """Atomically save project state to JSON file."""
        state["updated_at"] = _utcnow_iso()

        # Ensure directory exists
        self.project_dir.mkdir(parents=True, exist_ok=True)

        tmp_path = self.state_file.with_suffix(".tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(str(tmp_path), str(self.state_file))
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

        # Update cache
        self._state_cache = state
        try:
            self._cache_mtime = self.state_file.stat().st_mtime
        except OSError:
            self._cache_mtime = 0.0

    def _create_empty_state(self) -> dict:
        now = _utcnow_iso()
        return {
            "version": "1.0",
            "project_id": None,
            "created_at": now,
            "updated_at": now,
            "total_frames": 0,
            "frames": {},
            "summary": {
                phase: {"completed": 0, "failed": 0, "pending": 0, "total": 0}
                for phase in _ALL_PHASES
            },
        }

    # ------------------------------------------------------------------
    # Frame-level helpers
    # ------------------------------------------------------------------

    def _ensure_frame(self, state: dict, frame_index: int, **kwargs: Any) -> dict:
        """Return (and lazily create) a frame entry inside *state*."""
        key = str(frame_index)
        if key not in state["frames"]:
            now = _utcnow_iso()
            state["frames"][key] = {
                "frame_index": frame_index,
                "image_path": kwargs.get("image_path", ""),
                "phases": {
                    phase: {"status": "pending", "completed_at": None}
                    for phase in _ALL_PHASES
                },
                "metadata": {
                    "last_modified": now,
                    "processing_time_seconds": 0.0,
                    "total_cost_usd": 0.0,
                    "notes": "",
                },
            }
        return state["frames"][key]

    # ------------------------------------------------------------------
    # Frame phase updates
    # ------------------------------------------------------------------

    def update_frame_phase(
        self,
        frame_index: int,
        phase: PhaseName,
        status: PhaseStatus,
        *,
        save: bool = True,
        **kwargs: Any,
    ) -> None:
        """Update phase status for a single frame.

        Extra *kwargs* are stored inside the phase dict (e.g.
        ``result_saved=True``, ``narration_length=156``).

        Set ``save=False`` when doing bulk updates – the caller is responsible
        for calling ``save_state()`` once at the end.
        """
        state = self.load_state()
        frame = self._ensure_frame(state, frame_index, **kwargs)

        phase_data = frame["phases"][phase]
        phase_data["status"] = status

        if status == "completed":
            phase_data["completed_at"] = _utcnow_iso()
        elif status == "failed":
            phase_data["retry_count"] = phase_data.get("retry_count", 0) + 1
            phase_data["last_attempt"] = _utcnow_iso()

        # Store extra fields
        for k, v in kwargs.items():
            if k not in ("image_path",):
                phase_data[k] = v

        frame["metadata"]["last_modified"] = _utcnow_iso()

        if save:
            self._update_summary(state)
            self.save_state(state)

    def update_frame_phases_bulk(
        self,
        updates: list[tuple[int, PhaseName, PhaseStatus]],
        **kwargs: Any,
    ) -> None:
        """Batch update multiple frame-phases in a single disk write."""
        state = self.load_state()
        now = _utcnow_iso()
        for frame_index, phase, status in updates:
            frame = self._ensure_frame(state, frame_index, **kwargs)
            phase_data = frame["phases"][phase]
            phase_data["status"] = status
            if status == "completed":
                phase_data["completed_at"] = now
            frame["metadata"]["last_modified"] = now
        self._update_summary(state)
        self.save_state(state)

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def get_frame_phase_status(
        self,
        frame_index: int,
        phase: PhaseName,
    ) -> PhaseStatus:
        """Return the status string for a frame-phase (defaults to 'pending')."""
        state = self.load_state()
        key = str(frame_index)
        if key not in state["frames"]:
            return "pending"
        return state["frames"][key]["phases"].get(phase, {}).get("status", "pending")

    def get_frames_by_phase_status(
        self,
        phase: PhaseName,
        status: PhaseStatus,
    ) -> list[int]:
        """Return sorted list of frame indices matching *phase* + *status*."""
        state = self.load_state()
        result = []
        for frame in state["frames"].values():
            if frame["phases"].get(phase, {}).get("status") == status:
                result.append(frame["frame_index"])
        return sorted(result)

    def get_state_summary(self) -> dict:
        """Return only the summary portion of the state."""
        state = self.load_state()
        self._update_summary(state)
        return state.get("summary", {})

    # ------------------------------------------------------------------
    # Init frames from project data
    # ------------------------------------------------------------------

    def init_frames_from_project(
        self,
        rows: list,
        *,
        project_id: str | None = None,
    ) -> None:
        """Initialise frame entries for every row in the project.

        Existing frame entries are kept (idempotent). This is called once at
        the start of a pipeline run to ensure every frame has a state entry.
        """
        state = self.load_state()
        if project_id:
            state["project_id"] = project_id
        state["total_frames"] = len(rows)

        for idx, row in enumerate(rows):
            image_path = row[0] if len(row) > 0 else ""
            self._ensure_frame(state, idx, image_path=image_path)

        self._update_summary(state)
        self.save_state(state)

    # ------------------------------------------------------------------
    # Summary builder
    # ------------------------------------------------------------------

    def _update_summary(self, state: dict) -> None:
        summary = state.setdefault("summary", {})
        for phase in _ALL_PHASES:
            counts: dict[str, int] = {"completed": 0, "failed": 0, "pending": 0}
            for frame in state["frames"].values():
                s = frame.get("phases", {}).get(phase, {}).get("status", "pending")
                if s == "completed":
                    counts["completed"] += 1
                elif s == "failed":
                    counts["failed"] += 1
                else:
                    counts["pending"] += 1
            counts["total"] = len(state["frames"])
            summary[phase] = counts

    # ========================================================================
    # Pipeline Progress (`.pipeline_progress.json`)
    # ========================================================================

    def start_pipeline(
        self,
        pipeline_id: str,
        total_frames: int,
        *,
        phases: tuple[str, ...] = ("vision", "writer"),
    ) -> None:
        """Create a new pipeline progress file."""
        now = _utcnow_iso()
        progress: dict[str, Any] = {
            "version": "1.0",
            "pipeline_id": pipeline_id,
            "started_at": now,
            "updated_at": now,
            "status": "running",
            "current_phase": phases[0] if phases else "vision",
            "phases": {},
            "error": None,
            "can_resume": True,
            "resume_from_frame": 0,
        }
        for i, phase in enumerate(phases):
            progress["phases"][phase] = {
                "status": "running" if i == 0 else "pending",
                "started_at": now if i == 0 else None,
                "completed_at": None,
                "frames_processed": 0,
                "frames_total": total_frames,
                "progress_percent": 0,
            }

        self._write_progress(progress)

    def update_pipeline_progress(
        self,
        phase: PhaseName,
        frames_processed: int,
        **kwargs: Any,
    ) -> None:
        progress = self._read_progress()
        if progress is None:
            return

        progress["updated_at"] = _utcnow_iso()
        progress["current_phase"] = phase

        pd = progress["phases"].get(phase, {})
        pd["frames_processed"] = frames_processed
        total = pd.get("frames_total", 0)
        pd["progress_percent"] = int((frames_processed / total) * 100) if total > 0 else 0

        # extra fields
        for k, v in kwargs.items():
            pd[k] = v

        progress["phases"][phase] = pd
        progress["resume_from_frame"] = frames_processed

        self._write_progress(progress)

    def complete_pipeline_phase(self, phase: PhaseName) -> None:
        progress = self._read_progress()
        if progress is None:
            return
        pd = progress["phases"].get(phase, {})
        pd["status"] = "completed"
        pd["completed_at"] = _utcnow_iso()
        pd["progress_percent"] = 100
        progress["phases"][phase] = pd
        progress["updated_at"] = _utcnow_iso()
        self._write_progress(progress)

    def fail_pipeline(self, error: str) -> None:
        progress = self._read_progress()
        if progress is None:
            return
        progress["status"] = "failed"
        progress["error"] = error
        progress["updated_at"] = _utcnow_iso()
        self._write_progress(progress)

    def complete_pipeline(self) -> None:
        progress = self._read_progress()
        if progress is None:
            return
        progress["status"] = "completed"
        progress["updated_at"] = _utcnow_iso()
        self._write_progress(progress)

    def load_pipeline_progress(self) -> Optional[dict]:
        return self._read_progress()

    def clear_pipeline_progress(self) -> None:
        if self.progress_file.exists():
            try:
                self.progress_file.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------------
    # Internal helpers for progress file
    # ------------------------------------------------------------------

    def _read_progress(self) -> dict | None:
        if not self.progress_file.exists():
            return None
        try:
            with open(self.progress_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _write_progress(self, progress: dict) -> None:
        self.project_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = self.progress_file.with_suffix(".tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(progress, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(str(tmp_path), str(self.progress_file))
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise


    # ========================================================================
    # Render State (`.render_state.json`)
    # ========================================================================

    def load_render_state(self) -> dict:
        """Load render state from JSON file."""
        if not self.render_state_file.exists():
            return {
                "version": "1.0",
                "renders": [],
                "latest_render_id": None,
            }
        try:
            with open(self.render_state_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {
                "version": "1.0",
                "renders": [],
                "latest_render_id": None,
            }

    def save_render_state(self, render_state: dict) -> None:
        """Atomically save render state to JSON file."""
        self.project_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = self.render_state_file.with_suffix(".tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(render_state, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(str(tmp_path), str(self.render_state_file))
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def start_render(
        self,
        render_id: str,
        settings: dict,
        total_frames: int,
    ) -> None:
        """Create a new render entry."""
        render_state = self.load_render_state()
        now = _utcnow_iso()

        # Check dependencies
        state = self.load_state()
        deps_ready = {
            "vision": True,
            "writer": True,
            "zoom": True,
            "tts": True,
        }
        for phase in ["vision", "writer", "zoom", "tts"]:
            summary = state.get("summary", {}).get(phase, {})
            if summary.get("completed", 0) < total_frames:
                deps_ready[phase] = False

        render_entry = {
            "render_id": render_id,
            "created_at": now,
            "updated_at": now,
            "status": "running",
            "output_path": None,
            "settings": settings,
            "frames": {
                "total": total_frames,
                "processed": 0,
                "failed": 0,
                "skipped": 0,
            },
            "progress_percent": 0,
            "elapsed_seconds": 0,
            "output_size_bytes": None,
            "output_duration_seconds": None,
            "error": None,
            "dependencies_ready": deps_ready,
        }

        render_state["renders"].append(render_entry)
        render_state["latest_render_id"] = render_id
        self.save_render_state(render_state)

    def update_render_progress(
        self,
        render_id: str,
        frames_processed: int,
        **kwargs: Any,
    ) -> None:
        """Update render progress."""
        render_state = self.load_render_state()
        for render in render_state["renders"]:
            if render["render_id"] == render_id:
                render["updated_at"] = _utcnow_iso()
                render["frames"]["processed"] = frames_processed
                total = render["frames"]["total"]
                render["progress_percent"] = (
                    int((frames_processed / total) * 100) if total > 0 else 0
                )
                for k, v in kwargs.items():
                    render[k] = v
                break
        self.save_render_state(render_state)

    def complete_render(
        self,
        render_id: str,
        output_path: str,
        output_size_bytes: int,
        output_duration_seconds: float,
    ) -> None:
        """Mark render as completed."""
        render_state = self.load_render_state()
        for render in render_state["renders"]:
            if render["render_id"] == render_id:
                render["status"] = "completed"
                render["updated_at"] = _utcnow_iso()
                render["output_path"] = output_path
                render["output_size_bytes"] = output_size_bytes
                render["output_duration_seconds"] = output_duration_seconds
                render["progress_percent"] = 100
                break
        self.save_render_state(render_state)

    def fail_render(self, render_id: str, error: str) -> None:
        """Mark render as failed."""
        render_state = self.load_render_state()
        for render in render_state["renders"]:
            if render["render_id"] == render_id:
                render["status"] = "failed"
                render["error"] = error
                render["updated_at"] = _utcnow_iso()
                break
        self.save_render_state(render_state)

    def get_latest_render(self) -> dict | None:
        """Get the latest render entry."""
        render_state = self.load_render_state()
        latest_id = render_state.get("latest_render_id")
        if not latest_id:
            return None
        for render in render_state["renders"]:
            if render["render_id"] == latest_id:
                return render
        return None
