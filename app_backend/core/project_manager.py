import copy
import hashlib
import json
import logging
import os
import shutil
import threading
import time


# Mock pyqt objects to avoid breaking logic that calls them
class MockSignal:
    def emit(self, *args, **kwargs):
        pass

    def connect(self, func):
        pass


class ProjectManager:
    """Pure Python version of ProjectManager for Backend use."""

    def __init__(self):
        self.logger = logging.getLogger("MKStudio.ProjectManager")
        self.data = []
        self.file_path = None
        self.processing_history = []
        self._temp_dir = None
        self.project_name = ""

        # Signals (Mocked for compatibility)
        self.auto_save_performed = MockSignal()
        self.data_changed = MockSignal()
        self.project_loaded = MockSignal()
        self.project_saved = MockSignal()
        self.load_progress = MockSignal()

        self.project_settings = self._default_project_settings("")
        self._has_unsaved_changes = False
        self._history_stack = []
        self._history_index = -1
        self._max_history_states = 30
        self._save_lock = threading.RLock()
        self._save_state()

    @classmethod
    def _default_project_settings(cls, story_name: str = ""):
        return {
            "tts": {"chrome_profile": "", "max_chars": 500},
            "video": {"resolution": "1920x1080", "fps": 30},
            "story": {
                "story_id": "",
                "story_name": story_name or "",
                "locked": False,
                "migration_version": 1,
            },
            "pipeline": {
                "pipeline_version": "story_agent_unified",
                "agent_mode": "story_agent_unified",
                "caption_strategy": "story_agent_unified",
                "max_retries": 3,
                "session_window_size": 10,
                "token_budget": 2500,
                "entity_registry": {},
                "terminology_glossary": {},
                "generator": {
                    "profile_version": 2,
                    "agent_role": "story_review_narrator",
                    "narrative_mode": "dramatic_grounded",
                    "intensity": "medium",
                    "genre": "drama",
                    "style": "youtube_recap_unified",
                    "quality_gate": {
                        "enabled": False,
                        "rewrite_threshold": 0.42,
                        "judge_pass_threshold": 0.85,
                        "judge_rewrite_threshold": 0.72,
                        "max_rewrite_attempts": 1,
                    },
                    "anti_repeat": {"enabled": False},
                    "story_bible": {
                        "narrator_voice": "reviewer",
                        "xung_ho_policy": {
                            "protagonist_male": ["main", "cau ta", "han"],
                            "protagonist_female": ["co ay", "co", "nu chinh"],
                            "antagonist": ["han ta", "ke phan dien"],
                        },
                        "forbidden_phrases": [
                            "khong the tin noi",
                            "qua la ba dao",
                            "cuoc doi that vo thuong",
                        ],
                    },
                },
                "ai": {
                    "provider": "",
                    "preset": "agent",
                    "auto_fallback": True,
                    "fallback_model": "",
                    "models": {
                        "main_model": "",
                        "embedding": "",
                        "crop_model": "",
                    },
                },
                "chapter_script_max_lines": 200,
                "agent_runtime_state": {
                    "working_state": {},
                    "chapter_script": "",
                    "chapter_script_lines": [],
                    "updated_at": None,
                },
                "last_checkpoint_at": None,
                "frames": {},
                "benchmark_annotations": {},
            },
        }

    def mark_as_modified(self):
        self._has_unsaved_changes = True

    def has_unsaved_changes(self):
        return self._has_unsaved_changes

    def new_project(self):
        self.data = []
        self.file_path = None
        self.processing_history = []
        self.project_name = ""
        self.project_settings = self._default_project_settings(self.project_name)
        self._has_unsaved_changes = False
        self._history_stack = []
        self._history_index = -1
        self._save_state()
        self.data_changed.emit()

    def load_project(self, path):
        try:
            self.load_progress.emit("Kiểm tra file...", 10)
            if not os.path.exists(path):
                return False

            with open(path, "r", encoding="utf-8") as f:
                project_data = json.load(f)

            if isinstance(project_data, list):
                self.data = project_data
                self.project_name = os.path.splitext(os.path.basename(path))[0]
                self.project_settings = self._default_project_settings(self.project_name)
            else:
                self.data = project_data.get("data", [])
                self.project_name = project_data.get(
                    "name", os.path.splitext(os.path.basename(path))[0]
                )
                loaded_settings = project_data.get("settings", {})
                self.project_settings = self._default_project_settings(self.project_name)
                if isinstance(loaded_settings, dict):
                    for key, value in loaded_settings.items():
                        if key == "notebook_context":
                            continue
                        if isinstance(value, dict) and isinstance(
                            self.project_settings.get(key), dict
                        ):
                            self.project_settings[key].update(value)
                        else:
                            self.project_settings[key] = value

            self.file_path = path
            self._has_unsaved_changes = False
            self._history_stack = []
            self._history_index = -1
            self._save_state()

            try:
                from app_backend.core.settings import Settings

                Settings.add_recent(path)
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("Could not add recent project: %s", exc)

            self.load_progress.emit("Hoàn thành!", 100)
            self.project_loaded.emit(path)
            return True
        except Exception as e:
            self.logger.error(f"Error loading project: {e}")
            return False

    def save_project(self, path=None):
        with self._save_lock:
            target_path = path or self.file_path
            if not target_path:
                raise ValueError("No file path provided")

            self.file_path = target_path
            target_dir = os.path.dirname(os.path.abspath(self.file_path)) or "."
            os.makedirs(target_dir, exist_ok=True)
            clean_settings = dict(self.project_settings or {})
            clean_settings.pop("notebook_context", None)

            project_data = {
                "name": self.project_name,
                "data": self.data,
                "settings": clean_settings,
                "project_uid": self.get_project_uid(),
                "created": (
                    os.path.getctime(os.path.dirname(self.file_path))
                    if os.path.exists(os.path.dirname(self.file_path))
                    else None
                ),
            }

            encoded = json.dumps(project_data, ensure_ascii=False, indent=2)
            json.loads(encoded)
            stamp = f"{int(time.time() * 1000)}-{os.getpid()}"
            target_name = os.path.basename(self.file_path)
            tmp_path = os.path.join(target_dir, f".{target_name}.{stamp}.tmp")
            backup_path = f"{self.file_path}.bak"

            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write(encoded)
                    f.flush()
                    os.fsync(f.fileno())
                with open(tmp_path, "r", encoding="utf-8") as f:
                    json.load(f)
                if os.path.exists(self.file_path):
                    try:
                        shutil.copy2(self.file_path, backup_path)
                    except OSError:
                        self.logger.warning(
                            "Could not copy project backup before save", exc_info=True
                        )
                for attempt in range(3):
                    try:
                        os.replace(tmp_path, self.file_path)
                        break
                    except PermissionError:
                        if attempt == 2:
                            raise
                        time.sleep(0.1 * (attempt + 1))
            finally:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        self.logger.debug("Could not remove temp project file: %s", tmp_path)

            try:
                from app_backend.core.settings import Settings

                Settings.add_recent(self.file_path)
            except Exception as exc:  # noqa: BLE001
                self.logger.debug("Could not add recent project after save: %s", exc)

            self._has_unsaved_changes = False
            self.project_saved.emit(self.file_path)

    def normalize_row(self, item):
        if not item:
            return (None, None, "", "", None)
        if isinstance(item, dict):
            return (
                item.get("image"),
                item.get("video_reup"),
                item.get("text") or "",
                item.get("text_export") or "",
                item.get("zin"),
            )

        item_list = list(item)
        if len(item_list) == 2:
            return (item_list[0], None, item_list[1] or "", "", None)
        if len(item_list) == 3:
            return (item_list[0], None, item_list[1] or "", "", item_list[2])
        if len(item_list) == 4:
            return (item_list[0], item_list[1], item_list[2] or "", "", item_list[3])

        # New canonical 5 elements
        return (
            item_list[0] if len(item_list) > 0 else None,
            item_list[1] if len(item_list) > 1 else None,
            item_list[2] if len(item_list) > 2 else "",
            item_list[3] if len(item_list) > 3 else "",
            item_list[4] if len(item_list) > 4 else None,
        )

    def get_project_data(self):
        return [self.normalize_row(item) for item in self.data]

    def add_rows(self, rows):
        if not rows:
            return 0
        self.data.extend(rows)
        self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()
        return len(rows)

    def set_project_data(self, rows, mark_modified=True, *, record_history=True, emit_change=True):
        self.data = list(rows or [])
        if mark_modified:
            self.mark_as_modified()
        if record_history:
            self._save_state()
        if emit_change:
            self.data_changed.emit()
        return True

    def update_row_data(self, index, *, record_history=True, emit_change=True, **kwargs):
        if index < 0 or index >= len(self.data):
            return False
        curr = list(self.normalize_row(self.data[index]))

        # Map fields
        mapping = {
            "image_path": 0,
            "video_reup": 1,
            "text": 2,
            "text_export": 3,
            "zin_coordinates": 4,
        }
        changed = False
        for key, val in kwargs.items():
            idx = mapping.get(key)
            if idx is not None and val is not None and val != curr[idx]:
                curr[idx] = val
                changed = True

        if changed:
            self.data[index] = tuple(curr)
            self.mark_as_modified()
            if record_history:
                self._save_state()
            if emit_change:
                self.data_changed.emit()
            return True
        return False

    def remove_row_at(self, index):
        if index < 0 or index >= len(self.data):
            return False
        self.data.pop(index)
        self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()
        return True

    def clear_all_data(self):
        """Replace all rows with an empty project (used by import replace and clear-all)."""
        self.data = []
        pipeline = self.get_pipeline_settings()
        pipeline["frames"] = {}
        self.project_settings["pipeline"] = pipeline
        self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()

    def can_undo(self) -> bool:
        return self._history_index > 0

    def can_redo(self) -> bool:
        return self._history_index < len(self._history_stack) - 1

    def _restore_snapshot_at_index(self) -> None:
        snap = self._history_stack[self._history_index]
        self.data = [self.normalize_row(row) for row in snap["data"]]
        pipeline = self.get_pipeline_settings()
        pipeline["frames"] = {}
        self.project_settings["pipeline"] = pipeline

    def undo(self) -> bool:
        if not self.can_undo():
            return False
        self._history_index -= 1
        self._restore_snapshot_at_index()
        self.mark_as_modified()
        self.data_changed.emit()
        return True

    def redo(self) -> bool:
        if not self.can_redo():
            return False
        self._history_index += 1
        self._restore_snapshot_at_index()
        self.mark_as_modified()
        self.data_changed.emit()
        return True

    def get_project_uid(self):
        stable = (
            os.path.abspath(self.file_path).lower()
            if self.file_path
            else (self.project_name or "").strip().lower()
        )
        return hashlib.md5(stable.encode("utf-8"), usedforsecurity=False).hexdigest()

    def get_story_context(self):
        return self.project_settings.get("story", {})

    @staticmethod
    def _deep_merge(base, incoming):
        if not isinstance(base, dict):
            base = {}
        if not isinstance(incoming, dict):
            incoming = {}
        merged = dict(base)
        for key, value in incoming.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key] = ProjectManager._deep_merge(merged.get(key), value)
            else:
                merged[key] = value
        return merged

    def set_story_context(self, payload, *, record_history=True, emit_change=True):
        current = dict(self.project_settings.get("story", {}) or {})
        self.project_settings["story"] = self._deep_merge(current, payload or {})
        self.mark_as_modified()
        if record_history:
            self._save_state()
        if emit_change:
            self.data_changed.emit()
        return self.project_settings["story"]

    def get_pipeline_settings(self):
        pipeline = self.project_settings.get("pipeline", {})
        if not isinstance(pipeline, dict):
            pipeline = {}
            self.project_settings["pipeline"] = pipeline
        return pipeline

    def update_pipeline_settings(self, *, record_history=True, emit_change=True, **kwargs):
        pipeline = self.get_pipeline_settings()
        self.project_settings["pipeline"] = self._deep_merge(pipeline, kwargs or {})
        self.mark_as_modified()
        if record_history:
            self._save_state()
        if emit_change:
            self.data_changed.emit()
        return self.project_settings["pipeline"]

    def set_frame_render_zoom(self, row_index: int, center_x: float, center_y: float) -> None:
        pipeline = self.get_pipeline_settings()
        frames = pipeline.setdefault("frames", {})
        key = str(row_index)
        cur = dict(frames.get(key, {}) or {})
        cur["render_zoom"] = {"center_x": float(center_x), "center_y": float(center_y)}
        frames[key] = cur
        pipeline["frames"] = frames
        self.project_settings["pipeline"] = pipeline
        self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()

    def clear_frame_render_zoom(self, row_index: int) -> None:
        pipeline = self.get_pipeline_settings()
        frames = pipeline.setdefault("frames", {})
        key = str(row_index)
        cur = dict(frames.get(key, {}) or {})
        cur.pop("render_zoom", None)
        frames[key] = cur
        pipeline["frames"] = frames
        self.project_settings["pipeline"] = pipeline
        self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()

    def update_frame_pipeline_state(
        self, row_index, payload, *, record_history=True, emit_change=True, **kwargs
    ):
        pipeline = self.get_pipeline_settings()
        frames = pipeline.get("frames", {})
        if not isinstance(frames, dict):
            frames = {}
        key = str(row_index)
        current = dict(frames.get(key, {}) or {})
        frames[key] = self._deep_merge(current, payload or {})
        pipeline["frames"] = frames
        self.project_settings["pipeline"] = pipeline
        self.mark_as_modified()
        if record_history:
            self._save_state()
        if emit_change:
            self.data_changed.emit()
        return frames[key]

    def get_latest_frame_states_by_row(self):
        pipeline = self.project_settings.get("pipeline", {}) or {}
        frames = pipeline.get("frames", {}) or {}
        return frames  # Simplified for now

    def _save_state(self):
        if self._history_index < len(self._history_stack) - 1:
            self._history_stack = self._history_stack[: self._history_index + 1]
        self._history_stack.append({"data": [list(row) for row in self.data]})
        if len(self._history_stack) > self._max_history_states:
            self._history_stack.pop(0)
        self._history_index = len(self._history_stack) - 1

    def close_project(self):
        self.data = []
        self.file_path = None
        self.project_name = ""
        self._has_unsaved_changes = False

    def snapshot_runtime_state(self) -> dict:
        """Deep-copy the in-memory project state for transactional rollback.

        Used by flows (e.g. download-crop finalize) that mutate the open
        project and need to revert cleanly if a later step fails.
        """
        return {
            "data": copy.deepcopy(self.data),
            "project_settings": copy.deepcopy(self.project_settings),
            "file_path": self.file_path,
            "project_name": self.project_name,
            "has_unsaved_changes": self._has_unsaved_changes,
        }

    def restore_runtime_state(self, snapshot: dict) -> None:
        """Restore a snapshot captured by snapshot_runtime_state."""
        if not isinstance(snapshot, dict):
            return
        self.data = copy.deepcopy(snapshot.get("data") or [])
        self.project_settings = copy.deepcopy(
            snapshot.get("project_settings") or self._default_project_settings("")
        )
        self.file_path = snapshot.get("file_path")
        self.project_name = snapshot.get("project_name") or ""
        self._has_unsaved_changes = bool(snapshot.get("has_unsaved_changes"))
        self.data_changed.emit()

    # Backwards compatibility methods
    def get_recent_projects(self):
        try:
            from app_backend.core.settings import Settings

            return Settings.get_recent()
        except Exception:
            return []

    def get_frame_pipeline_state_by_row(self, index):
        pipeline = self.project_settings.get("pipeline", {}) or {}
        frames = pipeline.get("frames", {}) or {}
        return dict(frames.get(str(index), {}) or {})
