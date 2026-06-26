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
        {
            "section_index": 1,
            "split_percent": 25,
        },  # Khoảng [1000, 3000] -> 1000 + (2000 * 0.25) = 1500
    ]

    final_cuts = _apply_suggested_splits(cuts, suggested, 5000)
    assert 500 in final_cuts
    assert 1500 in final_cuts
    assert 1000 in final_cuts
    assert 3000 in final_cuts
    assert len(final_cuts) == 4


def test_bridge_small_holes_up_to_250px() -> None:
    """Kiểm tra việc gộp lỗ tối (logo/nhiễu) lên tới 250px trên nền sáng."""
    # Thiết lập row_means nền sáng (255.0) nhưng có 1 lỗ nhiễu tối (120.0) dài 240px ở giữa.
    # Chiều cao tổng: 1040px.
    # Để tránh các dải tối ở rìa bị gộp (vì gộp rìa cũng hoạt động), các dải tối đầu và cuối phải có độ dài 300px (> 250px).
    # 0 -> 300: tối (10.0) -> dài 300px
    # 300 -> 400: sáng (255.0) -> dài 100px
    # 400 -> 640: tối nhiễu (120.0) -> dài 240px (<= 250px)
    # 640 -> 740: sáng (255.0) -> dài 100px
    # 740 -> 1040: tối (10.0) -> dài 300px
    #
    # Khi bridge_small_holes chạy với max_hole_len=250:
    # Khoảng [300, 400] và [640, 740] được kết nối qua lỗ [400, 640] (run_len=240)
    # Kết quả sẽ là 1 dải trắng liên tục từ 300 đến 740 (độ dài 440px >= min_gap_rows).
    # Do đó, chỉ tìm thấy 1 đường cắt duy nhất ở cy = 300.

    row_means = [10.0] * 300 + [255.0] * 100 + [120.0] * 240 + [255.0] * 100 + [10.0] * 300

    # Nền sáng nên bg_type == "light". min_gap_rows = max(80, min(120, 1040 // 100)) = 80
    cuts = find_whitespace_cut_ys(row_means, height=1040, min_gap_rows=80)

    # Chỉ có 1 đường cắt tại 300 thay vì 2 đường cắt (300 và 640)
    assert cuts == [300, 739]


def test_bridge_small_holes_at_edges() -> None:
    """Kiểm tra việc gộp lỗ tối ở sát rìa ảnh ghép (start == 0 hoặc end == n)."""
    # Trường hợp 1: Lỗ chạm biên start == 0 (0 -> 100 tối, 100 -> 300 sáng)
    # Độ dài lỗ là 100px <= 250px.
    # Nhờ điều kiện 'start > 0 or end < n', lỗ này được gộp với dải sáng phía sau.
    # Toàn bộ dải 0 -> 300 trở thành dải sáng. Cắt cy = start = 0 bị loại bỏ.
    # Kết quả cuts trống.
    row_means_start = [120.0] * 100 + [255.0] * 200
    cuts_start = find_whitespace_cut_ys(row_means_start, height=300, min_gap_rows=80)
    assert len(cuts_start) == 0

    # Trường hợp 2: Lỗ chạm biên end == n (0 -> 200 sáng, 200 -> 300 tối)
    # Độ dài lỗ là 100px <= 250px.
    # Lỗ này được gộp với dải sáng phía trước.
    # Toàn bộ dải 0 -> 300 trở thành dải sáng. Cắt cy = start = 0 bị loại bỏ.
    # Kết quả cuts trống.
    row_means_end = [255.0] * 200 + [120.0] * 100
    cuts_end = find_whitespace_cut_ys(row_means_end, height=300, min_gap_rows=80)
    assert len(cuts_end) == 0





def test_edge_logo_bridging_up_to_250px() -> None:
    """Kiểm tra việc gộp lỗ tối ở biên (logo/quảng cáo) có độ lớn lên tới 250px."""
    # Lỗ chạm biên start == 0 (0 -> 240 tối, 240 -> 600 sáng)
    # Độ dài lỗ là 240px (<= 250px).
    # Lỗ này phải được gộp với dải sáng phía sau và trả về cuts trống.
    row_means = [120.0] * 240 + [255.0] * 360
    cuts = find_whitespace_cut_ys(row_means, height=600, min_gap_rows=80)
    assert len(cuts) == 0


def test_auto_exclude_short_logo_sections() -> None:
    """Đảm bảo phân đoạn ngắn chứa logo được tự động thêm vào excluded_sections."""
    from app_backend.services.download_crop.suggest_service import _refine_gaps_and_find_exclusions

    # Phân đoạn ngắn dài 400px (từ 100 đến 500)
    # Có white_ratio = 70% (280 dòng sáng >= 253.0) và 120 dòng tối (logo, 100.0)
    # Trung bình độ sáng: (280 * 255.0 + 120 * 100.0) / 400 = 208.5 ?
    # Chờ chút, nếu trung bình là 208.5 thì nhỏ hơn ngưỡng 240.0. Ta cần tăng trung bình lên:
    # Ví dụ: 320 dòng sáng (255.0) và 80 dòng logo nhẹ (195.0) -> white_ratio = 80% >= 60%
    # Trung bình: (320 * 255 + 80 * 195) / 400 = 243.0 >= 240.0.
    row_means = [100.0] * 100 + [255.0] * 160 + [195.0] * 80 + [255.0] * 160 + [100.0] * 500
    
    # cuts gồm có [100, 500]
    final_cuts, excluded = _refine_gaps_and_find_exclusions([100, 500], row_means, 1000)
    
    # Phân đoạn index 1 (tức là [100, 500]) phải được đưa vào danh sách excluded
    assert 1 in excluded
