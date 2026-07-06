"""Stealth injection và browser JS evaluation helpers."""

from __future__ import annotations

import json
import logging

logger = logging.getLogger("MKStudio.DownloadCrop.Browser")


def install_browser_stealth(page, *, platform: str) -> None:
    """Inject script ngay trước khi page tải để ẩn dấu hiệu automation."""
    script = """
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
    Object.defineProperty(navigator, 'platform', { get: () => %s });
    Object.defineProperty(navigator, 'language', { get: () => 'vi-VN' });
    Object.defineProperty(navigator, 'languages', {
      get: () => ['vi-VN', 'vi', 'en-US', 'en'],
    });
    Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
    window.chrome = window.chrome || { runtime: {} };
    const originalQuery = navigator.permissions && navigator.permissions.query;
    if (originalQuery) {
      navigator.permissions.query = (parameters) => (
        parameters && parameters.name === 'notifications'
          ? Promise.resolve({ state: Notification.permission })
          : originalQuery(parameters)
      );
    }
    """ % json.dumps(platform)
    try:
        if hasattr(page, "run_cdp"):
            page.run_cdp("Page.addScriptToEvaluateOnNewDocument", source=script)
        elif hasattr(page, "add_init_script"):
            page.add_init_script(script=script)
        else:
            raise AttributeError("browser_page_missing_stealth_api")
    except Exception:
        logger.debug("download_crop:stealth_injection_failed")


def run_browser_js(page, script: str):
    """Eval JS trong page — hỗ trợ cả Playwright (`evaluate`) và DrissionPage (`run_js_loaded`)."""
    if hasattr(page, "run_js_loaded"):
        return page.run_js_loaded(f"return ({script})();")
    if hasattr(page, "evaluate"):
        return page.evaluate(script)
    raise AttributeError("browser_page_missing_js_api")
