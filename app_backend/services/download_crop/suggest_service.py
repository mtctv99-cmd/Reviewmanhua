"""Suggest crop service — Tối ưu hóa: heuristic trước, chỉ dùng AI Vision cho các khúc quá dài."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.core.settings import Settings
from app_backend.services.crop_ai_suggest import (
    enforce_section_constraints,
    find_whitespace_cut_ys,
    suggest_splits_via_vision,
)
from app_backend.services.download_crop.image_pipeline import (
    LazyStitchedImage,
)

logger = logging.getLogger("MKStudio.DownloadCrop.Suggest")

# Batch config: xử lý 30 ảnh mỗi lần, overlap 1 ảnh để boundary heuristic thấy đủ gap.
AI_THRESHOLD_PX = 1500  # Sections > this height trigger AI Vision analysis
BATCH_SIZE = 30
OVERLAP_FILES = 1

_ProgressCallback = Callable[[int, int, str], None]  # current, total, message


def _build_client(runtime: dict) -> OpenAICompatibleClient:
    return OpenAICompatibleClient(
        base_url=str(runtime.get("base_url") or "https://api.openai.com/v1"),
        api_key=str(runtime.get("api_key") or "").strip(),
        transport_profile=(str(runtime.get("transport_override") or "").strip() or "auto"),
        timeout_sec=120,
        max_retries=2,
    )


def _apply_suggested_splits(
    cuts: list[int], suggested_splits: list[dict], stitched_height: int
) -> list[int]:
    """Tính toán tọa độ pixel từ tỷ lệ % AI gợi ý và thêm vào cuts."""
    if not suggested_splits:
        return cuts
    points = [0] + sorted({int(c) for c in cuts if 0 < c < stitched_height}) + [stitched_height]
    new_cuts = set(cuts)
    for split in suggested_splits:
        s_idx = split.get("section_index")
        s_pct = split.get("split_percent")
        if s_idx is None or s_pct is None:
            continue
        if 0 <= s_idx < len(points) - 1:
            y0 = points[s_idx]
            y1 = points[s_idx + 1]
            split_y = y0 + int((y1 - y0) * s_pct / 100)
            if 0 < split_y < stitched_height:
                new_cuts.add(split_y)
    return sorted(new_cuts)


def _process_single_batch(
    chunk_files: list[dict],
    world_offset_y: int,
    gap_threshold: float,
    min_gap_rows: int,
) -> tuple[list[int], list[float], int]:
    """Heuristic 1 batch file, cuts in world Y, return row_means + chunk_height."""
    logger.debug(
        "suggest_crop:batch_process chunk_files=%d world_offset=%d",
        len(chunk_files),
        world_offset_y,
    )
    stitched = LazyStitchedImage(chunk_files)
    chunk_row_means = stitched.compute_row_means_gray()
    chunk_height = stitched.height

    chunk_cuts = find_whitespace_cut_ys(
        chunk_row_means,
        height=chunk_height,
        gap_threshold=gap_threshold,
        min_gap_rows=min_gap_rows,
    )
    world_cuts = [c + world_offset_y for c in chunk_cuts if 0 < c < chunk_height]
    return world_cuts, chunk_row_means, chunk_height


def _dedupe_overlap(
    cuts: list[int],
    overlap_y_start: int,
    overlap_y_end: int,
) -> list[int]:
    """Remove cuts within overlap zone (already processed by prior batch)."""
    return [c for c in cuts if not (overlap_y_start <= c < overlap_y_end)]



def _refine_gaps_and_find_exclusions(
    cuts: list[int],
    row_means: list[float],
    height: int,
) -> tuple[list[int], list[int]]:
    """
    1. Co viền sát khoảng trắng (edge-cut): thay thế các đường cắt đơn lẻ ở giữa khoảng trắng
       bằng 2 đường cắt ôm sát hai bên (bắt đầu khoảng trắng và kết thúc khoảng trắng).
    2. Tự động nhận diện các phân đoạn khoảng trắng hoặc phân đoạn trống để đưa vào danh sách loại bỏ (excluded).
    """
    from app_backend.services.crop_ai_suggest import detect_background_color_type
    if not row_means or height <= 2:
        return cuts, []

    bg_type = detect_background_color_type(row_means)
    is_light = (bg_type == "light")
    threshold = 253.0 if is_light else 15.0

    def is_gap_row(y: int) -> bool:
        if y < 0 or y >= height:
            return False
        val = row_means[y]
        return val >= threshold if is_light else val <= threshold

    refined_cuts = set()
    for c in cuts:
        if is_gap_row(c):
            # Tìm biên của khoảng trắng liên tục chứa điểm c
            start_y = c
            while start_y > 0 and is_gap_row(start_y - 1):
                start_y -= 1
            end_y = c
            while end_y < height and is_gap_row(end_y):
                end_y += 1
            
            # Nếu khoảng trắng đủ lớn (ví dụ >= 16px), tạo 2 đường cắt ôm sát
            if end_y - start_y >= 16:
                if 0 < start_y < height:
                    refined_cuts.add(start_y)
                if 0 < end_y < height:
                    refined_cuts.add(end_y)
            else:
                refined_cuts.add(c)
        else:
            refined_cuts.add(c)

    final_cuts = sorted(refined_cuts)

    # Xác định các phân đoạn trống/khoảng trắng để loại bỏ
    excluded_sections = []
    points = [0] + final_cuts + [height]
    for i in range(len(points) - 1):
        y0, y1 = points[i], points[i + 1]
        seg_rows = row_means[y0:y1]
        if seg_rows:
            avg_val = sum(seg_rows) / len(seg_rows)
            # Điều kiện loại bỏ phân đoạn trống hoặc khoảng trắng:
            if is_light:
                if avg_val >= 253.0:
                    excluded_sections.append(i)
            else:
                if avg_val <= 15.0:
                    excluded_sections.append(i)

    return final_cuts, excluded_sections


def suggest_crop(
    *,
    session_id: str,
    downloaded_files: list[dict],
    tier: str = "balanced",
    stitched_cache: dict[str, Any],
    progress_callback: _ProgressCallback | None = None,
) -> dict:
    """Heuristic batch 30 + overlap 1, emit progress via callback, no full stitch."""
    logger.info(
        "suggest_crop:start session=%s files=%d batch_size=%d overlap=%d",
        session_id,
        len(downloaded_files),
        BATCH_SIZE,
        OVERLAP_FILES,
    )
    if not downloaded_files:
        raise ValueError("Chua co anh trong phien.")

    n_files = len(downloaded_files)
    total_height = sum(int(f.get("height") or 0) for f in downloaded_files)
    all_row_means: list[float] = []
    all_cuts: list[int] = []

    step = BATCH_SIZE - OVERLAP_FILES
    if step < 1:
        step = BATCH_SIZE

    prev_overlap_height = 0
    batch_count = 0

    for start_idx in range(0, n_files, step):
        chunk = downloaded_files[start_idx : start_idx + BATCH_SIZE]
        if not chunk:
            break

        world_offset = sum(int(f.get("height") or 0) for f in downloaded_files[:start_idx])

        chunk_cuts, chunk_row_means, chunk_height = _process_single_batch(
            chunk,
            world_offset,
            gap_threshold=253.0,
            min_gap_rows=24,
        )

        if batch_count > 0:
            overlap_height = prev_overlap_height
            chunk_cuts = _dedupe_overlap(
                chunk_cuts,
                world_offset,
                world_offset + overlap_height,
            )

        all_cuts.extend(chunk_cuts)
        all_row_means.extend(chunk_row_means)
        batch_count += 1

        prev_overlap_height = sum(int(f.get("height") or 0) for f in chunk[-OVERLAP_FILES:])

        logger.info(
            "suggest_crop:batch_done batch=%d start_idx=%d batch_files=%d cuts_found=%d total_cuts=%d",
            batch_count,
            start_idx,
            len(chunk),
            len(chunk_cuts),
            len(all_cuts),
        )
        if progress_callback:
            done_files = min(start_idx + BATCH_SIZE, n_files)
            progress_callback(
                done_files,
                n_files,
                f"Dang phan tich anh {done_files}/{n_files}...",
            )

    logger.info(
        "suggest_crop:done session=%s total_cuts=%d section_count=%d total_height=%d",
        session_id,
        len(all_cuts),
        int(len([x for x in all_cuts if 0 < x < total_height]) + 1) if all_cuts else 1,
        total_height,
    )
    # Global final enforce
    all_cuts = sorted(set(all_cuts))
    all_cuts, constraint_meta = enforce_section_constraints(
        all_cuts,
        total_height,
        all_row_means,
    )

    all_cuts, excluded_sections = _refine_gaps_and_find_exclusions(
        all_cuts,
        all_row_means,
        total_height,
    )

    section_count = len([c for c in all_cuts if 0 < c < total_height]) + 1

    return {
        "cuts": all_cuts,
        "excluded_sections": excluded_sections,
        "confidence_scores": [],
        "reasons": [],
        "unsure_indices": [],
        "source": "cv",
        "notes": f"Heuristic batch (batch_size={BATCH_SIZE})",
        "stitched_height": total_height,
        "meta": {
            **constraint_meta,
            "section_count": section_count,
            "tier": tier,
            "ai_threshold_px": AI_THRESHOLD_PX,
        },
    }


def suggest_section(
    *,
    session_id: str,
    downloaded_files: list[dict],
    index: int,
    y0: int,
    y1: int,
    stitched_cache: dict[str, Any],
) -> dict:
    """Call AI Vision for fine splits + exclusion (ADS/credit) on one oversized section."""
    from app_backend.services.download_crop.image_pipeline import get_or_build_stitched

    stitched = get_or_build_stitched(session_id, downloaded_files, cache=stitched_cache)

    runtime = Settings.resolve_ai_runtime()
    api_key = str(runtime.get("api_key") or "").strip()
    models = runtime.get("models") or {}
    model = str(models.get("crop_agent") or models.get("main_model") or "").strip()

    result = {"suggested_splits": [], "is_excluded": False, "reason": ""}

    if api_key and model:
        try:
            client = _build_client(runtime)
            result = suggest_splits_via_vision(
                client=client,
                model=model,
                stitched=stitched,
                oversized_sections=[(index, y0, y1)],
                use_cache=True,
            )
        except Exception as e:
            logger.exception("AI suggest section failed: %s", e)

    return result
