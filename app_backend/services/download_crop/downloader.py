"""Download orchestrator — chọn engine (Drission/Playwright) + multi-chapter loop."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any, Callable

from app_backend.services.download_crop.browsers.cookies import env_cookie_header_for_url
from app_backend.services.download_crop.browsers.drission_engine import (
    build_drission_page,
    close_drission_page,
)
from app_backend.services.download_crop.browsers.playwright_engine import (
    build_playwright_browser,
    close_browser_engine,
)
from app_backend.services.download_crop.browsers.profiles import browser_profile_for_url
from app_backend.services.download_crop.errors import HumanVerificationRequiredError
from app_backend.services.download_crop.error_messages import sanitize_user_error_message
from app_backend.services.download_crop.sites import (
    download_happymh_chapter,
    matches_happymh,
)
from app_backend.services.download_crop.url_utils import (
    increment_chapter_url,
    is_happymh_mangaread_url,
)

logger = logging.getLogger("MKStudio.DownloadCrop.Orchestrator")


def _prefer_drission_for_url(url: str) -> bool:
    return is_happymh_mangaread_url(url)


def run_download(
    *,
    session_id: str,
    source_url: str,
    output_dir: Path,
    auto_next: int,
    headless: bool,
    allow_url_increment: bool,
    profiles_root: Path,
    set_progress: Callable[[str, dict | None], None],
    series_has_chapter_url: Callable[[str], bool] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    browser_cookie_header: str | None = None,
    download_single_chapter: Callable[..., tuple[dict, Any]] | None = None,
    find_next_chapter_url_fn: Callable[[Any, str], str | None] | None = None,
) -> dict:
    """Chạy download — chọn engine theo URL, loop qua chapters.

    `download_single_chapter` và `find_next_chapter_url_fn` được inject để service facade
    có thể truyền callable đã bind với tự context. Nếu None → chỉ Drission/HappyMH chạy được.
    """
    if browser_cookie_header is None:
        browser_cookie_header = env_cookie_header_for_url(source_url)

    if _prefer_drission_for_url(source_url):
        return _run_happymh_drission(
            session_id=session_id,
            source_url=source_url,
            output_dir=output_dir,
            auto_next=auto_next,
            headless=headless,
            allow_url_increment=allow_url_increment,
            profiles_root=profiles_root,
            browser_cookie_header=browser_cookie_header,
            set_progress=set_progress,
            series_has_chapter_url=series_has_chapter_url,
            cancel_check=cancel_check,
            find_next_chapter_url_fn=find_next_chapter_url_fn,
        )

    if download_single_chapter is None or find_next_chapter_url_fn is None:
        raise ValueError(
            "Generic engine cần download_single_chapter và find_next_chapter_url_fn — "
            "hãy gọi qua DownloadCropService."
        )

    return _run_playwright_loop(
        session_id=session_id,
        source_url=source_url,
        output_dir=output_dir,
        auto_next=auto_next,
        headless=headless,
        allow_url_increment=allow_url_increment,
        profiles_root=profiles_root,
        browser_cookie_header=browser_cookie_header,
        set_progress=set_progress,
        series_has_chapter_url=series_has_chapter_url,
        cancel_check=cancel_check,
        download_single_chapter=download_single_chapter,
        find_next_chapter_url_fn=find_next_chapter_url_fn,
    )


def _run_happymh_drission(
    *,
    session_id: str,
    source_url: str,
    output_dir: Path,
    auto_next: int,
    headless: bool,
    allow_url_increment: bool,
    profiles_root: Path,
    browser_cookie_header: str | None,
    set_progress,
    series_has_chapter_url,
    cancel_check,
    find_next_chapter_url_fn,
) -> dict:
    total_chapters = max(1, auto_next + 1)
    chapter_results: list[dict] = []
    final_next_url = None
    status_reason = None
    page = build_drission_page(
        source_url=source_url,
        headless=headless,
        profiles_root=profiles_root,
        browser_cookie_header=browser_cookie_header,
    )
    try:
        current_url = source_url
        for chapter_index in range(total_chapters):
            if cancel_check is not None and cancel_check():
                status_reason = "Người dùng đã hủy."
                final_next_url = current_url
                break
            if (
                series_has_chapter_url is not None
                and chapter_index > 0
                and series_has_chapter_url(current_url)
            ):
                status_reason = (
                    "Chap tiếp theo đã có trong lịch sử tải. "
                    "Hãy cập nhật link để tránh tải trùng."
                )
                break
            chapter_number = chapter_index + 1
            chapter_result = download_happymh_chapter(
                page,
                source_url=current_url,
                output_dir=output_dir,
                chapter_number=chapter_number,
                chapter_total=total_chapters,
                session_id=session_id,
                headless=headless,
                set_progress=set_progress,
                cancel_check=cancel_check,
            )
            next_url = None
            if find_next_chapter_url_fn is not None:
                try:
                    next_url = find_next_chapter_url_fn(page, current_url)
                except Exception:
                    next_url = None
            if not next_url and allow_url_increment:
                next_url = increment_chapter_url(current_url, 1)
            if next_url == current_url:
                next_url = None
                status_reason = (
                    "Link chương tiếp theo bị lặp với link hiện tại. Hãy cập nhật link."
                )
            elif not next_url and chapter_index < total_chapters - 1:
                status_reason = "Không suy ra được link chương tiếp theo. Hãy cập nhật link."
            chapter_result["next_url"] = next_url
            chapter_results.append(chapter_result)
            if not chapter_result.get("saved_paths"):
                status_reason = chapter_result.get("empty_reason") or status_reason
                final_next_url = next_url
                break
            if chapter_index >= total_chapters - 1:
                final_next_url = next_url
                break
            if not next_url:
                final_next_url = None
                break
            current_url = next_url
    except HumanVerificationRequiredError as exc:
        final_next_url = source_url
        status_reason = str(exc)
    except Exception as exc:
        logger.exception("download_crop:drission_happymh_failed url=%s", source_url)
        final_next_url = source_url
        status_reason = sanitize_user_error_message(str(exc))
    finally:
        close_drission_page(page)
    return {
        "chapters": chapter_results,
        "next_url": final_next_url,
        "status_reason": status_reason,
    }


def _run_playwright_loop(
    *,
    session_id: str,
    source_url: str,
    output_dir: Path,
    auto_next: int,
    headless: bool,
    allow_url_increment: bool,
    profiles_root: Path,
    browser_cookie_header: str | None,
    set_progress,
    series_has_chapter_url,
    cancel_check,
    download_single_chapter,
    find_next_chapter_url_fn,
) -> dict:
    total_chapters = max(1, auto_next + 1)
    chapter_results: list[dict] = []
    final_next_url = None
    status_reason: str | None = None
    max_empty_reader_skips = 32
    empty_reader_skip_streak = 0

    browser, page = build_playwright_browser(
        source_url=source_url,
        headless=headless,
        profiles_root=profiles_root,
    )
    try:
        current_url = source_url
        stop_download = False
        for chapter_index in range(total_chapters):
            if stop_download:
                break
            if cancel_check is not None and cancel_check():
                final_next_url = current_url
                status_reason = "Người dùng đã hủy."
                break
            ch = chapter_index + 1
            if (
                series_has_chapter_url is not None
                and chapter_index > 0
                and series_has_chapter_url(current_url)
            ):
                final_next_url = None
                status_reason = (
                    "Chap tiếp theo đã có trong lịch sử tải. "
                    "Hãy cập nhật link để tránh tải trùng."
                )
                break
            while True:
                msg = f"Đang tải trang chương {ch}/{total_chapters}…"
                if empty_reader_skip_streak > 0:
                    msg = (
                        f"Bỏ qua trang không ảnh ({empty_reader_skip_streak}), "
                        f"chuyển tới chương kế (slot {ch}/{total_chapters})…"
                    )
                if set_progress is not None:
                    set_progress(
                        session_id,
                        {
                            "phase": "page",
                            "chapter_current": ch,
                            "chapter_total": total_chapters,
                            "image_current": 0,
                            "image_total": 0,
                            "message": msg,
                            "percent": None,
                        },
                    )
                try:
                    chapter_result, page = download_single_chapter(
                        page,
                        browser,
                        current_url,
                        output_dir,
                        ch,
                        headless=headless,
                        session_id=session_id,
                        chapter_total=total_chapters,
                    )
                except HumanVerificationRequiredError as exc:
                    final_next_url = current_url
                    status_reason = str(exc)
                    stop_download = True
                    break
                except Exception as exc:
                    logger.exception(
                        "download_crop:multi_chapter_stop reason=chapter_exception url=%s",
                        current_url,
                    )
                    final_next_url = current_url
                    status_reason = sanitize_user_error_message(str(exc))
                    stop_download = True
                    break

                next_url = None
                try:
                    next_url = find_next_chapter_url_fn(page, current_url)
                except Exception:
                    next_url = None
                if not next_url and allow_url_increment:
                    next_url = increment_chapter_url(current_url, 1)
                if next_url == current_url:
                    next_url = None
                    status_reason = (
                        "Link chương tiếp theo bị lặp với link hiện tại. Hãy cập nhật link."
                    )
                elif not next_url and chapter_index < total_chapters - 1:
                    status_reason = (
                        "Không suy ra được link chương tiếp theo. Hãy cập nhật link."
                    )

                if not chapter_result["saved_paths"]:
                    if chapter_result.get("empty_reason"):
                        status_reason = str(chapter_result["empty_reason"])
                    if next_url and next_url != current_url:
                        empty_reader_skip_streak += 1
                        if empty_reader_skip_streak > max_empty_reader_skips:
                            final_next_url = next_url
                            status_reason = (
                                "Đã bỏ qua quá nhiều trang không có ảnh liên tiếp. "
                                "Hãy dán link chương trực tiếp hoặc kiểm tra trang nguồn."
                            )
                            stop_download = True
                            break
                        current_url = next_url
                        continue

                    chapter_result["next_url"] = next_url
                    chapter_results.append(chapter_result)
                    final_next_url = None
                    if not status_reason:
                        status_reason = (
                            "Trang này không có ảnh hợp lệ và không tìm được chương tiếp theo "
                            "(có thể hết chương hoặc trang lỗi)."
                        )
                    stop_download = True
                    break

                empty_reader_skip_streak = 0
                chapter_result["next_url"] = next_url
                chapter_results.append(chapter_result)
                if chapter_index >= total_chapters - 1:
                    final_next_url = next_url
                    break
                if not next_url:
                    final_next_url = None
                    break
                current_url = next_url
                break
            if stop_download:
                break
    finally:
        close_browser_engine(browser)

    return {
        "chapters": chapter_results,
        "next_url": final_next_url,
        "status_reason": status_reason,
    }
