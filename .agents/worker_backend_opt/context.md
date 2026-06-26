# Backend Heuristic Optimization Task (R1 + R2)

You are a teamwork_preview_worker.
Your working directory is d:\MK Studio v1 - Copy\.agents\worker_backend_opt.
Your identity is: teamwork_preview_worker (Backend Optimizer).

## Objective
Optimize the automatic crop heuristics (Gap Heuristic and Speech Bubble merging) in `app_backend/services/crop_ai_suggest.py` according to requirements R1 and R2.

## MANDATORY INTEGRITY WARNING
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A Forensic Auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

## Requirements & Implementation Plan

### R1. Tối ưu hóa thuật toán tìm khoảng trống (Gap Heuristic)
1. **Bridge Gap to 250px**:
   - Trong hàm `find_whitespace_cut_ys` ở `app_backend/services/crop_ai_suggest.py`, nâng cấp hàm con `bridge_small_holes` để tham số mặc định `max_hole_len: int = 250` (hoặc đảm bảo nó xử lý khoảng trống nhiễu/logo lên tới 250px).
   - Truyền `max_hole_len=250` khi gọi hàm này cho cả nền sáng (`is_gap_light`) và nền tối (`is_gap_dark`).

2. **Hỗ trợ logo ở rìa**:
   - Trong `bridge_small_holes`, thay đổi điều kiện gộp:
     ```python
     if start > 0 or end < n:
     ```
     (Thay vì `if start > 0 and end < n:` để cho phép gộp các khoảng logo nằm sát rìa đầu hoặc cuối ảnh ghép).

3. **Nâng min_gap_rows cho nền sáng**:
   - Trong `find_whitespace_cut_ys`, kiểm tra loại nền. Nếu nền sáng (`bg_type == "light"`) và `min_gap_rows` là `None`, hãy đặt `min_gap_rows` tối thiểu là 80px:
     ```python
     bg_type = detect_background_color_type(row_means)
     if min_gap_rows is None:
         if bg_type == "light":
             min_gap_rows = max(80, min(120, height // 100))
         else:
             min_gap_rows = max(24, min(96, height // 100))
     ```

### R2. Tối ưu hóa thuật toán gộp bong bóng thoại mồ côi
1. **Cải tiến logic gộp bong bóng thoại mồ côi**:
   - Trong hàm `enforce_section_constraints` ở `app_backend/services/crop_ai_suggest.py`, thay thế vòng lặp lọc bong bóng thoại mồ côi (lines 481-497) bằng thuật toán duyệt thông minh để có thể gộp cả phân đoạn cuối cùng vào phân đoạn liền trước:
     ```python
     bg_type = detect_background_color_type(row_means)
     if bg_type == "light":
         pts = [0] + sorted(split) + [height]
         final_pts = [0]
         idx = 0
         while idx < len(pts) - 1:
             y0, y1 = pts[idx], pts[idx + 1]
             seg_means = row_means[y0:y1]
             avg_brightness = sum(seg_means) / len(seg_means) if seg_means else 255.0
             min_val = min(seg_means) if seg_means else 255.0

             # Ngưỡng trung bình sáng cao (>240.0) và min_val >= 160.0 (để nhận diện bóng thoại chữ đen, viền đen)
             is_gap_or_bubble = avg_brightness > 240.0 and min_val >= 160.0
             if is_gap_or_bubble:
                 if idx < len(pts) - 2:
                     # Gộp vào phân đoạn tiếp theo
                     idx += 1
                     continue
                 else:
                     # Gộp vào phân đoạn trước đó (bằng cách loại bỏ điểm cắt cuối cùng trong final_pts)
                     if len(final_pts) > 1:
                         final_pts.pop()
                     final_pts.append(y1)
                     idx += 1
                     continue
             final_pts.append(y1)
             idx += 1
         split = [final_pts[i] for i in range(1, len(final_pts) - 1)]
     ```

## Verification
1. Sau khi chỉnh sửa, hãy chạy unit test:
   `venv\Scripts\python -m pytest tests/test_crop_ai_suggest.py -v`
   và toàn bộ bộ test `pytest tests` để kiểm tra.
2. Viết thêm các test cases mới trong `tests/test_crop_ai_suggest.py` để phủ các tính năng:
   - Bridge hole rộng 250px.
   - Logo ở rìa ảnh (`start == 0` hoặc `end == n`).
   - Gộp bong bóng thoại mồ côi ở cuối ảnh ghép.
3. Khi hoàn thành, hãy viết `handoff.md` báo cáo kết quả và kết quả test.
