"""Site adapters cho download tool."""

from app_backend.services.download_crop.sites._collect_urls import collect_image_urls
from app_backend.services.download_crop.sites._find_next import find_next_chapter_url
from app_backend.services.download_crop.sites.base import SiteAdapter
from app_backend.services.download_crop.sites.generic import (
    collect_reader_debug_info,
    happymh_network_warning_sample,
    nudge_lazy_images,
    recover_happymh_network_warning,
    smart_scroll,
)
from app_backend.services.download_crop.sites.happymh import (
    download_happymh_chapter,
    matches_happymh,
)

__all__ = [
    "SiteAdapter",
    "collect_image_urls",
    "collect_reader_debug_info",
    "download_happymh_chapter",
    "find_next_chapter_url",
    "happymh_network_warning_sample",
    "matches_happymh",
    "nudge_lazy_images",
    "recover_happymh_network_warning",
    "smart_scroll",
]
