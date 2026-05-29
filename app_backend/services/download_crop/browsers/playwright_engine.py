"""Playwright engine: bundled chromium + Chrome/Edge CDP fallback."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from app_backend.services.download_crop.browsers.profiles import (
    browser_port_for_url,
    browser_profile_for_url,
    browser_profile_path_for_url,
    find_windows_browser_executable,
    wait_for_debug_port,
)
from app_backend.services.download_crop.browsers.stealth import install_browser_stealth
from app_backend.services.download_crop.constants import (
    CHROMIUM_AUTOMATION_STABILITY_ARGS,
)
from app_backend.services.download_crop.url_utils import prefer_playwright_cdp_for_url

logger = logging.getLogger("MKStudio.DownloadCrop.Playwright")

try:
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_AVAILABLE = True
except Exception:
    PLAYWRIGHT_AVAILABLE = False
    sync_playwright = None  # type: ignore[assignment]


def _ensure_playwright() -> None:
    if not PLAYWRIGHT_AVAILABLE:
        raise ValueError(
            "Thiếu dependency `playwright`. Hãy cài `pip install playwright` "
            "rồi chạy `python -m playwright install chromium`."
        )


def build_playwright_cdp_browser(
    *,
    source_url: str,
    headless: bool,
    browser_name: str,
    profiles_root: Path,
):
    """Khởi động Chrome/Edge cài sẵn rồi attach CDP."""
    _ensure_playwright()

    executable = find_windows_browser_executable(browser_name)
    if executable is None:
        raise ValueError(f"Không tìm thấy {browser_name} trên máy.")

    profile = browser_profile_for_url(source_url)
    profile_path = browser_profile_path_for_url(source_url, base_dir=profiles_root) / f"{browser_name}-cdp"
    profile_path.mkdir(parents=True, exist_ok=True)

    viewport = profile["viewport"]
    port = browser_port_for_url(f"{source_url}::{browser_name}::cdp")
    launch_args = [
        str(executable),
        f"--remote-debugging-port={port}",
        f"--user-data-dir={profile_path}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=IsolateOrigins,site-per-process",
        f"--window-size={viewport['width']},{viewport['height']}",
        "--lang=vi-VN",
        *CHROMIUM_AUTOMATION_STABILITY_ARGS,
        "about:blank",
    ]
    if headless:
        launch_args.insert(-1, "--headless=new")

    browser_process = subprocess.Popen(
        launch_args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if not wait_for_debug_port(port):
        try:
            browser_process.terminate()
        except Exception:
            pass
        raise ValueError(f"{browser_name} không mở cổng debug kịp thời.")

    playwright_driver = None
    browser = None
    try:
        playwright_driver = sync_playwright().start()
        browser = playwright_driver.chromium.connect_over_cdp(
            f"http://127.0.0.1:{port}",
            timeout=30_000,
        )
        if not browser.contexts:
            raise RuntimeError("playwright_cdp_missing_context")
        context = browser.contexts[0]
        try:
            context.set_extra_http_headers(
                {"Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7"}
            )
        except Exception:
            logger.debug("download_crop:playwright_cdp_headers_failed")
        page = context.pages[0] if context.pages else context.new_page()
        try:
            page.set_viewport_size(viewport)
        except Exception:
            logger.debug("download_crop:playwright_cdp_viewport_failed")
        install_browser_stealth(page, platform=str(profile["platform"]))
        logger.info(
            "download_crop:playwright_cdp_attached browser=%s url=%s",
            browser_name,
            source_url,
        )
        return {
            "engine": "playwright_cdp",
            "driver": playwright_driver,
            "browser": browser,
            "context": context,
            "process": browser_process,
            "browser_name": browser_name,
        }, page
    except Exception as exc:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
        if playwright_driver is not None:
            try:
                playwright_driver.stop()
            except Exception:
                pass
        try:
            browser_process.terminate()
        except Exception:
            pass
        raise ValueError(
            f"Không bám được vào {browser_name} qua CDP. "
            "Hãy kiểm tra lại browser trên máy rồi thử lại."
        ) from exc


def build_playwright_browser(
    *,
    source_url: str,
    headless: bool,
    profiles_root: Path,
):
    """Khởi động Playwright với fallback chain: chrome → msedge → bundled chromium."""
    _ensure_playwright()

    if prefer_playwright_cdp_for_url(source_url):
        for browser_name in ("chrome", "msedge"):
            try:
                return build_playwright_cdp_browser(
                    source_url=source_url,
                    headless=headless,
                    browser_name=browser_name,
                    profiles_root=profiles_root,
                )
            except Exception as exc:
                logger.debug(
                    "download_crop:playwright_cdp_candidate_failed browser=%s error=%s",
                    browser_name,
                    exc,
                )

    profile = browser_profile_for_url(source_url)
    profile_path = browser_profile_path_for_url(source_url, base_dir=profiles_root) / "playwright"
    profile_path.mkdir(parents=True, exist_ok=True)

    viewport = profile["viewport"]
    playwright_driver = None
    launch_errors: list[str] = []
    try:
        playwright_driver = sync_playwright().start()
        launch_candidates = ["chrome", "msedge", None]
        context = None
        selected_channel = "bundled"
        for channel in launch_candidates:
            launch_kwargs = {
                "user_data_dir": str(profile_path),
                "headless": headless,
                "viewport": viewport,
                "user_agent": str(profile["user_agent"]),
                "locale": "vi-VN",
                "device_scale_factor": float(profile.get("device_scale_factor") or 1),
                "is_mobile": bool(profile.get("is_mobile")),
                "has_touch": bool(profile.get("has_touch")),
                "extra_http_headers": {
                    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7"
                },
                "ignore_default_args": ["--enable-automation"],
                "args": [
                    "--disable-dev-shm-usage",
                    "--disable-features=IsolateOrigins,site-per-process",
                    "--no-default-browser-check",
                    f"--window-size={viewport['width']},{viewport['height']}",
                    "--lang=vi-VN",
                    *CHROMIUM_AUTOMATION_STABILITY_ARGS,
                ],
            }
            if channel:
                launch_kwargs["channel"] = channel
            try:
                context = playwright_driver.chromium.launch_persistent_context(**launch_kwargs)
                selected_channel = channel or "bundled"
                break
            except Exception as launch_exc:
                launch_errors.append(f"{channel or 'bundled'}: {launch_exc}")
                logger.debug(
                    "download_crop:playwright_channel_failed channel=%s error=%s",
                    channel or "bundled",
                    launch_exc,
                )
        if context is None:
            raise RuntimeError("; ".join(launch_errors) or "playwright_launch_failed")
        logger.info(
            "download_crop:playwright_channel_selected channel=%s url=%s",
            selected_channel,
            source_url,
        )
    except Exception as exc:
        if playwright_driver is not None:
            try:
                playwright_driver.stop()
            except Exception:
                logger.debug("download_crop:playwright_driver_stop_failed")
        raise ValueError(
            "Không khởi động được Playwright Chromium. "
            "Hãy chạy `python -m playwright install chromium` rồi thử lại."
        ) from exc
    context.set_default_navigation_timeout(60_000)
    context.set_default_timeout(30_000)
    page = context.pages[0] if context.pages else context.new_page()
    install_browser_stealth(page, platform=str(profile["platform"]))
    return {"engine": "playwright", "driver": playwright_driver, "context": context}, page


def close_browser_engine(browser) -> None:
    if not isinstance(browser, dict):
        return

    context = browser.get("context")
    driver = browser.get("driver")
    remote_browser = browser.get("browser")
    process = browser.get("process")
    try:
        if context is not None:
            context.close()
    except Exception:
        logger.debug("download_crop:playwright_context_close_failed")
    try:
        if remote_browser is not None:
            remote_browser.close()
    except Exception:
        logger.debug("download_crop:playwright_browser_close_failed")
    try:
        if driver is not None:
            driver.stop()
    except Exception:
        logger.debug("download_crop:playwright_driver_stop_failed")
    try:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
    except Exception:
        logger.debug("download_crop:playwright_process_terminate_failed")


def open_browser_page(page, url: str):
    page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    try:
        page.wait_for_load_state("networkidle", timeout=4_000)
    except Exception:
        logger.debug("download_crop:playwright_networkidle_timeout url=%s", url)
    return page


def ensure_browser_page(browser, page, *, source_url: str):
    try:
        if not page.is_closed():
            return page
    except Exception:
        logger.debug("download_crop:page_is_closed_check_failed")
    if not isinstance(browser, dict):
        return page

    context = browser.get("context")
    if context is None:
        return page

    try:
        candidates = [candidate for candidate in context.pages if not candidate.is_closed()]
    except Exception:
        candidates = []
    active_page = candidates[-1] if candidates else None
    if active_page is None:
        active_page = context.new_page()
        install_browser_stealth(
            active_page,
            platform=str(browser_profile_for_url(source_url)["platform"]),
        )
    return active_page


def open_browser_page_with_recovery(browser, page, url: str):
    active_page = ensure_browser_page(browser, page, source_url=url)
    for attempt in range(2):
        try:
            return open_browser_page(active_page, url)
        except Exception as exc:
            message = str(exc).lower()
            if "target page, context or browser has been closed" not in message:
                raise
            logger.warning(
                "download_crop:page_recover_after_close url=%s attempt=%s",
                url,
                attempt + 1,
            )
            active_page = ensure_browser_page(browser, active_page, source_url=url)
    return open_browser_page(active_page, url)
