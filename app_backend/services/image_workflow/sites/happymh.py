"""HappyMH adapter — Drission-based with network packet capture."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable

from app_backend.services.image_workflow.errors import HumanVerificationRequiredError
from app_backend.services.image_workflow.sites._happymh_loop import (
    _ordered_packet_urls,
    adaptive_scroll,
    save_packet_images,
)
from app_backend.services.image_workflow.sites._happymh_scan import detect_happymh_block
from app_backend.services.image_workflow.url_utils import (
    guess_slug_and_chapter,
    is_happymh_mangaread_url,
)

logger = logging.getLogger("MKStudio.DownloadCrop.HappyMH")


def matches_happymh(url: str) -> bool:
    return is_happymh_mangaread_url(url)


def download_happymh_chapter(
    page,
    *,
    source_url: str,
    output_dir: Path,
    chapter_number: int,
    chapter_total: int,
    session_id: str,
    headless: bool,
    set_progress: Callable[[str, dict | None], None],
    cancel_check: Callable[[], bool] | None = None,
) -> dict:
    """Tải 1 chương HappyMH bằng DrissionPage — capture packet từ ruicdn.happymh.com."""
    listener = getattr(page, "listen", None)
    start = getattr(listener, "start", None) if listener is not None else None
    if callable(start):
        try:
            start("ruicdn.happymh.com")
        except Exception:
            logger.debug("download_crop:drission_listen_start_failed")

    if set_progress is not None:
        set_progress(
            session_id,
            {
                "phase": "page",
                "chapter_current": chapter_number,
                "chapter_total": chapter_total,
                "image_current": 0,
                "image_total": 0,
                "message": f"Chương {chapter_number}/{chapter_total}: mở HappyMH bằng DrissionPage…",
                "percent": None,
            },
        )

    try:
        page.get(source_url)
    except Exception as exc:
        logger.warning("download_crop:drission_get_failed url=%s err=%s", source_url, exc)
    time.sleep(1.2)

    block_reason = detect_happymh_block(page)
    if block_reason:
        if headless:
            raise HumanVerificationRequiredError(block_reason)
        time.sleep(2.0)
        block_reason = detect_happymh_block(page)
        if block_reason:
            raise HumanVerificationRequiredError(block_reason)

    if cancel_check is not None and cancel_check():
        return _empty_result(source_url, chapter_number, "Người dùng đã hủy.")

    packet_bodies: dict[str, bytes] = {}
    packet_order: list[str] = []
    final_state = adaptive_scroll(
        page,
        session_id=session_id,
        chapter_number=chapter_number,
        chapter_total=chapter_total,
        packet_bodies=packet_bodies,
        packet_order=packet_order,
        set_progress=set_progress,
    )

    scans = final_state.get("scans") if isinstance(final_state.get("scans"), list) else []
    scan_urls = [str(item.get("src") or "").strip() for item in scans if isinstance(item, dict)]
    scan_urls = [url for url in scan_urls if url]
    packet_urls = _ordered_packet_urls(packet_order, scan_urls)

    saved = save_packet_images(
        packet_urls=packet_urls,
        packet_bodies=packet_bodies,
        output_dir=output_dir,
        source_url=source_url,
        chapter_number=chapter_number,
        session_id=session_id,
        chapter_total=chapter_total,
        set_progress=set_progress,
    )

    slug, detected_chapter = guess_slug_and_chapter(source_url)
    chapter_label = detected_chapter if detected_chapter is not None else chapter_number
    empty_reason = None
    if not saved:
        empty_reason = (
            "Không bắt được packet ảnh HappyMH từ ruicdn.happymh.com. "
            "Hãy thử không headless, profile/cookie đã xác minh, hoặc kiểm tra link chương."
        )
    logger.info(
        "download_crop:drission_happymh_result url=%s packets=%s scans=%s saved=%s",
        source_url,
        len(packet_order),
        len(scan_urls),
        len(saved),
    )
    return {
        "source_url": source_url,
        "chapter_label": str(chapter_label),
        "chapter_number": detected_chapter if detected_chapter is not None else chapter_number,
        "image_count": len(saved),
        "saved_paths": saved,
        "status": "downloaded" if saved else "empty",
        "empty_reason": empty_reason,
    }


def _empty_result(source_url: str, chapter_number: int, reason: str) -> dict:
    slug, detected_chapter = guess_slug_and_chapter(source_url)
    chapter_label = detected_chapter if detected_chapter is not None else chapter_number
    return {
        "source_url": source_url,
        "chapter_label": str(chapter_label),
        "chapter_number": detected_chapter if detected_chapter is not None else chapter_number,
        "image_count": 0,
        "saved_paths": [],
        "status": "empty",
        "empty_reason": reason,
    }
