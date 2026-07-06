"""HappyMH state scanner + packet drainer (Drission)."""

from __future__ import annotations

import logging
import time

from app_backend.services.image_workflow.browsers.cookies import reader_image_passes_filter
from app_backend.services.image_workflow.constants import VERIFICATION_TEXT_MARKERS

logger = logging.getLogger("MKStudio.DownloadCrop.HappyMH")


def _run_drission_js(page, script: str):
    """Chạy JS arrow-function trên DrissionPage hoặc Playwright.

    DrissionPage 4.x chỉ coi script bắt đầu bằng `function`/`async` là function;
    arrow-function `() => ...` bị bọc thành `function(){ () => ... }` nên không bao
    giờ thực thi (trả None). Vì vậy với DrissionPage ta gói thành IIFE
    `return (<arrow>)();`. Playwright `evaluate` nhận arrow-function trực tiếp.
    """
    run_js = getattr(page, "run_js", None)
    if callable(run_js):
        try:
            return run_js(f"return ({script.strip()})();")
        except Exception:
            return None
    evaluate = getattr(page, "evaluate", None)
    if callable(evaluate):
        try:
            return evaluate(script)
        except Exception:
            return None
    return None


def detect_happymh_block(page) -> str | None:
    info = _run_drission_js(
        page,
        """
        () => ({
          title: (document.title || '').trim(),
          text: (document.body?.innerText || '').trim().slice(0, 1200),
        })
        """,
    )
    title = str((info or {}).get("title") or "") if isinstance(info, dict) else ""
    text = str((info or {}).get("text") or "") if isinstance(info, dict) else ""
    sample = f"{title}\n{text}".lower()
    for marker in VERIFICATION_TEXT_MARKERS:
        if marker.lower() in sample:
            return (
                "HappyMH đang yêu cầu xác minh Cloudflare. "
                "Hãy mở lại không headless, xác minh/profile/cookie rồi tải lại."
            )
    if "网络错误" in sample or "页面可能已经过期" in sample:
        return (
            "HappyMH đang trả về cảnh báo mạng thay vì ảnh truyện. "
            "Hãy dùng profile/cookie đã xác minh hoặc thử tải lại không headless."
        )
    return None


def scan_state(page) -> dict:
    result = _run_drission_js(
        page,
        r"""
        () => {
          const scans = Array.from(document.querySelectorAll('img[id^="scan"]'))
            .map((img) => {
              const match = String(img.id || '').match(/scan(\d+)/i);
              return {
                id: img.id || '',
                index: match ? parseInt(match[1], 10) : 999999,
                src: img.currentSrc || img.src || img.getAttribute('data-src') || '',
                complete: Boolean(img.complete),
                naturalWidth: Number(img.naturalWidth || 0),
                naturalHeight: Number(img.naturalHeight || 0),
              };
            })
            .filter((item) => item.src && item.src.includes('ruicdn.happymh.com'))
            .sort((a, b) => a.index - b.index);
          return {
            y: Number(window.scrollY || window.pageYOffset || 0),
            innerHeight: Number(window.innerHeight || 800),
            scrollHeight: Number(Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)),
            scans,
            loadedCount: scans.filter((item) => item.complete && item.naturalWidth >= 100 && item.naturalHeight >= 80).length,
          };
        }
        """,
    )
    if isinstance(result, dict):
        return result
    return {"y": 0, "innerHeight": 800, "scrollHeight": 0, "scans": [], "loadedCount": 0}


def drain_packets(page, packet_bodies: dict[str, bytes], packet_order: list[str]) -> int:
    added = 0
    listener = getattr(page, "listen", None)
    wait = getattr(listener, "wait", None) if listener is not None else None
    if not callable(wait):
        return 0
    deadline = time.monotonic() + 0.65
    while time.monotonic() < deadline:
        try:
            packet = wait(timeout=0.2)
        except Exception:
            break
        if not packet:
            break
        try:
            url = str(packet.request.url or "").strip()
            body = packet.response.body if packet.response is not None else None
        except Exception:
            continue
        if "ruicdn.happymh.com" not in url or url in packet_bodies:
            continue
        if not isinstance(body, (bytes, bytearray)):
            continue
        body_bytes = bytes(body)
        if not reader_image_passes_filter(body_bytes):
            continue
        packet_bodies[url] = body_bytes
        packet_order.append(url)
        added += 1
    return added
