"""Browser engines for download tool: Playwright + DrissionPage."""

from app_backend.services.image_workflow.browsers.cookies import (
    apply_browser_cookie_header,
    apply_drission_cookie_header,
    cookie_header_to_playwright_list,
    env_cookie_header_for_url,
    looks_like_html,
    reader_image_passes_filter,
    run_browser_js,
)
from app_backend.services.image_workflow.browsers.drission_engine import (
    DRISSION_AVAILABLE,
    build_drission_page,
    close_drission_page,
)
from app_backend.services.image_workflow.browsers.playwright_engine import (
    PLAYWRIGHT_AVAILABLE,
    build_playwright_browser,
    build_playwright_cdp_browser,
    close_browser_engine,
    ensure_browser_page,
    open_browser_page,
    open_browser_page_with_recovery,
)
from app_backend.services.image_workflow.browsers.profiles import (
    browser_profile_for_url,
    browser_profile_path_for_url,
)
from app_backend.services.image_workflow.browsers.stealth import install_browser_stealth

__all__ = [
    "DRISSION_AVAILABLE",
    "PLAYWRIGHT_AVAILABLE",
    "apply_browser_cookie_header",
    "apply_drission_cookie_header",
    "browser_profile_for_url",
    "browser_profile_path_for_url",
    "build_drission_page",
    "build_playwright_browser",
    "build_playwright_cdp_browser",
    "close_browser_engine",
    "close_drission_page",
    "cookie_header_to_playwright_list",
    "ensure_browser_page",
    "env_cookie_header_for_url",
    "install_browser_stealth",
    "looks_like_html",
    "open_browser_page",
    "open_browser_page_with_recovery",
    "reader_image_passes_filter",
    "run_browser_js",
]
