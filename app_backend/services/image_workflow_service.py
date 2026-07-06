"""Compat shim — DownloadCropService đã được tách sang `download_crop/` package.

File này giữ lại các symbol public mà service_container và tests import cũ tham chiếu.
Logic thật nằm ở `app_backend/services/download_crop/`.
"""

from __future__ import annotations

from app_backend.services.image_workflow.browsers.drission_engine import DRISSION_AVAILABLE
from app_backend.services.image_workflow.browsers.playwright_engine import (
    PLAYWRIGHT_AVAILABLE,
)
from app_backend.services.image_workflow.service import DownloadCropService
from app_backend.services.image_workflow.url_utils import (
    guess_slug_and_chapter,
    increment_chapter_url,
    natural_sort_key,
    utc_now,
)

__all__ = [
    "DRISSION_AVAILABLE",
    "DownloadCropService",
    "PLAYWRIGHT_AVAILABLE",
    "guess_slug_and_chapter",
    "increment_chapter_url",
    "natural_sort_key",
    "utc_now",
]
