"""Heuristic whitespace cuts + optional vision (per-section batches) for excluded sections."""

from __future__ import annotations

import base64
import io
import json
import re
from typing import Any

from PIL import Image

from app_backend.adapters.ai.openai_compatible_adapter import AIProviderError, OpenAICompatibleClient


def compute_row_means_gray(image: Image.Image) -> list[float]:
    gray = image.convert("L")
    w, h = gray.size
    px = gray.load()
    out: list[float] = []
    for y in range(h):
        s = 0
        for x in range(w):
            s += px[x, y]
        out.append(s / float(w))
    return out


def _default_min_section_px(height: int) -> int:
    """Khúc quá ngắn sẽ được gộp — tránh cắt vụn."""
    return max(96, min(320, height // 120))


def _default_max_section_px(height: int) -> int:
    """Khúc quá dài sẽ tách thêm — tránh một panel quá lớn cho vision."""
    return min(6500, max(2800, height // 3))


def find_whitespace_cut_ys(
    row_means: list[float],
    *,
    height: int,
    gap_threshold: float = 247.5,
    min_gap_rows: int | None = None,
    min_cut_distance: int = 36,
    max_cuts: int = 400,
) -> list[int]:
    """Tìm vị trí Y (trung tâm dải trắng dày) để đặt đường cắt ngang."""
    if height <= 2 or not row_means:
        return []
    if min_gap_rows is None:
        min_gap_rows = max(12, min(96, height // 100))

    is_gap = [rm >= gap_threshold for rm in row_means]
    cuts: list[int] = []
    y = 0
    while y < height:
        if not is_gap[y]:
            y += 1
            continue
        start = y
        while y < height and is_gap[y]:
            y += 1
        run_len = y - start
        if run_len >= min_gap_rows:
            cy = (start + y - 1) // 2
            if 0 < cy < height:
                cuts.append(cy)

    cuts.sort()
    merged: list[int] = []
    for c in cuts:
        if not merged or abs(c - merged[-1]) >= min_cut_distance:
            merged.append(c)
        else:
            merged[-1] = (merged[-1] + c) // 2

    if len(merged) > max_cuts:
        step = max(1, len(merged) // max_cuts)
        merged = merged[::step][:max_cuts]

    return [c for c in merged if 0 < c < height]


def _best_split_y_in_range(
    row_means: list[float],
    y0: int,
    y1: int,
    *,
    min_edge: int,
) -> int:
    """Chọn Y trong (y0,y1) ưu tiên dòng sáng (khe nội dung)."""
    h = len(row_means)
    lo = max(y0 + min_edge, 0)
    hi = min(y1 - min_edge, h - 1)
    if lo >= hi:
        return (y0 + y1) // 2
    best_y = lo
    best_v = -1.0
    for y in range(lo, hi + 1):
        rm = row_means[y]
        if rm > best_v:
            best_v = rm
            best_y = y
    if best_v >= 246.0:
        return best_y
    return (y0 + y1) // 2


def merge_short_segments(cuts: list[int], height: int, min_section_px: int) -> list[int]:
    """Bỏ đường cắt giữa các khúc quá ngắn (gộp lại)."""
    if min_section_px <= 0 or height <= 2:
        return cuts
    pts = [0] + sorted({int(c) for c in cuts if 0 < c < height}) + [height]
    guard = 0
    while guard < len(pts) + height:
        guard += 1
        changed = False
        for i in range(len(pts) - 1):
            if pts[i + 1] - pts[i] < min_section_px and len(pts) > 2:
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
            split_y = _best_split_y_in_range(row_means, y0, y1, min_edge=min_edge)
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
    """Chuẩn hóa độ dài khúc: gộp quá ngắn, tách quá dài."""
    min_h = min_section_px if min_section_px is not None else _default_min_section_px(height)
    max_h = max_section_px if max_section_px is not None else _default_max_section_px(height)
    if max_h <= min_h:
        max_h = min_h + 100
    merged = merge_short_segments(list(cuts), height, min_h)
    split = split_long_segments(merged, height, row_means, max_h)
    # Tách dài có thể tạo khúc quá ngắn — gộp lại một lượt.
    split = merge_short_segments(split, height, min_h)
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
    raw = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw, re.IGNORECASE)
    if fence:
        raw = fence.group(1).strip()
    try:
        out = json.loads(raw)
        return out if isinstance(out, dict) else {}
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            out = json.loads(raw[start : end + 1])
            return out if isinstance(out, dict) else {}
        raise


# Số ảnh mỗi lần gọi (tránh payload quá lớn / giới hạn provider)
_VISION_BATCH_SIZE = 8


def suggest_excluded_via_vision(
    client: OpenAICompatibleClient,
    model: str,
    stitched: Image.Image,
    cuts: list[int],
    stitched_height: int,
) -> tuple[list[int], str]:
    """
    Gửi từng lô ảnh: mỗi ảnh là một khúc đã crop (đủ lớn để đọc, không còn một dải cực dài).
    """
    sorted_cuts = sorted({int(c) for c in cuts if 0 < c < stitched_height})
    points = [0] + sorted_cuts + [stitched_height]
    num_sections = len(points) - 1
    if num_sections == 0:
        return [], ""

    w = stitched.width
    all_excluded: list[int] = []
    note_parts: list[str] = []

    for batch_start in range(0, num_sections, _VISION_BATCH_SIZE):
        batch_end = min(batch_start + _VISION_BATCH_SIZE, num_sections)
        lines = []
        content: list[dict[str, Any]] = []
        user_intro = (
            "Đây là các khúc ảnh cắt từ một trang ghép dọc (webtoon/comic). "
            f"Lô này gồm các khúc index TOÀN CỤC từ {batch_start} đến {batch_end - 1} (theo thứ tự từ trên xuống). "
            "Mỗi ảnh đính kèm theo đúng thứ tự sau đoạn text. "
            "Nhiệm vụ: chọn các index cần LOẠI (không xuất file): quảng cáo, trang trống, recap-only, credit-only, "
            "khung site, trùng bìa. Giữ nội dung truyện chính. Nếu không chắc, không loại.\n\n"
            "Danh sách khúc trong lô:\n"
        )
        for i in range(batch_start, batch_end):
            y0, y1 = points[i], points[i + 1]
            lines.append(f"- Index {i}: chiều cao khúc {y1 - y0}px (Y gốc [{y0}, {y1}))")
        user_intro += "\n".join(lines)
        user_intro += (
            '\n\nTrả về JSON duy nhất: {"excluded_indices":[...], "notes":"tiếng Việt ngắn (tuỳ chọn)"} '
            f"trong đó excluded_indices chỉ chứa số trong khoảng [{batch_start}, {batch_end - 1}]."
        )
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
                        "Chỉ trả về một JSON hợp lệ, không bọc markdown."
                    ),
                },
                {"role": "user", "content": content},
            ],
            "temperature": 0.1,
            "max_tokens": 1024,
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
            raise ValueError(f"Model không trả JSON hợp lệ (lô {batch_start}-{batch_end}): {exc}") from exc

        raw_ex = parsed.get("excluded_indices") or parsed.get("excluded_sections")
        if raw_ex is None:
            raw_ex = []
        if not isinstance(raw_ex, list):
            raw_ex = []

        for item in raw_ex:
            try:
                idx = int(item)
            except (TypeError, ValueError):
                continue
            if batch_start <= idx < batch_end:
                all_excluded.append(idx)

        bn = str(parsed.get("notes") or "").strip()
        if bn:
            note_parts.append(bn)

    return sorted(set(all_excluded)), " | ".join(note_parts).strip()
