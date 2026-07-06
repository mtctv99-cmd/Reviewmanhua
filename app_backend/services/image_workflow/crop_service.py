"""Crop service — save_crops/save_crop_draft/finalize/copy_outputs."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any, Callable

from app_backend.services.image_workflow.image_pipeline import (
    apply_blur,
    build_asset_url,
    get_or_build_stitched,
)
from app_backend.services.image_workflow.url_utils import utc_now

logger = logging.getLogger("MKStudio.DownloadCrop.CropService")


def save_crop_draft_payload(
    session: dict,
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
    return session


def set_session_save_dir_on_payload(session: dict, save_dir: str) -> dict:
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


def perform_save_crops(
    session: dict,
    *,
    cuts: list[int],
    excluded_sections: list[int],
    blur_areas: list[dict],
    stitched_cache: dict[str, Any],
    session_id: str,
    public_assets_root: Path | None = None,
) -> dict:
    """Cắt ảnh ghép thành section JPEG. Trả session đã update (chưa write)."""
    downloaded_files = session.get("downloaded_files") or []
    if not downloaded_files:
        raise ValueError("Chưa có ảnh để tải để crop.")

    cropped_dir = Path(session["cropped_dir"])
    if cropped_dir.exists():
        shutil.rmtree(cropped_dir, ignore_errors=True)
    cropped_dir.mkdir(parents=True, exist_ok=True)

    stitched = get_or_build_stitched(session_id, downloaded_files, cache=stitched_cache)
    stitched_height = stitched.height
    cut_points = [0]
    cut_points.extend(sorted({int(value) for value in cuts if 0 < int(value) < stitched_height}))
    cut_points.append(stitched_height)

    # Tính row_means và background type để phục vụ co viền sát (Snapping)
    from app_backend.services.crop_suggest_service import (
        compute_row_means_gray,
        detect_background_color_type,
    )
    from app_backend.services.image_workflow.image_pipeline import LazyStitchedImage

    cached_rm = stitched_cache.get(f"{session_id}_row_means")
    if cached_rm is not None:
        row_means = cached_rm
    elif isinstance(stitched, LazyStitchedImage):
        row_means = stitched.compute_row_means_gray()
    else:
        row_means = compute_row_means_gray(stitched)
    stitched_cache[f"{session_id}_row_means"] = row_means

    bg_type = detect_background_color_type(row_means)
    is_dark_bg = bg_type == "dark"

    import multiprocessing
    from concurrent.futures import ThreadPoolExecutor

    tasks = []
    visible_index = 1
    excluded = {int(index) for index in excluded_sections}
    for section_index, (start_y, end_y) in enumerate(zip(cut_points[:-1], cut_points[1:])):
        if section_index in excluded or end_y <= start_y:
            continue

        # Co viền sát (Snapping)
        y0 = max(0, start_y)
        y1 = min(stitched_height, end_y)

        snapped_start_y = y0
        _thresh = 15.0 if is_dark_bg else 242.0
        _stride = max(1, (y1 - y0) // 50 or 1)
        snapped_start_y = y0
        for y in range(y0, y1, _stride):
            if (row_means[y] > _thresh) if is_dark_bg else (row_means[y] < _thresh):
                lo, hi = max(y0, y - _stride), min(y1 - 1, y)
                while lo < hi:
                    mid = (lo + hi) // 2
                    if (row_means[mid] > _thresh) if is_dark_bg else (row_means[mid] < _thresh):
                        hi = mid
                    else:
                        lo = mid + 1
                snapped_start_y = lo
                break

        snapped_end_y = y1
        for y in range(y1 - 1, y0 - 1, -_stride):
            if (row_means[y] > _thresh) if is_dark_bg else (row_means[y] < _thresh):
                lo, hi = max(y0, y - _stride + 1), min(y1 - 1, y)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if (row_means[mid] > _thresh) if is_dark_bg else (row_means[mid] < _thresh):
                        lo = mid
                    else:
                        hi = mid - 1
                snapped_end_y = lo + 1
                break

        if snapped_start_y < snapped_end_y:
            start_y = max(y0, snapped_start_y - 12)
            end_y = min(y1, snapped_end_y + 12)

        # Kiểm tra độ sáng để lọc ảnh trắng tinh (blank frames) và rác rìa
        section_height = end_y - start_y
        section_means = row_means[start_y:end_y]
        if section_means:
            avg_brightness = sum(section_means) / len(section_means)

            # Loại bỏ ảnh trắng tinh / đen tinh
            if not is_dark_bg and avg_brightness >= 254.5:
                continue
            if is_dark_bg and avg_brightness <= 1.0:
                continue

            # Loại bỏ rác rìa mỏng dính (< 100px)
            if section_height < 100:
                if not is_dark_bg and avg_brightness > 250.0:
                    continue
                if is_dark_bg and avg_brightness < 10.0:
                    continue

        output_path = cropped_dir / f"cut_{visible_index:03d}.jpg"
        tasks.append((visible_index, start_y, end_y, output_path))
        visible_index += 1

    def _crop_and_save_worker(task):
        v_idx, s_y, e_y, out_path = task
        sec_img = stitched.crop((0, s_y, stitched.width, e_y))
        sec_img = apply_blur(sec_img, blur_areas, section_start_y=s_y, section_end_y=e_y)
        sec_rgb = sec_img.convert("RGB")
        sec_rgb.save(out_path, format="JPEG", quality=85)
        w, h = sec_rgb.size
        return {
            "index": v_idx,
            "name": out_path.name,
            "path": str(out_path.resolve()),
            "asset_url": build_asset_url(out_path, root=public_assets_root),
            "width": w,
            "height": h,
        }

    # Chạy song song ThreadPool
    saved_files = []
    max_workers = min(8, multiprocessing.cpu_count())
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        results = executor.map(_crop_and_save_worker, tasks)
        saved_files = sorted(list(results), key=lambda x: x["index"])

    if not saved_files:
        raise ValueError("Không có section nào được lưu sau khi crop.")

    session["cropped_files"] = saved_files
    session["cropped_count"] = len(saved_files)
    session["status"] = "cropped"
    session["error"] = None
    return session


def copy_outputs_to_save_dir(
    session: dict,
    *,
    save_dir: str,
) -> list[dict]:
    """Copy file đã crop sang save_dir, trả list metadata mới (path đã đổi)."""
    cropped_files = session.get("cropped_files") or []
    if not cropped_files:
        raise ValueError("Chưa có ảnh đã crop để copy.")

    target_dir = Path(save_dir).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    copied: list[dict] = []
    for file_meta in cropped_files:
        source_path = Path(str(file_meta.get("path") or ""))
        if not source_path.exists():
            continue
        dest_path = target_dir / source_path.name
        shutil.copy2(source_path, dest_path)
        copied.append(
            {
                **file_meta,
                "path": str(dest_path.resolve()),
                "saved_to": str(target_dir),
            }
        )
    return copied
