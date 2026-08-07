"""Suggest crop service — Tối ưu hóa: heuristic trước, chỉ dùng AI Vision cho các khúc quá dài."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from app_backend.services.crop_suggest_service import (
    enforce_section_constraints,
    find_whitespace_cut_ys,
)
from app_backend.services.image_workflow.image_pipeline import (
    LazyStitchedImage,
)

logger = logging.getLogger("MKStudio.DownloadCrop.Suggest")

# Global computation + streaming. STREAM_BATCH ở dưới.
BATCH_SIZE = 30
OVERLAP_FILES = 0  # unused, kept for log compat
MIN_EXCLUDED_SECTION_PX = 45

_ProgressCallback = Callable[[int, int, str], None]  # current, total, message


def _ranges_for_short_sections(cuts: list[int], height: int) -> list[tuple[int, int]]:
    points = [0] + [c for c in sorted(set(cuts)) if 0 < c < height] + [height]
    return [
        (start, end)
        for start, end in zip(points, points[1:], strict=False)
        if 0 < end - start < MIN_EXCLUDED_SECTION_PX
    ]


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
    from app_backend.services.crop_suggest_service import detect_background_color_type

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
    # Global computation — row_means da duoc parallel boi ThreadPoolExecutor (image_pipeline.py)
    all_row_means = LazyStitchedImage(downloaded_files).compute_row_means_gray()
    stitched_cache[f"{session_id}_row_means"] = all_row_means

    global_cuts, global_excl = find_whitespace_cut_ys(
        all_row_means,
        height=total_height,
        gap_threshold=253.0,
    )

    # Hard limit: cut moi 30 file de tranh file xuat qua dai
    HARD_LIMIT_FILES = 30
    hard_limit_tops = []
    tmp_top = 0
    for j, f in enumerate(downloaded_files):
        tmp_top += int(f.get("height") or 0)
        if (j + 1) % HARD_LIMIT_FILES == 0 and (j + 1) < n_files:
            hard_limit_tops.append(tmp_top)

    global_cuts.extend(hard_limit_tops)
    all_cuts = sorted(set(global_cuts))

    # Streaming: filter global results per batch de UI cap nhat dan
    STREAM_BATCH = 30
    all_excl = list(global_excl)
    for s_y, e_y in _ranges_for_short_sections(all_cuts, total_height):
        if (s_y, e_y) not in all_excl:
            all_excl.append((s_y, e_y))
    # Build excluded_ranges list for response
    resp_excl = []
    for s_y, e_y in all_excl:
        d = {"start": s_y, "end": e_y}
        if d not in resp_excl:
            resp_excl.append(d)
    current_top = 0
    for j in range(0, n_files, STREAM_BATCH):
        chunk_end = min(j + STREAM_BATCH, n_files)
        chunk_h = sum(int(f.get("height") or 0) for f in downloaded_files[j:chunk_end])
        chunk_bottom = current_top + chunk_h
        chunk_cuts = [c for c in all_cuts if current_top <= c < chunk_bottom]
        chunk_excl = []
        for s_y, e_y in all_excl:
            if current_top <= s_y < chunk_bottom or current_top <= e_y < chunk_bottom:
                d = {"start": s_y, "end": e_y}
                if d not in chunk_excl:
                    chunk_excl.append(d)
        if progress_callback:
            progress_callback(
                min(chunk_end, n_files), n_files, "Dang phan tich...", chunk_cuts, chunk_excl
            )
        current_top = chunk_bottom

    section_count = len([c for c in all_cuts if 0 < c < total_height]) + 1

    return {
        "cuts": all_cuts,
        "excluded_ranges": resp_excl,
        "excluded_sections": [],
        "confidence_scores": [],
        "reasons": [],
        "unsure_indices": [],
        "source": "cv",
        "notes": f"Heuristic global (stream_batch=30)",
        "stitched_height": total_height,
        "meta": {
            "section_count": section_count,
            "tier": tier,
        },
    }
