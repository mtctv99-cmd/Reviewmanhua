"""DownloadCropService facade — composes session_store, downloader, crop_service, suggest_service."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app_backend.events.hub import EventHub
from app_backend.services.download_crop import crop_service as _crop
from app_backend.services.download_crop import downloader as _downloader
from app_backend.services.download_crop import suggest_service as _suggest
from app_backend.services.download_crop.browsers.playwright_engine import (
    open_browser_page_with_recovery,
)
from app_backend.services.download_crop.error_messages import (
    sanitize_user_error_message,
)
from app_backend.services.download_crop.image_pipeline import (
    collect_image_manifest,
    convert_directory_to_png,
    normalize_directory_images,
)
from app_backend.services.download_crop.session_store import (
    SessionStore,
    reset_session_for_new_download,
    suggest_session_label,
)
from app_backend.services.download_crop.sites import (
    collect_image_urls,
    collect_reader_debug_info,
    find_next_chapter_url,
    nudge_lazy_images,
    recover_happymh_network_warning,
    smart_scroll,
)
from app_backend.services.download_series_service import DownloadSeriesService
from app_backend.services.project_service import ProjectService

logger = logging.getLogger("MKStudio.DownloadCrop")


class DownloadCropService:
    """Facade duy trì API gốc — internal logic delegated tới sub-modules."""

    def __init__(
        self,
        *,
        project_service: ProjectService,
        download_series_service: DownloadSeriesService,
        sessions_root: Path | None = None,
        event_hub: EventHub | None = None,
    ) -> None:
        self._logger = logger
        self._project_service = project_service
        self._download_series_service = download_series_service
        self._event_hub = event_hub
        self._store = SessionStore()
        if sessions_root is not None:
            self._store.base_dir = sessions_root
            self._store.browser_profiles_dir = sessions_root / "browser_profiles"
            self._store.base_dir.mkdir(parents=True, exist_ok=True)
            self._store.browser_profiles_dir.mkdir(parents=True, exist_ok=True)
        self._stitched_cache: dict[str, Any] = {}

    # ---- session CRUD ----

    def list_sessions(self) -> list[dict]:
        return self._store.list_all()

    def get_session(self, session_id: str) -> dict:
        return self._store.read(session_id)

    def create_session(self, launch_origin: str = "start_screen") -> dict:
        project_summary = self._project_service.get_current_project_summary()
        return self._store.create_blank(launch_origin, project_summary=project_summary)

    def list_project_sessions(self) -> dict:
        """Crop sessions linked to the current project (project-scoped index).

        Shape matches the renderer's ProjectCropSessionList: enriches each
        project pointer with live state from the session store, flagging
        pointers whose runtime session is gone as `missing`.
        """
        summary = self._project_service.get_current_project_summary()
        has_project = bool(summary.get("has_project"))
        project_path = summary.get("path")
        if not has_project:
            return {"has_project": False, "project_path": None, "sessions": []}

        pointers = self._project_service.list_download_crop_sessions()
        sessions: list[dict] = []
        for pointer in pointers:
            session_id = str(pointer.get("session_id") or "").strip()
            if not session_id:
                continue
            entry = {
                "session_id": session_id,
                "name": str(pointer.get("name") or "").strip(),
                "source_dir": str(pointer.get("source_dir") or "").strip(),
                "save_dir": str(pointer.get("save_dir") or "").strip(),
                "status": "unknown",
                "downloaded_count": 0,
                "cropped_count": 0,
                "created_at": pointer.get("created_at"),
                "updated_at": pointer.get("updated_at"),
                "missing": True,
                "has_crop_draft": False,
            }
            try:
                session = self._store.read(session_id)
            except ValueError:
                sessions.append(entry)
                continue
            raw_draft = session.get("crop_draft")
            crop_draft: dict = raw_draft if isinstance(raw_draft, dict) else {}
            entry.update(
                {
                    "name": entry["name"] or str(session.get("session_label") or "").strip(),
                    "source_dir": entry["source_dir"]
                    or str(session.get("source_dir") or "").strip(),
                    "save_dir": entry["save_dir"] or str(crop_draft.get("save_dir") or "").strip(),
                    "status": session.get("status") or "unknown",
                    "downloaded_count": int(session.get("downloaded_count") or 0),
                    "cropped_count": int(session.get("cropped_count") or 0),
                    "created_at": session.get("created_at") or entry["created_at"],
                    "updated_at": session.get("updated_at") or entry["updated_at"],
                    "missing": False,
                    "has_crop_draft": isinstance(session.get("crop_draft"), dict),
                }
            )
            sessions.append(entry)

        sessions.sort(key=lambda s: s.get("updated_at") or "", reverse=True)
        return {
            "has_project": True,
            "project_path": project_path,
            "sessions": sessions,
        }

    def create_project_session(
        self,
        launch_origin: str = "editor",
        *,
        source_dir: str,
        save_dir: str,
    ) -> dict:
        """Create a session, import images, lock save dir, link to current project."""
        resolved_source = str(source_dir or "").strip()
        resolved_save = str(save_dir or "").strip()
        if not resolved_source:
            raise ValueError("Hãy chọn thư mục ảnh nguồn.")
        if not resolved_save:
            raise ValueError("Hãy chọn thư mục lưu ảnh cắt.")

        session = self.create_session(launch_origin)
        session_id = session["session_id"]
        self.load_images_from_directory(session_id, source_dir=resolved_source)
        self.set_session_save_dir(session_id, save_dir=resolved_save)
        return self.link_session_to_current_project(
            session_id,
            source_dir=resolved_source,
            save_dir=resolved_save,
        )

    def delete_session(self, session_id: str) -> None:
        self._store.delete(session_id)

    def _read_session(self, session_id: str) -> dict:
        return self._store.read(session_id)

    def _write_session(self, session_id: str, payload: dict) -> dict:
        return self._store.write(session_id, payload)

    def _set_download_progress(self, session_id: str, progress: dict | None) -> None:
        self._store.set_download_progress(session_id, progress)

    def _refresh_session_project_context(self, session: dict) -> dict:
        summary = self._project_service.get_current_project_summary()
        session["has_open_project"] = bool(summary.get("has_project"))
        session["project_path"] = summary.get("path")
        return session

    def link_session_to_current_project(
        self,
        session_id: str,
        *,
        source_dir: str | None = None,
        save_dir: str | None = None,
        session_name: str | None = None,
    ) -> dict:
        project_path = str(self._project_service.manager.file_path or "").strip()
        if not project_path:
            raise ValueError("Hãy mở hoặc tạo project trước khi gắn phiên cắt.")

        session = self._read_session(session_id)
        resolved_source_dir = str(source_dir or session.get("source_dir") or "").strip()
        resolved_save_dir = str(save_dir or "").strip()
        if not resolved_save_dir:
            crop_draft = session.get("crop_draft") or {}
            if isinstance(crop_draft, dict):
                resolved_save_dir = str(crop_draft.get("save_dir") or "").strip()
        session_label = str(
            session_name
            or session.get("session_label")
            or suggest_session_label(resolved_source_dir, session_id)
        ).strip()
        if resolved_save_dir:
            session = _crop.set_session_save_dir_on_payload(session, resolved_save_dir)
        else:
            session["save_dir_locked"] = False
        session["linked_project_path"] = project_path
        session["source_dir"] = resolved_source_dir
        session["session_label"] = session_label
        session = self._write_session(session_id, session)
        self._project_service.upsert_download_crop_session(
            session_id=session_id,
            name=session_label,
            source_dir=resolved_source_dir,
            save_dir=resolved_save_dir,
            created_at=session.get("created_at"),
            updated_at=session.get("updated_at"),
        )
        return session

    @staticmethod
    def _sanitize_user_error_message(message: str) -> str:
        return sanitize_user_error_message(message)

    def _fetch_image_bytes(self, page, image_url: str, referer_url: str, *, user_agent: str):
        from app_backend.services.download_crop.image_fetch import fetch_image_bytes

        return fetch_image_bytes(page, image_url, referer_url, user_agent=user_agent)

    def _fetch_image_bytes_via_js(self, page, image_url: str):
        from app_backend.services.download_crop.image_fetch import fetch_image_via_js

        return fetch_image_via_js(page, image_url)

    @staticmethod
    def _ordered_happymh_packet_urls(packet_order, scan_urls):
        from app_backend.services.download_crop.sites._happymh_loop import (
            _ordered_packet_urls,
        )

        return _ordered_packet_urls(list(packet_order), list(scan_urls))

    @staticmethod
    def _prefer_drission_for_url(url: str) -> bool:
        from app_backend.services.download_crop.url_utils import is_happymh_mangaread_url

        return is_happymh_mangaread_url(url)

    def _build_drission_page(
        self,
        *,
        source_url: str,
        headless: bool,
        browser_cookie_header: str | None = None,
    ):
        import app_backend.services.download_crop_service as _shim

        if not getattr(_shim, "DRISSION_AVAILABLE", False):
            raise ValueError(
                "Thiếu dependency `DrissionPage`. "
                "Hãy cài `pip install DrissionPage` rồi tải lại HappyMH."
            )
        from app_backend.services.download_crop.browsers.drission_engine import (
            build_drission_page,
        )

        return build_drission_page(
            source_url=source_url,
            headless=headless,
            profiles_root=self._profiles_root(),
            browser_cookie_header=browser_cookie_header,
        )

    def load_images_from_directory(
        self, session_id: str, *, source_dir: str, append: bool = False
    ) -> dict:
        import shutil as _shutil

        from app_backend.services.download_crop.constants import IMG_EXTS
        from app_backend.services.download_crop.image_pipeline import (
            batch_convert_images_parallel,
        )
        from app_backend.services.download_crop.url_utils import natural_sort_key

        session = self._read_session(session_id)
        source_path = Path(source_dir.strip())
        if not source_path.is_dir():
            raise ValueError("Thư mục không tồn tại hoặc không phải thư mục.")

        download_dir = Path(session["download_dir"])
        if append:
            download_dir.mkdir(parents=True, exist_ok=True)
            existing = [
                p for p in download_dir.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXTS
            ]
            start_index = len(existing) + 1
        else:
            if download_dir.exists():
                _shutil.rmtree(download_dir, ignore_errors=True)
            download_dir.mkdir(parents=True, exist_ok=True)
            start_index = 1

        candidates = [
            c for c in source_path.iterdir() if c.is_file() and c.suffix.lower() in IMG_EXTS
        ]
        if not candidates:
            try:
                all_files = list(source_path.iterdir())
                file_count = len([f for f in all_files if f.is_file()])
                if file_count == 0:
                    raise ValueError(
                        "Thư mục không chứa bất kỳ tệp nào. Vui lòng chọn thư mục chứa ảnh."
                    )
                non_image_files = [
                    f.name for f in all_files if f.is_file() and f.suffix.lower() not in IMG_EXTS
                ]
                if non_image_files:
                    raise ValueError(
                        f"Thư mục chứa {file_count} tệp nhưng không có định dạng ảnh hợp lệ "
                        f"(jpg, jpeg, png, webp, gif, avif). "
                        f"Tệp tìm thấy: {', '.join(non_image_files[:5])}"
                        + ("..." if len(non_image_files) > 5 else "")
                    )
            except OSError:
                pass
            raise ValueError(
                "Không có tệp ảnh hợp lệ trong thư mục (jpg, jpeg, png, webp, gif, avif)."
            )

        candidates.sort(key=lambda item: natural_sort_key(item.name))

        # Giới hạn số file import — lazy stitch xử lý RAM nhưng convert vẫn tốn thời gian
        MAX_IMPORT_FILES = 5000
        if len(candidates) > MAX_IMPORT_FILES:
            raise ValueError(
                f"Thư mục chứa {len(candidates)} ảnh — vượt giới hạn {MAX_IMPORT_FILES} ảnh/lần import. "
                f"Hãy chọn thư mục con chứa ít ảnh hơn, hoặc chia nhỏ thư mục."
            )

        conversion_pairs = []
        for offset, source in enumerate(candidates):
            dest = download_dir / f"import_{start_index + offset:04d}.png"
            conversion_pairs.append((source, dest))
        batch_convert_images_parallel(conversion_pairs)

        downloaded_files, stitched_width, stitched_height = collect_image_manifest(download_dir)
        if not downloaded_files:
            raise ValueError(
                "Không thể đọc kích thước ảnh từ thư mục đã chọn. "
                "Kiểm tra xem các tệp có phải là ảnh hợp lệ không."
            )

        # Re-stitch on next save/suggest is handled by the in-memory cache
        # invalidating on the new file signature (path/size set changed).
        session["downloaded_files"] = downloaded_files
        session["downloaded_count"] = len(downloaded_files)
        session["stitched_width"] = stitched_width
        session["stitched_height"] = stitched_height
        session["status"] = "downloaded"
        session["source_url"] = ""
        session["error"] = None
        if not append:
            # Fresh import wipes the crop draft; append preserves existing
            # cuts/blur (their Y coords still valid — new images sit below).
            session["crop_draft"] = None
            session["source_dir"] = str(source_path.resolve())
        return self._write_session(session_id, session)

    # ---- crop draft + suggest ----

    def save_crop_draft(
        self,
        session_id: str,
        *,
        cuts: list[int],
        excluded_sections: list[int],
        blur_areas: list[dict],
        blur_radius: int,
        preview_zoom: float,
        step: str,
        finalize_mode: str | None,
        save_dir: str | None,
        project_name: str | None,
        project_path: str | None,
    ) -> dict:
        session = self._read_session(session_id)
        session = _crop.save_crop_draft_payload(
            session,
            cuts=cuts,
            excluded_sections=excluded_sections,
            blur_areas=blur_areas,
            blur_radius=blur_radius,
            preview_zoom=preview_zoom,
            step=step,
            finalize_mode=finalize_mode,
            save_dir=save_dir,
            project_name=project_name,
            project_path=project_path,
        )
        return self._write_session(session_id, session)

    def set_session_save_dir(self, session_id: str, *, save_dir: str) -> dict:
        session = self._read_session(session_id)
        session = _crop.set_session_save_dir_on_payload(session, save_dir)
        return self._write_session(session_id, session)

    def save_crops(
        self,
        session_id: str,
        *,
        cuts: list[int],
        excluded_sections: list[int],
        blur_areas: list[dict],
    ) -> dict:
        session = self._read_session(session_id)
        session["status"] = "cropping"
        self._write_session(session_id, session)
        session = _crop.perform_save_crops(
            session,
            cuts=cuts,
            excluded_sections=excluded_sections,
            blur_areas=blur_areas,
            stitched_cache=self._stitched_cache,
            session_id=session_id,
        )
        self._refresh_session_project_context(session)
        return self._write_session(session_id, session)

    def suggest_crop(self, session_id: str, *, tier: str = "balanced") -> dict:
        session = self._read_session(session_id)
        downloaded_files = session.get("downloaded_files") or []
        self._logger.info(
            "suggest_crop:start session=%s files=%d tier=%s",
            session_id,
            len(downloaded_files),
            tier,
        )
        progress_callback = None
        if self._event_hub is not None:

            def _fire_progress(c, t, m):
                try:
                    import json as _json

                    _payload = (
                        f"event: crop:suggest_progress\ndata: "
                        + _json.dumps(
                            {"session_id": session_id, "current": c, "total": t, "message": m},
                            ensure_ascii=False,
                        )
                        + "\n\n"
                    )
                    for _q in list(self._event_hub._subscribers):
                        try:
                            _q.put_nowait(_payload)
                        except Exception:
                            self._event_hub._subscribers.discard(_q)
                    self._logger.debug(
                        "suggest_crop:progress session=%s current=%d/%d", session_id, c, t
                    )
                except Exception as exc:
                    self._logger.warning(
                        "suggest_crop:progress_error session=%s error=%s", session_id, exc
                    )

            progress_callback = _fire_progress

        return _suggest.suggest_crop(
            session_id=session_id,
            downloaded_files=downloaded_files,
            tier=tier,
            stitched_cache=self._stitched_cache,
            progress_callback=progress_callback,
        )

    def suggest_section(self, session_id: str, *, index: int, y0: int, y1: int) -> dict:
        session = self._read_session(session_id)
        downloaded_files = session.get("downloaded_files") or []
        return _suggest.suggest_section(
            session_id=session_id,
            downloaded_files=downloaded_files,
            index=index,
            y0=y0,
            y1=y1,
            stitched_cache=self._stitched_cache,
        )

    async def suggest_sections_async(self, session_id: str, *, sections: list[dict]) -> dict:
        """Kích hoạt tác vụ ngầm chạy AI Vision gợi ý điểm cắt cho danh sách các khúc dài."""
        session = self._read_session(session_id)
        downloaded_files = session.get("downloaded_files") or []

        import asyncio

        async def _background_suggest():
            logger.info(
                "suggest_sections_async:background_start session_id=%s sections=%d",
                session_id,
                len(sections),
            )
            if not self._event_hub:
                return
            try:
                sem = asyncio.Semaphore(3)
                completed_count = 0
                total_count = len(sections)

                async def _process_single_section(sec):
                    nonlocal completed_count
                    async with sem:
                        loop = asyncio.get_running_loop()
                        from app_backend.services.download_crop import suggest_service as _suggest

                        result = await loop.run_in_executor(
                            None,
                            lambda: _suggest.suggest_section(
                                session_id=session_id,
                                downloaded_files=downloaded_files,
                                index=sec["index"],
                                y0=sec["y0"],
                                y1=sec["y1"],
                                stitched_cache=self._stitched_cache,
                            ),
                        )
                        await self._event_hub.publish(
                            "crop:section_suggested",
                            {
                                "session_id": session_id,
                                "index": sec["index"],
                                "y0": sec["y0"],
                                "y1": sec["y1"],
                                "suggested_splits": result.get("suggested_splits") or [],
                                "is_excluded": result.get("is_excluded", False),
                                "reason": result.get("reason", ""),
                            },
                        )
                        completed_count += 1
                        await self._event_hub.publish(
                            "crop:suggest_progress",
                            {
                                "session_id": session_id,
                                "current": completed_count,
                                "total": total_count,
                                "message": f"Đang gợi ý bằng AI {completed_count}/{total_count}...",
                            },
                        )

                await asyncio.gather(*[_process_single_section(sec) for sec in sections])
            except Exception as e:
                self._logger.warning("Background suggest splits failed: %s", e)

        asyncio.create_task(_background_suggest())
        return {"status": "processing", "sections_count": len(sections)}

    # ---- download flow ----

    def _profiles_root(self) -> Path:
        return self._store.browser_profiles_dir

    def _download_single_chapter(
        self,
        page,
        browser,
        url: str,
        output_dir: Path,
        chapter_number: int,
        *,
        headless: bool,
        session_id: str | None = None,
        chapter_total: int | None = None,
    ) -> tuple[dict, Any]:
        """Generic single-chapter download (Playwright) — bind tới context của service."""
        import time as _time
        from urllib.parse import urlparse as _urlparse

        from app_backend.services.download_crop.browsers.stealth import run_browser_js
        from app_backend.services.download_crop.constants import IMG_EXTS
        from app_backend.services.download_crop.error_messages import (
            download_percent_for_image,
        )
        from app_backend.services.download_crop.errors import HumanVerificationRequiredError
        from app_backend.services.download_crop.image_fetch import (
            begin_image_capture,
            fetch_image_bytes,
            finish_image_capture,
        )
        from app_backend.services.download_crop.url_utils import guess_slug_and_chapter
        from app_backend.services.download_crop.verification import (
            detect_human_verification,
            wait_for_human_verification_if_needed,
        )

        try:
            page = open_browser_page_with_recovery(browser, page, url)
            user_agent = run_browser_js(page, "() => navigator.userAgent") or "Mozilla/5.0"
            capture_state = begin_image_capture(page)
            wait_for_human_verification_if_needed(
                page,
                set_progress=self._set_download_progress,
                session_id=session_id,
                chapter_number=chapter_number,
                chapter_total=chapter_total,
                headless=headless,
            )

            image_urls: list[str] = []
            for attempt in range(4):
                _time.sleep(4.0 if attempt == 0 else 2.2)
                nudge_lazy_images(page)
                smart_scroll(page)
                image_urls = collect_image_urls(page)
                if image_urls:
                    break
                if recover_happymh_network_warning(page):
                    image_urls = collect_image_urls(page)
                    if image_urls:
                        break
                wait_for_human_verification_if_needed(
                    page,
                    set_progress=self._set_download_progress,
                    session_id=session_id,
                    chapter_number=chapter_number,
                    chapter_total=chapter_total,
                    headless=headless,
                )

            if not image_urls and detect_human_verification(page):
                raise HumanVerificationRequiredError(
                    "Trang vẫn đang yêu cầu xác minh (Cloudflare). "
                    "Hãy tick «Xác minh bạn là con người» trong cửa sổ trình duyệt, đợi vào được trang đọc, rồi bấm tải lại."
                )

            packet_image_bodies: dict[str, bytes] = {}
            packet_image_order: list[str] = []
            for item in finish_image_capture(capture_state):
                packet_url = str(item.get("url") or "").strip()
                packet_body = item.get("body")
                if (
                    not packet_url
                    or packet_url in packet_image_bodies
                    or not isinstance(packet_body, (bytes, bytearray))
                ):
                    continue
                packet_image_bodies[packet_url] = bytes(packet_body)
                packet_image_order.append(packet_url)

            if not image_urls and packet_image_order:
                image_urls = packet_image_order

            slug, detected_chapter = guess_slug_and_chapter(url)
            chapter_label = detected_chapter if detected_chapter is not None else chapter_number
            saved: list[str] = []
            total_urls = len(image_urls)
            chapter_cap = chapter_total if chapter_total is not None else 1
            for index, image_url in enumerate(image_urls, start=1):
                if session_id and chapter_total is not None and total_urls > 0:
                    pct = download_percent_for_image(
                        chapter_number, chapter_total, index, total_urls
                    )
                    self._set_download_progress(
                        session_id,
                        {
                            "phase": "image",
                            "chapter_current": chapter_number,
                            "chapter_total": chapter_cap,
                            "image_current": index,
                            "image_total": total_urls,
                            "message": f"Chương {chapter_number}/{chapter_cap} — ảnh {index}/{total_urls}",
                            "percent": pct,
                        },
                    )
                extension = Path(_urlparse(image_url).path).suffix.lower()
                if extension not in IMG_EXTS:
                    extension = ".jpg"
                file_name = f"{slug}_c{chapter_label:03d}_{index:03d}{extension}"
                target_path = output_dir / file_name
                body = packet_image_bodies.get(image_url)
                if not body:
                    body = fetch_image_bytes(
                        page,
                        image_url,
                        url,
                        user_agent=user_agent,
                    )
                if body:
                    target_path.write_bytes(body)
                    saved.append(str(target_path))

            empty_reason = None
            if not saved:
                debug_info = collect_reader_debug_info(page)
                sample = str(debug_info.get("body_text_sample") or "")
                if "网络错误" in sample or "页面可能已经过期" in sample:
                    empty_reason = (
                        "HappyMH đang trả về cảnh báo mạng thay vì ảnh truyện. "
                        "Hãy mở bằng Chrome/Edge thật, làm mới hoặc dán cookie HappyMH đã đăng nhập/xác minh rồi tải lại."
                    )
            return {
                "source_url": url,
                "chapter_label": str(chapter_label),
                "chapter_number": (
                    detected_chapter if detected_chapter is not None else chapter_number
                ),
                "image_count": len(saved),
                "saved_paths": saved,
                "status": "downloaded" if saved else "empty",
                "empty_reason": empty_reason,
            }, page
        except Exception as exc:
            self._logger.error("download_crop:chapter_download_failed url=%s error=%s", url, exc)
            raise

    def start_download(
        self,
        session_id: str,
        *,
        source_url: str,
        series_id: str | None,
        auto_next: int,
        headless: bool,
        allow_url_increment: bool,
        browser_cookie_header: str | None = None,
    ) -> dict:
        import shutil as _shutil

        session = self._read_session(session_id)
        normalized_source_url = source_url.strip()
        if series_id:
            series = self._download_series_service.get_series(series_id)
            if not normalized_source_url:
                normalized_source_url = str(series.get("next_url") or "").strip()
            if self._download_series_service.has_chapter_url(series_id, normalized_source_url):
                raise ValueError(
                    "Chương/link này đã có trong lịch sử tải. Hãy chọn tải tiếp hoặc cập nhật link."
                )
        download_dir = Path(session["download_dir"])
        cropped_dir = Path(session["cropped_dir"])
        for directory in (download_dir, cropped_dir):
            if directory.exists():
                _shutil.rmtree(directory, ignore_errors=True)
            directory.mkdir(parents=True, exist_ok=True)

        session = reset_session_for_new_download(session)
        session["status"] = "downloading"
        session["series_id"] = series_id
        session["source_url"] = normalized_source_url
        session["download_config"] = {
            "auto_next": auto_next,
            "headless": headless,
            "allow_url_increment": allow_url_increment,
        }
        self._write_session(session_id, session)

        try:
            self._set_download_progress(
                session_id,
                {
                    "phase": "starting",
                    "message": "Đang khởi chạy trình duyệt…",
                    "percent": None,
                },
            )

            def _series_has(url: str) -> bool:
                if not series_id:
                    return False
                return self._download_series_service.has_chapter_url(series_id, url)

            download_meta = _downloader.run_download(
                session_id=session_id,
                source_url=session["source_url"],
                output_dir=download_dir,
                auto_next=auto_next,
                headless=headless,
                allow_url_increment=allow_url_increment,
                profiles_root=self._profiles_root(),
                set_progress=self._set_download_progress,
                series_has_chapter_url=_series_has if series_id else None,
                browser_cookie_header=browser_cookie_header,
                download_single_chapter=self._download_single_chapter,
                find_next_chapter_url_fn=find_next_chapter_url,
            )
            download_meta["status_reason"] = (
                sanitize_user_error_message(str(download_meta.get("status_reason") or ""))
                if download_meta.get("status_reason")
                else None
            )
            self._set_download_progress(
                session_id,
                {
                    "phase": "scanning",
                    "message": "Đang quét ảnh đã tải…",
                    "percent": 99,
                },
            )
            normalize_directory_images(download_dir)
            convert_directory_to_png(download_dir)
            downloaded_files, stitched_width, stitched_height = collect_image_manifest(download_dir)
            if not downloaded_files:
                if download_meta.get("status_reason"):
                    raise ValueError(str(download_meta["status_reason"]))
                raise ValueError(
                    "Không tìm thấy ảnh nào sau khi tải. Thử: URL đúng trang đọc có ảnh; "
                    "bật/tắt headless; nếu trang chặn bot thì xác minh trong cửa sổ trình duyệt; "
                    "hoặc dùng «Nhập từ thư mục» nếu đã có ảnh."
                )
            session = self._read_session(session_id)
            session["downloaded_files"] = downloaded_files
            session["downloaded_count"] = len(downloaded_files)
            session["stitched_width"] = stitched_width
            session["stitched_height"] = stitched_height
            session["status"] = "downloaded"
            session["download_progress"] = None
            if series_id:
                series_state = self._download_series_service.register_download_batch(
                    series_id,
                    session_id=session_id,
                    chapters=download_meta.get("chapters") or [],
                    next_url=download_meta.get("next_url"),
                    status_reason=download_meta.get("status_reason"),
                )
                session["series_state"] = series_state
        except Exception as exc:
            friendly_error = sanitize_user_error_message(str(exc))
            session = self._read_session(session_id)
            session["status"] = "failed"
            session["error"] = friendly_error
            session["download_progress"] = None
            if series_id:
                try:
                    session["series_state"] = self._download_series_service.mark_error(
                        series_id, friendly_error
                    )
                except Exception:
                    self._logger.warning(
                        "download_crop:mark_series_error_failed series_id=%s", series_id
                    )
            self._logger.exception("download_crop:start_download_failed session=%s", session_id)
            self._write_session(session_id, session)
            if isinstance(exc, ValueError) and friendly_error == (
                str(exc).strip() or friendly_error
            ):
                raise
            raise ValueError(friendly_error) from exc
        return self._write_session(session_id, session)

    # ---- finalize ----

    def _copy_outputs_to_directory(self, file_paths: list[str], target_dir: Path) -> list[dict]:
        import shutil as _shutil

        target_dir.mkdir(parents=True, exist_ok=True)
        out: list[dict] = []
        for raw in file_paths:
            src = Path(str(raw or "")).resolve()
            if not src.exists():
                continue
            dest = target_dir / src.name
            _shutil.copy2(src, dest)
            out.append(
                {
                    "name": dest.name,
                    "path": str(dest.resolve()),
                    "saved_to": str(target_dir.resolve()),
                }
            )
        return out

    def finalize(
        self,
        session_id: str,
        *,
        target_mode: str,
        save_dir: str | None,
        project_name: str | None,
        project_path: str | None,
        story_id: str | None = None,
    ) -> dict:
        session = self._refresh_session_project_context(self._read_session(session_id))

        if target_mode == "save_downloads_only":
            return self._finalize_save_downloads(session, session_id, save_dir)

        cropped_files = [item["path"] for item in session.get("cropped_files") or []]
        if not cropped_files:
            raise ValueError("Chưa có ảnh crop để hoàn tất.")

        session["status"] = "finalizing"
        session["finalize_target"] = target_mode
        session["error"] = None
        self._refresh_session_project_context(session)
        self._write_session(session_id, session)

        project_snapshot = None
        created_project_path: str | None = None
        if target_mode in ("append_current_project", "create_project", "open_existing_project"):
            project_snapshot = self._project_service.manager.snapshot_runtime_state()

        try:
            files_for_import = list(cropped_files)
            exported_files: list[dict] = []
            if save_dir:
                exported_files = self._copy_outputs_to_directory(cropped_files, Path(save_dir))
                files_for_import = [item["path"] for item in exported_files]

            return self._dispatch_finalize_target(
                target_mode=target_mode,
                session_id=session_id,
                save_dir=save_dir,
                project_name=project_name,
                project_path=project_path,
                story_id=story_id,
                files_for_import=files_for_import,
                exported_files=exported_files,
            )
        except Exception as exc:
            if project_snapshot is not None:
                self._project_service.manager.restore_runtime_state(project_snapshot)
            if created_project_path:
                try:
                    created_path = Path(created_project_path)
                    if created_path.exists():
                        created_path.unlink()
                except Exception:
                    self._logger.warning(
                        "download_crop:cleanup_created_project_failed path=%s",
                        created_project_path,
                    )
            session = self._read_session(session_id)
            session["status"] = "failed"
            session["error"] = str(exc)
            self._refresh_session_project_context(session)
            self._write_session(session_id, session)
            raise

    def _finalize_save_downloads(
        self, session: dict, session_id: str, save_dir: str | None
    ) -> dict:
        if not save_dir:
            raise ValueError("Hãy chọn thư mục lưu đầu ra.")
        downloaded = session.get("downloaded_files") or []
        paths = [item["path"] for item in downloaded if item.get("path")]
        if not paths:
            raise ValueError("Chưa có ảnh để tải để lưu.")
        session["status"] = "finalizing"
        session["finalize_target"] = "save_downloads_only"
        session["error"] = None
        self._write_session(session_id, session)
        try:
            exported_files = self._copy_outputs_to_directory(paths, Path(save_dir))
            session["status"] = "completed"
            session["error"] = None
            self._refresh_session_project_context(session)
            self._write_session(session_id, session)
            return {
                "mode": "save_downloads_only",
                "saved_dir": str(Path(save_dir).resolve()),
                "files": exported_files,
                "session": session,
            }
        except Exception as exc:
            session = self._read_session(session_id)
            session["status"] = "failed"
            session["error"] = str(exc)
            self._refresh_session_project_context(session)
            self._write_session(session_id, session)
            raise

    def _dispatch_finalize_target(
        self,
        *,
        target_mode: str,
        session_id: str,
        save_dir: str | None,
        project_name: str | None,
        project_path: str | None,
        story_id: str | None,
        files_for_import: list[str],
        exported_files: list[dict],
    ) -> dict:
        if target_mode == "append_current_project":
            return self._finalize_append_current(
                session_id, save_dir, files_for_import, exported_files
            )
        if target_mode == "save_only":
            return self._finalize_save_only(session_id, save_dir, exported_files)
        if target_mode == "create_project":
            return self._finalize_create_project(
                session_id,
                save_dir,
                project_name,
                story_id,
                files_for_import,
                exported_files,
            )
        if target_mode == "open_existing_project":
            return self._finalize_open_existing(
                session_id,
                save_dir,
                project_path,
                files_for_import,
                exported_files,
            )
        raise ValueError("target_mode không hợp lệ.")

    def _finalize_append_current(
        self,
        session_id: str,
        save_dir: str | None,
        files_for_import: list[str],
        exported_files: list[dict],
    ) -> dict:
        project_summary = self._project_service.get_current_project_summary()
        if not project_summary.get("has_project"):
            raise ValueError("Hiện chưa có project nào đang mở để append.")
        result = self._project_service.import_media(
            files_for_import,
            append_mode=True,
            is_reup_target=False,
        )
        session = self.link_session_to_current_project(session_id, save_dir=save_dir)
        session["status"] = "completed"
        session["error"] = None
        self._refresh_session_project_context(session)
        self._write_session(session_id, session)
        return {
            "mode": "append_current_project",
            "import_result": result,
            "saved_dir": str(Path(save_dir).resolve()) if save_dir else None,
            "files": exported_files,
            "project": self._project_service.get_current_project_summary(),
            "session": session,
        }

    def _finalize_save_only(
        self,
        session_id: str,
        save_dir: str | None,
        exported_files: list[dict],
    ) -> dict:
        if not save_dir:
            raise ValueError("Hãy chọn thư mục lưu đầu ra.")
        session = self._read_session(session_id)
        session["status"] = "completed"
        session["error"] = None
        self._refresh_session_project_context(session)
        self._write_session(session_id, session)
        return {
            "mode": "save_only",
            "saved_dir": str(Path(save_dir).resolve()),
            "files": exported_files,
            "session": session,
        }

    def _finalize_create_project(
        self,
        session_id: str,
        save_dir: str | None,
        project_name: str | None,
        story_id: str | None,
        files_for_import: list[str],
        exported_files: list[dict],
    ) -> dict:
        if not project_name or not save_dir:
            raise ValueError("Cần tên project và thư mục lưu project mới.")
        project = self._project_service.create_project(
            project_name,
            save_dir,
            story_id=story_id.strip() if story_id and story_id.strip() else None,
        )
        result = self._project_service.import_media(
            files_for_import,
            append_mode=True,
            is_reup_target=False,
        )
        session = self.link_session_to_current_project(session_id, save_dir=save_dir)
        session["status"] = "completed"
        session["error"] = None
        self._refresh_session_project_context(session)
        self._write_session(session_id, session)
        return {
            "mode": "create_project",
            "project": project,
            "import_result": result,
            "saved_dir": str(Path(save_dir).resolve()) if save_dir else None,
            "files": exported_files,
            "session": session,
        }

    def _finalize_open_existing(
        self,
        session_id: str,
        save_dir: str | None,
        project_path: str | None,
        files_for_import: list[str],
        exported_files: list[dict],
    ) -> dict:
        if not project_path:
            raise ValueError("Cần chọn project có sẵn.")
        project = self._project_service.open_project(project_path)
        result = self._project_service.import_media(
            files_for_import,
            append_mode=True,
            is_reup_target=False,
        )
        session = self.link_session_to_current_project(session_id, save_dir=save_dir)
        session["status"] = "completed"
        session["error"] = None
        self._refresh_session_project_context(session)
        self._write_session(session_id, session)
        return {
            "mode": "open_existing_project",
            "project": project,
            "import_result": result,
            "saved_dir": str(Path(save_dir).resolve()) if save_dir else None,
            "files": exported_files,
            "session": session,
        }

    # ---- record_feedback / import_from_directory passthroughs ----

    def record_feedback(
        self,
        session_id: str,
        *,
        ai_excluded: list[int],
        user_excluded: list[int],
    ) -> dict:
        from app_backend.services.crop_ai_suggest import (
            _compute_image_signature,
        )
        from app_backend.services.crop_ai_suggest import record_user_feedback as _record

        session = self._read_session(session_id)
        downloaded_files = session.get("downloaded_files") or []
        if not downloaded_files:
            raise ValueError("Chưa có ảnh trong phiên.")

        # Compute signature: dùng manifest hash cho file set lớn, tránh load toàn bộ vào RAM
        import hashlib as _hashlib

        if len(downloaded_files) > 100:
            manifest_str = str(
                [(f.get("path"), f.get("width"), f.get("height")) for f in downloaded_files]
            )
            image_signature = _hashlib.md5(
                manifest_str.encode(), usedforsecurity=False
            ).hexdigest()[:12]
        else:
            from app_backend.services.download_crop.image_pipeline import build_stitched_image

            stitched = build_stitched_image(downloaded_files)
            image_signature = _compute_image_signature(stitched)
        _record(
            session_id=session_id,
            image_signature=image_signature,
            ai_excluded=ai_excluded,
            user_excluded=user_excluded,
        )
        return {
            "recorded": True,
            "ai_excluded": ai_excluded,
            "user_excluded": user_excluded,
        }
