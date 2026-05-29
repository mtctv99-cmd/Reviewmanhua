"""HappyMH adaptive scroll + save packets — Drission flow."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from urllib.parse import urlparse

from app_backend.services.download_crop.browsers.cookies import reader_image_passes_filter
from app_backend.services.download_crop.constants import IMG_EXTS
from app_backend.services.download_crop.error_messages import download_percent_for_image
from app_backend.services.download_crop.sites._happymh_scan import (
    _run_drission_js,
    drain_packets,
    scan_state,
)
from app_backend.services.download_crop.url_utils import guess_slug_and_chapter

logger = logging.getLogger("MKStudio.DownloadCrop.HappyMHLoop")


def adaptive_scroll(
    page,
    *,
    session_id: str,
    chapter_number: int,
    chapter_total: int,
    packet_bodies: dict[str, bytes],
    packet_order: list[str],
    set_progress,
) -> dict:
    try:
        _run_drission_js(page, "() => window.scrollTo(0, 0)")
    except Exception:
        pass
    last_packet_count = len(packet_order)
    last_loaded_count = 0
    stagnant_rounds = 0
    for _step in range(180):
        added = drain_packets(page, packet_bodies, packet_order)
        state = scan_state(page)
        y = int(float(state.get("y") or 0))
        viewport = max(500, int(float(state.get("innerHeight") or 800)))
        scroll_height = int(float(state.get("scrollHeight") or 0))
        scans = state.get("scans") if isinstance(state.get("scans"), list) else []
        loaded_count = int(float(state.get("loadedCount") or 0))
        if session_id and set_progress is not None:
            set_progress(
                session_id,
                {
                    "phase": "page",
                    "chapter_current": chapter_number,
                    "chapter_total": chapter_total,
                    "image_current": len(packet_order),
                    "image_total": max(len(scans), len(packet_order), 0),
                    "message": (
                        f"Chương {chapter_number}/{chapter_total}: đang cuộn HappyMH "
                        f"({len(packet_order)} packet, {loaded_count} ảnh đã load)…"
                    ),
                    "percent": None,
                },
            )
        progressed = (
            added > 0
            or len(packet_order) > last_packet_count
            or loaded_count > last_loaded_count
        )
        near_bottom = scroll_height > 0 and y + viewport >= scroll_height - 24
        if progressed:
            stagnant_rounds = 0
        else:
            stagnant_rounds += 1
        if near_bottom and stagnant_rounds >= 8:
            break
        last_packet_count = len(packet_order)
        last_loaded_count = loaded_count
        next_y = (
            min(scroll_height, y + max(420, int(viewport * 0.85))) if scroll_height else y + 700
        )
        try:
            _run_drission_js(page, f"() => window.scrollTo(0, {next_y})")
        except Exception:
            break
        time.sleep(0.12 if progressed else 0.28)
    drain_packets(page, packet_bodies, packet_order)
    return scan_state(page)


def _ordered_packet_urls(packet_order: list[str], scan_urls: list[str]) -> list[str]:
    packet_set = set(packet_order)
    ordered: list[str] = []
    for url in scan_urls:
        if url in packet_set and url not in ordered:
            ordered.append(url)
    for url in packet_order:
        if url not in ordered:
            ordered.append(url)
    return ordered


def save_packet_images(
    *,
    packet_urls: list[str],
    packet_bodies: dict[str, bytes],
    output_dir: Path,
    source_url: str,
    chapter_number: int,
    session_id: str,
    chapter_total: int,
    set_progress,
) -> list[str]:
    slug, detected_chapter = guess_slug_and_chapter(source_url)
    chapter_label = detected_chapter if detected_chapter is not None else chapter_number
    saved: list[str] = []
    total = len(packet_urls)
    for index, image_url in enumerate(packet_urls, start=1):
        body = packet_bodies.get(image_url)
        if not body or not reader_image_passes_filter(body):
            continue
        if session_id and total > 0 and set_progress is not None:
            set_progress(
                session_id,
                {
                    "phase": "image",
                    "chapter_current": chapter_number,
                    "chapter_total": chapter_total,
                    "image_current": index,
                    "image_total": total,
                    "message": f"Chương {chapter_number}/{chapter_total} — lưu ảnh {index}/{total}",
                    "percent": download_percent_for_image(
                        chapter_number, chapter_total, index, total
                    ),
                },
            )
        extension = Path(urlparse(image_url).path).suffix.lower()
        if extension not in IMG_EXTS:
            extension = ".jpg"
        target_path = output_dir / f"{slug}_c{chapter_label:03d}_{index:03d}{extension}"
        target_path.write_bytes(body)
        saved.append(str(target_path))
    return saved
