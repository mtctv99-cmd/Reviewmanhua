from __future__ import annotations

import json
import logging
import multiprocessing
import os
import re
import shutil
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from hashlib import sha1
from io import BytesIO
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFilter

from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.bootstrap import CONFIG
from app_backend.core.settings import Settings
from app_backend.services.crop_ai_suggest import (
    _compute_image_signature,
    compute_row_means_gray,
    detect_suspicious_sections,
    enforce_section_constraints,
    find_whitespace_cut_ys,
    get_adaptive_batch_size,
    record_user_feedback,
    suggest_excluded_via_vision,
)
from app_backend.services.download_series_service import DownloadSeriesService
from app_backend.services.project_service import ProjectService

try:
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_AVAILABLE = True
except Exception:  # noqa: BLE001
    PLAYWRIGHT_AVAILABLE = False
    sync_playwright = None

try:
    from DrissionPage import ChromiumOptions, ChromiumPage

    DRISSION_AVAILABLE = True
except Exception:  # noqa: BLE001
    ChromiumOptions = None
    ChromiumPage = None
    DRISSION_AVAILABLE = False

IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")
# URL kh├┤ng c├│ ─æu├┤i trong path (CDN, query) vß║½n c├│ thß╗â l├á ß║únh ΓÇö chß╗ë chß║╖n ─æu├┤i r├╡ r├áng kh├┤ng phß║úi ß║únh.
BLOCKED_URL_PATH_EXTS = (".html", ".htm", ".js", ".css", ".json", ".svg", ".ico", ".woff", ".woff2")
EDGE_DARK_PIXEL_THRESHOLD = 20
EDGE_DARK_COVERAGE_THRESHOLD = 0.90  # 0.95 → 0.90 (cho phép 10% pixels sáng)
EDGE_MAX_TRIM_ROWS = 12  # 8 → 12 (xử lý viền dày hơn)
EDGE_MIN_RETAINED_HEIGHT = 32
# Chuỗi UTF-8 (tránh mojibake): nút reader Trung/Nhật/Hàn + tiếng Anh/Việt
NEXT_LABELS = (
    "\u4e0b\u4e00\u7ae0",  # 下一章
    "\u4e0b\u4e00\u8bdd",  # 下一话
    "\u4e0b\u4e00\u8282",  # 下一节
    "\u4e0b\u4e00\u9875",  # 下一页
    "\u6b21\u306e",  # 次の
    "\u6b21\u3078",  # 次へ
    "\ub2e4\uc74c",  # 다음
    "\ub2e4\uc74c\ud654",  # 다음화
    "\ub2e4\uc74c\ud3b8",  # 다음편
    "next",
    "next chapter",
    "next ch",
    "chap tiep",
    "chương tiếp",
    "chuong tiep",
    "chương sau",
    "chapter tiếp",
)
PLAYWRIGHT_CDP_PRIORITY_HOST_MARKERS = ("happymh.com",)
VERIFICATION_TEXT_MARKERS = (
    "verify you are human",
    "verification required",
    "are you human",
    "i am human",
    "security check",
    "captcha",
    "cloudflare",
    "turnstile",
    "recaptcha",
    "hcaptcha",
    # Trung: 人机验证 / 人机验证中 (Cloudflare, HappyMH…)
    "\u4eba\u673a\u9a8c\u8bc1",
    "\u4eba\u673a\u9a8c\u8bc1\u4e2d",
    # Việt (Turnstile UI)
    "xác minh bạn là con người",
    "đang kiểm tra trình duyệt",
    # Tab Cloudflare thường là «Chờ một chút…» / Just a moment
    "chờ một chút",
    "just a moment",
    "checking your browser",
)
DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
MOBILE_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36"
)

# Giảm popup «Khôi phục trang» / session crashed khi mở profile riêng (Edge/CDP).
_CHROMIUM_AUTOMATION_STABILITY_ARGS: tuple[str, ...] = (
    "--disable-infobars",
    "--disable-session-crashed-bubble",
)


class HumanVerificationRequiredError(RuntimeError):
    pass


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
        except Exception:  # noqa: BLE001
            chapter = None
    if chapter is None:
        hm = re.search(r"/mangaread/([^/]+)/(\d+)(?:/)?(?:\?|$|#)", url, re.IGNORECASE)
        if hm:
            slug = hm.group(1)
            try:
                chapter = int(hm.group(2))
            except Exception:  # noqa: BLE001
                chapter = None
    return (slug or "chapter"), chapter


def increment_chapter_url(url: str, step: int = 1) -> str | None:
    """T─âng sß╗æ ch╞░╞íng trong URL ΓÇö thß╗¡ nhiß╗üu dß║íng path (chap, ep, episode, chapterΓÇª)."""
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
    # HappyMH: id cuối path không tuần tự — không đoán bằng +1 (dùng DOM / _happymh_find_next_reader_url)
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


class DownloadCropService:
    def __init__(
        self,
        project_service: ProjectService,
        download_series_service: DownloadSeriesService | None = None,
    ) -> None:
        self._logger = logging.getLogger("MKStudio.DownloadCropService")
        self._project_service = project_service
        self._download_series_service = download_series_service or DownloadSeriesService()
        self._base_dir = CONFIG.workspace_root / "data" / "tool_sessions" / "download_crop"
        self._browser_profiles_dir = self._base_dir / "browser_profiles"
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._browser_profiles_dir.mkdir(parents=True, exist_ok=True)

    def _session_dir(self, session_id: str) -> Path:
        return self._base_dir / session_id

    def _session_file(self, session_id: str) -> Path:
        return self._session_dir(session_id) / "session.json"

    def _read_session(self, session_id: str) -> dict:
        path = self._session_file(session_id)
        if not path.exists():
            raise ValueError("download_crop_session_not_found")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            self._logger.error(
                "Corrupt session file %s: %s. Attempting recovery...",
                path,
                e,
            )
            # Thử đọc backup nếu có
            backup = path.with_suffix(".json.backup")
            if backup.exists():
                try:
                    return json.loads(backup.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    pass
            raise ValueError("download_crop_session_corrupted") from e

    def _write_session(self, session_id: str, payload: dict) -> dict:
        session_dir = self._session_dir(session_id)
        session_dir.mkdir(parents=True, exist_ok=True)
        payload["updated_at"] = utc_now()

        # Atomic write: backup → ghi vào file tạm → rename để tránh corrupt
        session_file = self._session_file(session_id)
        backup_file = session_file.with_suffix(".json.backup")
        temp_file = session_file.with_suffix(".json.tmp")

        try:
            # Backup file hiện tại nếu tồn tại
            if session_file.exists():
                try:
                    session_file.replace(backup_file)
                except Exception:
                    pass  # Ignore backup errors

            # Ghi vào file tạm
            temp_file.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            # Rename atomic
            temp_file.replace(session_file)
        finally:
            # Cleanup temp file nếu còn tồn tại
            if temp_file.exists():
                try:
                    temp_file.unlink()
                except Exception:
                    pass

        return payload

    def _refresh_session_project_context(self, session: dict) -> dict:
        project_summary = self._project_service.get_current_project_summary()
        session["has_open_project"] = bool(project_summary.get("has_project"))
        session["project_path"] = project_summary.get("path")
        return session

    @staticmethod
    def _suggest_session_label(source_dir: str, session_id: str) -> str:
        folder_name = Path(source_dir).resolve().name.strip()
        if folder_name:
            return folder_name
        return session_id

    def _link_session_to_current_project(
        self,
        session_id: str,
        *,
        source_dir: str | None = None,
        save_dir: str | None = None,
        session_name: str | None = None,
    ) -> dict:
        project_path = str(self._project_service.manager.file_path or "").strip()
        if not project_path:
            raise ValueError("Hãy mở hoặc tạo project trước khi gắn phiên cắt.")

        session = self._read_session(session_id)
        resolved_source_dir = str(source_dir or session.get("source_dir") or "").strip()
        resolved_save_dir = str(save_dir or "").strip()
        if not resolved_save_dir:
            crop_draft = session.get("crop_draft") or {}
            if isinstance(crop_draft, dict):
                resolved_save_dir = str(crop_draft.get("save_dir") or "").strip()
        session_label = str(
            session_name
            or session.get("session_label")
            or self._suggest_session_label(resolved_source_dir, session_id)
        ).strip()
        if resolved_save_dir:
            session = self._set_session_save_dir_on_payload(session, resolved_save_dir)
        else:
            session["save_dir_locked"] = False
        session["linked_project_path"] = project_path
        session["source_dir"] = resolved_source_dir
        session["session_label"] = session_label
        session = self._write_session(session_id, session)
        self._project_service.upsert_download_crop_session(
            session_id=session_id,
            name=session_label,
            source_dir=resolved_source_dir,
            save_dir=resolved_save_dir,
            created_at=session.get("created_at"),
            updated_at=session.get("updated_at"),
        )
        return session

    def _set_download_progress(self, session_id: str, progress: dict | None) -> None:
        session = self._read_session(session_id)
        session["download_progress"] = progress
        self._write_session(session_id, session)

    @staticmethod
    def _sanitize_user_error_message(message: str) -> str:
        normalized = (message or "").strip()
        if not normalized:
            return "Lỗi tải chương."
        lowered = normalized.lower()
        if any(marker in lowered for marker in VERIFICATION_TEXT_MARKERS):
            return (
                "Trang nguồn đang yêu cầu xác minh (Cloudflare). "
                "Hãy tắt headless, xác minh trong cửa sổ trình duyệt hoặc dán cookie rồi tải lại."
            )
        if "网络错误" in normalized or "页面可能已经过期" in normalized:
            return (
                "HappyMH đang trả về cảnh báo mạng thay vì ảnh truyện. "
                "Hãy mở bằng Chrome/Edge thật, làm mới hoặc dán cookie HappyMH đã đăng nhập/xác minh rồi tải lại."
            )
        if (
            "javascript running error" in lowered
            or "referenceerror" in lowered
            or "collectfromscripttext" in lowered
        ):
            return (
                "Tool đọc trang chương gặp lỗi nội bộ khi phân tích ảnh. "
                "Hãy mở lại app rồi tải lại. Nếu vẫn còn, hãy cập nhật link chap hiện tại."
            )
        if (
            "target page, context or browser has been closed" in lowered
            or "targetclosederror" in lowered
        ):
            return (
                "Trình duyệt tải chap vừa bị đóng hoặc tự làm mới tab. "
                "Hãy bấm tải lại để mở lại chap hiện tại."
            )
        if "không có ảnh hợp lệ" in lowered or "không tìm thấy ảnh nào sau khi tải" in lowered:
            return "Chương vừa tải không có ảnh hợp lệ, hãy kiểm tra lại link nguồn."
        return normalized

    @staticmethod
    def _download_percent_for_image(
        chapter_current: int,
        chapter_total: int,
        image_index: int,
        image_total: int,
    ) -> int | None:
        """0ΓÇô99 trong l├║c tß║úi; 100 d├ánh cho b╞░ß╗¢c ho├án tß║Ñt ß╗ƒ caller."""
        if chapter_total <= 0 or image_total <= 0:
            return None
        span = 100.0 / chapter_total
        base = (chapter_current - 1) * span
        # image_index: 1..N ΓÇö phß║ºn ch╞░╞íng hiß╗çn tß║íi theo sß╗æ ß║únh ─æ├ú xß╗¡ l├╜ (gß╗ôm ß║únh ─æang tß║úi)
        frac = min(float(image_index) / float(image_total), 1.0)
        return int(min(99, round(base + frac * span)))

    def _build_asset_url(self, path: Path) -> str:
        normalized = path.resolve().as_posix()
        return f"/assets/{quote(normalized, safe='/:')}"

    @staticmethod
    def _browser_profile_for_url(url: str) -> dict:
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower()
        is_mobile = host.startswith("m.")
        if is_mobile:
            return {
                "user_agent": MOBILE_USER_AGENT,
                "viewport": {"width": 430, "height": 932},
                "device_scale_factor": 2,
                "is_mobile": True,
                "has_touch": True,
                "platform": "Linux armv8l",
                "platform_hint": "android",
            }
        return {
            "user_agent": DESKTOP_USER_AGENT,
            "viewport": {"width": 1365, "height": 900},
            "device_scale_factor": 1,
            "is_mobile": False,
            "has_touch": False,
            "platform": "Win32",
            "platform_hint": "windows",
        }

    def _browser_profile_path_for_url(self, url: str) -> Path:
        override = os.getenv("MK_STUDIO_HAPPYMH_PROFILE_DIR")
        if override and is_happymh_mangaread_url(url):
            override_path = Path(override).expanduser()
            if override_path.exists():
                return override_path
        host = (urlparse(url).netloc or "default").lower()
        safe_host = re.sub(r"[^a-z0-9]+", "-", host).strip("-") or "default"
        return self._browser_profiles_dir / safe_host

    @staticmethod
    def _prefer_playwright_cdp_for_url(url: str) -> bool:
        host = (urlparse(url).netloc or "").lower()
        return any(marker in host for marker in PLAYWRIGHT_CDP_PRIORITY_HOST_MARKERS)

    @staticmethod
    def _find_windows_browser_executable(browser_name: str) -> Path | None:
        browser_key = browser_name.strip().lower()
        local_app_data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        program_files = Path(os.environ.get("ProgramFiles") or "C:/Program Files")
        program_files_x86 = Path(os.environ.get("ProgramFiles(x86)") or "C:/Program Files (x86)")

        candidates_map = {
            "msedge": [
                local_app_data / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                program_files / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                program_files_x86 / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ],
            "chrome": [
                local_app_data / "Google" / "Chrome" / "Application" / "chrome.exe",
                program_files / "Google" / "Chrome" / "Application" / "chrome.exe",
                program_files_x86 / "Google" / "Chrome" / "Application" / "chrome.exe",
            ],
        }
        for candidate in candidates_map.get(browser_key, []):
            if candidate.exists():
                return candidate
        return None

    @staticmethod
    def _wait_for_debug_port(port: int, timeout_seconds: float = 12.0) -> bool:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.8):
                    return True
            except OSError:
                time.sleep(0.25)
        return False

    @staticmethod
    def _browser_port_for_url(url: str) -> int:
        host = (urlparse(url).netloc or "default").lower()
        digest = sha1(host.encode("utf-8")).hexdigest()
        return 12000 + (int(digest[:6], 16) % 20000)

    @staticmethod
    def _detect_happymh_reader_network_error(page, current_url: str) -> None:
        return None

    @staticmethod
    def _dark_pixel_coverage_for_row(gray: Image.Image, y: int) -> float:
        row = gray.crop((0, y, gray.width, y + 1))
        hist = row.histogram()
        dark_pixels = sum(hist[: EDGE_DARK_PIXEL_THRESHOLD + 1])
        return dark_pixels / max(1, gray.width)

    def _count_dark_edge_rows(self, gray: Image.Image, *, from_top: bool) -> int:
        if gray.height <= 1:
            return 0
        limit = min(EDGE_MAX_TRIM_ROWS, gray.height - 1)
        count = 0
        for offset in range(limit):
            y = offset if from_top else gray.height - 1 - offset
            coverage = self._dark_pixel_coverage_for_row(gray, y)
            if coverage >= EDGE_DARK_COVERAGE_THRESHOLD:
                count += 1
                continue
            break
        return count

    @staticmethod
    def _save_normalized_session_image(
        image: Image.Image, path: Path, *, source_format: str
    ) -> None:
        if source_format == "JPEG":
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            image.save(path, format="JPEG", quality=95, subsampling=0)
            return
        if source_format == "PNG":
            image.save(path, format="PNG", optimize=True)
            return
        if source_format == "WEBP":
            image.save(path, format="WEBP", quality=95)
            return
        image.save(path, format=source_format)

    @staticmethod
    def _convert_image_to_png(source_path: Path, dest_path: Path) -> bool:
        """
        Convert image to PNG format. Handles animated images (GIF) by extracting first frame.

        Returns:
            True if conversion succeeded, False otherwise
        """
        try:
            with Image.open(source_path) as source:
                # Handle animated images (GIF, WEBP, etc.)
                if getattr(source, "is_animated", False):
                    # Extract first frame
                    image = Image.new("RGB", source.size)
                    image.paste(source.convert("RGB"))
                else:
                    image = source.copy()

                # Convert to RGB if needed (e.g., RGBA, P mode)
                if image.mode not in ("RGB", "L", "LA"):
                    image = image.convert("RGB")
                elif image.mode == "LA":
                    # Convert LA (grayscale with alpha) to RGB
                    image = image.convert("RGB")

                # Save as PNG
                image.save(dest_path, format="PNG", optimize=True)
                return True
        except Exception:
            # If conversion fails, try direct copy as fallback
            try:
                import shutil

                shutil.copy2(source_path, dest_path)
                return False
            except Exception:
                return False

    @staticmethod
    def _convert_image_to_png_fast(source_path: Path, dest_path: Path) -> bool:
        """
        Fast PNG conversion without optimization (for bulk imports).
        Optimize=False speeds up conversion significantly.
        """
        try:
            with Image.open(source_path) as source:
                # Handle animated images (GIF, WEBP, etc.)
                if getattr(source, "is_animated", False):
                    image = Image.new("RGB", source.size)
                    image.paste(source.convert("RGB"))
                else:
                    image = source.copy()

                # Convert to RGB if needed
                if image.mode not in ("RGB", "L", "LA"):
                    image = image.convert("RGB")
                elif image.mode == "LA":
                    image = image.convert("RGB")

                # Save as PNG without optimization (fast mode)
                image.save(dest_path, format="PNG", optimize=False)
                return True
        except Exception:
            try:
                shutil.copy2(source_path, dest_path)
                return False
            except Exception:
                return False

    def _normalize_session_image_edges(self, path: Path) -> bool:
        try:
            with Image.open(path) as source:
                if getattr(source, "is_animated", False):
                    return False
                source_format = str(source.format or "").upper()
                if source_format not in {"JPEG", "PNG", "WEBP"}:
                    return False
                image = source.copy()
        except Exception:  # noqa: BLE001
            return False

        if image.height <= EDGE_MIN_RETAINED_HEIGHT:
            return False

        gray = image.convert("L")
        trim_top = self._count_dark_edge_rows(gray, from_top=True)
        trim_bottom = self._count_dark_edge_rows(gray, from_top=False)
        if trim_top + trim_bottom <= 0:
            return False

        retained_height = image.height - trim_top - trim_bottom
        if retained_height < EDGE_MIN_RETAINED_HEIGHT:
            overflow = EDGE_MIN_RETAINED_HEIGHT - retained_height
            if trim_bottom >= overflow:
                trim_bottom -= overflow
            else:
                overflow -= trim_bottom
                trim_bottom = 0
                trim_top = max(0, trim_top - overflow)
            if trim_top + trim_bottom <= 0:
                return False

        cropped = image.crop((0, trim_top, image.width, image.height - trim_bottom))
        if cropped.height >= image.height:
            return False

        self._save_normalized_session_image(cropped, path, source_format=source_format)
        return True

    def _normalize_session_directory_images(self, directory: Path) -> int:
        normalized = 0
        candidates = [
            candidate
            for candidate in directory.iterdir()
            if candidate.is_file() and candidate.suffix.lower() in IMG_EXTS
        ]
        for path in sorted(candidates, key=lambda item: natural_sort_key(item.name)):
            if self._normalize_session_image_edges(path):
                normalized += 1
        return normalized

    def _convert_session_directory_to_png(self, directory: Path) -> int:
        """
        Convert all images in directory to PNG format using parallel processing.

        Returns:
            Number of images successfully converted
        """
        candidates = [
            candidate
            for candidate in directory.iterdir()
            if candidate.is_file() and candidate.suffix.lower() in IMG_EXTS
        ]

        if not candidates:
            return 0

        # Prepare conversion pairs (skip if already PNG)
        conversion_pairs = []
        for path in sorted(candidates, key=lambda item: natural_sort_key(item.name)):
            if path.suffix.lower() != ".png":
                png_path = path.with_suffix(".png")
                conversion_pairs.append((path, png_path))

        if not conversion_pairs:
            return 0

        # Batch convert in parallel (fast mode)
        converted = self._batch_convert_images_parallel(conversion_pairs)

        # Delete original files after conversion
        for source_path, _ in conversion_pairs:
            try:
                source_path.unlink()
            except Exception:
                pass

        return converted

    @staticmethod
    def _batch_convert_image_to_png_fast(params: tuple[Path, Path]) -> bool:
        """
        Static method for multiprocessing pool. Converts image without optimization.
        """
        source_path, dest_path = params
        try:
            with Image.open(source_path) as source:
                if getattr(source, "is_animated", False):
                    image = Image.new("RGB", source.size)
                    image.paste(source.convert("RGB"))
                else:
                    image = source.copy()

                if image.mode not in ("RGB", "L", "LA"):
                    image = image.convert("RGB")
                elif image.mode == "LA":
                    image = image.convert("RGB")

                image.save(dest_path, format="PNG", optimize=False)
                return True
        except Exception:
            try:
                shutil.copy2(source_path, dest_path)
                return False
            except Exception:
                return False

    def _batch_convert_images_parallel(
        self, source_dest_pairs: list[tuple[Path, Path]], max_workers: int | None = None
    ) -> int:
        """
        Parallel batch conversion of images to PNG (fast mode, no optimization).

        Args:
            source_dest_pairs: List of (source_path, dest_path) tuples
            max_workers: Number of parallel workers (default: CPU count)

        Returns:
            Number of successfully converted images
        """
        if not source_dest_pairs:
            return 0

        if max_workers is None:
            max_workers = min(8, multiprocessing.cpu_count())  # Cap at 8 to avoid resource issues

        converted = 0
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = {
                executor.submit(self._batch_convert_image_to_png_fast, pair): pair
                for pair in source_dest_pairs
            }

            for future in as_completed(futures):
                try:
                    if future.result():
                        converted += 1
                except Exception as e:
                    source_path, dest_path = futures[future]
                    self._logger.warning(
                        "download_crop:batch_convert_failed source=%s error=%s",
                        source_path,
                        e,
                    )

        return converted

    def _get_or_build_stitched(self, session_id: str, downloaded_files: list[dict]) -> Image.Image:
        """Get cached stitched image or build new one."""
        cache_path = self._session_dir(session_id) / "stitched_cache.jpg"

        # Check cache
        if cache_path.exists():
            try:
                return Image.open(cache_path)
            except Exception:
                pass

        # Build new
        stitched = self._build_stitched_image(downloaded_files)

        # Save cache
        try:
            stitched_rgb = stitched.convert("RGB")
            stitched_rgb.save(cache_path, format="JPEG", quality=95, optimize=True)
        except Exception:
            pass

        return stitched

    def _collect_image_manifest(self, directory: Path) -> tuple[list[dict], int, int]:
        files = []
        total_height = 0
        stitched_width = 0
        candidates = [
            candidate
            for candidate in directory.iterdir()
            if candidate.is_file() and candidate.suffix.lower() in IMG_EXTS
        ]
        for index, path in enumerate(
            sorted(candidates, key=lambda item: natural_sort_key(item.name)), start=1
        ):
            try:
                with Image.open(path) as image:
                    width, height = image.size
            except Exception:  # noqa: BLE001
                continue
            stitched_width = max(stitched_width, width)
            total_height += height
            files.append(
                {
                    "index": index,
                    "name": path.name,
                    "path": str(path.resolve()),
                    "asset_url": self._build_asset_url(path),
                    "width": width,
                    "height": height,
                }
            )
        return files, stitched_width, total_height

    def list_sessions(self) -> list[dict]:
        """List all sessions sorted by updated_at (newest first)."""
        sessions = []
        sessions_root = self._base_dir
        if not sessions_root.exists():
            return []

        for session_dir in sessions_root.iterdir():
            if not session_dir.is_dir():
                continue
            session_file = session_dir / "session.json"
            if not session_file.exists():
                continue
            try:
                session = json.loads(session_file.read_text(encoding="utf-8"))
                crop_draft = (
                    session.get("crop_draft") if isinstance(session.get("crop_draft"), dict) else {}
                )
                sessions.append(
                    {
                        "session_id": session.get("session_id"),
                        "name": str(
                            session.get("session_label") or session.get("session_id") or ""
                        ).strip(),
                        "source_dir": str(session.get("source_dir") or "").strip(),
                        "save_dir": str(crop_draft.get("save_dir") or "").strip(),
                        "status": session.get("status"),
                        "has_crop_draft": "crop_draft" in session,
                        "downloaded_count": session.get("downloaded_count", 0),
                        "cropped_count": session.get("cropped_count", 0),
                        "created_at": session.get("created_at"),
                        "updated_at": session.get("updated_at"),
                        "missing": False,
                    }
                )
            except Exception:
                continue

        # Sort by updated_at descending (newest first)
        sessions.sort(key=lambda s: s.get("updated_at") or "", reverse=True)
        return sessions

    def list_project_sessions(self) -> dict:
        project_path = str(self._project_service.manager.file_path or "").strip()
        linked_sessions = (
            self._project_service.list_download_crop_sessions() if project_path else []
        )
        items = []
        for linked in linked_sessions:
            session_id = str(linked.get("session_id") or "").strip()
            if not session_id:
                continue
            try:
                session = self._refresh_session_project_context(self._read_session(session_id))
                crop_draft = (
                    session.get("crop_draft") if isinstance(session.get("crop_draft"), dict) else {}
                )
                items.append(
                    {
                        "session_id": session_id,
                        "name": str(
                            linked.get("name") or session.get("session_label") or session_id
                        ),
                        "source_dir": str(
                            linked.get("source_dir") or session.get("source_dir") or ""
                        ).strip(),
                        "save_dir": str(
                            linked.get("save_dir") or crop_draft.get("save_dir") or ""
                        ).strip(),
                        "status": session.get("status"),
                        "downloaded_count": session.get("downloaded_count", 0),
                        "cropped_count": session.get("cropped_count", 0),
                        "created_at": session.get("created_at") or linked.get("created_at"),
                        "updated_at": session.get("updated_at") or linked.get("updated_at"),
                        "missing": False,
                    }
                )
            except ValueError:
                items.append(
                    {
                        "session_id": session_id,
                        "name": str(linked.get("name") or session_id),
                        "source_dir": str(linked.get("source_dir") or "").strip(),
                        "save_dir": str(linked.get("save_dir") or "").strip(),
                        "status": "missing",
                        "downloaded_count": 0,
                        "cropped_count": 0,
                        "created_at": linked.get("created_at"),
                        "updated_at": linked.get("updated_at"),
                        "missing": True,
                    }
                )
        items.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
        return {
            "has_project": bool(project_path),
            "project_path": project_path or None,
            "sessions": items,
        }

    def create_project_session(
        self,
        launch_origin: str,
        *,
        source_dir: str,
        save_dir: str,
    ) -> dict:
        if not self._project_service.manager.file_path:
            raise ValueError("Hãy mở hoặc tạo project trước khi tạo phiên cắt.")

        clean_source_dir = str(source_dir or "").strip()
        clean_save_dir = str(save_dir or "").strip()
        if not clean_source_dir:
            raise ValueError("Hãy chọn thư mục ảnh.")
        if not clean_save_dir:
            raise ValueError("Hãy chọn thư mục lưu ảnh cắt.")

        session = self.create_session(launch_origin)
        session_id = str(session["session_id"])
        try:
            loaded = self.load_images_from_directory(session_id, source_dir=clean_source_dir)
            loaded = self.save_crop_draft(
                session_id,
                cuts=[],
                excluded_sections=[],
                blur_areas=[],
                blur_radius=80,
                preview_zoom=0.28,
                step="crop",
                finalize_mode="save_only",
                save_dir=clean_save_dir,
                project_name=None,
                project_path=None,
            )
            session_name = self._suggest_session_label(clean_source_dir, session_id)
            return self._link_session_to_current_project(
                loaded["session_id"],
                source_dir=clean_source_dir,
                save_dir=clean_save_dir,
                session_name=session_name,
            )
        except Exception:
            shutil.rmtree(self._session_dir(session_id), ignore_errors=True)
            raise

    def create_session(self, launch_origin: str) -> dict:
        session_id = f"download_crop_{uuid4().hex}"
        session_dir = self._session_dir(session_id)
        downloaded_dir = session_dir / "downloaded"
        cropped_dir = session_dir / "cropped"
        downloaded_dir.mkdir(parents=True, exist_ok=True)
        cropped_dir.mkdir(parents=True, exist_ok=True)
        project_summary = self._project_service.get_current_project_summary()
        payload = {
            "session_id": session_id,
            "status": "idle",
            "launch_origin": launch_origin,
            "series_id": None,
            "has_open_project": bool(project_summary.get("has_project")),
            "project_path": project_summary.get("path"),
            "source_url": "",
            "download_dir": str(downloaded_dir.resolve()),
            "cropped_dir": str(cropped_dir.resolve()),
            "downloaded_files": [],
            "cropped_files": [],
            "downloaded_count": 0,
            "cropped_count": 0,
            "stitched_width": 0,
            "stitched_height": 0,
            "download_config": {},
            "finalize_target": None,
            "error": None,
            "crop_draft": None,
            "download_progress": None,
            "source_dir": "",
            "session_label": "",
            "save_dir_locked": False,
            "linked_project_path": None,
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        return self._write_session(session_id, payload)

    def get_session(self, session_id: str) -> dict:
        return self._refresh_session_project_context(self._read_session(session_id))

    @staticmethod
    def _reset_session_for_new_download(session: dict) -> dict:
        session["downloaded_files"] = []
        session["cropped_files"] = []
        session["downloaded_count"] = 0
        session["cropped_count"] = 0
        session["stitched_width"] = 0
        session["stitched_height"] = 0
        session["crop_draft"] = None
        session["download_progress"] = None
        session["finalize_target"] = None
        session["error"] = None
        session.pop("series_state", None)
        return session

    def load_images_from_directory(self, session_id: str, *, source_dir: str) -> dict:
        session = self._read_session(session_id)
        source_path = Path(source_dir.strip())
        if not source_path.is_dir():
            raise ValueError("Thư mục không tồn tại hoặc không phải thư mục.")

        download_dir = Path(session["download_dir"])
        if download_dir.exists():
            shutil.rmtree(download_dir, ignore_errors=True)
        download_dir.mkdir(parents=True, exist_ok=True)

        candidates = [
            candidate
            for candidate in source_path.iterdir()
            if candidate.is_file() and candidate.suffix.lower() in IMG_EXTS
        ]
        if not candidates:
            # Try to provide more helpful error message by listing what files were found
            try:
                all_files = list(source_path.iterdir())
                file_count = len([f for f in all_files if f.is_file()])
                if file_count == 0:
                    raise ValueError(
                        "Thư mục không chứa bất kỳ tệp nào. Vui lòng chọn thư mục chứa ảnh."
                    )
                # Files exist but wrong format
                non_image_files = [
                    f.name for f in all_files if f.is_file() and f.suffix.lower() not in IMG_EXTS
                ]
                if non_image_files:
                    raise ValueError(
                        f"Thư mục chứa {file_count} tệp nhưng không có định dạng ảnh hợp lệ (jpg, jpeg, png, webp, gif, avif). "
                        f"Tệp tìm thấy: {', '.join(non_image_files[:5])}"
                        + ("..." if len(non_image_files) > 5 else "")
                    )
            except OSError:
                pass  # Fallback to generic message if we can't list files

            raise ValueError(
                "Không có tệp ảnh hợp lệ trong thư mục (jpg, jpeg, png, webp, gif, avif)."
            )

        candidates.sort(key=lambda item: natural_sort_key(item.name))

        # Prepare conversion pairs for parallel processing
        conversion_pairs = []
        for index, source in enumerate(candidates, start=1):
            dest = download_dir / f"import_{index:04d}.png"
            conversion_pairs.append((source, dest))

        # Batch convert images in parallel (fast mode - no optimization)
        converted = self._batch_convert_images_parallel(conversion_pairs)
        self._logger.info(
            "download_crop:batch_converted %d images using parallel processing in session=%s",
            converted,
            session_id,
        )

        # Skip edge normalization during import for speed
        # Normalization will be done on-demand when needed

        downloaded_files, stitched_width, stitched_height = self._collect_image_manifest(
            download_dir
        )
        if not downloaded_files:
            raise ValueError(
                "Không thể đọc kích thước ảnh từ thư mục đã chọn. "
                "Kiểm tra xem các tệp có phải là ảnh hợp lệ không."
            )

        session["downloaded_files"] = downloaded_files
        session["downloaded_count"] = len(downloaded_files)
        session["stitched_width"] = stitched_width
        session["stitched_height"] = stitched_height
        session["status"] = "downloaded"
        session["source_url"] = ""
        session["error"] = None
        session["crop_draft"] = None
        return self._write_session(session_id, session)

    def save_crop_draft(
        self,
        session_id: str,
        *,
        cuts: list[int],
        excluded_sections: list[int],
        blur_areas: list[dict],
        blur_radius: int,
        preview_zoom: float,
        step: str,
        finalize_mode: str | None,
        save_dir: str | None,
        project_name: str | None,
        project_path: str | None,
    ) -> dict:
        session = self._read_session(session_id)
        if not session.get("downloaded_files"):
            raise ValueError("Chưa có ảnh trong phiên.")
        session["crop_draft"] = {
            "cuts": [int(value) for value in cuts],
            "excluded_sections": [int(value) for value in excluded_sections],
            "blur_areas": blur_areas,
            "blur_radius": int(blur_radius),
            "preview_zoom": float(preview_zoom),
            "step": step if step in ("crop", "finish") else "crop",
            "finalize_mode": finalize_mode,
            "save_dir": (save_dir or "").strip(),
            "project_name": (project_name or "").strip(),
            "project_path": (project_path or "").strip(),
            "updated_at": utc_now(),
        }
        return self._write_session(session_id, session)

    @staticmethod
    def _set_session_save_dir_on_payload(session: dict, save_dir: str) -> dict:
        normalized_save_dir = str(save_dir or "").strip()
        if not normalized_save_dir:
            raise ValueError("Hãy chọn thư mục lưu ảnh cắt.")

        draft = session.get("crop_draft")
        if not isinstance(draft, dict):
            draft = {}

        session["crop_draft"] = {
            "cuts": [int(value) for value in draft.get("cuts") or []],
            "excluded_sections": [int(value) for value in draft.get("excluded_sections") or []],
            "blur_areas": list(draft.get("blur_areas") or []),
            "blur_radius": int(draft.get("blur_radius") or 80),
            "preview_zoom": float(draft.get("preview_zoom") or 0.28),
            "step": draft.get("step") if draft.get("step") in ("crop", "finish") else "crop",
            "finalize_mode": draft.get("finalize_mode"),
            "save_dir": normalized_save_dir,
            "project_name": str(draft.get("project_name") or "").strip(),
            "project_path": str(draft.get("project_path") or "").strip(),
            "updated_at": utc_now(),
        }
        session["save_dir_locked"] = True
        return session

    def set_session_save_dir(self, session_id: str, *, save_dir: str) -> dict:
        session = self._read_session(session_id)
        session = self._set_session_save_dir_on_payload(session, save_dir)
        return self._write_session(session_id, session)

    def start_download(
        self,
        session_id: str,
        *,
        source_url: str,
        series_id: str | None,
        auto_next: int,
        headless: bool,
        allow_url_increment: bool,
        browser_cookie_header: str | None = None,
    ) -> dict:
        session = self._read_session(session_id)
        normalized_source_url = source_url.strip()
        if series_id:
            series = self._download_series_service.get_series(series_id)
            if not normalized_source_url:
                normalized_source_url = str(series.get("next_url") or "").strip()
            if self._download_series_service.has_chapter_url(series_id, normalized_source_url):
                raise ValueError(
                    "Chương/link này đã có trong lịch sử tải. Hãy chọn tải tiếp hoặc cập nhật link."
                )
        download_dir = Path(session["download_dir"])
        cropped_dir = Path(session["cropped_dir"])
        for directory in (download_dir, cropped_dir):
            if directory.exists():
                shutil.rmtree(directory, ignore_errors=True)
            directory.mkdir(parents=True, exist_ok=True)

        session = self._reset_session_for_new_download(session)
        session["status"] = "downloading"
        session["series_id"] = series_id
        session["source_url"] = normalized_source_url
        session["download_config"] = {
            "auto_next": auto_next,
            "headless": headless,
            "allow_url_increment": allow_url_increment,
        }
        self._write_session(session_id, session)

        try:
            self._set_download_progress(
                session_id,
                {
                    "phase": "starting",
                    "message": "Đang khởi chạy trình duyệt…",
                    "percent": None,
                },
            )
            download_meta = self._download_with_browser_engine(
                session_id=session_id,
                source_url=session["source_url"],
                output_dir=download_dir,
                series_id=series_id,
                auto_next=auto_next,
                headless=headless,
                allow_url_increment=allow_url_increment,
                browser_cookie_header=browser_cookie_header,
            )
            download_meta["status_reason"] = (
                self._sanitize_user_error_message(str(download_meta.get("status_reason") or ""))
                if download_meta.get("status_reason")
                else None
            )
            self._set_download_progress(
                session_id,
                {
                    "phase": "scanning",
                    "message": "Đang quét ảnh đã tải…",
                    "percent": 99,
                },
            )
            normalized = self._normalize_session_directory_images(download_dir)
            if normalized:
                self._logger.info(
                    "download_crop:normalized edge bands for %d downloaded image(s) in session=%s",
                    normalized,
                    session_id,
                )

            # Auto-convert images to PNG format
            converted = self._convert_session_directory_to_png(download_dir)
            if converted:
                self._logger.info(
                    "download_crop:converted to PNG format for %d downloaded image(s) in session=%s",
                    converted,
                    session_id,
                )

            downloaded_files, stitched_width, stitched_height = self._collect_image_manifest(
                download_dir
            )
            if not downloaded_files:
                if download_meta.get("status_reason"):
                    raise ValueError(str(download_meta["status_reason"]))
                raise ValueError(
                    "Không tìm thấy ảnh nào sau khi tải. Thử: URL đúng trang đọc có ảnh; bật/tắt "
                    "headless; nếu trang chặn bot thì xác minh trong cửa sổ trình duyệt; hoặc dùng "
                    "«Nhập từ thư mục» nếu đã có ảnh. Đảm bảo: pip install playwright && "
                    "python -m playwright install chromium."
                )
            session = self._read_session(session_id)
            session["downloaded_files"] = downloaded_files
            session["downloaded_count"] = len(downloaded_files)
            session["stitched_width"] = stitched_width
            session["stitched_height"] = stitched_height
            session["status"] = "downloaded"
            session["download_progress"] = None
            if series_id:
                series_state = self._download_series_service.register_download_batch(
                    series_id,
                    session_id=session_id,
                    chapters=download_meta.get("chapters") or [],
                    next_url=download_meta.get("next_url"),
                    status_reason=download_meta.get("status_reason"),
                )
                session["series_state"] = series_state
        except Exception as exc:  # noqa: BLE001
            friendly_error = self._sanitize_user_error_message(str(exc))
            session = self._read_session(session_id)
            session["status"] = "failed"
            session["error"] = friendly_error
            session["download_progress"] = None
            if series_id:
                try:
                    session["series_state"] = self._download_series_service.mark_error(
                        series_id,
                        friendly_error,
                    )
                except Exception:  # noqa: BLE001
                    self._logger.warning(
                        "download_crop:mark_series_error_failed series_id=%s",
                        series_id,
                    )
            self._logger.exception("download_crop:start_download_failed session=%s", session_id)
            self._write_session(session_id, session)
            if isinstance(exc, ValueError) and friendly_error == (
                str(exc).strip() or friendly_error
            ):
                raise
            raise ValueError(friendly_error) from exc
        return self._write_session(session_id, session)

    def save_crops(
        self,
        session_id: str,
        *,
        cuts: list[int],
        excluded_sections: list[int],
        blur_areas: list[dict],
    ) -> dict:
        session = self._read_session(session_id)
        downloaded_files = session.get("downloaded_files") or []
        if not downloaded_files:
            raise ValueError("Chưa có ảnh để tải để crop.")

        cropped_dir = Path(session["cropped_dir"])
        if cropped_dir.exists():
            shutil.rmtree(cropped_dir, ignore_errors=True)
        cropped_dir.mkdir(parents=True, exist_ok=True)

        session["status"] = "cropping"
        self._write_session(session_id, session)

        stitched = self._get_or_build_stitched(session_id, downloaded_files)
        stitched_height = stitched.height
        cut_points = [0]
        cut_points.extend(
            sorted({int(value) for value in cuts if 0 < int(value) < stitched_height})
        )
        cut_points.append(stitched_height)

        saved_files = []
        visible_index = 1
        excluded = {int(index) for index in excluded_sections}
        for section_index, (start_y, end_y) in enumerate(zip(cut_points[:-1], cut_points[1:])):
            if section_index in excluded or end_y <= start_y:
                continue
            section = stitched.crop((0, start_y, stitched.width, end_y))
            section = self._apply_blur(
                section, blur_areas, section_start_y=start_y, section_end_y=end_y
            )
            output_path = cropped_dir / f"cut_{visible_index:03d}.jpg"
            section_rgb = section.convert("RGB")
            section_rgb.save(output_path, format="JPEG", quality=92)
            width, height = section_rgb.size

            saved_files.append(
                {
                    "index": visible_index,
                    "name": output_path.name,
                    "path": str(output_path.resolve()),
                    "asset_url": self._build_asset_url(output_path),
                    "width": width,
                    "height": height,
                }
            )
            visible_index += 1

        if not saved_files:
            raise ValueError("Không có section nào được lưu sau khi crop.")

        session["cropped_files"] = saved_files
        session["cropped_count"] = len(saved_files)
        session["status"] = "cropped"
        session["error"] = None
        self._refresh_session_project_context(session)
        return self._write_session(session_id, session)

    def suggest_crop(self, session_id: str, *, tier: str = "balanced") -> dict:
        """
        Gß╗úi ├╜ ─æ╞░ß╗¥ng cß║»t (khe trß║»ng, heuristic) v├á t├╣y chß╗ìn loß║íi kh├║c (vision).

        Args:
            session_id: ID cß╗ºa session
            tier: "fast" (heuristic only), "balanced" (heuristic + selective vision), "best" (full vision)
        """
        session = self._read_session(session_id)
        downloaded_files = session.get("downloaded_files") or []
        if not downloaded_files:
            raise ValueError("Chưa có ảnh trong phiên.")

        stitched = self._get_or_build_stitched(session_id, downloaded_files)
        stitched_height = stitched.height
        row_means = compute_row_means_gray(stitched)
        cuts = find_whitespace_cut_ys(row_means, height=stitched_height)
        cuts, constraint_meta = enforce_section_constraints(cuts, stitched_height, row_means)
        section_count = len([c for c in cuts if 0 < c < stitched_height]) + 1

        runtime = Settings.resolve_ai_runtime()
        api_key = str(runtime.get("api_key") or "").strip()
        models = runtime.get("models") or {}
        model = str(models.get("crop_agent") or models.get("main_model") or "").strip()

        notes_parts: list[str] = []
        source = "cv"
        excluded: list[int] = []
        confidence_scores: list[float] = []
        reasons: list[str] = []
        unsure_indices: list[int] = []
        from_cache = False

        # Fast tier: chß╗ë heuristic
        if tier == "fast":
            notes_parts.append("Chế độ nhanh: chỉ dùng heuristic, không gọi AI.")
            return {
                "cuts": cuts,
                "excluded_sections": excluded,
                "confidence_scores": confidence_scores,
                "reasons": reasons,
                "unsure_indices": unsure_indices,
                "source": "cv",
                "notes": " ".join(notes_parts).strip(),
                "stitched_height": stitched_height,
                "meta": {
                    **constraint_meta,
                    "section_count": section_count,
                    "tier": tier,
                },
            }

        # Balanced tier: heuristic + selective vision (chß╗ë sectionσÅ»τûæ)
        if tier == "balanced":
            points = (
                [0] + sorted({int(c) for c in cuts if 0 < c < stitched_height}) + [stitched_height]
            )
            suspicious = detect_suspicious_sections(points, row_means)

            if api_key and model and suspicious:
                try:
                    client = OpenAICompatibleClient(
                        base_url=str(runtime.get("base_url") or "https://api.openai.com/v1"),
                        api_key=api_key,
                        transport_profile=(
                            str(runtime.get("transport_override") or "").strip() or "auto"
                        ),
                        timeout_sec=120,
                        max_retries=2,
                    )
                    # Chß╗ë gß╗ìi vision cho sectionσÅ»τûæ
                    vision_result = suggest_excluded_via_vision(
                        client,
                        model,
                        stitched,
                        cuts,
                        stitched_height,
                        session_id=session_id,
                        use_cache=True,
                    )
                    excluded = vision_result["excluded_indices"]
                    confidence_scores = vision_result["confidence_scores"]
                    reasons = vision_result["reasons"]
                    unsure_indices = vision_result["unsure_indices"]
                    from_cache = vision_result.get("from_cache", False)

                    if vision_result["notes"]:
                        notes_parts.append(vision_result["notes"])

                    cache_status = "(từ cache)" if from_cache else ""
                    notes_parts.append(
                        f"Vision selective: {len(suspicious)} sectionσÅ»τûæ {cache_status}."
                    )
                    source = "cv+vision_selective"
                except Exception as exc:  # noqa: BLE001
                    self._logger.exception("suggest_crop:vision_failed session=%s", session_id)
                    notes_parts.append(f"Vision lỗi — chỉ dùng đường cắt heuristic: {exc}")
            else:
                notes_parts.append(
                    "Chế độ cân bằng: không có section nghi ngờ hoặc chưa cấu hình AI — chỉ dùng heuristic."
                )
            return {
                "cuts": cuts,
                "excluded_sections": excluded,
                "confidence_scores": confidence_scores,
                "reasons": reasons,
                "unsure_indices": unsure_indices,
                "source": source,
                "notes": " ".join(notes_parts).strip(),
                "stitched_height": stitched_height,
                "meta": {
                    **constraint_meta,
                    "section_count": section_count,
                    "tier": tier,
                    "suspicious_count": len(suspicious) if suspicious else 0,
                },
            }

        # Best tier: full vision
        if api_key and model:
            try:
                client = OpenAICompatibleClient(
                    base_url=str(runtime.get("base_url") or "https://api.openai.com/v1"),
                    api_key=api_key,
                    transport_profile=(
                        str(runtime.get("transport_override") or "").strip() or "auto"
                    ),
                    timeout_sec=120,
                    max_retries=2,
                )
                vision_result = suggest_excluded_via_vision(
                    client,
                    model,
                    stitched,
                    cuts,
                    stitched_height,
                    session_id=session_id,
                    use_cache=True,
                )
                excluded = vision_result["excluded_indices"]
                confidence_scores = vision_result["confidence_scores"]
                reasons = vision_result["reasons"]
                unsure_indices = vision_result["unsure_indices"]
                from_cache = vision_result.get("from_cache", False)

                if vision_result["notes"]:
                    notes_parts.append(vision_result["notes"])

                # Adaptive batch size info
                section_heights = [
                    points[i + 1] - points[i]
                    for i, points in enumerate(
                        [
                            [0]
                            + sorted({int(c) for c in cuts if 0 < c < stitched_height})
                            + [stitched_height]
                        ]
                    )
                ]
                batch_size = get_adaptive_batch_size(section_heights) if section_heights else 8
                batches = max(1, (section_count + batch_size - 1) // batch_size)

                cache_status = "(tß╗½ cache)" if from_cache else ""
                notes_parts.append(
                    f"Vision full: {batches} lô × adaptive {batch_size} khúc/lô {cache_status}."
                )
                source = "cv+vision"
            except Exception as exc:  # noqa: BLE001
                self._logger.exception("suggest_crop:vision_failed session=%s", session_id)
                notes_parts.append(f"Vision lỗi — chỉ dùng đường cắt heuristic: {exc}")
        else:
            notes_parts.append(
                "Chưa cấu hình API key hoặc model crop — chỉ gợi ý đường cắt từ khoảng trắng.",
            )

        return {
            "cuts": cuts,
            "excluded_sections": excluded,
            "confidence_scores": confidence_scores,
            "reasons": reasons,
            "unsure_indices": unsure_indices,
            "source": source,
            "notes": " ".join(notes_parts).strip(),
            "stitched_height": stitched_height,
            "meta": {
                **constraint_meta,
                "section_count": section_count,
                "tier": tier,
            },
        }

    def finalize(
        self,
        session_id: str,
        *,
        target_mode: str,
        save_dir: str | None,
        project_name: str | None,
        project_path: str | None,
        story_id: str | None = None,
    ) -> dict:
        session = self._refresh_session_project_context(self._read_session(session_id))

        if target_mode == "save_downloads_only":
            if not save_dir:
                raise ValueError("Hãy chọn thư mục lưu đầu ra.")
            downloaded = session.get("downloaded_files") or []
            paths = [item["path"] for item in downloaded if item.get("path")]
            if not paths:
                raise ValueError("Chưa có ảnh để tải để lưu.")
            session["status"] = "finalizing"
            session["finalize_target"] = target_mode
            session["error"] = None
            self._write_session(session_id, session)
            try:
                exported_files = self._copy_outputs_to_directory(paths, Path(save_dir))
                session["status"] = "completed"
                session["error"] = None
                self._refresh_session_project_context(session)
                self._write_session(session_id, session)
                return {
                    "mode": target_mode,
                    "saved_dir": str(Path(save_dir).resolve()),
                    "files": exported_files,
                    "session": session,
                }
            except Exception as exc:
                session = self._read_session(session_id)
                session["status"] = "failed"
                session["error"] = str(exc)
                self._refresh_session_project_context(session)
                self._write_session(session_id, session)
                raise

        cropped_files = [item["path"] for item in session.get("cropped_files") or []]
        if not cropped_files:
            raise ValueError("Chưa có ảnh crop để hoàn tất.")

        session["status"] = "finalizing"
        session["finalize_target"] = target_mode
        session["error"] = None
        self._refresh_session_project_context(session)
        self._write_session(session_id, session)

        project_snapshot = None
        created_project_path: str | None = None
        if target_mode in ("append_current_project", "create_project", "open_existing_project"):
            project_snapshot = self._project_service.manager.snapshot_runtime_state()

        try:
            files_for_import = list(cropped_files)
            exported_files: list[dict] = []
            if save_dir:
                exported_files = self._copy_outputs_to_directory(cropped_files, Path(save_dir))
                files_for_import = [item["path"] for item in exported_files]

            if target_mode == "append_current_project":
                project_summary = self._project_service.get_current_project_summary()
                if not project_summary.get("has_project"):
                    raise ValueError("Hiện chưa có project nào đang mở để append.")
                result = self._project_service.import_media(
                    files_for_import,
                    append_mode=True,
                    is_reup_target=False,
                )
                session = self._link_session_to_current_project(session_id, save_dir=save_dir)
                session["status"] = "completed"
                session["error"] = None
                self._refresh_session_project_context(session)
                self._write_session(session_id, session)
                return {
                    "mode": target_mode,
                    "import_result": result,
                    "saved_dir": str(Path(save_dir).resolve()) if save_dir else None,
                    "files": exported_files,
                    "project": self._project_service.get_current_project_summary(),
                    "session": session,
                }

            if target_mode == "save_only":
                if not save_dir:
                    raise ValueError("Hãy chọn thư mục lưu đầu ra.")
                session["status"] = "completed"
                session["error"] = None
                self._refresh_session_project_context(session)
                self._write_session(session_id, session)
                return {
                    "mode": target_mode,
                    "saved_dir": str(Path(save_dir).resolve()),
                    "files": exported_files,
                    "session": session,
                }

            if target_mode == "create_project":
                if not project_name or not save_dir:
                    raise ValueError("Cần tên project và thư mục lưu project mới.")
                project = self._project_service.create_project(
                    project_name,
                    save_dir,
                    story_id=story_id.strip() if story_id and story_id.strip() else None,
                )
                created_project_path = self._project_service.manager.file_path
                result = self._project_service.import_media(
                    files_for_import,
                    append_mode=True,
                    is_reup_target=False,
                )
                session = self._link_session_to_current_project(session_id, save_dir=save_dir)
                session["status"] = "completed"
                session["error"] = None
                self._refresh_session_project_context(session)
                self._write_session(session_id, session)
                return {
                    "mode": target_mode,
                    "project": project,
                    "import_result": result,
                    "saved_dir": str(Path(save_dir).resolve()) if save_dir else None,
                    "files": exported_files,
                    "session": session,
                }

            if target_mode == "open_existing_project":
                if not project_path:
                    raise ValueError("Cần chọn project có sẵn.")
                project = self._project_service.open_project(project_path)
                result = self._project_service.import_media(
                    files_for_import,
                    append_mode=True,
                    is_reup_target=False,
                )
                session = self._link_session_to_current_project(session_id, save_dir=save_dir)
                session["status"] = "completed"
                session["error"] = None
                self._refresh_session_project_context(session)
                self._write_session(session_id, session)
                return {
                    "mode": target_mode,
                    "project": project,
                    "import_result": result,
                    "saved_dir": str(Path(save_dir).resolve()) if save_dir else None,
                    "files": exported_files,
                    "session": session,
                }

            raise ValueError("target_mode không hợp lệ.")
        except Exception as exc:
            if project_snapshot is not None:
                self._project_service.manager.restore_runtime_state(project_snapshot)
            if created_project_path:
                try:
                    created_path = Path(created_project_path)
                    if created_path.exists():
                        created_path.unlink()
                except Exception:
                    self._logger.warning(
                        "download_crop:cleanup_created_project_failed path=%s",
                        created_project_path,
                    )
            session = self._read_session(session_id)
            session["status"] = "failed"
            session["error"] = str(exc)
            self._refresh_session_project_context(session)
            self._write_session(session_id, session)
            raise

    def record_feedback(
        self,
        session_id: str,
        *,
        ai_excluded: list[int],
        user_excluded: list[int],
    ) -> dict:
        """Ghi nhß║¡n user corrections ─æß╗â cß║úi thiß╗çn AI suggestions."""
        session = self._read_session(session_id)
        downloaded_files = session.get("downloaded_files") or []
        if not downloaded_files:
            raise ValueError("Ch╞░a c├│ ß║únh trong phi├¬n.")

        stitched = self._build_stitched_image(downloaded_files)
        image_signature = _compute_image_signature(stitched)

        record_user_feedback(session_id, image_signature, ai_excluded, user_excluded)

        return {
            "session_id": session_id,
            "ai_excluded": ai_excluded,
            "user_excluded": user_excluded,
            "false_positives": sorted(set(ai_excluded) - set(user_excluded)),
            "false_negatives": sorted(set(user_excluded) - set(ai_excluded)),
        }

    def _copy_outputs_to_directory(self, file_paths: list[str], target_dir: Path) -> list[dict]:
        target_dir.mkdir(parents=True, exist_ok=True)
        copied = []

        # Use fast conversion without optimization for speed
        # (or you can use _convert_image_to_png for quality if file count is small)
        for index, file_path in enumerate(file_paths, start=1):
            source = Path(file_path)
            dest_name = source.stem + ".png"

            part_index = ((index - 1) // 500) + 1
            part_dir = target_dir / f"part{part_index}"
            part_dir.mkdir(parents=True, exist_ok=True)

            destination = part_dir / dest_name
            # Use fast conversion here since we're doing bulk export
            self._convert_image_to_png_fast(source, destination)
            copied.append(
                {
                    "index": index,
                    "name": destination.name,
                    "path": str(destination.resolve()),
                    "asset_url": self._build_asset_url(destination),
                }
            )
        return copied

    @staticmethod
    def _cookie_header_to_playwright_list(raw: str, *, domain: str) -> list[dict[str, str]]:
        """Parse `Cookie` header thành danh sách dict cho Playwright `add_cookies`."""
        out: list[dict[str, str]] = []
        for segment in (raw or "").split(";"):
            segment = segment.strip()
            if not segment or "=" not in segment:
                continue
            name, value = segment.split("=", 1)
            name = name.strip()
            value = value.strip()
            if not name:
                continue
            out.append(
                {
                    "name": name,
                    "value": value,
                    "domain": domain,
                    "path": "/",
                }
            )
        return out

    @staticmethod
    def _cookie_domain_for_netloc(netloc: str) -> str:
        host = (netloc or "").lower().strip()
        if host.startswith("www."):
            host = host[4:]
        parts = [p for p in host.split(".") if p]
        if len(parts) >= 2:
            return "." + ".".join(parts[-2:])
        return host

    def _apply_browser_cookie_header(
        self,
        browser,
        source_url: str,
        cookie_header: str | None,
    ) -> None:
        if not cookie_header or not str(cookie_header).strip():
            return
        netloc = urlparse(source_url).netloc.lower()
        if not netloc:
            return
        domain = self._cookie_domain_for_netloc(netloc)
        raw = str(cookie_header).strip()
        try:
            cookies = self._cookie_header_to_playwright_list(raw, domain=domain)
        except Exception:  # noqa: BLE001
            self._logger.warning("download_crop:cookie_header_parse_failed")
            return
        if not cookies:
            return
        if isinstance(browser, dict):
            context = browser.get("context")
            if context is not None:
                try:
                    context.add_cookies(cookies)
                    self._logger.info(
                        "download_crop:browser_cookie_header_applied engine=%s count=%s",
                        browser.get("engine"),
                        len(cookies),
                    )
                except Exception as exc:  # noqa: BLE001
                    self._logger.warning(
                        "download_crop:playwright_add_cookies_failed error=%s", exc
                    )
                    return
        else:
            self._logger.warning("download_crop:browser_cookie_header_missing_context")

    @staticmethod
    def _env_cookie_header_for_url(source_url: str) -> str | None:
        if not is_happymh_mangaread_url(source_url):
            return None
        for name in ("MK_STUDIO_HAPPYMH_COOKIE", "HAPPYMH_COOKIE"):
            value = os.getenv(name)
            if value and value.strip():
                return value.strip()
        return None

    def _build_browser_engine(
        self,
        *,
        source_url: str,
        headless: bool,
        browser_cookie_header: str | None = None,
    ):
        if not PLAYWRIGHT_AVAILABLE:
            raise ValueError(
                "Thiếu dependency `playwright`. Hãy cài `pip install playwright` "
                "rồi chạy `python -m playwright install chromium`."
            )
        browser, page = self._build_playwright_browser(source_url=source_url, headless=headless)
        cookie_header = browser_cookie_header or self._env_cookie_header_for_url(source_url)
        self._apply_browser_cookie_header(browser, source_url, cookie_header)
        return browser, page

    def _build_playwright_cdp_browser(
        self,
        *,
        source_url: str,
        headless: bool,
        browser_name: str,
    ):
        if not PLAYWRIGHT_AVAILABLE:
            raise ValueError(
                "Thiếu dependency `playwright`. Hãy cài `pip install playwright` "
                "rồi chạy `python -m playwright install chromium`."
            )

        executable = self._find_windows_browser_executable(browser_name)
        if executable is None:
            raise ValueError(f"Không tìm thấy {browser_name} trên máy.")

        browser_profile = self._browser_profile_for_url(source_url)
        profile_path = self._browser_profile_path_for_url(source_url) / f"{browser_name}-cdp"
        profile_path.mkdir(parents=True, exist_ok=True)

        viewport = browser_profile["viewport"]
        port = self._browser_port_for_url(f"{source_url}::{browser_name}::cdp")
        launch_args = [
            str(executable),
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_path}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=IsolateOrigins,site-per-process",
            f"--window-size={viewport['width']},{viewport['height']}",
            "--lang=vi-VN",
            *_CHROMIUM_AUTOMATION_STABILITY_ARGS,
            "about:blank",
        ]
        if headless:
            launch_args.insert(-1, "--headless=new")

        browser_process = subprocess.Popen(
            launch_args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if not self._wait_for_debug_port(port):
            try:
                browser_process.terminate()
            except Exception:  # noqa: BLE001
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
            except Exception:  # noqa: BLE001
                self._logger.debug("download_crop:playwright_cdp_headers_failed")
            page = context.pages[0] if context.pages else context.new_page()
            try:
                page.set_viewport_size(viewport)
            except Exception:  # noqa: BLE001
                self._logger.debug("download_crop:playwright_cdp_viewport_failed")
            self._install_browser_stealth(page, platform=str(browser_profile["platform"]))
            self._logger.info(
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
        except Exception as exc:  # noqa: BLE001
            if browser is not None:
                try:
                    browser.close()
                except Exception:  # noqa: BLE001
                    pass
            if playwright_driver is not None:
                try:
                    playwright_driver.stop()
                except Exception:  # noqa: BLE001
                    pass
            try:
                browser_process.terminate()
            except Exception:  # noqa: BLE001
                pass
            raise ValueError(
                f"Không bám được vào {browser_name} qua CDP. "
                "Hãy kiểm tra lại browser trên máy rồi thử lại."
            ) from exc

    def _build_playwright_browser(self, *, source_url: str, headless: bool):
        if not PLAYWRIGHT_AVAILABLE:
            raise ValueError(
                "Thiếu dependency `playwright`. Hãy cài `pip install playwright` "
                "rồi chạy `python -m playwright install chromium`."
            )

        if self._prefer_playwright_cdp_for_url(source_url):
            # Chrome trước: Edge+CDP hay gặp popup «Khôi phục trang» / đóng đột ngột.
            for browser_name in ("chrome", "msedge"):
                try:
                    return self._build_playwright_cdp_browser(
                        source_url=source_url,
                        headless=headless,
                        browser_name=browser_name,
                    )
                except Exception as exc:  # noqa: BLE001
                    self._logger.debug(
                        "download_crop:playwright_cdp_candidate_failed browser=%s error=%s",
                        browser_name,
                        exc,
                    )

        browser_profile = self._browser_profile_for_url(source_url)
        profile_path = self._browser_profile_path_for_url(source_url) / "playwright"
        profile_path.mkdir(parents=True, exist_ok=True)

        viewport = browser_profile["viewport"]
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
                    "user_agent": str(browser_profile["user_agent"]),
                    "locale": "vi-VN",
                    "device_scale_factor": float(browser_profile.get("device_scale_factor") or 1),
                    "is_mobile": bool(browser_profile.get("is_mobile")),
                    "has_touch": bool(browser_profile.get("has_touch")),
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
                        *_CHROMIUM_AUTOMATION_STABILITY_ARGS,
                    ],
                }
                if channel:
                    launch_kwargs["channel"] = channel
                try:
                    context = playwright_driver.chromium.launch_persistent_context(**launch_kwargs)
                    selected_channel = channel or "bundled"
                    break
                except Exception as launch_exc:  # noqa: BLE001
                    launch_errors.append(f"{channel or 'bundled'}: {launch_exc}")
                    self._logger.debug(
                        "download_crop:playwright_channel_failed channel=%s error=%s",
                        channel or "bundled",
                        launch_exc,
                    )
            if context is None:
                raise RuntimeError("; ".join(launch_errors) or "playwright_launch_failed")
            self._logger.info(
                "download_crop:playwright_channel_selected channel=%s url=%s",
                selected_channel,
                source_url,
            )
        except Exception as exc:  # noqa: BLE001
            if playwright_driver is not None:
                try:
                    playwright_driver.stop()
                except Exception:  # noqa: BLE001
                    self._logger.debug("download_crop:playwright_driver_stop_failed")
            raise ValueError(
                "Không khởi động được Playwright Chromium. "
                "Hãy chạy `python -m playwright install chromium` rồi thử lại."
            ) from exc
        context.set_default_navigation_timeout(60_000)
        context.set_default_timeout(30_000)
        page = context.pages[0] if context.pages else context.new_page()
        self._install_browser_stealth(page, platform=str(browser_profile["platform"]))
        return {"engine": "playwright", "driver": playwright_driver, "context": context}, page

    def _install_browser_stealth(self, page, *, platform: str) -> None:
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
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:stealth_injection_failed")

    @staticmethod
    def _run_browser_js(page, script: str):
        if hasattr(page, "run_js_loaded"):
            return page.run_js_loaded(f"return ({script})();")
        if hasattr(page, "evaluate"):
            return page.evaluate(script)
        raise AttributeError("browser_page_missing_js_api")

    def _close_browser_engine(self, browser) -> None:
        if not isinstance(browser, dict):
            return

        context = browser.get("context")
        driver = browser.get("driver")
        remote_browser = browser.get("browser")
        process = browser.get("process")
        try:
            if context is not None:
                context.close()
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:playwright_context_close_failed")
        try:
            if remote_browser is not None:
                remote_browser.close()
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:playwright_browser_close_failed")
        try:
            if driver is not None:
                driver.stop()
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:playwright_driver_stop_failed")
        try:
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:playwright_process_terminate_failed")

    def _open_browser_page(self, page, url: str):
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
        try:
            page.wait_for_load_state("networkidle", timeout=4_000)
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:playwright_networkidle_timeout url=%s", url)
        return page

    def _ensure_browser_page(self, browser, page, *, source_url: str):
        try:
            if not page.is_closed():
                return page
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:page_is_closed_check_failed")
        if not isinstance(browser, dict):
            return page

        context = browser.get("context")
        if context is None:
            return page

        try:
            candidates = [candidate for candidate in context.pages if not candidate.is_closed()]
        except Exception:  # noqa: BLE001
            candidates = []
        active_page = candidates[-1] if candidates else None
        if active_page is None:
            active_page = context.new_page()
            self._install_browser_stealth(
                active_page,
                platform=str(self._browser_profile_for_url(source_url)["platform"]),
            )
        return active_page

    def _open_browser_page_with_recovery(self, browser, page, url: str):
        active_page = self._ensure_browser_page(browser, page, source_url=url)
        for attempt in range(2):
            try:
                return self._open_browser_page(active_page, url)
            except Exception as exc:  # noqa: BLE001
                message = str(exc).lower()
                if "target page, context or browser has been closed" not in message:
                    raise
                self._logger.warning(
                    "download_crop:page_recover_after_close url=%s attempt=%s",
                    url,
                    attempt + 1,
                )
                active_page = self._ensure_browser_page(browser, active_page, source_url=url)
        return self._open_browser_page(active_page, url)

    def _begin_image_capture(self, page):
        responses: list = []

        def _handle_response(response) -> None:
            try:
                resource_type = str(getattr(response.request, "resource_type", "") or "").lower()
            except Exception:  # noqa: BLE001
                resource_type = ""
            if resource_type not in {"image", "media"}:
                return
            responses.append(response)

        try:
            page.on("response", _handle_response)
            return {
                "page": page,
                "handler": _handle_response,
                "responses": responses,
            }
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:image_listener_start_failed")
            return None

    def _finish_image_capture(self, capture_state) -> list[dict[str, bytes | str]]:
        if not capture_state:
            return []

        page = capture_state.get("page")
        handler = capture_state.get("handler")
        responses = capture_state.get("responses") or []
        try:
            if page is not None and handler is not None and hasattr(page, "remove_listener"):
                page.remove_listener("response", handler)
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:image_listener_stop_failed")

        captured = []
        seen_urls: set[str] = set()
        for response in responses:
            try:
                url = str(response.url or "").strip()
                if not url or url in seen_urls:
                    continue
                status = int(response.status or 0)
                if status >= 400:
                    continue
                body = response.body()
                if not self._looks_like_reader_image(body):
                    continue
            except Exception:  # noqa: BLE001
                continue
            seen_urls.add(url)
            captured.append({"url": url, "body": body})
        return captured

    def _download_with_browser_engine(
        self,
        *,
        session_id: str,
        source_url: str,
        output_dir: Path,
        series_id: str | None,
        auto_next: int,
        headless: bool,
        allow_url_increment: bool,
        browser_cookie_header: str | None = None,
    ) -> dict:
        if self._prefer_drission_for_url(source_url):
            return self._download_happymh_with_drission(
                session_id=session_id,
                source_url=source_url,
                output_dir=output_dir,
                series_id=series_id,
                auto_next=auto_next,
                headless=headless,
                allow_url_increment=allow_url_increment,
                browser_cookie_header=browser_cookie_header,
            )

        total_chapters = max(1, auto_next + 1)
        chapter_results = []
        final_next_url = None
        status_reason = None
        max_empty_reader_skips = 32
        empty_reader_skip_streak = 0

        browser, page = self._build_browser_engine(
            source_url=source_url,
            headless=headless,
            browser_cookie_header=browser_cookie_header,
        )
        try:
            current_url = source_url
            stop_download = False
            for chapter_index in range(total_chapters):
                if stop_download:
                    break
                ch = chapter_index + 1
                if (
                    series_id
                    and chapter_index > 0
                    and self._download_series_service.has_chapter_url(series_id, current_url)
                ):
                    self._logger.info(
                        "download_crop:multi_chapter_stop reason=duplicate_history url=%s",
                        current_url,
                    )
                    final_next_url = None
                    status_reason = (
                        "Chap tiếp theo đã có trong lịch sử tải. "
                        "Hãy cập nhật link để tránh tải trùng."
                    )
                    break
                while True:
                    msg = f"Đang tải trang chương {ch}/{total_chapters}…"
                    if empty_reader_skip_streak > 0:
                        msg = (
                            f"Bỏ qua trang không ảnh ({empty_reader_skip_streak}), "
                            f"chuyển tới chương kế (slot {ch}/{total_chapters})…"
                        )
                    self._set_download_progress(
                        session_id,
                        {
                            "phase": "page",
                            "chapter_current": ch,
                            "chapter_total": total_chapters,
                            "image_current": 0,
                            "image_total": 0,
                            "message": msg,
                            "percent": None,
                        },
                    )
                    try:
                        chapter_result, page = self._download_single_chapter(
                            page,
                            browser,
                            current_url,
                            output_dir,
                            ch,
                            headless=headless,
                            session_id=session_id,
                            chapter_total=total_chapters,
                        )
                    except HumanVerificationRequiredError as exc:
                        self._logger.info(
                            "download_crop:multi_chapter_stop reason=human_verification url=%s",
                            current_url,
                        )
                        final_next_url = current_url
                        status_reason = str(exc)
                        stop_download = True
                        break
                    except Exception as exc:  # noqa: BLE001
                        self._logger.exception(
                            "download_crop:multi_chapter_stop reason=chapter_exception url=%s",
                            current_url,
                        )
                        final_next_url = current_url
                        status_reason = self._sanitize_user_error_message(str(exc))
                        stop_download = True
                        break

                    next_url = self._find_next_chapter_url(page, current_url)
                    if not next_url and allow_url_increment:
                        next_url = increment_chapter_url(current_url, 1)
                    if next_url == current_url:
                        self._logger.info(
                            "download_crop:multi_chapter_stop reason=next_url_same url=%s",
                            current_url,
                        )
                        next_url = None
                        status_reason = (
                            "Link chương tiếp theo bị lặp với link hiện tại. Hãy cập nhật link."
                        )
                    elif not next_url and chapter_index < total_chapters - 1:
                        status_reason = (
                            "Không suy ra được link chương tiếp theo. Hãy cập nhật link."
                        )

                    if not chapter_result["saved_paths"]:
                        if chapter_result.get("empty_reason"):
                            status_reason = str(chapter_result["empty_reason"])
                        if next_url and next_url != current_url:
                            empty_reader_skip_streak += 1
                            if empty_reader_skip_streak > max_empty_reader_skips:
                                self._logger.info(
                                    "download_crop:empty_reader_skip_cap url=%s next=%s",
                                    current_url,
                                    next_url,
                                )
                                final_next_url = next_url
                                status_reason = (
                                    "Đã bỏ qua quá nhiều trang không có ảnh liên tiếp. "
                                    "Hãy dán link chương trực tiếp hoặc kiểm tra trang nguồn."
                                )
                                stop_download = True
                                break
                            self._logger.info(
                                "download_crop:skip_empty_reader_page url=%s next=%s streak=%s",
                                current_url,
                                next_url,
                                empty_reader_skip_streak,
                            )
                            current_url = next_url
                            continue

                        chapter_result["next_url"] = next_url
                        chapter_results.append(chapter_result)
                        final_next_url = None
                        if not status_reason:
                            status_reason = (
                                "Trang này không có ảnh hợp lệ và không tìm được chương tiếp theo "
                                "(có thể hết chương hoặc trang lỗi)."
                            )
                        stop_download = True
                        break

                    empty_reader_skip_streak = 0
                    chapter_result["next_url"] = next_url
                    chapter_results.append(chapter_result)
                    if chapter_index >= total_chapters - 1:
                        final_next_url = next_url
                        break
                    if not next_url:
                        self._logger.info(
                            "download_crop:multi_chapter_stop reason=no_next_url after=%s",
                            current_url,
                        )
                        final_next_url = None
                        break
                    current_url = next_url
                    break
                if stop_download:
                    break
        finally:
            self._close_browser_engine(browser)

        return {
            "chapters": chapter_results,
            "next_url": final_next_url,
            "status_reason": status_reason,
        }

    @staticmethod
    def _prefer_drission_for_url(url: str) -> bool:
        return is_happymh_mangaread_url(url)

    def _build_drission_page(
        self,
        *,
        source_url: str,
        headless: bool,
        browser_cookie_header: str | None = None,
    ):
        if not DRISSION_AVAILABLE or ChromiumOptions is None or ChromiumPage is None:
            raise ValueError(
                "Thiếu dependency `DrissionPage`. Hãy cài `pip install DrissionPage` rồi tải lại HappyMH."
            )

        profile_root = self._browser_profile_path_for_url(source_url) / "drission"
        profile_root.mkdir(parents=True, exist_ok=True)
        options = ChromiumOptions()
        try:
            options.set_user_data_path(str(profile_root))
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:drission_profile_failed path=%s", profile_root)
        for arg in (
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
            "--lang=zh-CN,zh;q=0.9,vi;q=0.8,en;q=0.7",
            f"--user-agent={MOBILE_USER_AGENT}",
        ):
            try:
                options.set_argument(arg)
            except Exception:  # noqa: BLE001
                self._logger.debug("download_crop:drission_arg_failed arg=%s", arg)
        if headless:
            try:
                options.headless(True)
            except Exception:  # noqa: BLE001
                self._logger.debug("download_crop:drission_headless_failed")

        page = ChromiumPage(options)
        self._apply_drission_cookie_header(
            page,
            source_url,
            browser_cookie_header or self._env_cookie_header_for_url(source_url),
        )
        return page

    def _close_drission_page(self, page) -> None:
        for method_name in ("quit", "close"):
            method = getattr(page, method_name, None)
            if not callable(method):
                continue
            try:
                method()
                return
            except Exception:  # noqa: BLE001
                self._logger.debug("download_crop:drission_close_failed method=%s", method_name)

    def _apply_drission_cookie_header(
        self, page, source_url: str, cookie_header: str | None
    ) -> None:
        if not cookie_header:
            return
        parsed = urlparse(source_url)
        domain = parsed.hostname or "m.happymh.com"
        try:
            cookies = self._parse_cookie_header(cookie_header, source_url)
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("download_crop:drission_cookie_parse_failed error=%s", exc)
            return
        if not cookies:
            return
        try:
            page.get(f"{parsed.scheme or 'https'}://{domain}/")
            for cookie in cookies:
                js_cookie = (
                    f"{cookie['name']}={cookie['value']}; path=/; domain={domain}; SameSite=Lax"
                )
                page.run_js(f"document.cookie = {json.dumps(js_cookie)}")
            self._logger.info("download_crop:drission_cookie_header_applied count=%s", len(cookies))
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("download_crop:drission_cookie_apply_failed error=%s", exc)

    def _run_drission_js(self, page, script: str):
        return self._run_browser_js(page, script)

    def _drission_detect_happymh_block(self, page) -> str | None:
        try:
            info = self._run_drission_js(
                page,
                """
                () => ({
                  title: (document.title || '').trim(),
                  text: (document.body?.innerText || '').trim().slice(0, 1200),
                })
                """,
            )
        except Exception:  # noqa: BLE001
            return None
        title = str((info or {}).get("title") or "") if isinstance(info, dict) else ""
        text = str((info or {}).get("text") or "") if isinstance(info, dict) else ""
        sample = f"{title}\n{text}".lower()
        for marker in VERIFICATION_TEXT_MARKERS:
            if marker.lower() in sample:
                return "HappyMH đang yêu cầu xác minh Cloudflare. Hãy mở lại không headless, xác minh/profile/cookie rồi tải lại."
        if "网络错误" in sample or "页面可能已经过期" in sample:
            return (
                "HappyMH đang trả về cảnh báo mạng thay vì ảnh truyện. "
                "Hãy dùng profile/cookie đã xác minh hoặc thử tải lại không headless."
            )
        return None

    def _drission_scan_state(self, page) -> dict:
        try:
            result = self._run_drission_js(
                page,
                r"""
                () => {
                  const scans = Array.from(document.querySelectorAll('img[id^="scan"]'))
                    .map((img) => {
                      const match = String(img.id || '').match(/scan(\d+)/i);
                      return {
                        id: img.id || '',
                        index: match ? parseInt(match[1], 10) : 999999,
                        src: img.currentSrc || img.src || img.getAttribute('data-src') || '',
                        complete: Boolean(img.complete),
                        naturalWidth: Number(img.naturalWidth || 0),
                        naturalHeight: Number(img.naturalHeight || 0),
                      };
                    })
                    .filter((item) => item.src && item.src.includes('ruicdn.happymh.com'))
                    .sort((a, b) => a.index - b.index);
                  return {
                    y: Number(window.scrollY || window.pageYOffset || 0),
                    innerHeight: Number(window.innerHeight || 800),
                    scrollHeight: Number(Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)),
                    scans,
                    loadedCount: scans.filter((item) => item.complete && item.naturalWidth >= 100 && item.naturalHeight >= 80).length,
                  };
                }
                """,
            )
        except Exception:  # noqa: BLE001
            return {"y": 0, "innerHeight": 800, "scrollHeight": 0, "scans": [], "loadedCount": 0}
        return (
            result
            if isinstance(result, dict)
            else {"y": 0, "innerHeight": 800, "scrollHeight": 0, "scans": [], "loadedCount": 0}
        )

    def _drain_drission_packets(
        self, page, packet_bodies: dict[str, bytes], packet_order: list[str]
    ) -> int:
        added = 0
        listener = getattr(page, "listen", None)
        wait = getattr(listener, "wait", None) if listener is not None else None
        if not callable(wait):
            return 0
        deadline = time.monotonic() + 0.65
        while time.monotonic() < deadline:
            try:
                packet = wait(timeout=0.2)
            except Exception:  # noqa: BLE001
                break
            if not packet:
                break
            try:
                url = str(packet.request.url or "").strip()
                body = packet.response.body if packet.response is not None else None
            except Exception:  # noqa: BLE001
                continue
            if "ruicdn.happymh.com" not in url or url in packet_bodies:
                continue
            if not isinstance(body, (bytes, bytearray)):
                continue
            body_bytes = bytes(body)
            if not self._looks_like_reader_image(body_bytes):
                continue
            packet_bodies[url] = body_bytes
            packet_order.append(url)
            added += 1
        return added

    def _happymh_adaptive_scroll_drission(
        self,
        page,
        *,
        session_id: str,
        chapter_number: int,
        chapter_total: int,
        packet_bodies: dict[str, bytes],
        packet_order: list[str],
    ) -> dict:
        try:
            self._run_drission_js(page, "() => window.scrollTo(0, 0)")
        except Exception:  # noqa: BLE001
            pass
        last_packet_count = len(packet_order)
        last_loaded_count = 0
        stagnant_rounds = 0
        for step_index in range(180):
            added = self._drain_drission_packets(page, packet_bodies, packet_order)
            state = self._drission_scan_state(page)
            y = int(float(state.get("y") or 0))
            viewport = max(500, int(float(state.get("innerHeight") or 800)))
            scroll_height = int(float(state.get("scrollHeight") or 0))
            scans = state.get("scans") if isinstance(state.get("scans"), list) else []
            loaded_count = int(float(state.get("loadedCount") or 0))
            if session_id:
                self._set_download_progress(
                    session_id,
                    {
                        "phase": "page",
                        "chapter_current": chapter_number,
                        "chapter_total": chapter_total,
                        "image_current": len(packet_order),
                        "image_total": max(len(scans), len(packet_order), 0),
                        "message": (
                            f"Chương {chapter_number}/{chapter_total}: đang cuộn HappyMH "
                            f"({len(packet_order)} packet, {loaded_count} ảnh đã load)…"
                        ),
                        "percent": None,
                    },
                )
            progressed = (
                added > 0
                or len(packet_order) > last_packet_count
                or loaded_count > last_loaded_count
            )
            near_bottom = scroll_height > 0 and y + viewport >= scroll_height - 24
            if progressed:
                stagnant_rounds = 0
            else:
                stagnant_rounds += 1
            if near_bottom and stagnant_rounds >= 8:
                break
            last_packet_count = len(packet_order)
            last_loaded_count = loaded_count
            next_y = (
                min(scroll_height, y + max(420, int(viewport * 0.85))) if scroll_height else y + 700
            )
            try:
                self._run_drission_js(page, f"() => window.scrollTo(0, {next_y})")
            except Exception:  # noqa: BLE001
                break
            time.sleep(0.12 if progressed else 0.28)
        self._drain_drission_packets(page, packet_bodies, packet_order)
        return self._drission_scan_state(page)

    @staticmethod
    def _ordered_happymh_packet_urls(packet_order: list[str], scan_urls: list[str]) -> list[str]:
        packet_set = set(packet_order)
        ordered: list[str] = []
        for url in scan_urls:
            if url in packet_set and url not in ordered:
                ordered.append(url)
        for url in packet_order:
            if url not in ordered:
                ordered.append(url)
        return ordered

    def _save_happymh_packet_images(
        self,
        *,
        packet_urls: list[str],
        packet_bodies: dict[str, bytes],
        output_dir: Path,
        source_url: str,
        chapter_number: int,
        session_id: str,
        chapter_total: int,
    ) -> list[str]:
        slug, detected_chapter = guess_slug_and_chapter(source_url)
        chapter_label = detected_chapter if detected_chapter is not None else chapter_number
        saved: list[str] = []
        total = len(packet_urls)
        for index, image_url in enumerate(packet_urls, start=1):
            body = packet_bodies.get(image_url)
            if not body or not self._looks_like_reader_image(body):
                continue
            if session_id and total > 0:
                self._set_download_progress(
                    session_id,
                    {
                        "phase": "image",
                        "chapter_current": chapter_number,
                        "chapter_total": chapter_total,
                        "image_current": index,
                        "image_total": total,
                        "message": f"Chương {chapter_number}/{chapter_total} — lưu ảnh {index}/{total}",
                        "percent": self._download_percent_for_image(
                            chapter_number, chapter_total, index, total
                        ),
                    },
                )
            extension = Path(urlparse(image_url).path).suffix.lower()
            if extension not in IMG_EXTS:
                extension = ".jpg"
            target_path = output_dir / f"{slug}_c{chapter_label:03d}_{index:03d}{extension}"
            target_path.write_bytes(body)
            saved.append(str(target_path))
        return saved

    def _download_happymh_chapter_with_drission(
        self,
        page,
        *,
        source_url: str,
        output_dir: Path,
        chapter_number: int,
        chapter_total: int,
        session_id: str,
        headless: bool,
    ) -> dict:
        listener = getattr(page, "listen", None)
        start = getattr(listener, "start", None) if listener is not None else None
        if callable(start):
            start("ruicdn.happymh.com")
        self._set_download_progress(
            session_id,
            {
                "phase": "page",
                "chapter_current": chapter_number,
                "chapter_total": chapter_total,
                "image_current": 0,
                "image_total": 0,
                "message": f"Chương {chapter_number}/{chapter_total}: mở HappyMH bằng DrissionPage…",
                "percent": None,
            },
        )
        page.get(source_url)
        time.sleep(1.2)
        block_reason = self._drission_detect_happymh_block(page)
        if block_reason:
            if headless:
                raise HumanVerificationRequiredError(block_reason)
            time.sleep(2.0)
            block_reason = self._drission_detect_happymh_block(page)
            if block_reason:
                raise HumanVerificationRequiredError(block_reason)

        packet_bodies: dict[str, bytes] = {}
        packet_order: list[str] = []
        final_state = self._happymh_adaptive_scroll_drission(
            page,
            session_id=session_id,
            chapter_number=chapter_number,
            chapter_total=chapter_total,
            packet_bodies=packet_bodies,
            packet_order=packet_order,
        )
        scans = final_state.get("scans") if isinstance(final_state.get("scans"), list) else []
        scan_urls = [str(item.get("src") or "").strip() for item in scans if isinstance(item, dict)]
        scan_urls = [url for url in scan_urls if url]
        packet_urls = self._ordered_happymh_packet_urls(packet_order, scan_urls)
        saved = self._save_happymh_packet_images(
            packet_urls=packet_urls,
            packet_bodies=packet_bodies,
            output_dir=output_dir,
            source_url=source_url,
            chapter_number=chapter_number,
            session_id=session_id,
            chapter_total=chapter_total,
        )
        slug, detected_chapter = guess_slug_and_chapter(source_url)
        chapter_label = detected_chapter if detected_chapter is not None else chapter_number
        empty_reason = None
        if not saved:
            empty_reason = (
                "Không bắt được packet ảnh HappyMH từ ruicdn.happymh.com. "
                "Hãy thử không headless, profile/cookie đã xác minh, hoặc kiểm tra link chương."
            )
        self._logger.info(
            "download_crop:drission_happymh_result url=%s packets=%s scans=%s saved=%s",
            source_url,
            len(packet_order),
            len(scan_urls),
            len(saved),
        )
        return {
            "source_url": source_url,
            "chapter_label": str(chapter_label),
            "chapter_number": detected_chapter if detected_chapter is not None else chapter_number,
            "image_count": len(saved),
            "saved_paths": saved,
            "status": "downloaded" if saved else "empty",
            "empty_reason": empty_reason,
        }

    def _download_happymh_with_drission(
        self,
        *,
        session_id: str,
        source_url: str,
        output_dir: Path,
        series_id: str | None,
        auto_next: int,
        headless: bool,
        allow_url_increment: bool,
        browser_cookie_header: str | None = None,
    ) -> dict:
        total_chapters = max(1, auto_next + 1)
        chapter_results: list[dict] = []
        final_next_url = None
        status_reason = None
        page = self._build_drission_page(
            source_url=source_url,
            headless=headless,
            browser_cookie_header=browser_cookie_header,
        )
        try:
            current_url = source_url
            for chapter_index in range(total_chapters):
                if (
                    series_id
                    and chapter_index > 0
                    and self._download_series_service.has_chapter_url(series_id, current_url)
                ):
                    status_reason = "Chap tiếp theo đã có trong lịch sử tải. Hãy cập nhật link để tránh tải trùng."
                    break
                chapter_number = chapter_index + 1
                chapter_result = self._download_happymh_chapter_with_drission(
                    page,
                    source_url=current_url,
                    output_dir=output_dir,
                    chapter_number=chapter_number,
                    chapter_total=total_chapters,
                    session_id=session_id,
                    headless=headless,
                )
                next_url = self._find_next_chapter_url(page, current_url)
                if not next_url and allow_url_increment:
                    next_url = increment_chapter_url(current_url, 1)
                if next_url == current_url:
                    next_url = None
                    status_reason = (
                        "Link chương tiếp theo bị lặp với link hiện tại. Hãy cập nhật link."
                    )
                elif not next_url and chapter_index < total_chapters - 1:
                    status_reason = "Không suy ra được link chương tiếp theo. Hãy cập nhật link."
                chapter_result["next_url"] = next_url
                chapter_results.append(chapter_result)
                if not chapter_result.get("saved_paths"):
                    status_reason = chapter_result.get("empty_reason") or status_reason
                    final_next_url = next_url
                    break
                if chapter_index >= total_chapters - 1:
                    final_next_url = next_url
                    break
                if not next_url:
                    final_next_url = None
                    break
                current_url = next_url
        except HumanVerificationRequiredError as exc:
            final_next_url = source_url
            status_reason = str(exc)
        except Exception as exc:  # noqa: BLE001
            self._logger.exception("download_crop:drission_happymh_failed url=%s", source_url)
            final_next_url = source_url
            status_reason = self._sanitize_user_error_message(str(exc))
        finally:
            self._close_drission_page(page)
        return {
            "chapters": chapter_results,
            "next_url": final_next_url,
            "status_reason": status_reason,
        }

    def _detect_human_verification(self, page) -> str | None:
        try:
            result = self._run_browser_js(
                page,
                """
                () => {
                  const text = `${document.title || ''}\n${document.body?.innerText || ''}`.toLowerCase();
                  const markers = %s;
                  const selectors = [
                    '[name="cf-turnstile-response"]',
                    '.cf-turnstile',
                    'iframe[src*="turnstile"]',
                    'iframe[src*="captcha"]',
                    'iframe[src*="challenge"]',
                    '.g-recaptcha',
                    '.h-captcha',
                    '#challenge-running',
                    '#cf-challenge-running',
                    '[data-sitekey]',
                    'input[name="cf_captcha_kind"]',
                  ];
                  const textMatch = markers.find((item) => text.includes(item));
                  const selectorMatch = selectors.find((item) => document.querySelector(item));
                  return textMatch || selectorMatch || '';
                }
                """ % json.dumps(list(VERIFICATION_TEXT_MARKERS), ensure_ascii=False),
            )
        except Exception:  # noqa: BLE001
            return None
        normalized = str(result or "").strip()
        return normalized or None

    def _wait_for_human_verification_if_needed(
        self,
        page,
        *,
        session_id: str | None,
        chapter_number: int,
        chapter_total: int | None,
        headless: bool,
    ) -> None:
        reason = self._detect_human_verification(page)
        if not reason:
            return

        if headless:
            raise HumanVerificationRequiredError(
                "Trang đang yêu cầu xác minh (Cloudflare / Turnstile). "
                "Hãy tắt «Trình duyệt headless» trong Tùy chọn nâng cao rồi tải lại, "
                "hoặc dán cookie từ Chrome sau khi đã tick xác minh."
            )

        chapter_cap = chapter_total if chapter_total is not None else 1
        if session_id:
            self._set_download_progress(
                session_id,
                {
                    "phase": "verification",
                    "chapter_current": chapter_number,
                    "chapter_total": chapter_cap,
                    "image_current": 0,
                    "image_total": 0,
                    "message": (
                        f"Chương {chapter_number}/{chapter_cap}: Cloudflare cần xác minh. "
                        "Tick «Xác minh bạn là con người» trong cửa sổ trình duyệt — tool sẽ tự tiếp tục."
                    ),
                    "percent": None,
                },
            )

        # Tối đa ~2,5 phút: Turnstile đôi khi chậm sau khi tick.
        for _ in range(100):
            time.sleep(1.5)
            reason = self._detect_human_verification(page)
            if not reason:
                time.sleep(1.2)
                return

        raise HumanVerificationRequiredError(
            "Vẫn còn màn xác minh Cloudflare sau vài phút. "
            "Hãy thử dán cookie từ Chrome (sau khi đã xác minh tay) vào ô Cookie HappyMH, rồi tải lại."
        )

    @staticmethod
    def _looks_like_html(body: bytes) -> bool:
        sample = body[:512].lstrip().lower()
        return (
            sample.startswith(b"<!doctype html")
            or sample.startswith(b"<html")
            or sample.startswith(b"<script")
            or b"<head" in sample
            or b"<body" in sample
        )

    def _fetch_image_bytes_via_js(
        self,
        page,
        image_url: str,
    ) -> bytes | None:
        """
        Fetch image qua JavaScript fetch() trong page context.
        Bypass CORS và hotlink protection tương tự WIN_THICH_NAC Method 2.
        """
        try:
            # Execute JavaScript fetch trong page context
            result = self._run_browser_js(
                page,
                f"""
                async () => {{
                    try {{
                        const response = await fetch({json.dumps(image_url)}, {{
                            credentials: 'include',
                            mode: 'no-cors',
                            cache: 'no-cache'
                        }});

                        if (!response.ok && response.status !== 0) {{
                            throw new Error('HTTP ' + response.status);
                        }}

                        const arrayBuffer = await response.arrayBuffer();
                        const bytes = new Uint8Array(arrayBuffer);

                        // Convert to base64 in chunks to avoid stack overflow
                        let base64 = '';
                        const chunkSize = 8192;
                        for (let i = 0; i < bytes.length; i += chunkSize) {{
                            const chunk = bytes.subarray(i, Math.min(i + chunkSize, bytes.length));
                            base64 += String.fromCharCode(...chunk);
                        }}

                        return btoa(base64);
                    }} catch (e) {{
                        return null;
                    }}
                }}
                """,
            )

            if not result:
                return None

            # Decode base64 to bytes
            import base64

            return base64.b64decode(result)

        except Exception:  # noqa: BLE001
            return None

    def _fetch_image_bytes(
        self,
        page,
        image_url: str,
        referer_url: str,
        *,
        user_agent: str,
    ) -> bytes | None:
        """
        Fetch image với dual-method strategy:
        Method 1: context.request API (có Referer + headers)
        Method 2: JavaScript fetch trong page (bypass CORS)
        """
        # Method 1: Context request API (original method)
        context = getattr(page, "context", None)
        if callable(context):
            context = context()
        request_api = getattr(context, "request", None) if context is not None else None

        if request_api is not None:
            try:
                response = request_api.get(
                    image_url,
                    timeout=30_000,
                    headers={
                        "User-Agent": user_agent,
                        "Referer": referer_url,
                        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
                        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
                        "Cache-Control": "no-cache",
                        "Pragma": "no-cache",
                    },
                )
                if response.ok:
                    body = response.body()
                    if body:
                        content_type = str(response.headers.get("content-type") or "").lower()
                        if (
                            "text/html" in content_type or "application/xhtml+xml" in content_type
                        ) and self._looks_like_html(body):
                            pass  # Try method 2
                        elif self._looks_like_html(body):
                            pass  # Try method 2
                        elif self._looks_like_reader_image(body):
                            return body
            except Exception:  # noqa: BLE001
                pass  # Try method 2

        # Method 2: JavaScript fetch (bypass CORS/hotlink)
        self._logger.debug("download_crop:trying_js_fetch url=%s", image_url)
        body = self._fetch_image_bytes_via_js(page, image_url)
        if body and self._looks_like_reader_image(body):
            self._logger.info("download_crop:js_fetch_success url=%s", image_url)
            return body

        if context is not None:
            img_page = None
            try:
                img_page = context.new_page()
                nav = img_page.goto(image_url, wait_until="commit", timeout=30_000)
                if nav and getattr(nav, "ok", False):
                    body = nav.body()
                    if body and self._looks_like_reader_image(body):
                        self._logger.info(
                            "download_crop:navigation_fetch_success url=%s", image_url
                        )
                        return body
            except Exception:  # noqa: BLE001
                pass
            finally:
                if img_page is not None:
                    try:
                        img_page.close()
                    except Exception:  # noqa: BLE001
                        pass

        return None

    @staticmethod
    def _looks_like_reader_image(body: bytes) -> bool:
        if not body or len(body) < 1024:
            return False
        try:
            with Image.open(BytesIO(body)) as image:
                width, height = image.size
                image_format = str(image.format or "").upper()
        except Exception:  # noqa: BLE001
            return False
        if image_format == "SVG":
            return False
        return width >= 240 and height >= 80

    def _nudge_lazy_images(self, page) -> None:
        try:
            self._run_browser_js(
                page,
                """
                () => {
                  function isPlaceholder(value) {
                    if (!value || typeof value !== 'string') return true;
                    const v = value.trim().toLowerCase();
                    return !v || v.startsWith('data:') || v.endsWith('/blank.gif') || v.endsWith('/blank.png');
                  }
                  for (const node of Array.from(document.querySelectorAll('img'))) {
                    const lazy =
                      node.getAttribute('data-src') ||
                      node.getAttribute('data-lazy-src') ||
                      node.getAttribute('data-original') ||
                      node.getAttribute('data-img') ||
                      node.getAttribute('data-imgurl') ||
                      node.getAttribute('data-image') ||
                      node.getAttribute('data-echo') ||
                      node.getAttribute('data-url');
                    const currentSrc = node.getAttribute('src') || node.currentSrc || '';
                    if (lazy && isPlaceholder(currentSrc)) {
                      node.setAttribute('src', lazy);
                    }
                    const lazySrcset =
                      node.getAttribute('data-srcset') ||
                      node.getAttribute('data-lazy-srcset') ||
                      node.getAttribute('data-set');
                    if (lazySrcset && isPlaceholder(node.getAttribute('srcset') || '')) {
                      node.setAttribute('srcset', lazySrcset);
                    }
                    try {
                      node.loading = 'eager';
                      node.decoding = 'sync';
                    } catch (e) {
                      /* ignore */
                    }
                  }
                }
                """,
            )
        except Exception:  # noqa: BLE001
            self._logger.debug("download_crop:lazy_image_nudge_failed")

    def _happymh_network_warning_sample(self, page) -> str | None:
        if not is_happymh_mangaread_url(str(getattr(page, "url", "") or "")):
            return None
        info = self._collect_reader_debug_info(page)
        sample = str(info.get("body_text_sample") or "")
        if "网络错误" in sample or "页面可能已经过期" in sample:
            return sample
        return None

    def _recover_happymh_network_warning(self, page) -> bool:
        recovered = False
        for attempt in range(2):
            if not self._happymh_network_warning_sample(page):
                return recovered
            try:
                self._logger.info(
                    "download_crop:happymh_network_warning_refresh attempt=%s",
                    attempt + 1,
                )
                page.reload(wait_until="domcontentloaded", timeout=60_000)
                time.sleep(4.0)
                self._nudge_lazy_images(page)
                self._smart_scroll(page)
                recovered = True
            except Exception:  # noqa: BLE001
                self._logger.debug("download_crop:happymh_network_warning_refresh_failed")
                return recovered
        return recovered and not self._happymh_network_warning_sample(page)

    def _collect_reader_debug_info(self, page) -> dict[str, str | int]:
        try:
            result = self._run_browser_js(
                page,
                """
                () => ({
                  title: (document.title || '').trim(),
                  img_count: document.querySelectorAll('img').length,
                  script_count: document.scripts.length,
                  body_text_sample: (document.body?.innerText || '').trim().slice(0, 280),
                })
                """,
            )
        except Exception:  # noqa: BLE001
            return {}
        if isinstance(result, dict):
            return result
        return {}

    def _download_single_chapter(
        self,
        page,
        browser,
        url: str,
        output_dir: Path,
        chapter_number: int,
        *,
        headless: bool,
        session_id: str | None = None,
        chapter_total: int | None = None,
    ) -> tuple[dict, object]:
        try:
            page = self._open_browser_page_with_recovery(browser, page, url)

            # Lấy user agent từ page
            user_agent = self._run_browser_js(page, "() => navigator.userAgent") or "Mozilla/5.0"

            capture_state = self._begin_image_capture(page)
            self._wait_for_human_verification_if_needed(
                page,
                session_id=session_id,
                chapter_number=chapter_number,
                chapter_total=chapter_total,
                headless=headless,
            )

            image_urls: list[str] = []
            for attempt in range(4):
                time.sleep(4.0 if attempt == 0 else 2.2)
                self._nudge_lazy_images(page)
                self._smart_scroll(page)
                image_urls = self._collect_image_urls(page)
                if image_urls:
                    break
                if self._recover_happymh_network_warning(page):
                    image_urls = self._collect_image_urls(page)
                    if image_urls:
                        break
                self._wait_for_human_verification_if_needed(
                    page,
                    session_id=session_id,
                    chapter_number=chapter_number,
                    chapter_total=chapter_total,
                    headless=headless,
                )

            if not image_urls and self._detect_human_verification(page):
                raise HumanVerificationRequiredError(
                    "Trang vẫn đang yêu cầu xác minh (Cloudflare). "
                    "Hãy tick «Xác minh bạn là con người» trong cửa sổ trình duyệt, đợi vào được trang đọc, rồi bấm tải lại."
                )

            packet_image_bodies: dict[str, bytes] = {}
            packet_image_order: list[str] = []
            for item in self._finish_image_capture(capture_state):
                packet_url = str(item.get("url") or "").strip()
                packet_body = item.get("body")
                if (
                    not packet_url
                    or packet_url in packet_image_bodies
                    or not isinstance(packet_body, (bytes, bytearray))
                ):
                    continue
                packet_image_bodies[packet_url] = bytes(packet_body)
                packet_image_order.append(packet_url)

            if packet_image_order:
                self._logger.info(
                    "download_crop:captured_network_images url=%s count=%s",
                    url,
                    len(packet_image_order),
                )

            if not image_urls and packet_image_order:
                image_urls = packet_image_order
                self._logger.info(
                    "download_crop:using_network_image_fallback url=%s count=%s",
                    url,
                    len(image_urls),
                )

            slug, detected_chapter = guess_slug_and_chapter(url)
            chapter_label = detected_chapter if detected_chapter is not None else chapter_number
            saved = []
            if not image_urls:
                debug_info = self._collect_reader_debug_info(page)
                self._logger.warning(
                    "download_crop:no_img_urls_from_page url=%s title=%s img_count=%s script_count=%s sample=%s",
                    url,
                    debug_info.get("title", ""),
                    debug_info.get("img_count", 0),
                    debug_info.get("script_count", 0),
                    debug_info.get("body_text_sample", ""),
                )
            else:
                self._logger.info(
                    "download_crop:collected_image_candidates url=%s count=%s", url, len(image_urls)
                )
            total_urls = len(image_urls)
            chapter_cap = chapter_total if chapter_total is not None else 1
            for index, image_url in enumerate(image_urls, start=1):
                if session_id and chapter_total is not None and total_urls > 0:
                    pct = self._download_percent_for_image(
                        chapter_number, chapter_total, index, total_urls
                    )
                    self._set_download_progress(
                        session_id,
                        {
                            "phase": "image",
                            "chapter_current": chapter_number,
                            "chapter_total": chapter_cap,
                            "image_current": index,
                            "image_total": total_urls,
                            "message": f"Chương {chapter_number}/{chapter_cap} — ảnh {index}/{total_urls}",
                            "percent": pct,
                        },
                    )
                extension = Path(urlparse(image_url).path).suffix.lower()
                if extension not in IMG_EXTS:
                    extension = ".jpg"
                file_name = f"{slug}_c{chapter_label:03d}_{index:03d}{extension}"
                target_path = output_dir / file_name
                body = packet_image_bodies.get(image_url)
                if not body:
                    body = self._fetch_image_bytes(
                        page,
                        image_url,
                        url,
                        user_agent=user_agent,
                    )
                if body:
                    target_path.write_bytes(body)
                    saved.append(str(target_path))
            empty_reason = None
            if not saved and image_urls:
                self._logger.warning(
                    "download_crop:all_image_downloads_failed url=%s tried=%s",
                    url,
                    len(image_urls),
                )
            if not saved:
                debug_info = self._collect_reader_debug_info(page)
                sample = str(debug_info.get("body_text_sample") or "")
                if "网络错误" in sample or "页面可能已经过期" in sample:
                    empty_reason = (
                        "HappyMH đang trả về cảnh báo mạng thay vì ảnh truyện. "
                        "Hãy mở bằng Chrome/Edge thật, làm mới hoặc dán cookie HappyMH đã đăng nhập/xác minh rồi tải lại."
                    )
            return {
                "source_url": url,
                "chapter_label": str(chapter_label),
                "chapter_number": (
                    detected_chapter if detected_chapter is not None else chapter_number
                ),
                "image_count": len(saved),
                "saved_paths": saved,
                "status": "downloaded" if saved else "empty",
                "empty_reason": empty_reason,
            }, page
        except Exception as e:
            self._logger.error(
                "download_crop:chapter_download_failed url=%s error=%s",
                url,
                str(e),
            )
            raise

    def _smart_scroll(self, page) -> None:
        """Lazy-load: cuß╗Ön xuß╗æng theo viewport, lß║╖p chß╗ë khi trang cao th├¬m ΓÇö kh├┤ng cuß╗Ön l├¬n ─æß║ºu lß║╖p lß║íi."""
        self._run_browser_js(page, "() => window.scrollTo(0, 0)")
        time.sleep(0.12)
        for round_idx in range(12):
            height = int(
                self._run_browser_js(
                    page,
                    "() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)",
                )
                or 0
            )
            if height < 8:
                break
            vh = int(self._run_browser_js(page, "() => window.innerHeight || 800") or 800)
            step = max(380, int(vh * 0.88))
            y_start = (
                0
                if round_idx == 0
                else int(
                    self._run_browser_js(page, "() => window.scrollY || window.pageYOffset || 0")
                    or 0
                )
            )
            y = float(y_start)
            while y < height:
                yy = int(min(y, height))
                self._run_browser_js(page, f"() => window.scrollTo(0, {yy})")
                time.sleep(0.16)
                y += step
            self._run_browser_js(page, "() => window.scrollTo(0, document.body.scrollHeight)")
            time.sleep(0.75)
            new_h = int(
                self._run_browser_js(
                    page,
                    "() => Math.max(document.body.scrollHeight, document.documentElement.scrollHeight)",
                )
                or 0
            )
            if new_h <= height + 8:
                break

    def _collect_image_urls(self, page) -> list[str]:
        """Thu URL ß║únh: ╞░u ti├¬n id scan0/scan1 (HappyMHΓÇª), bß╗Å data: URI, fallback reader th╞░ß╗¥ng."""
        try:
            raw_urls = (
                self._run_browser_js(
                    page,
                    r"""
                () => {
              const IMAGE_EXT_RE = /\\.(?:jpe?g|png|webp|gif|avif)(?:[?#][^"'\\s]*)?$/i;
              function firstFromSrcset(s) {
                if (!s || typeof s !== 'string') return null;
                const m = s.trim().split(',')[0].trim().split(/\\s+/)[0];
                return m || null;
              }
              function absUrl(s) {
                if (!s || typeof s !== 'string' || s.startsWith('data:')) return null;
                try {
                  const u = new URL(s, location.href).href;
                  return u.startsWith('data:') ? null : u;
                } catch (e) {
                  return null;
                }
              }
              function firstHttpFromImg(node) {
                const candidates = [
                  node.currentSrc,
                  node.src,
                  node.getAttribute('data-src'),
                  node.getAttribute('data-lazy-src'),
                  node.getAttribute('data-original'),
                  node.getAttribute('data-img'),
                  node.getAttribute('data-imgurl'),
                  node.getAttribute('data-image'),
                  node.getAttribute('data-echo'),
                  node.getAttribute('data-url'),
                  node.getAttribute('data-srcset') ? firstFromSrcset(node.getAttribute('data-srcset')) : null,
                  node.getAttribute('srcset') ? firstFromSrcset(node.getAttribute('srcset')) : null,
                  node.getAttribute('data-lazy-srcset') ? firstFromSrcset(node.getAttribute('data-lazy-srcset')) : null,
                  node.getAttribute('data-set') ? firstFromSrcset(node.getAttribute('data-set')) : null,
                ];
                for (const value of candidates) {
                  if (!value || typeof value !== 'string' || value.startsWith('data:')) continue;
                  const u = absUrl(value);
                  if (u && /^https?:\\/\\//i.test(u)) return u;
                }
                return null;
              }
              function push(out, value) {
                const u = absUrl(value);
                if (!u || !/^https?:\\/\\//i.test(u)) return;
                out.push(u);
              }
              function collectFromScriptText(out, text) {
                if (!text || typeof text !== 'string') return;
                const normalizedText = text.split('\\\\/').join('/');
                const matches = normalizedText.match(/https?:\/\/[^"'\s]+/gi) || [];
                for (const raw of matches) {
                  if (IMAGE_EXT_RE.test(raw) || /\\/uploads\\//i.test(raw) || /\\/comic\\//i.test(raw)) {
                    push(out, raw);
                  }
                }
                const protocolLess = normalizedText.match(/\/\/[^"'\s]+/gi) || [];
                for (const raw of protocolLess) {
                  if (IMAGE_EXT_RE.test(raw) || /\\/uploads\\//i.test(raw) || /\\/comic\\//i.test(raw)) {
                    push(out, `https:${raw}`);
                  }
                }
                const relative = normalizedText.match(/(?:\/|\.\/)[^"'\s]+\.(?:jpe?g|png|webp|gif|avif)(?:\?[^"'\s]*)?/gi) || [];
                for (const raw of relative) {
                  push(out, raw);
                }
              }
              const imgs = Array.from(document.querySelectorAll('img'));
              const scanImgs = imgs
                .filter((im) => im.id && im.id.match(/^scan\\d+$/i))
                .sort((a, b) => {
                  const na = parseInt(String(a.id).replace(/^scan/i, ''), 10);
                  const nb = parseInt(String(b.id).replace(/^scan/i, ''), 10);
                  if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
                  return String(a.id).localeCompare(String(b.id));
                });
              const out = [];
              if (scanImgs.length > 0) {
                for (const node of scanImgs) {
                  const u = firstHttpFromImg(node);
                  if (u) out.push(u);
                }
              } else {
                for (const node of imgs) {
                  const u = firstHttpFromImg(node);
                  if (u) out.push(u);
                }
                for (const src of document.querySelectorAll('picture source[srcset]')) {
                  const raw = firstFromSrcset(src.getAttribute('srcset') || '');
                  if (raw && !raw.startsWith('data:')) {
                    const u = absUrl(raw);
                    if (u && /^https?:\\/\\//i.test(u)) out.push(u);
                  }
                }
                const nodes = document.querySelectorAll('body *');
                for (let i = 0; i < nodes.length; i++) {
                  const bg = getComputedStyle(nodes[i]).backgroundImage;
                  if (!bg || !bg.startsWith('url(')) continue;
                  const m = bg.match(/url\\(["']?([^"')]+)["']?\\)/);
                  if (!m || !m[1] || m[1].startsWith('data:')) continue;
                  const u = absUrl(m[1]);
                  if (u && /^https?:\\/\\//i.test(u)) out.push(u);
                }
                for (const node of Array.from(nodes)) {
                  if (!node.attributes) continue;
                  for (const attr of Array.from(node.attributes)) {
                    const name = String(attr.name || '').toLowerCase();
                    const value = String(attr.value || '').trim();
                    if (!value || value.startsWith('data:')) continue;
                    if (
                      name.includes('src') ||
                      name.includes('img') ||
                      name.includes('image') ||
                      name.includes('poster') ||
                      name.includes('thumb') ||
                      name.includes('cover')
                    ) {
                      if (value.includes(',')) {
                        const first = firstFromSrcset(value);
                        if (first) push(out, first);
                      } else if (
                        IMAGE_EXT_RE.test(value) ||
                        /^https?:\\/\\//i.test(value) ||
                        value.startsWith('//') ||
                        value.startsWith('/')
                      ) {
                        push(out, value);
                      }
                    }
                  }
                }
                for (const script of Array.from(document.scripts)) {
                  collectFromScriptText(out, script.textContent || '');
                }
              }
              return out;
            }
                """,
                )
                or []
            )
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("download_crop:image_url_js_failed error=%s", exc)
            return []
        seen = set()
        resolved = []
        for candidate in raw_urls:
            if not candidate:
                continue
            normalized = candidate.strip()
            if normalized.lower().startswith("data:"):
                continue
            if normalized.startswith("//"):
                normalized = f"https:{normalized}"
            if not normalized.lower().startswith(("http://", "https://")):
                continue
            parsed = urlparse(normalized)
            suffix = Path(parsed.path.lower()).suffix
            if suffix not in IMG_EXTS:
                continue
            if normalized in seen:
                continue
            seen.add(normalized)
            resolved.append(normalized)
        # Giß╗» thß╗⌐ tß╗▒ DOM / scan ΓÇö kh├┤ng sort theo URL (hash CDN l├ám ─æß║úo trang)
        return resolved

    def _happymh_find_next_reader_url(self, page, current_url: str) -> str | None:
        """Cùng slug, id tiếp theo (id > id hiện tại) — ID HappyMH không +1 tuần tự."""
        if not is_happymh_mangaread_url(current_url):
            return None
        try:
            cu = json.dumps(current_url)
            raw = self._run_browser_js(
                page,
                f"""
                () => {{
                  const currentUrl = {cu};
                  function abs(href) {{
                    if (!href || typeof href !== 'string') return null;
                    const t = href.trim();
                    if (!t || t.toLowerCase().startsWith('javascript:')) return null;
                    try {{
                      return new URL(t, location.href).href;
                    }} catch (e) {{
                      return null;
                    }}
                  }}
                  let slug = null;
                  let curId = NaN;
                  try {{
                    const u = new URL(currentUrl, location.href);
                    let m = u.pathname.match(/\\/mangaread\\/([^/]+)\\/(\\d+)\\/?$/i);
                    if (m) {{
                      slug = m[1];
                      curId = parseInt(m[2], 10);
                    }} else {{
                      m = u.pathname.match(/\\/manga\\/read\\/([^/]+\\/[^/]+)\\/(\\d+)\\/?$/i);
                      if (m) {{
                        slug = m[1];
                        curId = parseInt(m[2], 10);
                      }}
                    }}
                  }} catch (e) {{
                    return null;
                  }}
                  if (!slug || !Number.isFinite(curId)) return null;
                  const seen = new Map();
                  function consider(href) {{
                    const full = abs(href);
                    if (!full) return;
                    try {{
                      const p = new URL(full).pathname;
                      let m = p.match(/\\/mangaread\\/([^/]+)\\/(\\d+)/i);
                      if (!m) m = p.match(/\\/manga\\/read\\/([^/]+\\/[^/]+)\\/(\\d+)/i);
                      if (!m || m[1] !== slug) return;
                      const id = parseInt(m[2], 10);
                      if (!Number.isFinite(id) || id === curId) return;
                      if (!seen.has(id) || seen.get(id).length > full.length) {{
                        seen.set(id, full);
                      }}
                    }} catch (e) {{
                      /* ignore */
                    }}
                  }}
                  document.querySelectorAll('a[href]').forEach((a) => consider(a.href));
                  document.querySelectorAll('[data-href]').forEach((el) => {{
                    consider(el.getAttribute('data-href') || '');
                  }});
                  const ids = Array.from(seen.keys()).filter((id) => id > curId).sort((a, b) => a - b);
                  if (ids.length) {{
                    return seen.get(ids[0]);
                  }}
                  return null;
                }}
                """,
            )
        except Exception:  # noqa: BLE001
            return None
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        return None

    def _find_next_chapter_url(self, page, current_url: str) -> str | None:
        """T├¼m link ch╞░╞íng tiß║┐p: rel=next, nh├ún/aria, hoß║╖c URL c├│ sß╗æ ch╞░╞íng = hiß╗çn tß║íi + 1."""
        rel_next = self._run_browser_js(
            page,
            """
            () => {
              function pick(h) {
                if (!h || typeof h !== 'string') return null;
                const t = h.trim();
                if (!t || t.toLowerCase().startsWith('javascript:')) return null;
                return t;
              }
              const ln = document.querySelector('link[rel~="next"]');
              if (ln && ln.href) {
                const p = pick(ln.href);
                if (p) return p;
              }
              const an = document.querySelector('a[rel~="next"][href]');
              if (an && an.href) {
                const p = pick(an.href);
                if (p) return p;
              }
              return null;
            }
            """,
        )
        if rel_next and isinstance(rel_next, str) and rel_next.strip():
            return urljoin(current_url, rel_next.strip())

        candidates = (
            self._run_browser_js(
                page,
                """
            () => Array.from(document.querySelectorAll('a[href]'))
              .map((anchor) => ({
                href: anchor.href,
                text: (anchor.innerText || anchor.textContent || '').trim().toLowerCase(),
                aria: (anchor.getAttribute('aria-label') || '').trim().toLowerCase(),
                title: (anchor.getAttribute('title') || '').trim().toLowerCase(),
                rel: (anchor.getAttribute('rel') || '').trim().toLowerCase(),
              }))
            """,
            )
            or []
        )
        for candidate in candidates:
            href = str(candidate.get("href") or "").strip()
            if not href or href.lower().startswith("javascript:"):
                continue
            text = str(candidate.get("text") or "")
            aria = str(candidate.get("aria") or "")
            title = str(candidate.get("title") or "")
            rel = str(candidate.get("rel") or "")
            combined = f"{text} {aria} {title} {rel}".lower()
            if any(label in combined for label in NEXT_LABELS):
                return urljoin(current_url, href)
            if rel == "next":
                return urljoin(current_url, href)

        # HappyMH (MUI): n├║t ┬½Σ╕ïΣ╕ÇΦ»¥┬╗ d├╣ng data-href, kh├┤ng phß║úi <a href>
        data_href_nodes = (
            self._run_browser_js(
                page,
                """
            () => Array.from(document.querySelectorAll('[data-href]'))
              .map((el) => ({
                href: (el.getAttribute('data-href') || '').trim(),
                text: (el.innerText || el.textContent || '').trim().toLowerCase(),
                aria: (el.getAttribute('aria-label') || '').trim().toLowerCase(),
                title: (el.getAttribute('title') || '').trim().toLowerCase(),
              }))
              .filter((x) => x.href && !x.href.toLowerCase().startsWith('javascript:'))
            """,
            )
            or []
        )

        def _resolve_href(raw: str) -> str | None:
            h = raw.strip()
            if not h:
                return None
            if h.lower().startswith("javascript:"):
                return None
            if h.startswith("//"):
                h = f"https:{h}"
            if h.startswith(("http://", "https://")):
                return h
            return urljoin(current_url, h)

        for item in data_href_nodes:
            href_raw = str(item.get("href") or "").strip()
            full = _resolve_href(href_raw)
            if not full:
                continue
            text = str(item.get("text") or "")
            aria = str(item.get("aria") or "")
            title = str(item.get("title") or "")
            combined = f"{text} {aria} {title}".lower()
            if any(label in combined for label in NEXT_LABELS):
                return full

        hm_next = self._happymh_find_next_reader_url(page, current_url)
        if hm_next:
            return hm_next

        _, cur_ch = guess_slug_and_chapter(current_url)
        if cur_ch is not None and not is_happymh_mangaread_url(current_url):
            for candidate in candidates:
                href = str(candidate.get("href") or "").strip()
                if not href or href.lower().startswith("javascript:"):
                    continue
                full = urljoin(current_url, href)
                _, href_ch = guess_slug_and_chapter(full)
                if href_ch == cur_ch + 1:
                    return full
            for item in data_href_nodes:
                full = _resolve_href(str(item.get("href") or ""))
                if not full:
                    continue
                _, href_ch = guess_slug_and_chapter(full)
                if href_ch == cur_ch + 1:
                    return full

        return None

    def _build_stitched_image(self, downloaded_files: list[dict]) -> Image.Image:
        # Lượt 1: tính kích thước ảnh ghép (streaming - không giữ ảnh trong RAM)
        max_width = 0
        total_height = 0
        for file_info in downloaded_files:
            with Image.open(file_info["path"]) as img:
                max_width = max(max_width, img.width)
                total_height += img.height

        # RGB background trắng (thay vì RGBA đen trong suốt)
        stitched = Image.new("RGB", (max_width, total_height), (255, 255, 255))

        # Lượt 2: dán từng ảnh vào canvas chung (mở từng ảnh một)
        current_y = 0
        for file_info in downloaded_files:
            with Image.open(file_info["path"]) as img:
                img_rgb = img.convert("RGB")
                x_off = (max_width - img_rgb.width) // 2
                stitched.paste(img_rgb, (x_off, current_y))
                current_y += img_rgb.height

        return stitched

    def _apply_blur(
        self,
        section: Image.Image,
        blur_areas: list[dict],
        *,
        section_start_y: int,
        section_end_y: int,
    ) -> Image.Image:
        if not blur_areas:
            return section
        output = section.copy()
        for area in blur_areas:
            global_y = int(area.get("y", 0))
            if not (section_start_y <= global_y <= section_end_y):
                continue
            radius = max(1, int(area.get("radius", 12)))
            local_y = global_y - section_start_y
            local_x = int(area.get("x", 0))
            box = (
                max(0, local_x - radius),
                max(0, local_y - radius),
                min(output.width, local_x + radius),
                min(output.height, local_y + radius),
            )
            region = output.crop(box)
            blurred = region.filter(ImageFilter.GaussianBlur(radius=max(2, radius // 3)))
            mask = Image.new("L", region.size, 0)
            draw = ImageDraw.Draw(mask)
            draw.ellipse((0, 0, region.width, region.height), fill=255)
            output.paste(blurred, box, mask)
        return output
