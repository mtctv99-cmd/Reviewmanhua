from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFilter

from app_backend.bootstrap import CONFIG
from app_backend.core.settings import Settings
from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.services.crop_ai_suggest import (
    compute_row_means_gray,
    enforce_section_constraints,
    find_whitespace_cut_ys,
    suggest_excluded_via_vision,
)
from app_backend.services.project_service import ProjectService

try:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright

    PLAYWRIGHT_AVAILABLE = True
except Exception:  # noqa: BLE001
    PLAYWRIGHT_AVAILABLE = False
    PlaywrightError = RuntimeError
    PlaywrightTimeoutError = RuntimeError

IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")
NEXT_LABELS = ("下一章", "下一话", "next", "next chapter", "chap tiep", "chương tiếp")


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
    return (slug or "chapter"), chapter


def increment_chapter_url(url: str, step: int = 1) -> str | None:
    pattern = re.compile(r"(?:chap(?:ter)?[-_/]?)" + r"(\d+)", re.IGNORECASE)
    match = pattern.search(url)
    if not match:
        return None
    chapter_number = int(match.group(1)) + step
    return pattern.sub(lambda item: item.group(0).replace(item.group(1), str(chapter_number)), url, count=1)


class DownloadCropService:
    def __init__(self, project_service: ProjectService) -> None:
        self._logger = logging.getLogger("MKStudio.DownloadCropService")
        self._project_service = project_service
        self._base_dir = CONFIG.workspace_root / "data" / "tool_sessions" / "download_crop"
        self._base_dir.mkdir(parents=True, exist_ok=True)

    def _session_dir(self, session_id: str) -> Path:
        return self._base_dir / session_id

    def _session_file(self, session_id: str) -> Path:
        return self._session_dir(session_id) / "session.json"

    def _read_session(self, session_id: str) -> dict:
        path = self._session_file(session_id)
        if not path.exists():
            raise ValueError("download_crop_session_not_found")
        return json.loads(path.read_text(encoding="utf-8"))

    def _write_session(self, session_id: str, payload: dict) -> dict:
        session_dir = self._session_dir(session_id)
        session_dir.mkdir(parents=True, exist_ok=True)
        payload["updated_at"] = utc_now()
        self._session_file(session_id).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return payload

    def _build_asset_url(self, path: Path) -> str:
        normalized = path.resolve().as_posix()
        return f"/assets/{quote(normalized, safe='/:')}"

    def _collect_image_manifest(self, directory: Path) -> tuple[list[dict], int, int]:
        files = []
        total_height = 0
        stitched_width = 0
        candidates = [
            candidate
            for candidate in directory.iterdir()
            if candidate.is_file() and candidate.suffix.lower() in IMG_EXTS
        ]
        for index, path in enumerate(sorted(candidates, key=lambda item: natural_sort_key(item.name)), start=1):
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
            "created_at": utc_now(),
            "updated_at": utc_now(),
        }
        return self._write_session(session_id, payload)

    def get_session(self, session_id: str) -> dict:
        return self._read_session(session_id)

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
            raise ValueError(
                "Không có file ảnh hợp lệ trong thư mục (jpg, jpeg, png, webp, gif, avif)."
            )

        candidates.sort(key=lambda item: natural_sort_key(item.name))

        for index, source in enumerate(candidates, start=1):
            suffix = source.suffix.lower() if source.suffix.lower() in IMG_EXTS else ".jpg"
            dest = download_dir / f"import_{index:04d}{suffix}"
            shutil.copy2(source, dest)

        downloaded_files, stitched_width, stitched_height = self._collect_image_manifest(download_dir)
        if not downloaded_files:
            raise ValueError("Không đọc được kích thước ảnh từ thư mục đã chọn.")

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

    def start_download(
        self,
        session_id: str,
        *,
        source_url: str,
        auto_next: int,
        headless: bool,
        allow_url_increment: bool,
        advanced_mode: bool,
    ) -> dict:
        del advanced_mode
        session = self._read_session(session_id)
        download_dir = Path(session["download_dir"])
        if download_dir.exists():
            shutil.rmtree(download_dir, ignore_errors=True)
        download_dir.mkdir(parents=True, exist_ok=True)

        session["status"] = "downloading"
        session["source_url"] = source_url.strip()
        session["download_config"] = {
            "auto_next": auto_next,
            "headless": headless,
            "allow_url_increment": allow_url_increment,
        }
        session["error"] = None
        self._write_session(session_id, session)

        try:
            self._download_with_playwright(
                source_url=session["source_url"],
                output_dir=download_dir,
                auto_next=auto_next,
                headless=headless,
                allow_url_increment=allow_url_increment,
            )
            downloaded_files, stitched_width, stitched_height = self._collect_image_manifest(download_dir)
            if not downloaded_files:
                raise ValueError(
                    "Không tìm thấy ảnh nào sau khi tải. Hãy kiểm tra URL hoặc cài Playwright đầy đủ."
                )
            session["downloaded_files"] = downloaded_files
            session["downloaded_count"] = len(downloaded_files)
            session["stitched_width"] = stitched_width
            session["stitched_height"] = stitched_height
            session["status"] = "downloaded"
        except Exception as exc:  # noqa: BLE001
            session["status"] = "failed"
            session["error"] = str(exc)
            self._logger.exception("download_crop:start_download_failed session=%s", session_id)
            self._write_session(session_id, session)
            raise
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
            raise ValueError("Chưa có ảnh đã tải để crop.")

        cropped_dir = Path(session["cropped_dir"])
        if cropped_dir.exists():
            shutil.rmtree(cropped_dir, ignore_errors=True)
        cropped_dir.mkdir(parents=True, exist_ok=True)

        session["status"] = "cropping"
        self._write_session(session_id, session)

        stitched = self._build_stitched_image(downloaded_files)
        stitched_height = stitched.height
        cut_points = [0]
        cut_points.extend(sorted({int(value) for value in cuts if 0 < int(value) < stitched_height}))
        cut_points.append(stitched_height)

        saved_files = []
        visible_index = 1
        excluded = {int(index) for index in excluded_sections}
        for section_index, (start_y, end_y) in enumerate(zip(cut_points[:-1], cut_points[1:])):
            if section_index in excluded or end_y <= start_y:
                continue
            section = stitched.crop((0, start_y, stitched.width, end_y))
            section = self._apply_blur(section, blur_areas, section_start_y=start_y, section_end_y=end_y)
            output_path = cropped_dir / f"cut_{visible_index:03d}.png"
            section.save(output_path, format="PNG")
            with Image.open(output_path) as image:
                width, height = image.size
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
        return self._write_session(session_id, session)

    def suggest_crop(self, session_id: str) -> dict:
        """Gợi ý đường cắt (khe trắng, heuristic) và tùy chọn loại khúc (vision)."""
        session = self._read_session(session_id)
        downloaded_files = session.get("downloaded_files") or []
        if not downloaded_files:
            raise ValueError("Chưa có ảnh trong phiên.")

        stitched = self._build_stitched_image(downloaded_files)
        stitched_height = stitched.height
        row_means = compute_row_means_gray(stitched)
        cuts = find_whitespace_cut_ys(row_means, height=stitched_height)
        cuts, constraint_meta = enforce_section_constraints(cuts, stitched_height, row_means)
        section_count = len([c for c in cuts if 0 < c < stitched_height]) + 1

        runtime = Settings.resolve_ai_runtime()
        api_key = str(runtime.get("api_key") or "").strip()
        models = runtime.get("models") or {}
        model = str(models.get("crop_agent") or models.get("vision_facts") or "").strip()

        notes_parts: list[str] = []
        source = "cv"
        excluded: list[int] = []

        if api_key and model:
            try:
                client = OpenAICompatibleClient(
                    base_url=str(runtime.get("base_url") or "https://api.openai.com/v1"),
                    api_key=api_key,
                    timeout_sec=120,
                    max_retries=2,
                )
                excluded, vnotes = suggest_excluded_via_vision(
                    client, model, stitched, cuts, stitched_height
                )
                if vnotes:
                    notes_parts.append(vnotes)
                batches = max(1, (section_count + 7) // 8)
                notes_parts.append(f"Vision: {batches} lô × tối đa 8 khúc/lô.")
                source = "cv+vision"
            except Exception as exc:  # noqa: BLE001
                self._logger.exception("suggest_crop:vision_failed session=%s", session_id)
                notes_parts.append(f"Vision lỗi — chỉ dùng đường cắt heuristic: {exc}")
        else:
            notes_parts.append(
                "Chưa cấu hình API key hoặc model Crop agent — chỉ gợi ý đường cắt từ khoảng trắng.",
            )

        return {
            "cuts": cuts,
            "excluded_sections": excluded,
            "source": source,
            "notes": " ".join(notes_parts).strip(),
            "stitched_height": stitched_height,
            "meta": {
                **constraint_meta,
                "section_count": section_count,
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
    ) -> dict:
        session = self._read_session(session_id)

        if target_mode == "save_downloads_only":
            if not save_dir:
                raise ValueError("Hãy chọn thư mục lưu đầu ra.")
            downloaded = session.get("downloaded_files") or []
            paths = [item["path"] for item in downloaded if item.get("path")]
            if not paths:
                raise ValueError("Chưa có ảnh đã tải để lưu.")
            session["status"] = "finalizing"
            session["finalize_target"] = target_mode
            self._write_session(session_id, session)
            exported_files = self._copy_outputs_to_directory(paths, Path(save_dir))
            session["status"] = "completed"
            self._write_session(session_id, session)
            return {
                "mode": target_mode,
                "saved_dir": str(Path(save_dir).resolve()),
                "files": exported_files,
                "session": session,
            }

        cropped_files = [item["path"] for item in session.get("cropped_files") or []]
        if not cropped_files:
            raise ValueError("Chưa có ảnh crop để hoàn tất.")

        session["status"] = "finalizing"
        session["finalize_target"] = target_mode
        self._write_session(session_id, session)

        if target_mode == "append_current_project":
            project_summary = self._project_service.get_current_project_summary()
            if not project_summary.get("has_project"):
                raise ValueError("Hiện chưa có project nào đang mở để append.")
            result = self._project_service.import_media(
                cropped_files,
                append_mode=True,
                is_reup_target=False,
            )
            session["status"] = "completed"
            self._write_session(session_id, session)
            return {
                "mode": target_mode,
                "import_result": result,
                "project": self._project_service.get_current_project_summary(),
                "session": session,
            }

        if target_mode == "save_only":
            if not save_dir:
                raise ValueError("Hãy chọn thư mục lưu đầu ra.")
            exported_files = self._copy_outputs_to_directory(cropped_files, Path(save_dir))
            session["status"] = "completed"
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
            project = self._project_service.create_project(project_name, save_dir)
            result = self._project_service.import_media(
                cropped_files,
                append_mode=True,
                is_reup_target=False,
            )
            session["status"] = "completed"
            self._write_session(session_id, session)
            return {
                "mode": target_mode,
                "project": project,
                "import_result": result,
                "session": session,
            }

        if target_mode == "open_existing_project":
            if not project_path:
                raise ValueError("Cần chọn project có sẵn.")
            project = self._project_service.open_project(project_path)
            result = self._project_service.import_media(
                cropped_files,
                append_mode=True,
                is_reup_target=False,
            )
            session["status"] = "completed"
            self._write_session(session_id, session)
            return {
                "mode": target_mode,
                "project": project,
                "import_result": result,
                "session": session,
            }

        raise ValueError("target_mode không hợp lệ.")

    def _copy_outputs_to_directory(self, file_paths: list[str], target_dir: Path) -> list[dict]:
        target_dir.mkdir(parents=True, exist_ok=True)
        copied = []
        for index, file_path in enumerate(file_paths, start=1):
            source = Path(file_path)
            destination = target_dir / source.name
            shutil.copy2(source, destination)
            copied.append(
                {
                    "index": index,
                    "name": destination.name,
                    "path": str(destination.resolve()),
                    "asset_url": self._build_asset_url(destination),
                }
            )
        return copied

    def _download_with_playwright(
        self,
        *,
        source_url: str,
        output_dir: Path,
        auto_next: int,
        headless: bool,
        allow_url_increment: bool,
    ) -> None:
        if not PLAYWRIGHT_AVAILABLE:
            raise ValueError(
                "Thiếu dependency `playwright`. Hãy cài `pip install playwright` và `playwright install chromium`."
            )

        total_chapters = max(1, auto_next + 1)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=headless)
            context = browser.new_context(ignore_https_errors=True)
            page = context.new_page()
            current_url = source_url
            for chapter_index in range(total_chapters):
                image_urls = self._download_single_chapter(page, current_url, output_dir, chapter_index + 1)
                if chapter_index >= total_chapters - 1:
                    break
                next_url = self._find_next_chapter_url(page, current_url)
                if not next_url and allow_url_increment:
                    next_url = increment_chapter_url(current_url, 1)
                if not next_url or next_url == current_url or not image_urls:
                    break
                current_url = next_url
            browser.close()

    def _download_single_chapter(
        self,
        page,
        url: str,
        output_dir: Path,
        chapter_number: int,
    ) -> list[str]:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except PlaywrightTimeoutError:
            page.goto(url, wait_until="load", timeout=60000)
        page.wait_for_timeout(2500)
        self._smart_scroll(page)
        image_urls = self._collect_image_urls(page)
        slug, detected_chapter = guess_slug_and_chapter(url)
        chapter_label = detected_chapter if detected_chapter is not None else chapter_number
        request_client = page.request
        saved = []
        for index, image_url in enumerate(image_urls, start=1):
            extension = Path(urlparse(image_url).path).suffix.lower()
            if extension not in IMG_EXTS:
                extension = ".jpg"
            file_name = f"{slug}_c{chapter_label:03d}_{index:03d}{extension}"
            target_path = output_dir / file_name
            try:
                response = request_client.get(image_url, timeout=30000, headers={"Referer": url})
                if response.ok:
                    target_path.write_bytes(response.body())
                    saved.append(str(target_path))
            except PlaywrightError:
                continue
        return saved

    def _smart_scroll(self, page) -> None:
        previous_height = -1
        stable_rounds = 0
        while stable_rounds < 4:
            current_height = page.evaluate("() => document.body.scrollHeight")
            page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(900)
            if current_height == previous_height:
                stable_rounds += 1
            else:
                stable_rounds = 0
                previous_height = current_height

    def _collect_image_urls(self, page) -> list[str]:
        raw_urls = page.evaluate(
            """
            () => {
              const out = [];
              const nodes = Array.from(document.querySelectorAll('img'));
              for (const node of nodes) {
                const candidates = [
                  node.currentSrc,
                  node.src,
                  node.getAttribute('data-src'),
                  node.getAttribute('data-lazy-src'),
                  node.getAttribute('data-original'),
                ];
                for (const value of candidates) {
                  if (value && typeof value === 'string') {
                    out.push(value);
                  }
                }
              }
              return out;
            }
            """
        ) or []
        seen = set()
        resolved = []
        for candidate in raw_urls:
            if not candidate:
                continue
            normalized = candidate.strip()
            if normalized.startswith("//"):
                normalized = f"https:{normalized}"
            parsed = urlparse(normalized)
            suffix = Path(parsed.path.lower()).suffix
            if suffix not in IMG_EXTS or normalized in seen:
                continue
            seen.add(normalized)
            resolved.append(normalized)
        return sorted(resolved, key=natural_sort_key)

    def _find_next_chapter_url(self, page, current_url: str) -> str | None:
        candidates = page.evaluate(
            """
            () => Array.from(document.querySelectorAll('a'))
              .map((anchor) => ({
                href: anchor.href,
                text: (anchor.innerText || anchor.textContent || '').trim().toLowerCase(),
              }))
            """
        ) or []
        for candidate in candidates:
            text = str(candidate.get("text") or "").strip().lower()
            href = str(candidate.get("href") or "").strip()
            if href and any(label in text for label in NEXT_LABELS):
                return urljoin(current_url, href)
        return None

    def _build_stitched_image(self, downloaded_files: list[dict]) -> Image.Image:
        opened = []
        max_width = 0
        total_height = 0
        for file_info in downloaded_files:
            image = Image.open(file_info["path"]).convert("RGBA")
            opened.append(image)
            max_width = max(max_width, image.width)
            total_height += image.height
        stitched = Image.new("RGBA", (max_width, total_height), (0, 0, 0, 0))
        current_y = 0
        for image in opened:
            x_off = (max_width - image.width) // 2
            stitched.paste(image, (x_off, current_y))
            current_y += image.height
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
