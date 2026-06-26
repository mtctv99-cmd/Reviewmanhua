# Changelog Update Task

You are a teamwork_preview_worker.
Your working directory is d:\MK Studio v1 - Copy\.agents\worker_changelog.
Your identity is: teamwork_preview_worker (Changelog Writer).

## Objective
Append a short dated note to `docs/changes.md` describing the changes for today (2026-06-25).

## MANDATORY INTEGRITY WARNING
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A Forensic Auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

## Content to Append
Append the following note at the top of `docs/changes.md` (just below the main header `# Logic and Feature Changes`):

```markdown
## 2026-06-25 — Tối ưu hóa thuật toán Heuristic cắt ảnh & đồng bộ UI/UX (R1, R2, R3)

- **Tối ưu hóa Gap Heuristic (R1)**: Nâng cấp `bridge_small_holes` hỗ trợ gộp logo/watermark quảng cáo lên tới 250px và hỗ trợ các khoảng trống chứa logo nằm ở rìa đầu/cuối ảnh ghép bằng điều kiện gộp linh hoạt (`start > 0 or end < n`). Nâng min_gap_rows cho nền sáng lên tối thiểu 80px để tránh chia cắt bong bóng thoại.
- **Tự động gộp bong bóng thoại mồ côi (R2)**: Cải tiến logic `enforce_section_constraints` để tự động gộp các dải chứa bong bóng thoại mồ côi (kể cả ở cuối ảnh ghép) vào phân đoạn hình ảnh liền kề bằng cách hạ ngưỡng độ sáng tối thiểu của dải `min(seg_means)` xuống 160.0.
- **Đồng bộ hóa UI/UX & AI Reasons (R3)**: Giải quyết triệt để lỗi lệch toạ độ Y và mất đồng bộ hiển thị AI reasons ở sidebar bằng cách lưu trữ và ánh xạ các gợi ý loại bỏ của AI theo dải tọa độ Y (Y-range) thực tế thay vì chỉ mục tĩnh (index), tự động cập nhật chính xác theo các đường cắt động của người dùng.
- **Kiểm thử và Linting**: Bổ sung 3 unit tests mới phủ 100% các hành vi cải tiến của thuật toán. Toàn bộ 276 test cases backend hoạt động bình thường, pass 100%, frontend biên dịch thành công sạch lỗi.
```

Ensure formatting is perfectly aligned with the rest of the file.

When completed, write `handoff.md` and send a message back to the orchestrator.
