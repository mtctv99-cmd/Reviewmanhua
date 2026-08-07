from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from app_backend.core.project_manager import ProjectManager
from app_backend.core.settings import Settings
from app_backend.services.frame_sync import compute_frame_sync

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

        self._bg_executor = ThreadPoolExecutor(
            max_workers=3, thread_name_prefix="StaticFramePreRender"
        )

    def _autosave_current_project(self) -> None:

        if not self.manager.file_path:

            return

        self.manager.save_project()

    def get_tool_catalog(self) -> list[dict[str, Any]]:

        return [
            {"id": "ai-settings", "title": "Cài đặt AI", "kind": "global"},
            {"id": "download-images", "title": "Tải ảnh chương", "kind": "contextual"},
            {"id": "crop-images", "title": "Cắt ảnh ghép", "kind": "contextual"},
            {"id": "tts", "title": "TTS (giọng đọc)", "kind": "contextual"},
            {"id": "merge-videos", "title": "Ghép video", "kind": "global"},
        ]

    def get_current_project_summary(self) -> dict[str, Any]:

        frames = self.list_frames()

        pl = self.manager.get_pipeline_settings()

        return {
            "name": self.manager.project_name or "",
            "path": self.manager.file_path,
            "has_project": bool(self.manager.file_path or frames),
            "frame_count": len(frames),
            "story": self.manager.get_story_context(),
            "dirty": bool(self.manager.has_unsaved_changes()),
            "mode": Settings.load_app_mode() if hasattr(Settings, "load_app_mode") else "generator",
            "can_undo": self.manager.can_undo(),
            "can_redo": self.manager.can_redo(),
            "tts": pl.get("tts") or {},
        }

    def get_recent_projects(self) -> list[dict[str, Any]]:

        return self.manager.get_recent_projects()

    def get_context_settings(self) -> dict[str, Any]:

        pipeline = self.manager.get_pipeline_settings() or {}

        raw = pipeline.get("session_window_size", 10)

        try:

            session_window_size = int(raw)

        except (TypeError, ValueError):

            session_window_size = 10

        session_window_size = max(1, min(20, session_window_size))

        return {
            "session_window_size": session_window_size,
        }

    def update_context_settings(self, *, session_window_size: int) -> dict[str, Any]:

        safe_size = max(1, min(20, int(session_window_size)))

        self.manager.update_pipeline_settings(session_window_size=safe_size)

        self._autosave_current_project()

        return self.get_context_settings()

    def update_current_project_story_context(self, story_id: str) -> dict[str, Any]:

        clean_story_id = story_id.strip()

        if not clean_story_id:

            raise ValueError("Chọn một ngữ cảnh hợp lệ.")

        if not (self.manager.file_path or self.manager.project_name):

            raise ValueError("Mở hoặc tạo project trước khi đổi ngữ cảnh.")

        from app_backend.core.story_context_service import StoryContextService

        svc = StoryContextService.get_instance()

        story_record = svc.get_story(clean_story_id)

        if story_record is None:

            raise ValueError("Không tìm thấy ngữ cảnh đã chọn.")

        project_path = (
            str(Path(self.manager.file_path).resolve()) if self.manager.file_path else None
        )

        project_name = (
            self.manager.project_name
            or (Path(self.manager.file_path).stem if self.manager.file_path else "")
            or "Project hiện tại"
        )

        self.manager.set_story_context(
            {
                "story_id": story_record.story_id,
                "story_name": story_record.story_name,
                "locked": True,
                "migration_version": 2,
            },
            record_history=False,
            emit_change=False,
        )

        svc.bind_project_to_story(
            project_uid=self.manager.get_project_uid(),
            project_name=project_name,
            story_id=story_record.story_id,
            project_path=project_path,
        )

        self._autosave_current_project()

        return self.get_current_project_summary()

    def open_project(self, path: str) -> dict[str, Any]:
        if not self.manager.load_project(path):
            raise ValueError("Không thể mở project. File không tôn tại hoặc không đúng định dạng.")
        self.trigger_background_prerender_for_all_project_frames()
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

    def create_project(self, name: str, path: str, story_id: str | None = None) -> dict[str, Any]:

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

        self.logger.info(
            "create_project:resolved_dir=%s project_file=%s", project_dir, project_file
        )

        if project_file.exists():

            raise ValueError(
                f"File project `{project_filename}` đã tồn tại trong thư mục đã chọn. "
                "Hãy dùng Open Project hoặc chọn tên khác."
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

        if story_id:

            try:

                from app_backend.core.story_context_service import StoryContextService

                svc = StoryContextService.get_instance()

                matching_story = next(
                    (story for story in svc.list_stories() if story.story_id == story_id),
                    None,
                )

                if matching_story is not None:

                    self.manager.set_story_context(
                        {
                            "story_id": matching_story.story_id,
                            "story_name": matching_story.story_name,
                            "locked": True,
                            "migration_version": 2,
                        },
                        record_history=False,
                        emit_change=False,
                    )

                    svc.bind_project_to_story(
                        project_uid=self.manager.get_project_uid(),
                        project_name=clean_name,
                        story_id=story_id,
                        project_path=str(project_file.resolve()),
                    )

                    self.manager.save_project(str(project_file))

                else:

                    self.logger.warning("create_project:unknown_story_id id=%s", story_id)

            except Exception as exc:

                self.logger.warning("create_project:story_bind_failed: %s", exc)

        return self.get_current_project_summary()

    def save_project(self, path: str | None) -> dict[str, Any]:

        target_path = path or self.manager.file_path

        if target_path:

            Path(target_path).parent.mkdir(parents=True, exist_ok=True)

        self.manager.save_project(path)

        return self.get_current_project_summary()

    def close_project(self, save_changes: bool = True) -> dict[str, Any]:

        try:

            self.manager.close_project()

            # Clear image optimizer cache to free memory when closing large projects

            from app_backend.services.image_optimizer import get_image_optimizer

            optimizer = get_image_optimizer()

            cleared = optimizer.clear_cache()

            self.logger.info(f"Cleared {cleared} thumbnail caches on project close")

        except Exception as exc:

            self.logger.warning(f"Failed to clear cache on project close: {exc}")

        return self.get_current_project_summary()

    def _compute_sync_status(
        self, display_text: str, pipeline_state: dict, image: str | None, video_reup: str | None
    ) -> dict:
        """Tính sync status cho frame — UI/render nhìn vào biết cần làm gì."""

        return compute_frame_sync(
            text=display_text,
            image_path=image,
            video_reup_path=video_reup,
            pipeline_state=pipeline_state,
        )

    def _row_to_frame(self, row_index: int, row: tuple[Any, Any, Any, Any, Any]) -> dict[str, Any]:

        image_new, video_reup, text_reup, text_export, zin = row

        pipeline_state = self.manager.get_frame_pipeline_state_by_row(row_index)

        display_text = (
            pipeline_state.get("narration_text") or pipeline_state.get("caption") or text_reup or ""
        )

        sync_status = self._compute_sync_status(display_text, pipeline_state, image_new, video_reup)

        return {
            "id": row_index,
            "index": row_index,
            "image": image_new,
            "video_reup": video_reup,
            "text": display_text,
            "text_export": text_export or "",
            "zin": zin,
            "pipeline_state": pipeline_state,
            "sync_status": sync_status,
        }

    def _remap_pipeline_frame_states(self, mapper) -> None:

        pipeline = self.manager.get_pipeline_settings()

        frames = pipeline.get("frames")

        if not isinstance(frames, dict) or not frames:

            return

        remapped: dict[str, Any] = {}

        for raw_key, state in frames.items():

            try:

                old_index = int(raw_key)

            except (TypeError, ValueError):

                remapped[str(raw_key)] = state

                continue

            next_index = mapper(old_index)

            if next_index is None:

                continue

            remapped[str(next_index)] = state

        pipeline["frames"] = remapped

        self.manager.project_settings["pipeline"] = pipeline

        self.manager.mark_as_modified()

    def _shift_pipeline_frame_states_after_insert(self, insert_at: int) -> None:

        self._remap_pipeline_frame_states(
            lambda old_index: old_index + 1 if old_index >= insert_at else old_index
        )

    def _shift_pipeline_frame_states_after_delete(self, deleted_index: int) -> None:

        def mapper(old_index: int) -> int | None:

            if old_index == deleted_index:

                return None

            return old_index - 1 if old_index > deleted_index else old_index

        self._remap_pipeline_frame_states(mapper)

    def _move_pipeline_frame_states(self, from_index: int, to_index: int) -> None:

        if from_index == to_index:

            return

        def mapper(old_index: int) -> int:

            if old_index == from_index:

                return to_index

            if from_index < to_index and from_index < old_index <= to_index:

                return old_index - 1

            if to_index <= old_index < from_index:

                return old_index + 1

            return old_index

        self._remap_pipeline_frame_states(mapper)

    def list_frames(self) -> list[dict[str, Any]]:

        return [
            self._row_to_frame(index, row)
            for index, row in enumerate(self.manager.get_project_data())
        ]

    def list_frames_paginated(self, skip: int, limit: int) -> dict[str, Any]:

        frames = self.list_frames()

        safe_skip = max(0, int(skip))

        safe_limit = max(1, int(limit))

        return {
            "frames": frames[safe_skip : safe_skip + safe_limit],
            "total": len(frames),
            "skip": safe_skip,
            "limit": safe_limit,
        }

    def clear_generated_frame_texts(self, start_frame_index: int = 0) -> None:

        rows = list(self.manager.get_project_data())

        if not rows:

            return

        safe_start = max(0, int(start_frame_index))

        changed = False

        for row_index in range(safe_start, len(rows)):

            if self.manager.update_row_data(
                row_index,
                text="",
                record_history=False,
                emit_change=False,
            ):

                changed = True

            state = self.manager.get_frame_pipeline_state_by_row(row_index)

            cleared_state = {
                **state,
                "status": "",
                "stage": "",
                "error": "",
                "caption": "",
                "narration_text": "",
                "needs_review": False,
                "tts": None,
                "sync": None,
            }

            if cleared_state != state:

                self.manager.update_frame_pipeline_state(
                    row_index,
                    cleared_state,
                    record_history=False,
                    emit_change=False,
                )

                changed = True

        if changed:

            self.manager._save_state()

            self.manager.data_changed.emit()

            self._autosave_current_project()

    def clear_generated_tts_and_video(self) -> None:

        rows = list(self.manager.get_project_data())

        if not rows:

            return

        changed = False

        for row_index in range(len(rows)):

            state = self.manager.get_frame_pipeline_state_by_row(row_index)

            cleared_state = {
                **state,
                "status": "",
                "stage": "",
                "error": "",
                "needs_review": False,
                "tts": None,
                "sync": None,
            }

            if cleared_state != state:

                self.manager.update_frame_pipeline_state(
                    row_index,
                    cleared_state,
                    record_history=False,
                    emit_change=False,
                )

                changed = True

        if changed:

            self.manager._save_state()

            self.manager.data_changed.emit()

            self._autosave_current_project()

        # Xóa file TTS + manifest — force_tts phải ép synth lại thật, không reuse cache
        try:
            fp = self.manager.file_path
            if fp:
                tts_dir = Path(fp).resolve().parent / "tts"
                if tts_dir.is_dir():
                    for mp3 in tts_dir.glob("frame_*.mp3"):
                        try:
                            mp3.unlink(missing_ok=True)
                            Path(str(mp3) + ".json").unlink(missing_ok=True)
                        except OSError:
                            pass
        except OSError:
            pass

    def save_generated_frame_text(self, frame_index: int, narration_text: str) -> None:

        text = str(narration_text or "").strip()

        if not text:

            return

        changed = self.manager.update_row_data(
            frame_index,
            text=text,
            record_history=False,
            emit_change=False,
        )

        state = self.manager.get_frame_pipeline_state_by_row(frame_index)

        next_state = {
            **state,
            "status": "completed",
            "stage": "writer",
            "error": "",
            "narration_text": text,
            "caption": text,
            "needs_review": False,
        }

        if next_state != state:

            self.manager.update_frame_pipeline_state(
                frame_index,
                next_state,
                record_history=False,
                emit_change=False,
            )

            changed = True

        if changed:

            self.manager._save_state()

            self.manager.data_changed.emit()

            self._autosave_current_project()

    def save_generated_frame_ocr(self, frame_index: int, ocr_text: str) -> None:
        """Persist OCR text from the narration pipeline into ``text_export``.

        Pipeline ghi cả narration (cột 2) và OCR (cột 3) trong cùng một lần Run

        nên người dùng không cần nhập tay. Bỏ qua chuỗi rỗng để không xóa OCR

        đã có sẵn nếu lần Run này không trích được gì.

        """

        text = str(ocr_text or "").strip()

        if not text:

            return

        changed = self.manager.update_row_data(
            frame_index,
            text_export=text,
            record_history=False,
            emit_change=False,
        )

        if changed:

            self.manager._save_state()

            self.manager.data_changed.emit()

            self._autosave_current_project()

    def save_generated_frame_metadata(
        self,
        frame_index: int,
        metadata: dict[str, Any] | None,
    ) -> None:
        """Persist evidence + critic snapshot for a frame into pipeline_state.

        Lưu lại đủ ngữ cảnh để sau này audit/debug: visual_event, scene info,

        importance/confidence, OCR typed gốc, critic score + issues, prosody

        hint. Đây là điều bản narration pipeline cũ không lưu — gây khó trace

        lý do narration "tệ" ở 1 frame cụ thể.

        """

        if not isinstance(metadata, dict) or not metadata:

            return

        clean = {k: v for k, v in metadata.items() if v is not None}

        if not clean:

            return

        self.manager.update_frame_pipeline_state(
            frame_index,
            clean,
            record_history=False,
            emit_change=False,
        )

    def get_frame(self, frame_index: int) -> dict[str, Any] | None:

        frames = self.manager.get_project_data()

        if frame_index < 0 or frame_index >= len(frames):

            return None

        return self._row_to_frame(frame_index, frames[frame_index])

    def update_frame(self, frame_index: int, payload: dict[str, Any]) -> dict[str, Any] | None:

        existing_frame = self.get_frame(frame_index)

        if existing_frame is None:

            return None

        changed = False

        if "render_zoom" in payload:

            rz = payload.get("render_zoom")

            if rz is None:

                self.manager.clear_frame_render_zoom(frame_index)

            else:

                self.manager.set_frame_render_zoom(
                    frame_index,
                    float(rz["center_x"]),
                    float(rz["center_y"]),
                )

            changed = True

        row_changed = self.manager.update_row_data(
            frame_index,
            image_path=payload.get("image"),
            text=payload.get("text"),
            video_reup=payload.get("video_reup"),
            text_export=payload.get("text_export"),
            zin_coordinates=payload.get("zin"),
        )

        if row_changed:

            changed = True

            updated_frame = self.get_frame(frame_index)

            if updated_frame is not None:

                pipeline_state = updated_frame.get("pipeline_state") or {}

                self.manager.update_frame_pipeline_state(
                    frame_index,
                    {
                        "sync": compute_frame_sync(
                            text=str(updated_frame.get("text") or ""),
                            image_path=updated_frame.get("image"),
                            video_reup_path=updated_frame.get("video_reup"),
                            pipeline_state=pipeline_state,
                        )
                    },
                    record_history=False,
                    emit_change=False,
                )

        if changed:

            self.manager.save_project()

            return self.get_frame(frame_index)

        return existing_frame

    def insert_frame(self, insert_at: int) -> dict[str, Any]:

        rows = list(self.manager.get_project_data())

        safe_index = max(0, min(int(insert_at), len(rows)))

        rows.insert(safe_index, (None, None, "", "", None))

        self.manager.set_project_data(rows)

        self._shift_pipeline_frame_states_after_insert(safe_index)

        self._autosave_current_project()

        inserted = self.get_frame(safe_index)

        if inserted is None:

            raise ValueError("Không chèn được dòng.")

        return inserted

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

            rows.append(
                (None, path, "", "", None) if is_reup_target else (path, None, "", "", None)
            )

        added = self.manager.add_rows(rows)

        if added:

            self._autosave_current_project()

        # Pre-render static 720p frames (Background Blur + Foreground Contain) chạy ngầm trong nền
        if added and self.manager.file_path:
            project_root = Path(self.manager.file_path).resolve().parent
            self._trigger_background_static_frame_prerender(rows, is_reup_target, project_root)

        return {
            "added": added,
            "frame_count": len(self.manager.get_project_data()),
        }

    def trigger_background_prerender_for_all_project_frames(self) -> None:
        """Tự động kiểm tra và pre-render tất cả frame tĩnh 720p chưa có khi mở project."""
        if not self.manager.file_path:
            return
        rows = self.manager.get_project_data()
        if not rows:
            return
        project_root = Path(self.manager.file_path).resolve().parent
        self._trigger_background_static_frame_prerender(
            rows, is_reup_target=False, project_root=project_root
        )

    def _trigger_background_static_frame_prerender(
        self, rows: list[tuple], is_reup_target: bool = False, project_root: Path | None = None
    ) -> None:
        """Khởi chạy background task để pre-render các frame tĩnh 720p ngầm không gây đơ UI."""
        if project_root is None:
            if not self.manager.file_path:
                return
            project_root = Path(self.manager.file_path).resolve().parent

        def _worker() -> None:
            draft_dir = project_root / "draft_frames"
            draft_dir.mkdir(parents=True, exist_ok=True)
            try:
                from app_backend.services.ffmpeg_builder import (
                    get_static_frame_path,
                    render_static_720p_frame,
                )

                for row in rows:
                    if not row:
                        continue
                    img_path = None
                    if is_reup_target and len(row) > 1 and row[1]:
                        img_path = row[1]
                    elif len(row) > 0 and row[0]:
                        img_path = row[0]
                    elif len(row) > 1 and row[1]:
                        img_path = row[1]
                    if not img_path:
                        continue
                    src = Path(img_path)
                    if not src.is_file():
                        continue
                    # Dùng get_static_frame_path thay vì chép hash inline để hash
                    # đồng bộ với zoom_headroom (frame 1472×828 vs 720p cũ).
                    dst = get_static_frame_path(src, project_root)
                    if dst.exists():
                        try:
                            if dst.stat().st_mtime >= src.stat().st_mtime:
                                continue
                        except OSError:
                            pass
                    try:
                        render_static_720p_frame(src, dst)
                    except Exception as e:
                        self.logger.warning("Không thể tạo draft frame cho %s: %s", src.name, e)
            except Exception as e:
                self.logger.warning("Lỗi background pre-render draft frames: %s", e)

        try:
            self._bg_executor.submit(_worker)
        except Exception as e:
            self.logger.warning("Không thể nộp task background static frame worker: %s", e)

    def import_text(self, file_path: str, append_mode: bool) -> dict[str, Any]:

        from app_backend.utils.text_import import (
            parse_srt_to_text_blocks,
            split_txt_to_paragraphs,
        )

        if not append_mode:

            self.manager.clear_all_data()

        with open(file_path, "r", encoding="utf-8", errors="ignore") as handle:

            content = handle.read()

        blocks = (
            parse_srt_to_text_blocks(content)
            if file_path.lower().endswith(".srt")
            else split_txt_to_paragraphs(content)
        )

        rows = [
            (None, None, block.strip(), "", None) for block in blocks if block and block.strip()
        ]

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

        if from_index < 0 or to_index < 0 or from_index >= len(frames) or to_index >= len(frames):

            raise ValueError("reorder_out_of_bounds")

        item = frames.pop(from_index)

        frames.insert(to_index, item)

        self.manager.set_project_data(frames)

        self._move_pipeline_frame_states(from_index, to_index)

        self._autosave_current_project()

        return {"ok": True, "frame_count": len(frames)}

    def delete_frame(self, frame_index: int) -> dict[str, Any]:

        deleted = bool(self.manager.remove_row_at(frame_index))

        if deleted:

            self._shift_pipeline_frame_states_after_delete(frame_index)

            self._autosave_current_project()

        return {
            "deleted": deleted,
            "frame_count": len(self.manager.get_project_data()),
        }

    def undo(self) -> dict[str, Any]:

        if not self.manager.undo():

            return {
                "applied": False,
                "frame_count": len(self.manager.get_project_data()),
            }

        self._autosave_current_project()

        return {"applied": True, "frame_count": len(self.manager.get_project_data())}

    def redo(self) -> dict[str, Any]:

        if not self.manager.redo():

            return {
                "applied": False,
                "frame_count": len(self.manager.get_project_data()),
            }

        self._autosave_current_project()

        return {"applied": True, "frame_count": len(self.manager.get_project_data())}

    def clear_all_frames(self) -> dict[str, Any]:

        self.manager.clear_all_data()

        self._autosave_current_project()

        return {"ok": True, "frame_count": len(self.manager.get_project_data())}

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

    # ------------------------------------------------------------------

    # Download/Crop session linkage

    # ------------------------------------------------------------------

    # Download/Crop sessions live in their own session store

    # (DownloadCropService.get_sessions_dir()), but each project remembers

    # which sessions it owns via project_settings["download_crop_sessions"].

    # The session store is the source of truth for session contents; this

    # list is just a project-scoped index so the UI can show "your sessions

    # for this project" without scanning every session on disk.

    def list_download_crop_sessions(self) -> list[dict[str, Any]]:
        """Return the linked download/crop sessions for the current project."""

        settings = self.manager.project_settings or {}

        raw = settings.get("download_crop_sessions") or []

        if not isinstance(raw, list):

            return []

        return [entry for entry in raw if isinstance(entry, dict) and entry.get("session_id")]

    def upsert_download_crop_session(
        self,
        *,
        session_id: str,
        name: str = "",
        source_dir: str = "",
        save_dir: str = "",
        created_at: str | None = None,
        updated_at: str | None = None,
    ) -> dict[str, Any]:
        """Upsert a download/crop session pointer onto the current project.

        Stored alongside other project_settings so it gets autosaved and

        survives restarts. Returns the persisted entry.

        """

        sid = (session_id or "").strip()

        if not sid:

            raise ValueError("session_id is required")

        settings = self.manager.project_settings

        existing = settings.get("download_crop_sessions")

        if not isinstance(existing, list):

            existing = []

        entry = {
            "session_id": sid,
            "name": (name or "").strip(),
            "source_dir": (source_dir or "").strip(),
            "save_dir": (save_dir or "").strip(),
        }

        if created_at:

            entry["created_at"] = str(created_at)

        if updated_at:

            entry["updated_at"] = str(updated_at)

        replaced = False

        merged: list[dict[str, Any]] = []

        for item in existing:

            if isinstance(item, dict) and item.get("session_id") == sid:

                merged.append({**item, **entry})

                replaced = True

            elif isinstance(item, dict) and item.get("session_id"):

                merged.append(item)

        if not replaced:

            merged.append(entry)

        settings["download_crop_sessions"] = merged

        self.manager.mark_as_modified()

        self._autosave_current_project()

        return entry
