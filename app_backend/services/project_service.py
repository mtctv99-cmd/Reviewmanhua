from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from app_backend.core.project_manager import ProjectManager
from app_backend.core.settings import Settings

INVALID_PROJECT_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1F]')
RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
}


class ProjectService:
    def __init__(self) -> None:
        self.logger = logging.getLogger("MKStudio.ProjectService")
        self.manager = ProjectManager()

    def _autosave_current_project(self) -> None:
        if not self.manager.file_path:
            return
        self.manager.save_project()

    def get_tool_catalog(self) -> list[dict[str, Any]]:
        return [
            {"id": "ai-settings", "title": "AI Settings", "kind": "global"},
            {"id": "text-validation", "title": "Text Validation", "kind": "contextual"},
            {"id": "download-images", "title": "Download images", "kind": "contextual"},
            {"id": "crop-images", "title": "Crop images", "kind": "contextual"},
        ]

    def get_current_project_summary(self) -> dict[str, Any]:
        frames = self.list_frames()
        return {
            "name": self.manager.project_name or "",
            "path": self.manager.file_path,
            "has_project": bool(self.manager.file_path or frames),
            "frame_count": len(frames),
            "story": self.manager.get_story_context(),
            "dirty": bool(self.manager.has_unsaved_changes()),
            "mode": Settings.load_app_mode() if hasattr(Settings, "load_app_mode") else "generator",
        }

    def get_recent_projects(self) -> list[dict[str, Any]]:
        return self.manager.get_recent_projects()

    def open_project(self, path: str) -> dict[str, Any]:
        if not self.manager.load_project(path):
            raise ValueError("Không thể mở project. File không tồn tại hoặc không đúng định dạng.")
        return self.get_current_project_summary()

    @staticmethod
    def _validate_project_name(name: str) -> str:
        trimmed = name.strip()
        if not trimmed:
            raise ValueError("Hãy nhập tên project.")
        if INVALID_PROJECT_NAME_CHARS.search(trimmed):
            raise ValueError('Tên project không được chứa các ký tự <>:"/\\|?*')
        if trimmed.endswith(".") or trimmed.endswith(" "):
            raise ValueError("Tên project không được kết thúc bằng dấu chấm hoặc khoảng trắng.")
        if trimmed.upper() in RESERVED_WINDOWS_NAMES:
            raise ValueError("Tên project đang trùng với tên hệ thống của Windows.")
        return trimmed

    @staticmethod
    def _normalize_project_filename(name: str) -> tuple[str, str]:
        trimmed = name.strip()
        if trimmed.lower().endswith(".mk"):
            display_name = trimmed[:-3].rstrip()
        else:
            display_name = trimmed
        if not display_name:
            raise ValueError("Tên project không hợp lệ.")
        filename = f"{display_name}.mk"
        return display_name, filename

    def create_project(self, name: str, path: str) -> dict[str, Any]:
        validated_name = self._validate_project_name(name)
        clean_name, project_filename = self._normalize_project_filename(validated_name)
        self.manager.new_project()
        self.manager.project_name = clean_name

        target_path = Path(path.strip())
        self.logger.info("create_project:start name=%s path=%s", clean_name, target_path)
        if not target_path.exists():
            raise ValueError("Thư mục lưu project không tồn tại.")
        if not target_path.is_dir():
            raise ValueError("Đường dẫn lưu project phải là một thư mục.")

        project_dir = target_path
        project_file = project_dir / project_filename
        self.logger.info("create_project:resolved_dir=%s project_file=%s", project_dir, project_file)
        if project_file.exists():
            raise ValueError(
                f"File project `{project_filename}` đã tồn tại trong thư mục đã chọn. Hãy dùng Open Project hoặc chọn tên khác."
            )

        try:
            project_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.logger.warning("create_project:mkdir_failed dir=%s error=%s", project_dir, exc)
            raise ValueError(f"Không thể tạo thư mục project: {exc}") from exc

        try:
            self.manager.save_project(str(project_file))
        except OSError as exc:
            self.logger.warning("create_project:save_failed file=%s error=%s", project_file, exc)
            raise ValueError(f"Không thể lưu project: {exc}") from exc

        self.logger.info("create_project:success file=%s", project_file)

        return self.get_current_project_summary()

    def save_project(self, path: str | None) -> dict[str, Any]:
        target_path = path or self.manager.file_path
        if target_path:
            Path(target_path).parent.mkdir(parents=True, exist_ok=True)
        self.manager.save_project(path)
        return self.get_current_project_summary()

    def close_project(self) -> dict[str, Any]:
        self.manager.close_project()
        return self.get_current_project_summary()

    def _row_to_frame(self, row_index: int, row: tuple[Any, Any, Any, Any, Any]) -> dict[str, Any]:
        image_new, video_reup, text_reup, text_export, zin = row
        return {
            "id": row_index,
            "index": row_index,
            "image": image_new,
            "video_reup": video_reup,
            "text": text_reup or "",
            "text_export": text_export or "",
            "zin": zin,
            "pipeline_state": self.manager.get_frame_pipeline_state_by_row(row_index),
        }

    def list_frames(self) -> list[dict[str, Any]]:
        return [
            self._row_to_frame(index, row)
            for index, row in enumerate(self.manager.get_project_data())
        ]

    def get_frame(self, frame_index: int) -> dict[str, Any] | None:
        frames = self.manager.get_project_data()
        if frame_index < 0 or frame_index >= len(frames):
            return None
        return self._row_to_frame(frame_index, frames[frame_index])

    def update_frame(self, frame_index: int, payload: dict[str, Any]) -> dict[str, Any] | None:
        existing_frame = self.get_frame(frame_index)
        if existing_frame is None:
            return None
        changed = self.manager.update_row_data(
            frame_index,
            image_path=payload.get("image"),
            text=payload.get("text"),
            video_reup=payload.get("video_reup"),
            text_export=payload.get("text_export"),
            zin_coordinates=payload.get("zin"),
        )
        if changed:
            self.manager.save_project()
            return self.get_frame(frame_index)
        return existing_frame

    def import_media(
        self,
        file_paths: list[str],
        append_mode: bool,
        is_reup_target: bool,
    ) -> dict[str, Any]:
        if not append_mode:
            self.manager.clear_all_data()
        rows = []
        for path in file_paths:
            rows.append((None, path, "", "", None) if is_reup_target else (path, None, "", "", None))
        added = self.manager.add_rows(rows)
        if added:
            self._autosave_current_project()
        return {
            "added": added,
            "frame_count": len(self.manager.get_project_data()),
        }

    def import_text(self, file_path: str, append_mode: bool) -> dict[str, Any]:
        from app_backend.utils.text_utils import parse_srt_to_text_blocks, split_txt_to_paragraphs

        if not append_mode:
            self.manager.clear_all_data()
        with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:
            content = handle.read()
        blocks = (
            parse_srt_to_text_blocks(content)
            if file_path.lower().endswith(".srt")
            else split_txt_to_paragraphs(content)
        )
        rows = [(None, None, block.strip(), "", None) for block in blocks if block and block.strip()]
        added = self.manager.add_rows(rows)
        if added:
            self._autosave_current_project()
        return {
            "added": added,
            "frame_count": len(self.manager.get_project_data()),
        }

    def reorder_frames(self, from_index: int, to_index: int) -> dict[str, Any]:
        if from_index == to_index:
            return {"ok": True, "frame_count": len(self.manager.get_project_data())}
        frames = list(self.manager.get_project_data())
        if (
            from_index < 0
            or to_index < 0
            or from_index >= len(frames)
            or to_index >= len(frames)
        ):
            raise ValueError("reorder_out_of_bounds")
        item = frames.pop(from_index)
        frames.insert(to_index, item)
        self.manager.set_project_data(frames)
        self._autosave_current_project()
        return {"ok": True, "frame_count": len(frames)}

    def delete_frame(self, frame_index: int) -> dict[str, Any]:
        deleted = bool(self.manager.remove_row_at(frame_index))
        if deleted:
            self._autosave_current_project()
        return {
            "deleted": deleted,
            "frame_count": len(self.manager.get_project_data()),
        }

    def get_pipeline_states(self) -> dict[str, Any]:
        return {
            "by_row": self.manager.get_latest_frame_states_by_row(),
            "settings": self.manager.get_pipeline_settings(),
        }

    def get_path_memory(self) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        try:
            path = Path("config/path_memory.json")
            if path.exists():
                import json

                payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            payload = {}
        return payload

    def update_path_memory(self, payload: dict[str, Any]) -> dict[str, Any]:
        path = Path("config/path_memory.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        import json

        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return payload
