"""SiteAdapter protocol — mỗi site có cách lấy ảnh + tìm next chapter riêng."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Protocol


class SiteAdapter(Protocol):
    """Adapter cho từng nguồn truyện. Implement để hỗ trợ site mới."""

    def matches(self, url: str) -> bool:
        """Trả về True nếu adapter này xử lý URL."""
        ...

    def download_chapter(
        self,
        page_or_browser: Any,
        *,
        source_url: str,
        output_dir: Path,
        chapter_number: int,
        chapter_total: int,
        session_id: str,
        headless: bool,
        set_progress: Callable[[str, dict | None], None],
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict:
        """Tải 1 chương — trả dict gồm saved_paths, status, empty_reason, chapter_label, chapter_number."""
        ...

    def find_next_url(self, page_or_browser: Any, current_url: str) -> str | None:
        """Tìm link chương kế tiếp (DOM-based)."""
        ...
