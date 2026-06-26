# Kế hoạch chi tiết Dự án Tối ưu hóa Crop Tool Heuristic & UI/UX

## Trạng thái dự án
- Tổng số Milestone: 5
- Trạng thái hiện tại: Chưa bắt đầu (Milestone 1: Baseline Verification)

## Chi tiết các bước thực hiện

### Milestone 1: Baseline Verification (Xác minh Baseline)
- **Mục tiêu**: Chạy các test hiện tại để đảm bảo codebase không có lỗi sẵn.
- **Subagent**: `teamwork_preview_worker`
- **Cách thức xác minh**: Kết quả test `pytest tests/test_crop_ai_suggest.py` thành công.

### Milestone 2: R1: Gap Heuristic Optimization (Tối ưu hóa Gap Heuristic)
- **Mục tiêu**:
  - Tự động gộp khoảng trắng chứa logo quảng cáo lớn (chiều cao logo tối đa 250px).
  - Hỗ trợ gộp khoảng trắng chứa logo ở rìa (sát đầu/cuối ảnh).
  - Nâng `min_gap_rows` lên tối thiểu 80px đối với nền sáng.
- **Subagent**: `teamwork_preview_worker` -> `teamwork_preview_reviewer`
- **Cách thức xác minh**: Viết unit test cho các trường hợp đặc biệt này và chạy thành công.

### Milestone 3: R2: Speech Bubble Merging (Gộp bong bóng thoại mồ côi)
- **Mục tiêu**:
  - Gộp dải chứa bong bóng thoại mồ côi vào phân đoạn chứa hình ảnh liền kề (trước hoặc sau).
  - Hạ ngưỡng độ sáng tối thiểu của dải `min(seg_means)` từ 230.0 xuống 160.0 để nhận diện chữ và viền bóng thoại đen.
- **Subagent**: `teamwork_preview_worker` -> `teamwork_preview_reviewer`
- **Cách thức xác minh**: Unit test mô phỏng dải ảnh có bong bóng thoại mồ côi (có nền sáng và các dòng chữ/viền tối tối thiểu 160.0) và kiểm tra xem có được gộp đúng vào phân đoạn hình ảnh bên cạnh hay không.

### Milestone 4: R3: UI/UX Sync & AI Reasons (Đồng bộ hóa UI/UX và lý do của AI)
- **Mục tiêu**:
  - Khắc phục vấn đề lệch/mất đồng bộ AI reasons hiển thị ở sidebar của Crop Tool khi người dùng thay đổi hoặc thêm bớt các đường cắt.
  - Sử dụng cơ chế mapping Y-range thay vì index tĩnh cho AI exclusions và reasons ở Frontend.
- **Subagent**: `teamwork_preview_worker` -> `teamwork_preview_reviewer`
- **Cách thức xác minh**: Biên dịch thành công Frontend (`npm run renderer:build`).

### Milestone 5: E2E Testing & Verification (Kiểm thử E2E và bàn giao)
- **Mục tiêu**:
  - Chạy toàn bộ test suite backend và frontend.
  - Chạy Forensic Audit để đảm bảo không vi phạm lề thói/tiêu chuẩn code.
  - Bàn giao kết quả.
- **Subagent**: `teamwork_preview_auditor`
- **Cách thức xác minh**: `pytest` pass 100%, `npm run renderer:build` pass, Audit CLEAN.
