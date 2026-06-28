"""Suggest crop service — Tối ưu hóa: heuristic trước, chỉ dùng AI Vision cho các khúc quá dài."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from app_backend.services.crop_ai_suggest import (
    enforce_section_constraints,
    find_whitespace_cut_ys,
)
from app_backend.services.download_crop.image_pipeline import (
    LazyStitchedImage,
)

logger = logging.getLogger("MKStudio.DownloadCrop.Suggest")

# Batch config: xử lý 30 ảnh mỗi lần, overlap 1 ảnh để boundary heuristic thấy đủ gap.
# Batch Size cho True Streaming: Mỗi 4 ảnh (khoảng 1-2 vạn pixel) sẽ phụt dao 1 lần. Đủ nhanh để không lag UI, đủ nhuyễn để tạo mưa dao.
BATCH_SIZE = 4
OVERLAP_FILES = 1

_ProgressCallback = Callable[[int, int, str], None]  # current, total, message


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

    chunk_cuts, _ = find_whitespace_cut_ys(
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
       Bổ sung thêm khoảng đệm an toàn (safety padding) để tránh cắt lẹm vào nội dung vẽ hoặc viền bóng thoại.
    2. Tự động nhận diện các phân đoạn khoảng trắng hoặc phân đoạn trống để đưa vào danh sách loại bỏ (excluded).
    """
    from app_backend.services.crop_ai_suggest import detect_background_color_type

    if not row_means or height <= 2:
        return cuts, []

    bg_type = detect_background_color_type(row_means)
    is_light = bg_type == "light"
    threshold = 253.0 if is_light else 15.0

    def is_gap_row(y: int) -> bool:
        if y < 0 or y >= height:
            return False
        val = row_means[y]
        return val >= threshold if is_light else val <= threshold

    refined_cuts = set()
    padding = 10  # Khoảng đệm an toàn bằng pixel để tránh chém sát nét vẽ/chữ
    for c in cuts:
        if is_gap_row(c):
            # Tìm biên của khoảng trắng liên tục chứa điểm c
            start_y = c
            while start_y > 0 and is_gap_row(start_y - 1):
                start_y -= 1
            end_y = c
            while end_y < height and is_gap_row(end_y):
                end_y += 1

            # Nếu khoảng trắng đủ lớn, tạo 2 đường cắt ôm sát với khoảng đệm an toàn
            if end_y - start_y >= 2 * padding + 8:
                if 0 < start_y + padding < height:
                    refined_cuts.add(start_y + padding)
                if 0 < end_y - padding < height:
                    refined_cuts.add(end_y - padding)
            elif end_y - start_y >= 16:
                # Khoảng trắng từ 16px đến 28px, co padding lại để tránh đè nhau
                small_pad = max(4, (end_y - start_y - 8) // 2)
                if 0 < start_y + small_pad < height:
                    refined_cuts.add(start_y + small_pad)
                if 0 < end_y - small_pad < height:
                    refined_cuts.add(end_y - small_pad)
            else:
                # Nếu khoảng trắng quá hẹp, đặt đường cắt ở chính giữa
                mid_y = (start_y + end_y) // 2
                if 0 < mid_y < height:
                    refined_cuts.add(mid_y)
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
            is_excluded = False
            # Điều kiện loại bỏ phân đoạn trống hoặc khoảng trắng:
            # 1. Phân đoạn quá ngắn (< 200px) thì loại bỏ luôn (rác, logo vụn, mảng sót).
            # 2. Khoảng trắng/tối hoàn toàn thuần khiết (kiểm tra cực trị min/max để bảo vệ bong bóng thoại)
            # 3. Hoặc khoảng trắng/tối chứa watermark/logo quảng cáo (tỷ lệ điểm trắng/tối rất cao và trung bình cực cao)
            # 4. Hoặc phân đoạn ngắn (< 600px) chứa logo/watermark rác có mật độ màu nền cao
            if len(seg_rows) < 200:
                is_excluded = True
            elif is_light:
                white_rows = sum(1 for r in seg_rows if r >= 253.0)
                white_ratio = white_rows / len(seg_rows)
                if avg_val >= 254.5 and min(seg_rows) >= 252.0:
                    is_excluded = True
                elif white_ratio >= 0.80 and avg_val >= 250.0:
                    is_excluded = True
                elif len(seg_rows) < 600 and white_ratio >= 0.60 and avg_val >= 240.0:
                    is_excluded = True
            else:
                dark_rows = sum(1 for r in seg_rows if r <= 15.0)
                dark_ratio = dark_rows / len(seg_rows)
                if avg_val <= 12.0 and max(seg_rows) <= 18.0:
                    is_excluded = True
                elif dark_ratio >= 0.80 and avg_val <= 18.0:
                    is_excluded = True
                elif len(seg_rows) < 600 and dark_ratio >= 0.60 and avg_val <= 25.0:
                    is_excluded = True

            if is_excluded:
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
    BATCH = 100
    OVERLAP = 5

    def _hard_limits(prev_top, files_subset, acc_cuts):
        tmp = prev_top
        for j, f in enumerate(files_subset):
            tmp += int(f.get("height") or 0)
            if (j + 1) % 30 == 0:
                acc_cuts.add(tmp)
        return tmp

    all_cuts = set()
    i = 0
    prev_batch_top = 0
    overlap_y_end_prev = 0

    while i < n_files:
        chunk_end = min(i + BATCH + OVERLAP, n_files)
        chunk_files = downloaded_files[i:chunk_end]
        world_cuts, chunk_row_means, chunk_h = _process_single_batch(
            chunk_files, prev_batch_top, 253.0, None,
        )

        fresh_cuts = _dedupe_overlap(world_cuts, overlap_y_end_prev, prev_batch_top + chunk_h)
        # Convert to local coords for refine, then back to world
        local_cuts = [c - prev_batch_top for c in fresh_cuts if prev_batch_top <= c < prev_batch_top + chunk_h]
        refined_local, _ = _refine_gaps_and_find_exclusions(local_cuts, chunk_row_means, chunk_h)
        refined_world = set(c + prev_batch_top for c in refined_local)

        non_overlap_files = downloaded_files[i:min(i + BATCH, n_files)]
        if non_overlap_files:
            _hard_limits(prev_batch_top, non_overlap_files, refined_world)

        all_cuts.update(c for c in refined_world if 0 < c < total_height)

        if progress_callback:
            progress_callback(
                min(i + BATCH, n_files), n_files,
                "Dang phan tich...",
                sorted(c for c in refined_world if prev_batch_top <= c < prev_batch_top + chunk_h),
                None,
            )

        overlap_y_end_prev = prev_batch_top + chunk_h - sum(
            int(f.get("height") or 0) for f in downloaded_files[min(i + BATCH, n_files):chunk_end]
        ) if chunk_end > i + BATCH else 0
        prev_batch_top += sum(int(f.get("height") or 0) for f in downloaded_files[i:min(i + BATCH, n_files)])
        i += BATCH

    # Cache row_means cho save_crops
    if n_files > 0:
        full_rm = LazyStitchedImage(downloaded_files).compute_row_means_gray()
        stitched_cache[f"{session_id}_row_means"] = full_rm

    final_cuts = sorted(all_cuts)
    section_count = len([c for c in final_cuts if 0 < c < total_height]) + 1

    return {
        "cuts": final_cuts,
        "excluded_ranges": [],
        "excluded_sections": [],
        "confidence_scores": [],
        "reasons": [],
        "unsure_indices": [],
        "source": "cv",
        "notes": f"Heuristic batch (batch_size={BATCH})",
        "stitched_height": total_height,
        "meta": {
            "section_count": section_count,
            "tier": tier,
        },
    }