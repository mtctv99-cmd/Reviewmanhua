"""Public API của download_crop package.

Module này tái xuất các symbol công khai từ các sub-module để giữ tương thích
với code import cũ (`from app_backend.services.image_workflow_service import ...`).
"""

from __future__ import annotations

from app_backend.services.image_workflow.constants import (
    BLOCKED_URL_PATH_EXTS,
    DESKTOP_USER_AGENT,
    DUPLICATE_HISTORY_LINK_ERROR,
    IMG_EXTS,
    MOBILE_USER_AGENT,
    NEXT_LABELS,
    PLAYWRIGHT_CDP_PRIORITY_HOST_MARKERS,
    STALE_NEXT_URL_ERROR,
    VERIFICATION_TEXT_MARKERS,
)
from app_backend.services.image_workflow.error_messages import (
    download_percent_for_image,
    sanitize_user_error_message,
)
from app_backend.services.image_workflow.errors import HumanVerificationRequiredError
from app_backend.services.image_workflow.url_utils import (
    cookie_domain_for_netloc,
    guess_slug_and_chapter,
    increment_chapter_url,
    is_happymh_mangaread_url,
    natural_sort_key,
    prefer_playwright_cdp_for_url,
    utc_now,
)


def __getattr__(name: str):
    """Lazy-import service to avoid circular imports khi load package."""
    if name == "DownloadCropService":
        from app_backend.services.image_workflow.service import DownloadCropService

        return DownloadCropService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "DownloadCropService",
    "BLOCKED_URL_PATH_EXTS",
    "DESKTOP_USER_AGENT",
    "DUPLICATE_HISTORY_LINK_ERROR",
    "IMG_EXTS",
    "MOBILE_USER_AGENT",
    "NEXT_LABELS",
    "PLAYWRIGHT_CDP_PRIORITY_HOST_MARKERS",
    "STALE_NEXT_URL_ERROR",
    "VERIFICATION_TEXT_MARKERS",
    "HumanVerificationRequiredError",
    "cookie_domain_for_netloc",
    "download_percent_for_image",
    "guess_slug_and_chapter",
    "increment_chapter_url",
    "is_happymh_mangaread_url",
    "natural_sort_key",
    "prefer_playwright_cdp_for_url",
    "sanitize_user_error_message",
    "utc_now",
]
