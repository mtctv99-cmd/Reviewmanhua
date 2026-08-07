"""Xử lý ảnh: convert PNG, normalize edges, stitch, blur, manifest."""

from __future__ import annotations

import logging
import multiprocessing
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import quote

from PIL import Image, ImageDraw, ImageFilter

from app_backend.services.image_workflow.constants import (
    EDGE_DARK_COVERAGE_THRESHOLD,
    EDGE_DARK_PIXEL_THRESHOLD,
    EDGE_MAX_TRIM_ROWS,
    EDGE_MIN_RETAINED_HEIGHT,
    IMG_EXTS,
)
from app_backend.services.image_workflow.url_utils import natural_sort_key

logger = logging.getLogger("MKStudio.DownloadCrop.Image")


def build_asset_url(path: Path, *, root: Path | None = None) -> str:
    """Build a `/assets/...` URL for a file.

    `root` is accepted for forward-compat (sandboxed public asset roots); the
    current asset route resolves absolute paths directly, so it is unused for
    now but kept so callers can pass it without raising TypeError.
    """
    normalized = path.resolve().as_posix()
    return f"/assets/{quote(normalized, safe='/:')}"


# ---------- Edge normalization (cắt viền đen mỏng) ----------


def _dark_pixel_coverage_for_row(gray: Image.Image, y: int) -> float:
    row = gray.crop((0, y, gray.width, y + 1))
    hist = row.histogram()
    dark_pixels = sum(hist[: EDGE_DARK_PIXEL_THRESHOLD + 1])
    return dark_pixels / max(1, gray.width)


def _count_dark_edge_rows(gray: Image.Image, *, from_top: bool) -> int:
    if gray.height <= 1:
        return 0
    limit = min(EDGE_MAX_TRIM_ROWS, gray.height - 1)
    count = 0
    for offset in range(limit):
        y = offset if from_top else gray.height - 1 - offset
        coverage = _dark_pixel_coverage_for_row(gray, y)
        if coverage >= EDGE_DARK_COVERAGE_THRESHOLD:
            count += 1
            continue
        break
    return count


def _save_normalized_image(image: Image.Image, path: Path, *, source_format: str) -> None:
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


def normalize_image_edges(path: Path) -> bool:
    """Cắt bỏ viền đen mỏng đầu/cuối ảnh. Trả về True nếu có thay đổi."""
    try:
        with Image.open(path) as source:
            if getattr(source, "is_animated", False):
                return False
            source_format = str(source.format or "").upper()
            if source_format not in {"JPEG", "PNG", "WEBP"}:
                return False
            image = source.copy()
    except Exception:
        return False

    if image.height <= EDGE_MIN_RETAINED_HEIGHT:
        return False

    gray = image.convert("L")
    trim_top = _count_dark_edge_rows(gray, from_top=True)
    trim_bottom = _count_dark_edge_rows(gray, from_top=False)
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

    _save_normalized_image(cropped, path, source_format=source_format)
    return True


def normalize_directory_images(directory: Path) -> int:
    normalized = 0
    candidates = [
        candidate
        for candidate in directory.iterdir()
        if candidate.is_file() and candidate.suffix.lower() in IMG_EXTS
    ]
    for path in sorted(candidates, key=lambda item: natural_sort_key(item.name)):
        if normalize_image_edges(path):
            normalized += 1
    return normalized


# ---------- PNG conversion (parallel) ----------


def _convert_image_to_png_fast_impl(source_path: Path, dest_path: Path) -> bool:
    """Worker function cho parallel pool — convert without optimize."""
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


def convert_image_to_png(source_path: Path, dest_path: Path) -> bool:
    """Convert sang PNG có optimize (dùng cho file lẻ, chất lượng cao)."""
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

            image.save(dest_path, format="PNG", optimize=True)
            return True
    except Exception:
        try:
            shutil.copy2(source_path, dest_path)
            return False
        except Exception:
            return False


def convert_image_to_png_fast(source_path: Path, dest_path: Path) -> bool:
    """Fast conversion (no optimize) — dùng cho bulk import."""
    return _convert_image_to_png_fast_impl(source_path, dest_path)


def batch_convert_images_parallel(
    source_dest_pairs: list[tuple[Path, Path]],
    max_workers: int | None = None,
) -> int:
    """Convert song song (no optimize) — trả về số file thành công."""
    if not source_dest_pairs:
        return 0

    if max_workers is None:
        max_workers = min(8, multiprocessing.cpu_count())

    converted = 0
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(_convert_image_to_png_fast_impl, src, dst): (src, dst)
            for src, dst in source_dest_pairs
        }

        for future in as_completed(futures):
            try:
                if future.result():
                    converted += 1
            except Exception as e:
                src, _dst = futures[future]
                logger.warning(
                    "download_crop:batch_convert_failed source=%s error=%s",
                    src,
                    e,
                )

    return converted


def convert_directory_to_png(directory: Path) -> int:
    """Convert toàn bộ ảnh trong directory sang PNG. Xóa file gốc sau khi convert."""
    candidates = [
        candidate
        for candidate in directory.iterdir()
        if candidate.is_file() and candidate.suffix.lower() in IMG_EXTS
    ]

    if not candidates:
        return 0

    pairs: list[tuple[Path, Path]] = []
    for path in sorted(candidates, key=lambda item: natural_sort_key(item.name)):
        if path.suffix.lower() != ".png":
            pairs.append((path, path.with_suffix(".png")))

    if not pairs:
        return 0

    converted = batch_convert_images_parallel(pairs)

    for source_path, _ in pairs:
        try:
            source_path.unlink()
        except Exception:
            pass

    return converted


# ---------- Manifest ----------


def collect_image_manifest(directory: Path) -> tuple[list[dict], int, int]:
    """Quét thư mục → trả về (files, max_width, total_height)."""
    files: list[dict] = []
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
        except Exception:
            continue
        stitched_width = max(stitched_width, width)
        total_height += height
        files.append(
            {
                "index": index,
                "name": path.name,
                "path": str(path.resolve()),
                "asset_url": build_asset_url(path),
                "width": width,
                "height": height,
            }
        )
    return files, stitched_width, total_height


# ---------- Stitching ----------


def build_stitched_image(downloaded_files: list[dict]) -> Image.Image:
    """Ghép nhiều ảnh thành 1 canvas dọc — open từng ảnh một để tiết kiệm RAM."""
    max_width = 0
    total_height = 0
    for file_info in downloaded_files:
        with Image.open(file_info["path"]) as img:
            max_width = max(max_width, img.width)
            total_height += img.height

    stitched = Image.new("RGB", (max_width, total_height), (255, 255, 255))

    current_y = 0
    for file_info in downloaded_files:
        with Image.open(file_info["path"]) as img:
            img_rgb = img.convert("RGB")
            x_off = (max_width - img_rgb.width) // 2
            stitched.paste(img_rgb, (x_off, current_y))
            current_y += img_rgb.height

    return stitched


def _stitch_signature(downloaded_files: list[dict]) -> tuple:
    """Cheap identity for the current file set — invalidates cache on change."""
    return tuple(
        (str(f.get("path") or ""), int(f.get("width") or 0), int(f.get("height") or 0))
        for f in downloaded_files
    )


def get_or_build_stitched(
    session_id: str,
    downloaded_files: list[dict],
    *,
    cache: dict[str, Any] | None = None,
) -> "Image.Image | LazyStitchedImage":
    """Return stitched image for a session, memoized in `cache` by session_id.

    For large file sets (>100 images), returns a LazyStitchedImage that loads
    images on-demand to avoid multi-GB RAM usage.

    The cache stores `(signature, image)` so a session whose file set changed
    rebuilds instead of returning a stale stitch.
    """
    LAZY_THRESHOLD = 30  # Trên 30 ảnh → dùng lazy stitch

    signature = _stitch_signature(downloaded_files)
    if cache is not None:
        entry = cache.get(session_id)
        if entry is not None and entry[0] == signature:
            return entry[1]

    if len(downloaded_files) > LAZY_THRESHOLD:
        result: Image.Image | LazyStitchedImage = LazyStitchedImage(downloaded_files)
    else:
        result = build_stitched_image(downloaded_files)

    if cache is not None:
        cache[session_id] = (signature, result)

    return result


# ---------- Blur ----------


def apply_blur(
    section: Image.Image,
    blur_areas: list[dict],
    *,
    section_start_y: int,
    section_end_y: int,
) -> Image.Image:
    """Áp blur vùng tròn lên section ảnh — dùng khi save crop."""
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


# ---------- Lazy Stitched Image ----------


class LazyStitchedImage:
    """Virtual stitched image — chỉ load ảnh cần thiết khi crop/analyze.

    RAM usage bounded by: max(single source image) + output section,
    thay vì toàn bộ canvas (có thể hàng GB với nhiều ảnh).
    """

    def __init__(self, downloaded_files: list[dict]) -> None:
        self._files = downloaded_files
        self._offsets: list[int] = []  # cumulative Y offset cho mỗi ảnh
        self._max_width = 0
        self._total_height = 0

        y = 0
        for f in downloaded_files:
            self._offsets.append(y)
            h = int(f.get("height") or 0)
            w = int(f.get("width") or 0)
            self._max_width = max(self._max_width, w)
            y += h
        self._total_height = y

    @property
    def width(self) -> int:
        return self._max_width

    @property
    def height(self) -> int:
        return self._total_height

    @property
    def size(self) -> tuple[int, int]:
        return (self._max_width, self._total_height)

    def _find_overlapping_files(self, y_start: int, y_end: int) -> list[tuple[dict, int]]:
        """Trả về list (file_info, file_y_offset) cho các ảnh overlap với [y_start, y_end)."""
        result = []
        for i, f in enumerate(self._files):
            file_top = self._offsets[i]
            file_bottom = file_top + int(f.get("height") or 0)
            if file_bottom <= y_start:
                continue
            if file_top >= y_end:
                break
            result.append((f, file_top))
        return result

    def crop(self, box: tuple[int, int, int, int]) -> "Image.Image":
        """Crop vùng (x1, y1, x2, y2) — chỉ load ảnh cần thiết.

        Tương thích với PIL Image.crop() interface.
        """
        x1, y1, x2, y2 = box
        out_w = x2 - x1
        out_h = y2 - y1
        if out_w <= 0 or out_h <= 0:
            return Image.new("RGB", (max(1, out_w), max(1, out_h)), (255, 255, 255))

        canvas = Image.new("RGB", (out_w, out_h), (255, 255, 255))
        overlapping = self._find_overlapping_files(y1, y2)

        for file_info, file_top in overlapping:
            try:
                with Image.open(file_info["path"]) as img:
                    img_rgb = img.convert("RGB")
                    img_w, img_h = img_rgb.size
                    # Center horizontally (same as build_stitched_image)
                    x_off = (self._max_width - img_w) // 2

                    # Compute overlap region in source image coords
                    src_y_start = max(0, y1 - file_top)
                    src_y_end = min(img_h, y2 - file_top)
                    src_x_start = max(0, x1 - x_off)
                    src_x_end = min(img_w, x2 - x_off)

                    if src_y_start >= src_y_end or src_x_start >= src_x_end:
                        continue

                    region = img_rgb.crop((src_x_start, src_y_start, src_x_end, src_y_end))

                    # Paste position on output canvas
                    paste_x = max(0, x_off - x1) + src_x_start - max(0, x1 - x_off)
                    paste_y = file_top + src_y_start - y1

                    # Simplified paste position
                    paste_x = x_off + src_x_start - x1
                    paste_y = file_top + src_y_start - y1

                    canvas.paste(region, (max(0, paste_x), max(0, paste_y)))
            except Exception:
                continue

        return canvas

    def compute_row_means_gray(self) -> list[float]:
        """Tính trung bình grayscale mỗi hàng — xử lý từng ảnh, không load hết.

        Trả về list[float] dài = total_height, mỗi phần tử là mean gray (0-255).
        """
        import concurrent.futures

        import numpy as np

        def _proc_one(file_info):
            try:
                with Image.open(file_info["path"]) as img:
                    gray = img.convert("L")
                    arr = np.asarray(gray, dtype=np.float32)
                    if arr.size == 0:
                        h = int(file_info.get("height") or 0)
                        return [255.0] * h
                    means = arr.mean(axis=1).tolist()
                    if arr.shape[1] < self._max_width:
                        n_pad = self._max_width - arr.shape[1]
                        means = [(m * arr.shape[1] + 255 * n_pad) / self._max_width for m in means]
                    return means
            except Exception:
                h = int(file_info.get("height") or 0)
                return [255.0] * h

        n_workers = min(8, len(self._files) or 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as ex:
            results = list(ex.map(_proc_one, self._files))

        row_means = []
        for r in results:
            row_means.extend(r)
        return row_means

    def convert(self, mode: str) -> "Image.Image":
        """Fallback cho code cũ gọi stitched.convert('L') — build full image.

        CHỈ dùng khi thực sự cần toàn bộ image (vd: vision API gửi full ảnh).
        Với file set lớn, nên dùng crop() thay vì convert().
        """
        return build_stitched_image(self._files).convert(mode)
