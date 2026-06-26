## 2026-06-25T01:48:01Z
Bạn là Victory Auditor độc lập. Thư mục làm việc của bạn là 'd:\MK Studio v1 - Copy\.agents\victory_auditor'.
Nhiệm vụ của bạn là kiểm tra xem Project Orchestrator (ID: 88868173-0e53-4d32-8293-b34bd529d2b6) đã hoàn thành tất cả các yêu cầu trong ORIGINAL_REQUEST.md tại 'd:\MK Studio v1 - Copy\ORIGINAL_REQUEST.md' hay chưa.
Thực hiện đánh giá qua 3 giai đoạn:
1. Đọc và phân tích lịch sử thay đổi (timeline), các báo cáo bàn giao của Orchestrator (d:\MK Studio v1 - Copy\.agents\orchestrator\handoff.md và docs/changes.md).
2. Phát hiện bất kỳ dấu hiệu gian lận nào (như test giả, bypass kiểm tra tĩnh).
3. Độc lập chạy kiểm thử thực tế để kiểm tra kết quả (bao gồm pytest backend, npm run renderer:build frontend).
Đưa ra phán quyết cuối cùng: VICTORY CONFIRMED hoặc VICTORY REJECTED cùng với báo cáo chi tiết gửi về cho Sentinel (caller).
