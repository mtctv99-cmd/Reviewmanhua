"""Heuristic whitespace cuts + optional vision (per-section batches) for excluded sections."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

import numpy as np
from PIL import Image

from app_backend.adapters.ai.openai_compatible_adapter import (
    AIProviderError,
    OpenAICompatibleClient,
)
from app_backend.bootstrap import CONFIG

# Vision cache database
_VISION_CACHE_DB: sqlite3.Connection | None = None
_VISION_CACHE_ENABLED = True


def _get_vision_cache_db() -> sqlite3.Connection:
    """Get or create vision cache database connection."""
    global _VISION_CACHE_DB
    if _VISION_CACHE_DB is None:
        cache_dir = CONFIG.workspace_root / "data" / "cache" / "crop_vision"
        cache_dir.mkdir(parents=True, exist_ok=True)
        db_path = cache_dir / "vision_cache.db"
        _VISION_CACHE_DB = sqlite3.connect(str(db_path), check_same_thread=False)
        _init_vision_cache_db(_VISION_CACHE_DB)
    return _VISION_CACHE_DB


def _init_vision_cache_db(conn: sqlite3.Connection) -> None:
    """Initialize vision cache database schema."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS vision_cache (
            cache_key TEXT PRIMARY KEY,
            excluded_indices TEXT,
            confidence_scores TEXT,
            reasons TEXT,
            unsure_indices TEXT,
            notes TEXT,
            created_at TEXT,
            model TEXT
        )
    """)
    try:
        conn.execute("ALTER TABLE vision_cache ADD COLUMN suggested_splits TEXT")
        conn.commit()
    except sqlite3.OperationalError:
        pass
    conn.execute("""
        CREATE TABLE IF NOT EXISTS user_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            image_signature TEXT,
            ai_excluded TEXT,
            user_excluded TEXT,
            false_positives TEXT,
            false_negatives TEXT,
            created_at TEXT
        )
    """)
    conn.commit()


def _get_cache_key(image_signature: str, cuts: tuple[int, ...], model: str) -> str:
    """Generate cache key from image signature and cuts."""
    cuts_hash = hashlib.sha256(str(cuts).encode()).hexdigest()[:16]
    return f"v_{image_signature}_{cuts_hash}_{model}"


def _compute_image_signature(image: Image.Image) -> str:
    """Compute a small hash of the image for cache key."""
    # Sample pixels at regular intervals for a fast, stable signature
    w, h = image.size
    sample_size = 16
    if w < sample_size or h < sample_size:
        sample_size = min(w, h)
    small = image.resize((sample_size, sample_size), Image.Resampling.LANCZOS).convert("RGB")
    arr = np.array(small)
    # Compute hash of pixel values
    return hashlib.md5(arr.tobytes(), usedforsecurity=False).hexdigest()[:12]


def get_vision_cache(
    image_signature: str, cuts: tuple[int, ...], model: str
) -> dict[str, Any] | None:
    """Get cached vision result if available."""
    if not _VISION_CACHE_ENABLED:
        return None
    try:
        conn = _get_vision_cache_db()
        cache_key = _get_cache_key(image_signature, cuts, model)
        cursor = conn.execute(
            "SELECT excluded_indices, confidence_scores, reasons, unsure_indices, notes, suggested_splits FROM vision_cache WHERE cache_key = ?",
            (cache_key,),
        )
        row = cursor.fetchone()
        if row:
            splits = json.loads(row[5]) if len(row) > 5 and row[5] else []
            return {
                "excluded_indices": json.loads(row[0]),
                "confidence_scores": json.loads(row[1]) if row[1] else [],
                "reasons": json.loads(row[2]) if row[2] else [],
                "unsure_indices": json.loads(row[3]) if row[3] else [],
                "notes": row[4],
                "suggested_splits": splits,
            }
    except Exception:  # noqa: BLE001
        pass
    return None


def save_vision_cache(
    image_signature: str,
    cuts: tuple[int, ...],
    model: str,
    excluded_indices: list[int],
    confidence_scores: list[float],
    reasons: list[str],
    unsure_indices: list[int],
    notes: str,
    suggested_splits: list[dict] = None,
) -> None:
    """Save vision result to cache."""
    if not _VISION_CACHE_ENABLED:
        return
    try:
        conn = _get_vision_cache_db()
        cache_key = _get_cache_key(image_signature, cuts, model)
        conn.execute(
            """
            INSERT OR REPLACE INTO vision_cache
            (cache_key, excluded_indices, confidence_scores, reasons, unsure_indices, notes, created_at, model, suggested_splits)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cache_key,
                json.dumps(excluded_indices),
                json.dumps(confidence_scores),
                json.dumps(reasons),
                json.dumps(unsure_indices),
                notes,
                datetime.now(timezone.utc).isoformat(),
                model,
                json.dumps(suggested_splits or []),
            ),
        )
        conn.commit()
    except Exception:  # noqa: BLE001
        pass


def record_user_feedback(
    session_id: str,
    image_signature: str,
    ai_excluded: list[int],
    user_excluded: list[int],
) -> None:
    """Record user corrections for learning."""
    try:
        conn = _get_vision_cache_db()
        false_positives = sorted(set(ai_excluded) - set(user_excluded))
        false_negatives = sorted(set(user_excluded) - set(ai_excluded))
        conn.execute(
            "DELETE FROM user_feedback WHERE session_id = ? AND image_signature = ?",
            (session_id, image_signature),
        )
        conn.execute(
            """
            INSERT INTO user_feedback
            (session_id, image_signature, ai_excluded, user_excluded, false_positives, false_negatives, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                image_signature,
                json.dumps(ai_excluded),
                json.dumps(user_excluded),
                json.dumps(false_positives),
                json.dumps(false_negatives),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()
    except Exception:  # noqa: BLE001
        pass


def get_user_feedback_stats(image_signature: str | None = None) -> dict[str, Any]:
    """Get feedback statistics for prompt optimization."""
    try:
        conn = _get_vision_cache_db()
        if image_signature:
            cursor = conn.execute(
                "SELECT false_positives, false_negatives FROM user_feedback WHERE image_signature = ?",
                (image_signature,),
            )
        else:
            cursor = conn.execute("SELECT false_positives, false_negatives FROM user_feedback")
        false_positives = []
        false_negatives = []
        for row in cursor.fetchall():
            false_positives.extend(json.loads(row[0]))
            false_negatives.extend(json.loads(row[1]))
        # Count occurrences
        from collections import Counter

        return {
            "common_false_positives": dict(Counter(false_positives).most_common(10)),
            "common_false_negatives": dict(Counter(false_negatives).most_common(10)),
        }
    except Exception:  # noqa: BLE001
        return {"common_false_positives": {}, "common_false_negatives": {}}


def compute_row_means_gray(image: Image.Image) -> list[float]:
    """Compute mean grayscale value for each row using NumPy vectorization."""
    gray = image.convert("L")
    arr = np.array(gray, dtype=np.float32)
    row_means = arr.mean(axis=1).tolist()
    return row_means


def _default_min_section_px(height: int) -> int:
    """Khúc quá ngắn sẽ được gộp — tránh cắt vụn (nâng lên 450px để bảo vệ bong bóng thoại)."""
    return max(450, min(800, height // 60))


def _default_max_section_px(height: int) -> int:
    """Khúc quá dài sẽ tách thêm — tránh một panel quá lớn cho vision."""
    return min(6500, max(2800, height // 3))


def detect_background_color_type(row_means: list[float]) -> str:
    """Tự động phát hiện màu nền chủ đạo là sáng (light) hay tối (dark)."""
    if not row_means:
        return "light"
    has_light_gap = False
    consecutive = 0
    for rm in row_means:
        if rm >= 240.0:
            consecutive += 1
            if consecutive >= 10:
                has_light_gap = True
                break
        else:
            consecutive = 0
    if has_light_gap:
        return "light"
    avg = sum(row_means) / len(row_means)
    return "dark" if avg < 80.0 else "light"


def draw_grid_overlay(image: Image.Image) -> Image.Image:
    """Vẽ thước đo tỉ lệ % (10-90) ở lề trái của ảnh để AI Vision dễ đề xuất đường cắt."""
    from PIL import ImageDraw

    w, h = image.size
    canvas = image.copy()
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([0, 0, 35, h], fill=(240, 240, 240))
    draw.line([35, 0, 35, h], fill=(180, 180, 180), width=1)
    for percent in range(10, 100, 10):
        y = int(h * percent / 100)
        draw.line([0, y, 35, y], fill=(255, 0, 0), width=1)
        try:
            draw.text((2, y - 6), f"{percent}%", fill=(255, 0, 0))
        except Exception:
            pass
    return canvas


def find_whitespace_cut_ys(
    row_means: list[float],
    height: int,
    bg_type: str = "light",
    gap_threshold: float = 253.0,
    min_gap_rows: int = 35,
    max_cuts: int = 200,
    min_cut_distance: int = 100,
) -> tuple[list[int], list[tuple[int, int]]]:
    """Tìm vị trí Y (mép trên và mép dưới dải trắng) để đặt đường cắt ngang và khoét rỗng."""
    if height <= 2 or not row_means:
        return [], []
    bg_type = detect_background_color_type(row_means)
    if min_gap_rows is None:
        if bg_type == "light":
            min_gap_rows = max(35, min(80, height // 150))
        else:
            min_gap_rows = max(24, min(96, height // 100))

    def bridge_small_holes(is_gap: list[bool], max_hole_len: int = 350) -> list[bool]:
        """Điền đầy các lỗ False ngắn (nền nhiễu/logo/watermark) nằm giữa các khoảng True."""
        n = len(is_gap)
        res = list(is_gap)
        y = 0
        while y < n:
            if is_gap[y]:
                y += 1
                continue
            start = y
            while y < n and not is_gap[y]:
                y += 1
            end = y
            if start > 0 or end < n:
                run_len = end - start
                if run_len <= max_hole_len:
                    hole_means = row_means[start:end]
                    avg_b = sum(hole_means) / run_len if run_len > 0 else 255.0
                    # Chỉ lấp (biến thành khoảng trắng) nếu lỗ này KHÔNG chứa nét vẽ đậm.
                    # Bong bóng thoại có chữ đen, nét vẽ nhân vật sẽ có min(hole_means) rất thấp (<50-80)
                    # Rác mờ, Watermark, Gradient nhẹ sẽ có min(hole_means) cao (>160) -> Lấp thành khoảng trắng.
                    if min(hole_means) > 170.0:
                        for i in range(start, end):
                            res[i] = True
        return res

    def get_exact_edge(start_y: int, direction: int, is_dark: bool) -> int:
        """Dò tìm ranh giới chính xác (Edge Boundary) giữa vùng trắng và vùng có nét vẽ."""
        h = len(row_means)
        curr = start_y
        threshold = 20.0 if is_dark else 240.0
        steps = 0
        while 0 < curr < h - 1 and steps < 50:
            nxt = curr + direction
            if nxt <= 0 or nxt >= h - 1:
                break
            val = row_means[curr]
            nxt_val = row_means[nxt]
            # Nếu chạm vùng frame (màu tối hơn 240 hoặc sáng hơn 20)
            if (not is_dark and nxt_val < threshold) or (is_dark and nxt_val > threshold):
                return curr  # Trả về vị trí trắng/đen cuối cùng trước khi vào frame
            # Nếu độ biến thiên đạo hàm lớn (nét vẽ sắc)
            if abs(nxt_val - val) > 15.0:
                return curr
            curr = nxt
            steps += 1

        # Nếu dò quá 50px mà không tìm thấy rìa nét cắt (do ảnh đổ bóng gradient nhạt nhòa),
        # thì trả về vị trí start_y ban đầu (biên của gap 253.0) để tránh chém phạm sâu vào hình.
        return start_y

    is_gap_light = [rm >= gap_threshold for rm in row_means]
    is_gap_light = bridge_small_holes(is_gap_light, max_hole_len=350)

    cuts_light = []
    excluded_light = []
    y = 0
    while y < height:
        if not is_gap_light[y]:
            y += 1
            continue
        start = y
        while y < height and is_gap_light[y]:
            y += 1
        end = y - 1
        run_len = end - start + 1
        if run_len >= min_gap_rows:
            e_start = get_exact_edge(start, -1, False)
            e_end = get_exact_edge(end, 1, False)
            # Áp dụng 2 dao cắt nếu khoảng rỗng bên trong còn đủ lớn (> 30px)
            if 0 < e_start < height - 1 and 0 < e_end < height - 1 and e_end - e_start >= 30:
                cuts_light.append(e_start)
                cuts_light.append(e_end)
                excluded_light.append((e_start, e_end))

    if cuts_light:
        final_cuts = sorted(set(cuts_light))
        points = [0] + final_cuts + [height]
        for i in range(len(points) - 1):
            s_y = points[i]
            e_y = points[i + 1]
            if 0 < s_y and e_y < height and e_y - s_y < 140:
                if (s_y, e_y) not in excluded_light:
                    excluded_light.append((s_y, e_y))
        return final_cuts, excluded_light
    else:
        if bg_type == "dark":
            is_gap_dark = [rm <= 15.0 for rm in row_means]
            is_gap_dark = bridge_small_holes(is_gap_dark, max_hole_len=350)
            cuts_dark = []
            excluded_dark = []
            y = 0
            while y < height:
                if not is_gap_dark[y]:
                    y += 1
                    continue
                start = y
                while y < height and is_gap_dark[y]:
                    y += 1
                end = y - 1
                run_len = end - start + 1
                if run_len >= min_gap_rows:
                    e_start = get_exact_edge(start, -1, True)
                    e_end = get_exact_edge(end, 1, True)
                    if (
                        0 < e_start < height - 1
                        and 0 < e_end < height - 1
                        and e_end - e_start >= 30
                    ):
                        cuts_dark.append(e_start)
                        cuts_dark.append(e_end)
                        excluded_dark.append((e_start, e_end))
            final_cuts_dark = sorted(set(cuts_dark))
            points_dark = [0] + final_cuts_dark + [height]
            for i in range(len(points_dark) - 1):
                s_y = points_dark[i]
                e_y = points_dark[i + 1]
                if 0 < s_y and e_y < height and e_y - s_y < 140:
                    if (s_y, e_y) not in excluded_dark:
                        excluded_dark.append((s_y, e_y))
            return final_cuts_dark, excluded_dark
        else:
            return [], []


def _best_split_y_in_range(
    row_means: list[float],
    y0: int,
    y1: int,
    *,
    min_edge: int,
    bg_type: str = "light",
) -> int:
    """Chọn Y trong (y0,y1) ưu tiên khoảng trống lớn và phạt nặng khoảng trống quá hẹp."""
    h = len(row_means)
    lo = max(y0 + min_edge, 0)
    hi = min(y1 - min_edge, h - 1)
    if lo >= hi:
        return (y0 + y1) // 2

    # Ngưỡng xác định gap
    threshold = 246.0 if bg_type == "light" else 20.0

    def is_gap(val: float) -> bool:
        return val >= threshold if bg_type == "light" else val <= threshold

    # Quét tìm các gap liên tục trong [lo, hi]
    gaps = []
    in_gap = False
    gap_start = -1
    for y in range(lo, hi + 1):
        val = row_means[y]
        if is_gap(val):
            if not in_gap:
                in_gap = True
                gap_start = y
        else:
            if in_gap:
                gaps.append((gap_start, y - 1))
                in_gap = False
    if in_gap:
        gaps.append((gap_start, hi))

    if gaps:
        best_score = -999999.0
        best_y = (y0 + y1) // 2
        for start, end in gaps:
            L = end - start + 1
            # Tính điểm cho gap dựa trên chiều dài
            if L >= 80:
                score = L + 10000.0
            elif L >= 60:
                score = L + 5000.0
            elif L >= 30:
                score = L + 1000.0
            else:
                score = float(L)

            # Ưu tiên gap ở gần giữa phân đoạn hơn một chút để tránh cắt lệch quá
            mid = (start + end) // 2
            center = (y0 + y1) // 2
            dist_penalty = abs(mid - center) * 0.1
            score -= dist_penalty

            if score > best_score:
                best_score = score
                best_y = mid
        return best_y

    # Fallback: tìm điểm sáng nhất (hoặc tối nhất) nếu không có gap đạt ngưỡng
    vals = row_means[lo : hi + 1]
    if vals and (max(vals) - min(vals) < 5.0):
        return (y0 + y1) // 2

    best_y = lo
    if bg_type == "dark":
        best_v = 999.0
        for y in range(lo, hi + 1):
            rm = row_means[y]
            if rm < best_v:
                best_v = rm
                best_y = y
    else:
        best_v = -1.0
        for y in range(lo, hi + 1):
            rm = row_means[y]
            if rm > best_v:
                best_v = rm
                best_y = y
    return best_y


def merge_short_segments(
    cuts: list[int], height: int, min_section_px: int, row_means: list[float] = None
) -> list[int]:
    """Bỏ đường cắt giữa các khúc quá ngắn (gộp lại), nhưng bảo vệ phân đoạn màu sáng (rác/bong bóng)."""
    if min_section_px <= 0 or height <= 2:
        return cuts
    pts = [0] + sorted({int(c) for c in cuts if 0 < c < height}) + [height]
    guard = 0
    while guard < len(pts) + height:
        guard += 1
        changed = False
        for i in range(len(pts) - 1):
            if pts[i + 1] - pts[i] < min_section_px and len(pts) > 2:
                can_merge = True
                if row_means is not None:
                    seg = row_means[pts[i] : pts[i + 1]]
                    if seg:
                        avg_b = sum(seg) / len(seg)
                        if avg_b >= 235.0:
                            can_merge = False
                if can_merge:
                    pts.pop(i + 1)
                    changed = True
                    break
        if not changed:
            break
    return [pts[i] for i in range(1, len(pts) - 1)]


def split_long_segments(
    cuts: list[int],
    height: int,
    row_means: list[float],
    max_section_px: int,
) -> list[int]:
    """Chèn thêm cắt trong khúc quá dài (ưu tiên khe trắng nội bộ)."""
    if max_section_px <= 0 or height <= 2:
        return cuts
    pts = [0] + sorted({int(c) for c in cuts if 0 < c < height}) + [height]
    safety = 0
    max_iter = max(500, height // 50)
    while safety < max_iter:
        safety += 1
        found = False
        for i in range(len(pts) - 1):
            y0, y1 = pts[i], pts[i + 1]
            if y1 - y0 <= max_section_px:
                continue
            min_edge = max(48, (y1 - y0) // 25)
            bg_type = detect_background_color_type(row_means)
            split_y = _best_split_y_in_range(row_means, y0, y1, min_edge=min_edge, bg_type=bg_type)
            if split_y <= y0 or split_y >= y1:
                split_y = (y0 + y1) // 2
            pts.append(split_y)
            pts.sort()
            found = True
            break
        if not found:
            break
    return [pts[i] for i in range(1, len(pts) - 1)]


def enforce_section_constraints(
    cuts: list[int],
    height: int,
    row_means: list[float],
    *,
    min_section_px: int | None = None,
    max_section_px: int | None = None,
) -> tuple[list[int], dict[str, int]]:
    """Chuẩn hóa độ dài khúc: gộp quá ngắn, tách quá dài, và tự động gộp bong bóng thoại mồ côi."""
    min_h = min_section_px if min_section_px is not None else _default_min_section_px(height)
    max_h = max_section_px if max_section_px is not None else _default_max_section_px(height)
    if max_h <= min_h:
        max_h = min_h + 100

    merged = merge_short_segments(list(cuts), height, min_h, row_means)
    split = split_long_segments(merged, height, row_means, max_h)
    split = merge_short_segments(split, height, min_h, row_means)

    meta = {"min_section_px": min_h, "max_section_px": max_h}
    return split, meta

    meta = {"min_section_px": min_h, "max_section_px": max_h}
    return split, meta


def _resize_long_side(image: Image.Image, max_side: int) -> Image.Image:
    w, h = image.size
    longest = max(w, h)
    if longest <= max_side:
        return image
    scale = max_side / float(longest)
    nw = max(1, int(round(w * scale)))
    nh = max(1, int(round(h * scale)))
    return image.resize((nw, nh), Image.Resampling.LANCZOS)


def _extract_json_object(text: str) -> dict[str, Any]:
    from app_backend.adapters.ai.openai_compatible_adapter import _parse_first_json_value

    raw = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw, re.IGNORECASE)
    if fence:
        raw = fence.group(1).strip()
    try:
        out = _parse_first_json_value(raw)
        if isinstance(out, dict):
            return out
    except (json.JSONDecodeError, ValueError):
        pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        try:
            out = _parse_first_json_value(raw[start : end + 1])
            if isinstance(out, dict):
                return out
        except (json.JSONDecodeError, ValueError):
            pass
    raise ValueError("no JSON object in model text")


def get_adaptive_batch_size(section_heights: list[int]) -> int:
    """Tính batch size thích hợp dựa trên độ dài trung bình của section."""
    if not section_heights:
        return 8
    avg_height = np.mean(section_heights)
    if avg_height < 500:
        return 12  # section nhỏ → batch lớn hơn
    elif avg_height > 1500:
        return 4  # section lớn → batch nhỏ hơn
    return 8


def detect_suspicious_sections(points: list[int], row_means: list[float]) -> list[int]:
    """Phát hiện section có vẻ đáng ngờ cần AI review."""
    suspicious = []
    for i in range(len(points) - 1):
        y0, y1 = points[i], points[i + 1]
        height = y1 - y0
        # Section quá ngắn hoặc quá dài
        if height < 150 or height > 3000:
            suspicious.append(i)
            continue
        # Section có content density thấp (nhiều trắng)
        section_means = row_means[y0:y1]
        white_ratio = sum(1 for m in section_means if m > 240) / len(section_means)
        if white_ratio > 0.3:
            suspicious.append(i)
    return suspicious


def _build_vision_prompt(
    batch_start: int,
    batch_end: int,
    points: list[int],
    feedback_stats: dict[str, Any] | None = None,
) -> str:
    """Build vision prompt với optional feedback context."""
    lines = []
    user_intro = (
        "Đây là các khúc ảnh cắt từ một trang ghép dọc (webtoon/comic). "
        f"Lô này gồm các khúc index TOÀN CỤC từ {batch_start} đến {batch_end - 1} (theo thứ tự từ trên xuống). "
        "Mỗi ảnh đính kèm theo đúng thứ tự sau đoạn text. "
        "Nhiệm vụ: chọn các index cần LOẠI (không xuất file): quảng cáo, trang trống, recap-only, credit-only, "
        "khung site, trùng bìa. Giữ nội dung truyện chính. Nếu không chắc, không loại.\n\n"
    )

    # Thêm feedback context nếu có
    if feedback_stats:
        fp = feedback_stats.get("common_false_positives", {})
        fn = feedback_stats.get("common_false_negatives", {})
        if fp:
            top_fp = list(fp.keys())[:3]
            user_intro += f"LƯU Ý: User thường KHÔNG loại các section có pattern: {', '.join(map(str, top_fp))}.\n"
        if fn:
            top_fn = list(fn.keys())[:3]
            user_intro += (
                f"LƯU Ý: User thường LOẠI các section có pattern: {', '.join(map(str, top_fn))}.\n"
            )
        user_intro += "\n"

    user_intro += "Danh sách khúc trong lô:\n"
    for i in range(batch_start, batch_end):
        y0, y1 = points[i], points[i + 1]
        lines.append(f"- Index {i}: chiều cao khúc {y1 - y0}px (Y gốc [{y0}, {y1}))")
    user_intro += "\n".join(lines)
    user_intro += (
        "\n\nTrả về JSON duy nhất với format:\n"
        "{\n"
        '  "excluded_indices": [1, 3, ...],\n'
        '  "confidence": [0.95, 0.72, ...],  // 0-1 cho mỗi excluded index\n'
        '  "reasons": ["quảng cáo", "credit page", ...],  // lý do cho mỗi excluded index\n'
        '  "unsure_indices": [5, 7, ...],  // các index không chắc chắn\n'
        '  "notes": "ghi chú ngắn (tiếng Việt, tùy chọn)"\n'
        "}\n"
        f"trong đó excluded_indices chỉ chứa số trong khoảng [{batch_start}, {batch_end - 1}]."
    )
    return user_intro


def suggest_excluded_via_vision(
    client: OpenAICompatibleClient,
    model: str,
    stitched: Image.Image,
    cuts: list[int],
    stitched_height: int,
    *,
    session_id: str | None = None,
    use_cache: bool = True,
) -> dict[str, Any]:
    """
    Gửi từng lô ảnh: mỗi ảnh là một khúc đã crop (đủ lớn để đọc, không còn một dải cực dài).
    Trả về dict với excluded_indices, confidence_scores, reasons, unsure_indices, notes.
    """
    # Check cache
    image_signature = _compute_image_signature(stitched)
    cuts_tuple = tuple(sorted({int(c) for c in cuts if 0 < c < stitched_height}))
    if use_cache:
        cached = get_vision_cache(image_signature, cuts_tuple, model)
        if cached:
            cached["from_cache"] = True
            return cached

    sorted_cuts = list(cuts_tuple)
    points = [0] + sorted_cuts + [stitched_height]
    num_sections = len(points) - 1
    if num_sections == 0:
        return {
            "excluded_indices": [],
            "confidence_scores": [],
            "reasons": [],
            "unsure_indices": [],
            "notes": "",
        }

    # Get feedback stats for prompt optimization
    feedback_stats = get_user_feedback_stats(image_signature) if session_id else None

    # Adaptive batch size
    section_heights = [points[i + 1] - points[i] for i in range(num_sections)]
    batch_size = get_adaptive_batch_size(section_heights)

    w = stitched.width
    all_excluded: list[int] = []
    all_confidence: list[float] = []
    all_reasons: list[str] = []
    all_unsure: list[int] = []
    note_parts: list[str] = []

    for batch_start in range(0, num_sections, batch_size):
        batch_end = min(batch_start + batch_size, num_sections)
        content: list[dict[str, Any]] = []
        user_intro = _build_vision_prompt(batch_start, batch_end, points, feedback_stats)
        content.append({"type": "text", "text": user_intro})

        for i in range(batch_start, batch_end):
            y0, y1 = points[i], points[i + 1]
            crop = stitched.crop((0, y0, w, y1)).convert("RGB")
            crop = _resize_long_side(crop, 640)
            buf = io.BytesIO()
            crop.save(buf, format="JPEG", quality=88, optimize=True)
            b64 = base64.standard_b64encode(buf.getvalue()).decode("ascii")
            content.append(
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            )

        body = {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Bạn hỗ trợ biên tập truyện/manhwa dọc. "
                        "Chỉ trả về một JSON hợp lệ, không bọc markdown. "
                        "Confidence score từ 0.0 (không chắc) đến 1.0 (rất chắc)."
                    ),
                },
                {"role": "user", "content": content},
            ],
            "temperature": 0.1,
            "max_tokens": 2048,
        }

        try:
            data = client.post_json("/chat/completions", body)
        except AIProviderError:
            raise

        choice0 = (data.get("choices") or [{}])[0]
        msg = (choice0.get("message") or {}).get("content") or ""
        if isinstance(msg, list):
            text_parts: list[str] = []
            for part in msg:
                if isinstance(part, dict) and part.get("type") == "text":
                    text_parts.append(str(part.get("text") or ""))
            msg = "".join(text_parts)

        try:
            parsed = _extract_json_object(str(msg))
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError(
                f"Model không trả JSON hợp lệ (lô {batch_start}-{batch_end}): {exc}"
            ) from exc

        raw_ex = parsed.get("excluded_indices") or parsed.get("excluded_sections")
        if raw_ex is None:
            raw_ex = []
        if not isinstance(raw_ex, list):
            raw_ex = []

        raw_conf = parsed.get("confidence") or []
        raw_reasons = parsed.get("reasons") or []
        raw_unsure = parsed.get("unsure_indices") or []

        for idx, item in enumerate(raw_ex):
            try:
                i = int(item)
            except (TypeError, ValueError):
                continue
            if batch_start <= i < batch_end:
                all_excluded.append(i)
                # Get confidence and reason for this index
                conf = raw_conf[idx] if idx < len(raw_conf) else 0.5
                reason = raw_reasons[idx] if idx < len(raw_reasons) else "unknown"
                all_confidence.append(float(conf) if isinstance(conf, (int, float)) else 0.5)
                all_reasons.append(str(reason))

        # Process unsure indices
        for item in raw_unsure:
            try:
                i = int(item)
            except (TypeError, ValueError):
                continue
            if batch_start <= i < batch_end:
                all_unsure.append(i)

        bn = str(parsed.get("notes") or "").strip()
        if bn:
            note_parts.append(bn)

    result = {
        "excluded_indices": sorted(set(all_excluded)),
        "confidence_scores": all_confidence,
        "reasons": all_reasons,
        "unsure_indices": sorted(set(all_unsure)),
        "notes": " | ".join(note_parts).strip(),
        "from_cache": False,
    }

    # Save to cache
    save_vision_cache(
        image_signature,
        cuts_tuple,
        model,
        result["excluded_indices"],
        result["confidence_scores"],
        result["reasons"],
        result["unsure_indices"],
        result["notes"],
    )

    return result


# File de append


# File de append


# File de append
def suggest_splits_via_vision(
    client,
    model: str,
    stitched,
    oversized_sections: list[tuple[int, int, int]],
    *,
    use_cache: bool = True,
) -> dict:
    """
    Gửi chỉ các phân đoạn quá dài lên AI Vision kèm thước đo lề trái.
    AI Vision trả về các tọa độ cắt tỉ lệ % gợi ý để chia nhỏ phân đoạn đó và đánh giá loại bỏ.
    """
    if not oversized_sections:
        return {"suggested_splits": [], "is_excluded": False, "reason": ""}
    import base64
    import io
    import logging

    logger = logging.getLogger("MKStudio.DownloadCrop.Suggest.Splits")

    suggested_splits = []
    is_excluded = False
    reason = ""
    content = []

    user_intro = (
        "Dưới đây là một phân đoạn ảnh truyện tranh được cắt dọc.\\n"
        "Nhiệm vụ của bạn:\\n"
        "Xác định xem phân đoạn này (hoặc phần lớn phân đoạn) có chứa nội dung rác cần loại bỏ hay không "
        "(như: quảng cáo Discord, logo nhóm dịch, trang giới thiệu credit, trang trống, banner quảng cáo khác). "
        "Chúng ta muốn giữ nguyên khúc này làm 1 frame duy nhất (không chia nhỏ thêm, không cắt nhỏ hay tìm tọa độ ranh giới bên trong).\\n\\n"
        "Danh sách các khúc ảnh cần phân tích:\\n"
    )

    for idx, (sec_idx, y0, y1) in enumerate(oversized_sections):
        user_intro += f"- Khúc Index {sec_idx}: chiều cao {y1 - y0}px.\\n"

    user_intro += (
        "\\nTrở về JSON duy nhất với format:\\n"
        "{\\n"
        '  "suggested_splits": [], // Luôn để rỗng vì chúng ta muốn giữ nguyên khúc này làm 1 frame duy nhất\\n'
        '  "is_excluded": true, // Điền true nếu khúc này chứa quảng cáo/logo dịch/rác cần loại bỏ, ngược lại điền false nếu là nội dung truyện\\n'
        '  "reason": "quảng cáo Discord / trang nhóm dịch" // Lý do loại bỏ nếu is_excluded là true\\n'
        "}\\n"
        "trong đó section_index phải tương ứng với Index gốc đã cho."
    )

    content.append({"type": "text", "text": user_intro})
    w = stitched.width
    for sec_idx, y0, y1 in oversized_sections:
        crop = stitched.crop((0, y0, w, y1)).convert("RGB")
        crop = draw_grid_overlay(crop)
        crop = _resize_long_side(crop, 640)

        buf = io.BytesIO()
        crop.save(buf, format="WEBP", quality=70)
        b64 = base64.standard_b64encode(buf.getvalue()).decode("ascii")
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/webp;base64,{b64}"}},
        )

    body = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "Bạn hỗ trợ biên tập truyện/manhwa dọc. Chỉ trả về một JSON hợp lệ, không bọc markdown.",
            },
            {"role": "user", "content": content},
        ],
        "temperature": 0.1,
        "max_tokens": 1024,
    }

    try:
        data = client.post_json("/chat/completions", body)
        choice0 = (data.get("choices") or [{}])[0]
        msg = (choice0.get("message") or {}).get("content") or ""

        if isinstance(msg, list):
            text_parts = [
                str(part.get("text") or "")
                for part in msg
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            msg = "".join(text_parts)

        parsed = _extract_json_object(str(msg))
        is_excluded = bool(parsed.get("is_excluded", False))
        reason = str(parsed.get("reason", "")).strip()
        # Always keep as single frame, no suggested splits inside
        suggested_splits = []
    except Exception as e:
        logger.warning(f"Error in suggest_splits_via_vision: {e}")

    return {"suggested_splits": suggested_splits, "is_excluded": is_excluded, "reason": reason}
