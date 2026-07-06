"""DrissionPage engine cho HappyMH (Cloudflare bypass)."""

from __future__ import annotations

import logging
from pathlib import Path

from app_backend.services.image_workflow.browsers.cookies import apply_drission_cookie_header
from app_backend.services.image_workflow.browsers.profiles import (
    browser_profile_path_for_url,
)
from app_backend.services.image_workflow.constants import MOBILE_USER_AGENT

logger = logging.getLogger("MKStudio.DownloadCrop.Drission")

try:
    from DrissionPage import ChromiumOptions, ChromiumPage

    DRISSION_AVAILABLE = True
except Exception:
    ChromiumOptions = None  # type: ignore[assignment]
    ChromiumPage = None  # type: ignore[assignment]
    DRISSION_AVAILABLE = False


def build_drission_page(
    *,
    source_url: str,
    headless: bool,
    profiles_root: Path,
    browser_cookie_header: str | None = None,
):
    if not DRISSION_AVAILABLE or ChromiumOptions is None or ChromiumPage is None:
        raise ValueError(
            "Thiếu dependency `DrissionPage`. Hãy cài `pip install DrissionPage` rồi tải lại HappyMH."
        )

    profile_root = browser_profile_path_for_url(source_url, base_dir=profiles_root) / "drission"
    profile_root.mkdir(parents=True, exist_ok=True)
    options = ChromiumOptions()
    try:
        options.set_user_data_path(str(profile_root))
    except Exception:
        logger.debug("download_crop:drission_profile_failed path=%s", profile_root)
    for arg in (
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-blink-features=AutomationControlled",
        "--lang=zh-CN,zh;q=0.9,vi;q=0.8,en;q=0.7",
        f"--user-agent={MOBILE_USER_AGENT}",
    ):
        try:
            options.set_argument(arg)
        except Exception:
            logger.debug("download_crop:drission_arg_failed arg=%s", arg)
    if headless:
        try:
            options.headless(True)
        except Exception:
            logger.debug("download_crop:drission_headless_failed")

    page = ChromiumPage(options)
    apply_drission_cookie_header(
        page,
        source_url,
        browser_cookie_header,
    )
    return page


def close_drission_page(page) -> None:
    for method_name in ("quit", "close"):
        method = getattr(page, method_name, None)
        if not callable(method):
            continue
        try:
            method()
            return
        except Exception:
            logger.debug("download_crop:drission_close_failed method=%s", method_name)
