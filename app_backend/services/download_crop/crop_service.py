"""Crop service — save_crops/save_crop_draft/finalize/copy_outputs."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any, Callable

from app_backend.services.download_crop.image_pipeline import (
    apply_blur,
    build_asset_url,
    get_or_build_stitched,
)
from app_backend.services.download_crop.url_utils import utc_now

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
    cut_points.extend(
        sorted({int(value) for value in cuts if 0 < int(value) < stitched_height})
    )
    cut_points.append(stitched_height)

    saved_files: list[dict] = []
    visible_index = 1
    excluded = {int(index) for index in excluded_sections}
    for section_index, (start_y, end_y) in enumerate(zip(cut_points[:-1], cut_points[1:])):
        if section_index in excluded or end_y <= start_y:
            continue
        section = stitched.crop((0, start_y, stitched.width, end_y))
        section = apply_blur(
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
                "asset_url": build_asset_url(output_path, root=public_assets_root),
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
