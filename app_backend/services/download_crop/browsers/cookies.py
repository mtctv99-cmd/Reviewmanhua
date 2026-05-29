"""Cookie helpers cho Playwright và DrissionPage."""

from __future__ import annotations

import json
import logging
import os
from urllib.parse import urlparse

from app_backend.services.download_crop.browsers.stealth import run_browser_js
from app_backend.services.download_crop.url_utils import (
    cookie_domain_for_netloc,
    is_happymh_mangaread_url,
)

logger = logging.getLogger("MKStudio.DownloadCrop.Browser")


def cookie_header_to_playwright_list(raw: str, *, domain: str) -> list[dict[str, str]]:
    """Parse `Cookie` header thành danh sách dict cho Playwright `add_cookies`."""
    out: list[dict[str, str]] = []
    for segment in (raw or "").split(";"):
        segment = segment.strip()
        if not segment or "=" not in segment:
            continue
        name, value = segment.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name:
            continue
        out.append(
            {
                "name": name,
                "value": value,
                "domain": domain,
                "path": "/",
            }
        )
    return out


def env_cookie_header_for_url(source_url: str) -> str | None:
    """Lấy cookie từ env vars cho HappyMH (fallback khi user không nhập)."""
    if not is_happymh_mangaread_url(source_url):
        return None
    for name in ("MK_STUDIO_HAPPYMH_COOKIE", "HAPPYMH_COOKIE"):
        value = os.getenv(name)
        if value and value.strip():
            return value.strip()
    return None


def apply_browser_cookie_header(
    browser,
    source_url: str,
    cookie_header: str | None,
) -> None:
    """Áp cookie header vào Playwright context."""
    if not cookie_header or not str(cookie_header).strip():
        return
    netloc = urlparse(source_url).netloc.lower()
    if not netloc:
        return
    domain = cookie_domain_for_netloc(netloc)
    raw = str(cookie_header).strip()
    try:
        cookies = cookie_header_to_playwright_list(raw, domain=domain)
    except Exception:
        logger.warning("download_crop:cookie_header_parse_failed")
        return
    if not cookies:
        return
    if isinstance(browser, dict):
        context = browser.get("context")
        if context is not None:
            try:
                context.add_cookies(cookies)
                logger.info(
                    "download_crop:browser_cookie_header_applied engine=%s count=%s",
                    browser.get("engine"),
                    len(cookies),
                )
            except Exception as exc:
                logger.warning("download_crop:playwright_add_cookies_failed error=%s", exc)
                return
    else:
        logger.warning("download_crop:browser_cookie_header_missing_context")


def apply_drission_cookie_header(page, source_url: str, cookie_header: str | None) -> None:
    """Áp cookie header cho DrissionPage qua document.cookie."""
    if not cookie_header:
        return
    parsed = urlparse(source_url)
    domain = parsed.hostname or "m.happymh.com"
    try:
        cookies = cookie_header_to_playwright_list(
            cookie_header,
            domain=domain,
        )
    except Exception as exc:
        logger.warning("download_crop:drission_cookie_parse_failed error=%s", exc)
        return
    if not cookies:
        return
    try:
        page.get(f"{parsed.scheme or 'https'}://{domain}/")
        for cookie in cookies:
            js_cookie = (
                f"{cookie['name']}={cookie['value']}; path=/; domain={domain}; SameSite=Lax"
            )
            page.run_js(f"document.cookie = {json.dumps(js_cookie)}")
        logger.info("download_crop:drission_cookie_header_applied count=%s", len(cookies))
    except Exception as exc:
        logger.warning("download_crop:drission_cookie_apply_failed error=%s", exc)


def reader_image_passes_filter(body: bytes, *, min_width: int = 240, min_height: int = 80) -> bool:
    """Detect ảnh reader hợp lệ (loại banner/icon/svg). Dùng từ image fetcher."""
    from io import BytesIO

    from PIL import Image

    if not body or len(body) < 1024:
        return False
    try:
        with Image.open(BytesIO(body)) as image:
            width, height = image.size
            image_format = str(image.format or "").upper()
    except Exception:
        return False
    if image_format == "SVG":
        return False
    return width >= min_width and height >= min_height


def looks_like_html(body: bytes) -> bool:
    sample = body[:512].lstrip().lower()
    return (
        sample.startswith(b"<!doctype html")
        or sample.startswith(b"<html")
        or sample.startswith(b"<script")
        or b"<head" in sample
        or b"<body" in sample
    )


__all__ = [
    "apply_browser_cookie_header",
    "apply_drission_cookie_header",
    "cookie_header_to_playwright_list",
    "env_cookie_header_for_url",
    "looks_like_html",
    "reader_image_passes_filter",
    "run_browser_js",
]
