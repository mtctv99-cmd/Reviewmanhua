from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import uuid4

from app_backend.bootstrap import CONFIG

DUPLICATE_HISTORY_LINK_ERROR = (
    "Chương/link này đã có trong lịch sử tải. Hãy chọn tải tiếp hoặc cập nhật link."
)
STALE_NEXT_URL_ERROR = (
    "Chap tiếp theo đã có trong lịch sử tải. Hãy cập nhật link để tránh tải trùng."
)


class DownloadSeriesService:
    def __init__(self) -> None:
        self._db_dir = CONFIG.workspace_root / "data" / "download_series"
        self._db_dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self._db_dir / "download_series.db"
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS download_series (
                    series_id TEXT PRIMARY KEY,
                    series_name TEXT NOT NULL,
                    seed_url TEXT NOT NULL,
                    next_url TEXT,
                    last_source_url TEXT,
                    last_chapter_label TEXT,
                    last_chapter_number INTEGER,
                    status TEXT NOT NULL,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_accessed_at TEXT
                )
                """)
            try:
                conn.execute(
                    "ALTER TABLE download_series ADD COLUMN last_accessed_at TEXT"
                )
            except sqlite3.OperationalError:
                pass
            conn.execute("""
                CREATE TABLE IF NOT EXISTS download_series_chapters (
                    entry_id TEXT PRIMARY KEY,
                    series_id TEXT NOT NULL,
                    chapter_label TEXT NOT NULL,
                    chapter_number INTEGER,
                    source_url TEXT NOT NULL,
                    session_id TEXT,
                    image_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(series_id, source_url)
                )
                """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_download_series_updated_at
                ON download_series(updated_at DESC)
                """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_download_series_chapters_series
                ON download_series_chapters(series_id, created_at DESC)
                """)

    @staticmethod
    def _utc_now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _normalize_name(name: str) -> str:
        normalized = (name or "").strip()
        if not normalized:
            raise ValueError("Nhập tên truyện.")
        return normalized

    @staticmethod
    def _normalize_url(source_url: str) -> str:
        normalized = (source_url or "").strip()
        if not normalized:
            raise ValueError("Nhập link chương.")
        return normalized

    @staticmethod
    def _sanitize_error_message(message: str) -> str:
        normalized = (message or "").strip()
        if not normalized:
            return ""
        lowered = normalized.lower()
        if (
            "javascript running error" in lowered
            or "referenceerror" in lowered
            or "collectfromscripttext" in lowered
        ):
            return (
                "Tool đọc trang chương đang lỗi nội bộ khi phân tích ảnh. "
                "Hãy mở lại app rồi tải lại. Nếu vẫn còn, hãy cập nhật link chap hiện tại."
            )
        if (
            "target page, context or browser has been closed" in lowered
            or "targetclosederror" in lowered
        ):
            return (
                "Trình duyệt tải chap vừa bị đóng hoặc tự làm mới tab. "
                "Hãy bấm tải lại để tool mở lại chap hiện tại."
            )
        if (
            "verify you are human" in lowered
            or "captcha" in lowered
            or "turnstile" in lowered
            or "recaptcha" in lowered
            or "hcaptcha" in lowered
        ):
            return (
                "Trang nguồn đang yêu cầu xác nhận bạn là người. "
                "Hãy tắt headless, xác nhận trong trình duyệt rồi tải lại."
            )
        if "không có ảnh hợp lệ" in lowered or "không tìm thấy ảnh nào sau khi tải" in lowered:
            return "Chương vừa tải không có ảnh hợp lệ, hãy kiểm tra lại link nguồn."
        return normalized

    @staticmethod
    def _has_chapter_url_with_conn(
        conn: sqlite3.Connection,
        series_id: str,
        source_url: str,
    ) -> bool:
        row = conn.execute(
            """
            SELECT 1
            FROM download_series_chapters
            WHERE series_id = ? AND source_url = ?
            LIMIT 1
            """,
            (series_id, source_url),
        ).fetchone()
        return row is not None

    def _series_from_row(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        next_url = str(row["next_url"] or "").strip()
        status = str(row["status"] or "ready")
        last_error = str(row["last_error"] or "")
        if (
            next_url
            and status == "ready"
            and self._has_chapter_url_with_conn(conn, str(row["series_id"]), next_url)
        ):
            status = "needs_link_update"
            last_error = STALE_NEXT_URL_ERROR
        return {
            "id": row["series_id"],
            "name": row["series_name"],
            "seed_url": row["seed_url"],
            "next_url": next_url,
            "last_source_url": row["last_source_url"] or "",
            "last_chapter_label": row["last_chapter_label"] or "",
            "last_chapter_number": row["last_chapter_number"],
            "status": status,
            "last_error": DownloadSeriesService._sanitize_error_message(last_error),
            "chapter_count": int(row["chapter_count"] or 0),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_accessed_at": row["last_accessed_at"] if "last_accessed_at" in row.keys() else None,
        }

    @staticmethod
    def _chapter_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["entry_id"],
            "series_id": row["series_id"],
            "chapter_label": row["chapter_label"],
            "chapter_number": row["chapter_number"],
            "source_url": row["source_url"],
            "session_id": row["session_id"] or "",
            "image_count": int(row["image_count"] or 0),
            "status": row["status"],
            "created_at": row["created_at"],
        }

    def list_series(self) -> list[dict[str, Any]]:
        with self._get_conn() as conn:
            rows = conn.execute("""
                SELECT
                    s.*,
                    (
                        SELECT COUNT(*)
                        FROM download_series_chapters c
                        WHERE c.series_id = s.series_id
                    ) AS chapter_count
                FROM download_series s
                ORDER BY datetime(COALESCE(s.last_accessed_at, s.updated_at)) DESC,
                         s.series_name COLLATE NOCASE ASC
                """).fetchall()
            return [self._series_from_row(conn, row) for row in rows]

    def touch_series(self, series_id: str) -> dict[str, Any]:
        """Cập nhật last_accessed_at để series nổi lên đầu danh sách MRU."""
        now = self._utc_now()
        with self._get_conn() as conn:
            cursor = conn.execute(
                "UPDATE download_series SET last_accessed_at = ? WHERE series_id = ?",
                (now, series_id),
            )
            if cursor.rowcount == 0:
                raise ValueError("Không tìm thấy truyện đã lưu.")
        return self.get_series(series_id)

    def get_series(self, series_id: str) -> dict[str, Any]:
        with self._get_conn() as conn:
            row = conn.execute(
                """
                SELECT
                    s.*,
                    (
                        SELECT COUNT(*)
                        FROM download_series_chapters c
                        WHERE c.series_id = s.series_id
                    ) AS chapter_count
                FROM download_series s
                WHERE s.series_id = ?
                """,
                (series_id,),
            ).fetchone()
            if row is None:
                raise ValueError("Không tìm thấy truyện đã lưu.")
            return self._series_from_row(conn, row)

    def create_series(self, name: str, source_url: str) -> dict[str, Any]:
        normalized_name = self._normalize_name(name)
        normalized_url = self._normalize_url(source_url)
        now = self._utc_now()
        series_id = f"download_series_{uuid4().hex}"
        with self._get_conn() as conn:
            conn.execute(
                """
                INSERT INTO download_series (
                    series_id,
                    series_name,
                    seed_url,
                    next_url,
                    last_source_url,
                    last_chapter_label,
                    last_chapter_number,
                    status,
                    last_error,
                    created_at,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    series_id,
                    normalized_name,
                    normalized_url,
                    normalized_url,
                    None,
                    None,
                    None,
                    "ready",
                    None,
                    now,
                    now,
                ),
            )
        return self.get_series(series_id)

    def update_series_link(self, series_id: str, source_url: str) -> dict[str, Any]:
        normalized_url = self._normalize_url(source_url)
        if self.has_chapter_url(series_id, normalized_url):
            self.mark_needs_link_update(
                series_id,
                STALE_NEXT_URL_ERROR,
                next_url=normalized_url,
            )
            raise ValueError(DUPLICATE_HISTORY_LINK_ERROR)
        now = self._utc_now()
        with self._get_conn() as conn:
            cursor = conn.execute(
                """
                UPDATE download_series
                SET
                    seed_url = ?,
                    next_url = ?,
                    status = ?,
                    last_error = NULL,
                    updated_at = ?
                WHERE series_id = ?
                """,
                (normalized_url, normalized_url, "ready", now, series_id),
            )
        if cursor.rowcount <= 0:
            raise ValueError("Không tìm thấy truyện đã lưu.")
        return self.get_series(series_id)

    def delete_series(self, series_id: str) -> dict[str, Any]:
        series = self.get_series(series_id)
        with self._get_conn() as conn:
            conn.execute(
                """
                DELETE FROM download_series_chapters
                WHERE series_id = ?
                """,
                (series_id,),
            )
            cursor = conn.execute(
                """
                DELETE FROM download_series
                WHERE series_id = ?
                """,
                (series_id,),
            )
        if cursor.rowcount <= 0:
            raise ValueError("Không tìm thấy truyện đã lưu.")
        return series

    def list_chapters(self, series_id: str) -> list[dict[str, Any]]:
        self.get_series(series_id)
        with self._get_conn() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM download_series_chapters
                WHERE series_id = ?
                ORDER BY
                    CASE WHEN chapter_number IS NULL THEN 1 ELSE 0 END ASC,
                    chapter_number DESC,
                    datetime(created_at) DESC
                """,
                (series_id,),
            ).fetchall()
        return [self._chapter_from_row(row) for row in rows]

    def has_chapter_url(self, series_id: str, source_url: str) -> bool:
        normalized_url = self._normalize_url(source_url)
        with self._get_conn() as conn:
            return self._has_chapter_url_with_conn(conn, series_id, normalized_url)

    def _mark_needs_link_update_with_conn(
        self,
        conn: sqlite3.Connection,
        series_id: str,
        message: str,
        *,
        next_url: Optional[str] = None,
        updated_at: Optional[str] = None,
    ) -> None:
        cursor = conn.execute(
            """
            UPDATE download_series
            SET
                next_url = COALESCE(?, next_url),
                status = ?,
                last_error = ?,
                updated_at = ?
            WHERE series_id = ?
            """,
            (
                next_url,
                "needs_link_update",
                self._sanitize_error_message(message) or STALE_NEXT_URL_ERROR,
                updated_at or self._utc_now(),
                series_id,
            ),
        )
        if cursor.rowcount <= 0:
            raise ValueError("Không tìm thấy truyện đã lưu.")

    def mark_needs_link_update(
        self,
        series_id: str,
        message: str,
        *,
        next_url: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._get_conn() as conn:
            self._mark_needs_link_update_with_conn(conn, series_id, message, next_url=next_url)
        return self.get_series(series_id)

    def mark_error(self, series_id: str, message: str) -> dict[str, Any]:
        now = self._utc_now()
        friendly_message = self._sanitize_error_message(message)
        with self._get_conn() as conn:
            cursor = conn.execute(
                """
                UPDATE download_series
                SET status = ?, last_error = ?, updated_at = ?
                WHERE series_id = ?
                """,
                ("error", friendly_message or "Lỗi tải chương.", now, series_id),
            )
        if cursor.rowcount <= 0:
            raise ValueError("Không tìm thấy truyện đã lưu.")
        return self.get_series(series_id)

    def register_download_batch(
        self,
        series_id: str,
        *,
        session_id: str,
        chapters: list[dict[str, Any]],
        next_url: Optional[str],
        status_reason: Optional[str] = None,
    ) -> dict[str, Any]:
        if not chapters:
            raise ValueError("Không có chương nào để lưu vào lịch sử tải.")

        series = self.get_series(series_id)
        normalized_chapters: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for chapter in chapters:
            source_url = self._normalize_url(str(chapter.get("source_url") or ""))
            if source_url in seen_urls:
                continue
            seen_urls.add(source_url)
            normalized_chapters.append(
                {
                    "chapter_label": str(chapter.get("chapter_label") or ""),
                    "chapter_number": chapter.get("chapter_number"),
                    "source_url": source_url,
                    "image_count": int(chapter.get("image_count") or 0),
                    "status": str(chapter.get("status") or "downloaded"),
                }
            )
        if not normalized_chapters:
            raise ValueError("Không có chương hợp lệ để lưu vào lịch sử tải.")

        next_link = (next_url or "").strip()
        final_status = "ready" if next_link else "needs_link_update"
        final_error = None
        if not next_link:
            final_error = self._sanitize_error_message(status_reason or "")
            if not final_error:
                final_error = "Cần cập nhật link chương tiếp theo."
        now = self._utc_now()

        with self._get_conn() as conn:
            existing_urls: set[str] = set()
            if normalized_chapters:
                placeholders = ", ".join("?" for _ in normalized_chapters)
                rows = conn.execute(
                    f"""
                    SELECT source_url
                    FROM download_series_chapters
                    WHERE series_id = ? AND source_url IN ({placeholders})
                    """,
                    [series_id, *[chapter["source_url"] for chapter in normalized_chapters]],
                ).fetchall()
                existing_urls = {str(row["source_url"]) for row in rows}

            chapters_to_insert = [
                chapter
                for chapter in normalized_chapters
                if chapter["source_url"] not in existing_urls
            ]
            if not chapters_to_insert:
                raise ValueError("Các chương vừa tải đã có trong lịch sử tải.")

            for chapter in chapters_to_insert:
                conn.execute(
                    """
                    INSERT INTO download_series_chapters (
                        entry_id,
                        series_id,
                        chapter_label,
                        chapter_number,
                        source_url,
                        session_id,
                        image_count,
                        status,
                        created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"download_series_chapter_{uuid4().hex}",
                        series_id,
                        chapter["chapter_label"],
                        chapter["chapter_number"],
                        chapter["source_url"],
                        session_id,
                        chapter["image_count"],
                        chapter["status"],
                        now,
                    ),
                )
            duplicate_next_link = bool(next_link) and self._has_chapter_url_with_conn(
                conn,
                series_id,
                next_link,
            )
            if duplicate_next_link:
                final_status = "needs_link_update"
                final_error = STALE_NEXT_URL_ERROR
            last_chapter = chapters_to_insert[-1]
            conn.execute(
                """
                UPDATE download_series
                SET
                    next_url = ?,
                    last_source_url = ?,
                    last_chapter_label = ?,
                    last_chapter_number = ?,
                    status = ?,
                    last_error = ?,
                    updated_at = ?
                WHERE series_id = ?
                """,
                (
                    next_link,
                    self._normalize_url(str(last_chapter.get("source_url") or series["next_url"])),
                    str(last_chapter.get("chapter_label") or ""),
                    last_chapter.get("chapter_number"),
                    final_status,
                    final_error,
                    now,
                    series_id,
                ),
            )
        return self.get_series(series_id)
