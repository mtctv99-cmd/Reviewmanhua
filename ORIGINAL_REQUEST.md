# Original User Request

## Initial Request — 2026-06-25T08:38:13+07:00

Dự án này nhằm tối ưu hóa thuật toán Heuristic cắt ảnh tự động (AI Suggest) và UI/UX của Crop Tool để nâng độ chính xác từ mức 75-85% lên trên 95%, giải quyết triệt để vấn đề khoảng trắng vùng có logo và bong bóng thoại bị cắt hỏng.

Working directory: d:/MK Studio v1 - Copy
Integrity mode: development

## Requirements

### R1. Tối ưu hóa thuật toán tìm khoảng trống (Gap Heuristic)
- Nâng cấp cơ chế bridge gap để tự động gộp khoảng trắng chứa logo/watermark quảng cáo lớn (hỗ trợ chiều cao logo lên tới 250px).
- Hỗ trợ gộp các khoảng trống chứa logo nằm ở rìa (sát đầu ảnh `start == 0` hoặc sát cuối ảnh `end == n`).
- Nâng ngưỡng chiều cao khe hở tối thiểu để đặt đường cắt (`min_gap_rows`) lên tối thiểu 70-80px đối với nền sáng, tránh việc chia cắt ở các khoảng trống đệm hẹp quanh bong bóng thoại.

### R2. Tối ưu hóa thuật toán gộp bong bóng thoại mồ côi
- Cải tiến logic `enforce_section_constraints` để tự động gộp các dải chứa bong bóng thoại mồ côi vào phân đoạn chứa hình ảnh liền kề (trước hoặc sau).
- Hạ ngưỡng độ sáng tối thiểu của dải (`min(seg_means)`) từ 230.0 xuống khoảng 150-180 để nhận diện chính xác các dải chứa chữ đen và viền đen của bóng thoại, đảm bảo không bỏ sót việc gộp bóng thoại.

### R3. Đồng bộ hóa và hiển thị trên giao diện (UI/UX)
- Đảm bảo các đường cắt mới và các vùng loại bỏ tự động (exclusion ranges) được phản ánh chính xác và đồng bộ trên màn hình preview và thanh sidebar của Crop Tool.
- Không xảy ra tình trạng lệch tọa độ Y hoặc mất đồng bộ giữa backend và frontend.

## Acceptance Criteria

### Thuật toán Heuristic & Loại bỏ Logo
- [ ] Các vùng trắng chứa logo quảng cáo ở đầu, giữa hoặc cuối ảnh ghép được tự động gộp và đánh dấu loại bỏ (Excluded) hoàn toàn trên giao diện.
- [ ] Các khoảng trắng hẹp dưới 75px ở cạnh bong bóng thoại không bị chèn đường cắt ngang làm tách rời bong bóng thoại khỏi tranh chính.
- [ ] Các phân đoạn chỉ chứa bong bóng thoại mồ côi (chữ đen, nền trắng, viền đen) được tự động gộp vào phân đoạn ảnh chính gần nhất.

### Tính ổn định & Biên dịch
- [ ] Biên dịch Frontend (`npm run renderer:build`) thành công không có lỗi.
- [ ] Chạy bộ kiểm thử backend (`pytest tests`) thành công 100%, không xảy ra lỗi hồi quy (regression) đối với các tính năng cũ.
