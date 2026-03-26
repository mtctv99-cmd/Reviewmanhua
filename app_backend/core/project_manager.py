import json
import os
import logging
import hashlib

# Mock pyqt objects to avoid breaking logic that calls them
class MockSignal:
    def emit(self, *args, **kwargs): pass
    def connect(self, func): pass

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
                "pipeline_version": "story_agent_v1",
                "agent_mode": "story_agent_sequential_v1",
                "caption_strategy": "story_agent_sequential_v1",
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
                    "style": "youtube_review_v1",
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
                    "preset": "balanced",
                    "auto_fallback": True,
                    "fallback_model": "",
                    "models": {
                        "vision_facts": "",
                        "text_filter_translate": "",
                        "narrator": "",
                        "chapter_writer": "",
                        "embedding": "",
                    },
                },
                "chapter_script_max_lines": 200,
                "agent_runtime_state": {
                    "working_state": {},
                    "chapter_script": "",
                    "chapter_script_lines": [],
                    "updated_at": None,
                },
                "chapter_output": {
                    "chapter_id": "",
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
            if not os.path.exists(path): return False
            
            with open(path, "r", encoding="utf-8") as f:
                project_data = json.load(f)

            if isinstance(project_data, list):
                self.data = project_data
                self.project_name = os.path.splitext(os.path.basename(path))[0]
                self.project_settings = self._default_project_settings(self.project_name)
            else:
                self.data = project_data.get("data", [])
                self.project_name = project_data.get("name", os.path.splitext(os.path.basename(path))[0])
                loaded_settings = project_data.get("settings", {})
                self.project_settings = self._default_project_settings(self.project_name)
                if isinstance(loaded_settings, dict):
                    for key, value in loaded_settings.items():
                        if key == "notebook_context": continue
                        if isinstance(value, dict) and isinstance(self.project_settings.get(key), dict):
                            self.project_settings[key].update(value)
                        else:
                            self.project_settings[key] = value

            self.file_path = path
            self._has_unsaved_changes = False
            self._save_state()
            
            try:
                from app_backend.core.settings import Settings
                Settings.add_recent(path)
            except Exception: pass

            self.load_progress.emit("Hoàn thành!", 100)
            self.project_loaded.emit(path)
            return True
        except Exception as e:
            self.logger.error(f"Error loading project: {e}")
            return False

    def save_project(self, path=None):
        target_path = path or self.file_path
        if not target_path:
            raise ValueError("No file path provided")
        
        self.file_path = target_path
        clean_settings = dict(self.project_settings or {})
        clean_settings.pop("notebook_context", None)
        
        project_data = {
            "name": self.project_name,
            "data": self.data,
            "settings": clean_settings,
            "project_uid": self.get_project_uid(),
            "created": os.path.getctime(os.path.dirname(self.file_path)) if os.path.exists(os.path.dirname(self.file_path)) else None,
        }

        with open(self.file_path, "w", encoding="utf-8") as f:
            json.dump(project_data, f, ensure_ascii=False, indent=2)

        try:
            from app_backend.core.settings import Settings
            Settings.add_recent(self.file_path)
        except Exception: pass

        self._has_unsaved_changes = False
        self.project_saved.emit(self.file_path)

    def normalize_row(self, item):
        if not item: return (None, None, "", "", None)
        if isinstance(item, dict):
            return (item.get("image"), item.get("video_reup"), item.get("text") or "", item.get("text_export") or "", item.get("zin"))
        
        item_list = list(item)
        if len(item_list) == 2:
            return (item_list[0], None, item_list[1] or "", "", None)
        if len(item_list) == 3:
            return (item_list[0], None, item_list[1] or "", "", item_list[2])
        if len(item_list) == 4:
            return (item_list[0], item_list[1], item_list[2] or "", "", item_list[3])

        # New canonical 5 elements
        return (item_list[0] if len(item_list) > 0 else None,
                item_list[1] if len(item_list) > 1 else None,
                item_list[2] if len(item_list) > 2 else "",
                item_list[3] if len(item_list) > 3 else "",
                item_list[4] if len(item_list) > 4 else None)

    def get_project_data(self):
        return [self.normalize_row(item) for item in self.data]

    def add_rows(self, rows):
        if not rows: return 0
        self.data.extend(rows)
        self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()
        return len(rows)

    def set_project_data(self, rows, mark_modified=True):
        self.data = list(rows or [])
        if mark_modified: self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()
        return True

    def update_row_data(self, index, **kwargs):
        if index < 0 or index >= len(self.data): return False
        curr = list(self.normalize_row(self.data[index]))
        
        # Map fields
        mapping = {"image_path": 0, "video_reup": 1, "text": 2, "text_export": 3, "zin_coordinates": 4}
        changed = False
        for key, val in kwargs.items():
            idx = mapping.get(key)
            if idx is not None and val is not None and val != curr[idx]:
                curr[idx] = val
                changed = True
        
        if changed:
            self.data[index] = tuple(curr)
            self.mark_as_modified()
            self._save_state()
            self.data_changed.emit()
            return True
        return False

    def remove_row_at(self, index):
        if index < 0 or index >= len(self.data): return False
        self.data.pop(index)
        self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()
        return True

    def get_project_uid(self):
        stable = os.path.abspath(self.file_path).lower() if self.file_path else (self.project_name or "").strip().lower()
        return hashlib.md5(stable.encode("utf-8")).hexdigest()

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

    def set_story_context(self, payload):
        current = dict(self.project_settings.get("story", {}) or {})
        self.project_settings["story"] = self._deep_merge(current, payload or {})
        self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()
        return self.project_settings["story"]

    def get_pipeline_settings(self):
        pipeline = self.project_settings.get("pipeline", {})
        if not isinstance(pipeline, dict):
            pipeline = {}
            self.project_settings["pipeline"] = pipeline
        return pipeline

    def update_pipeline_settings(self, **kwargs):
        pipeline = self.get_pipeline_settings()
        self.project_settings["pipeline"] = self._deep_merge(pipeline, kwargs or {})
        self.mark_as_modified()
        self._save_state()
        self.data_changed.emit()
        return self.project_settings["pipeline"]

    def update_frame_pipeline_state(self, row_index, payload):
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
        self._save_state()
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
