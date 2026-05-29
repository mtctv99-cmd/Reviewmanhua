"""Lưu trữ session download/crop trên đĩa với atomic write + backup recovery."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from uuid import uuid4

from app_backend.bootstrap import CONFIG
from app_backend.services.download_crop.url_utils import utc_now

logger = logging.getLogger("MKStudio.DownloadCrop.SessionStore")


class SessionStore:
    """Quản lý vòng đời session.json trên đĩa."""

    def __init__(self) -> None:
        self.base_dir: Path = CONFIG.workspace_root / "data" / "tool_sessions" / "download_crop"
        self.browser_profiles_dir: Path = self.base_dir / "browser_profiles"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.browser_profiles_dir.mkdir(parents=True, exist_ok=True)

    def session_dir(self, session_id: str) -> Path:
        return self.base_dir / session_id

    def session_file(self, session_id: str) -> Path:
        return self.session_dir(session_id) / "session.json"

    def read(self, session_id: str) -> dict:
        path = self.session_file(session_id)
        if not path.exists():
            raise ValueError("download_crop_session_not_found")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            logger.error(
                "Corrupt session file %s: %s. Attempting recovery...",
                path,
                e,
            )
            backup = path.with_suffix(".json.backup")
            if backup.exists():
                try:
                    return json.loads(backup.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    pass
            raise ValueError("download_crop_session_corrupted") from e

    def write(self, session_id: str, payload: dict) -> dict:
        session_dir = self.session_dir(session_id)
        session_dir.mkdir(parents=True, exist_ok=True)
        payload["updated_at"] = utc_now()

        session_file = self.session_file(session_id)
        backup_file = session_file.with_suffix(".json.backup")
        temp_file = session_file.with_suffix(".json.tmp")

        try:
            if session_file.exists():
                try:
                    session_file.replace(backup_file)
                except Exception:
                    pass

            temp_file.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            temp_file.replace(session_file)
        finally:
            if temp_file.exists():
                try:
                    temp_file.unlink()
                except Exception:
                    pass

        return payload

    def list_all(self) -> list[dict]:
        """Liệt kê tất cả session đã tồn tại trên đĩa, sort theo updated_at desc."""
        sessions: list[dict] = []
        if not self.base_dir.exists():
            return []

        for session_dir in self.base_dir.iterdir():
            if not session_dir.is_dir():
                continue
            session_file = session_dir / "session.json"
            if not session_file.exists():
                continue
            try:
                session = json.loads(session_file.read_text(encoding="utf-8"))
                crop_draft = (
                    session.get("crop_draft")
                    if isinstance(session.get("crop_draft"), dict)
                    else {}
                )
                sessions.append(
                    {
                        "session_id": session.get("session_id"),
                        "name": str(
                            session.get("session_label") or session.get("session_id") or ""
                        ).strip(),
                        "source_dir": str(session.get("source_dir") or "").strip(),
                        "save_dir": str(crop_draft.get("save_dir") or "").strip(),
                        "status": session.get("status"),
                        "has_crop_draft": "crop_draft" in session,
                        "downloaded_count": session.get("downloaded_count", 0),
                        "cropped_count": session.get("cropped_count", 0),
                        "created_at": session.get("created_at"),
                        "updated_at": session.get("updated_at"),
                        "missing": False,
                    }
                )
            except Exception:
                continue

        sessions.sort(key=lambda s: s.get("updated_at") or "", reverse=True)
        return sessions

    def create_blank(self, launch_origin: str, *, project_summary: dict) -> dict:
        session_id = f"download_crop_{uuid4().hex}"
        session_dir = self.session_dir(session_id)
        downloaded_dir = session_dir / "downloaded"
        cropped_dir = session_dir / "cropped"
        downloaded_dir.mkdir(parents=True, exist_ok=True)
        cropped_dir.mkdir(parents=True, exist_ok=True)
        payload: dict = {
            "session_id": session_id,
            "status": "idle",
            "launch_origin": launch_origin,
            "series_id": None,
            "has_open_project": bool(project_summary.get("has_project")),
            "project_path": project_summary.get("path"),
            "source_url": "",
            "download_dir": str(downloaded_dir.resolve()),
            "cropped_dir": str(cropped_dir.resolve()),
            "downloaded_files": [],
            "cropped_files": [],
            "downloaded_count": 0,
            "cropped_count": 0,
            "stitched_width": 0,
            "stitched_height": 0,
            "download_config": {},
            "finalize_target": None,
            "error": None,
            "crop_draft": None,
            "download_progress": None,
            "source_dir": "",
            "session_label": "",
            "save_dir_locked": False,
            "linked_project_path": None,
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        return self.write(session_id, payload)

    def set_download_progress(self, session_id: str, progress: dict | None) -> None:
        session = self.read(session_id)
        session["download_progress"] = progress
        self.write(session_id, session)

    def delete(self, session_id: str) -> None:
        """Remove a session directory (downloaded + cropped + session.json)."""
        import shutil

        target = self.session_dir(session_id)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)


def reset_session_for_new_download(session: dict) -> dict:
    """Reset các counter/file list trong session để chuẩn bị cho lượt tải mới."""
    session["downloaded_files"] = []
    session["cropped_files"] = []
    session["downloaded_count"] = 0
    session["cropped_count"] = 0
    session["stitched_width"] = 0
    session["stitched_height"] = 0
    session["crop_draft"] = None
    session["download_progress"] = None
    session["finalize_target"] = None
    session["error"] = None
    session.pop("series_state", None)
    return session


def suggest_session_label(source_dir: str, session_id: str) -> str:
    folder_name = Path(source_dir).resolve().name.strip()
    if folder_name:
        return folder_name
    return session_id
