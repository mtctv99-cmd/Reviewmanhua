"""Unit tests for crop heuristic (no API calls)."""

from __future__ import annotations

from PIL import Image

from app_backend.services.crop_ai_suggest import (
    compute_row_means_gray,
    enforce_section_constraints,
    find_whitespace_cut_ys,
    merge_short_segments,
    split_long_segments,
)


def _solid_strip(w: int, h: int, color: tuple[int, int, int]) -> Image.Image:
    return Image.new("RGB", (w, h), color)


def test_find_whitespace_finds_gap_between_black_bands() -> None:
    """Hai dải đen + dải trắng dày giữa → có ít nhất một cắt trong vùng trắng."""
    top = _solid_strip(200, 400, (0, 0, 0))
    gap = _solid_strip(200, 80, (255, 255, 255))
    bottom = _solid_strip(200, 400, (0, 0, 0))
    combined = Image.new("RGB", (200, 880))
    combined.paste(top, (0, 0))
    combined.paste(gap, (0, 400))
    combined.paste(bottom, (0, 480))
    means = compute_row_means_gray(combined)
    cuts = find_whitespace_cut_ys(means, height=880, min_gap_rows=8)
    assert len(cuts) >= 1
    # Edge-cut mode: cut placed at START of whitespace gap (content edge)
    assert any(c == 400 for c in cuts)


def test_merge_short_segments_merges_tiny_segments() -> None:
    height = 1000
    min_h = 200
    cuts = [100, 150, 900]
    out = merge_short_segments(cuts, height, min_h)
    pts = [0] + sorted(out) + [height]
    if len(pts) > 2:
        for i in range(len(pts) - 1):
            assert pts[i + 1] - pts[i] >= min_h


def test_split_long_segments_splits_oversized() -> None:
    height = 10000
    row_means = [128.0] * height
    max_h = 3000
    cuts: list[int] = []
    out = split_long_segments(cuts, height, row_means, max_h)
    pts = [0] + sorted(out) + [height]
    assert all(pts[i + 1] - pts[i] <= max_h for i in range(len(pts) - 1))


def test_enforce_section_constraints_end_to_end() -> None:
    """Ảnh: đen — trắng dày — đen; sau chuẩn hóa vẫn có cắt hợp lệ và khúc không vượt max."""
    top = _solid_strip(100, 500, (10, 10, 10))
    gap = _solid_strip(100, 100, (255, 255, 255))
    bottom = _solid_strip(100, 8000, (10, 10, 10))
    h_total = 500 + 100 + 8000
    combined = Image.new("RGB", (100, h_total))
    y = 0
    combined.paste(top, (0, y))
    y += 500
    combined.paste(gap, (0, y))
    y += 100
    combined.paste(bottom, (0, y))
    means = compute_row_means_gray(combined)
    raw = find_whitespace_cut_ys(means, height=h_total)
    final, meta = enforce_section_constraints(raw, h_total, means)
    assert meta["min_section_px"] > 0
    assert meta["max_section_px"] > meta["min_section_px"]
    pts = [0] + sorted(final) + [h_total]
    for i in range(len(pts) - 1):
        seg = pts[i + 1] - pts[i]
        assert seg <= meta["max_section_px"] + 2  # làm tròn pixel
        assert seg >= meta["min_section_px"] or len(pts) <= 2


def test_empty_cuts_still_valid() -> None:
    img = Image.new("RGB", (50, 200), (40, 40, 40))
    means = compute_row_means_gray(img)
    cuts = find_whitespace_cut_ys(means, height=200)
    final, _ = enforce_section_constraints(cuts, 200, means)
    assert isinstance(final, list)


def test_detect_background_color_type() -> None:
    from app_backend.services.crop_ai_suggest import detect_background_color_type
    
    # Nền sáng thông thường
    light_means = [255.0] * 100 + [50.0] * 200 + [255.0] * 100
    assert detect_background_color_type(light_means) == "light"
    
    # Nền tối thực sự (Dark mode)
    dark_means = [10.0] * 500 + [80.0] * 100 + [10.0] * 400
    assert detect_background_color_type(dark_means) == "dark"


def test_apply_suggested_splits() -> None:
    from app_backend.services.download_crop.suggest_service import _apply_suggested_splits
    
    cuts = [1000, 3000]
    suggested = [
        {"section_index": 0, "split_percent": 50},  # Khoảng [0, 1000] -> cắt ở 500
        {"section_index": 1, "split_percent": 25},  # Khoảng [1000, 3000] -> 1000 + (2000 * 0.25) = 1500
    ]
    
    final_cuts = _apply_suggested_splits(cuts, suggested, 5000)
    assert 500 in final_cuts
    assert 1500 in final_cuts
    assert 1000 in final_cuts
    assert 3000 in final_cuts
    assert len(final_cuts) == 4
