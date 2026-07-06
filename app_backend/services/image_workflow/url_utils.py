"""Tiện ích URL/parsing cho download tool."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from app_backend.services.image_workflow.constants import (
    PLAYWRIGHT_CDP_PRIORITY_HOST_MARKERS,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def natural_sort_key(value: str) -> list[int | str]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", value)]


def guess_slug_and_chapter(url: str) -> tuple[str, int | None]:
    parts = [part for part in urlparse(url).path.split("/") if part]
    slug = ""
    chapter = None
    if parts:
        slug = parts[-2] if "chap" in parts[-1].lower() and len(parts) >= 2 else parts[-1]
    match = re.search(r"(?:chap(?:ter)?[-_/]?)" + r"(\d+)", url, re.IGNORECASE)
    if match:
        try:
            chapter = int(match.group(1))
        except Exception:
            chapter = None
    if chapter is None:
        hm = re.search(r"/mangaread/([^/]+)/(\d+)(?:/)?(?:\?|$|#)", url, re.IGNORECASE)
        if hm:
            slug = hm.group(1)
            try:
                chapter = int(hm.group(2))
            except Exception:
                chapter = None
    return (slug or "chapter"), chapter


def increment_chapter_url(url: str, step: int = 1) -> str | None:
    """Tăng số chương trong URL — thử nhiều dạng path (chap, ep, episode, chapter…)."""
    primary = re.compile(r"(?:chap(?:ter)?[-_/]?)" + r"(\d+)", re.IGNORECASE)
    match = primary.search(url)
    if match:
        n = int(match.group(1)) + step
        return primary.sub(lambda item: item.group(0).replace(item.group(1), str(n)), url, count=1)
    extra = [
        re.compile(r"(?:episode|ep)[-_/](\d+)", re.IGNORECASE),
        re.compile(r"(?:/chapter|/chuong)/(\d+)(?=\D|$)", re.IGNORECASE),
        re.compile(r"(?:/ch/)(\d+)(?=\D|$)", re.IGNORECASE),
    ]
    for pat in extra:
        m = pat.search(url)
        if m:
            n = int(m.group(1)) + step
            return pat.sub(lambda item: item.group(0).replace(item.group(1), str(n)), url, count=1)
    return None


def is_happymh_mangaread_url(url: str) -> bool:
    """URL trang đọc HappyMH (mangaread hoặc manga/read/.../id)."""
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if "happymh.com" not in host:
        return False
    path = parsed.path
    if re.search(r"/mangaread/[^/]+/\d+", path, re.IGNORECASE):
        return True
    return bool(re.search(r"/manga/read/[^/]+/[^/]+/\d+", path, re.IGNORECASE))


def prefer_playwright_cdp_for_url(url: str) -> bool:
    host = (urlparse(url).netloc or "").lower()
    return any(marker in host for marker in PLAYWRIGHT_CDP_PRIORITY_HOST_MARKERS)


def cookie_domain_for_netloc(netloc: str) -> str:
    host = (netloc or "").lower().strip()
    if host.startswith("www."):
        host = host[4:]
    parts = [p for p in host.split(".") if p]
    if len(parts) >= 2:
        return "." + ".".join(parts[-2:])
    return host
