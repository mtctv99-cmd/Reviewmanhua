"""Generic reader adapter — DOM scan + Playwright fetch fallback."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

from app_backend.services.download_crop.browsers.playwright_engine import (
    open_browser_page_with_recovery,
)
from app_backend.services.download_crop.browsers.stealth import run_browser_js
from app_backend.services.download_crop.constants import IMG_EXTS, NEXT_LABELS
from app_backend.services.download_crop.error_messages import download_percent_for_image
from app_backend.services.download_crop.errors import HumanVerificationRequiredError
from app_backend.services.download_crop.image_fetch import (
    begin_image_capture,
    fetch_image_bytes,
    finish_image_capture,
)
from app_backend.services.download_crop.url_utils import (
    guess_slug_and_chapter,
    is_happymh_mangaread_url,
)
from app_backend.services.download_crop.verification import (
    detect_human_verification,
    wait_for_human_verification_if_needed,
)

logger = logging.getLogger("MKStudio.DownloadCrop.GenericSite")


def nudge_lazy_images(page) -> None:
    """Đẩy data-src/data-original vào src thật để lazy-load chịu render."""
    try:
        run_browser_js(
            page,
            """
            () => {
              function isPlaceholder(value) {
                if (!value || typeof value !== 'string') return true;
                const v = value.trim().toLowerCase();
                return !v || v.startsWith('data:') || v.endsWith('/blank.gif') || v.endsWith('/blank.png');
              }
              for (const node of Array.from(document.querySelectorAll('img'))) {
                const lazy =
                  node.getAttribute('data-src') ||
                  node.getAttribute('data-lazy-src') ||
                  node.getAttribute('data-original') ||
                  node.getAttribute('data-img') ||
                  node.getAttribute('data-imgurl') ||
                  node.getAttribute('data-image') ||
                  node.getAttribute('data-echo') ||
                  node.getAttribute('data-url');
                const currentSrc = node.getAttribute('src') || node.currentSrc || '';
                if (lazy && isPlaceholder(currentSrc)) {
                  node.setAttribute('src', lazy);
                }
                const lazySrcset =
                  node.getAttribute('data-srcset') ||
                  node.getAttribute('data-lazy-srcset') ||
                  node.getAttribute('data-set');
                if (lazySrcset && isPlaceholder(node.getAttribute('srcset') || '')) {
                  node.setAttribute('srcset', lazySrcset);
                }
                try {
                  node.loading = 'eager';
                  node.decoding = 'sync';
                } catch (e) {
                  /* ignore */
                }
              }
            }
            """,
        )
    except Exception:
        logger.debug("download_crop:lazy_image_nudge_failed")


def smart_scroll(page) -> None:
    """Lazy-load: cuộn xuống theo viewport, lặp đến khi trang ngừng cao thêm."""
    run_browser_js(page, "() => window.scrollTo(0, 0)")
    time.sleep(0.12)
    for round_idx in range(12):
        height = int(
            run_browser_js(
                page,
                "() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)",
            )
            or 0
        )
        if height < 8:
            break
        vh = int(run_browser_js(page, "() => window.innerHeight || 800") or 800)
        step = max(380, int(vh * 0.88))
        y_start = (
            0
            if round_idx == 0
            else int(
                run_browser_js(page, "() => window.scrollY || window.pageYOffset || 0") or 0
            )
        )
        y = float(y_start)
        while y < height:
            yy = int(min(y, height))
            run_browser_js(page, f"() => window.scrollTo(0, {yy})")
            time.sleep(0.16)
            y += step
        run_browser_js(page, "() => window.scrollTo(0, document.body.scrollHeight)")
        time.sleep(0.75)
        new_h = int(
            run_browser_js(
                page,
                "() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)",
            )
            or 0
        )
        if new_h <= height + 8:
            break


def collect_reader_debug_info(page) -> dict[str, str | int]:
    try:
        result = run_browser_js(
            page,
            """
            () => ({
              title: (document.title || '').trim(),
              img_count: document.querySelectorAll('img').length,
              script_count: document.scripts.length,
              body_text_sample: (document.body?.innerText || '').trim().slice(0, 280),
            })
            """,
        )
    except Exception:
        return {}
    if isinstance(result, dict):
        return result
    return {}


def happymh_network_warning_sample(page) -> str | None:
    if not is_happymh_mangaread_url(str(getattr(page, "url", "") or "")):
        return None
    info = collect_reader_debug_info(page)
    sample = str(info.get("body_text_sample") or "")
    if "网络错误" in sample or "页面可能已经过期" in sample:
        return sample
    return None


def recover_happymh_network_warning(page) -> bool:
    recovered = False
    for attempt in range(2):
        if not happymh_network_warning_sample(page):
            return recovered
        try:
            logger.info(
                "download_crop:happymh_network_warning_refresh attempt=%s",
                attempt + 1,
            )
            page.reload(wait_until="domcontentloaded", timeout=60_000)
            time.sleep(4.0)
            nudge_lazy_images(page)
            smart_scroll(page)
            recovered = True
        except Exception:
            logger.debug("download_crop:happymh_network_warning_refresh_failed")
            return recovered
    return recovered and not happymh_network_warning_sample(page)
