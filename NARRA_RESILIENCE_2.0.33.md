# MK Studio v2 2.0.33 — Narra retry, fallback và session

## Thay đổi
- Giữ HTTP status và Retry-After từ gateway để phân loại lỗi; nhận diện quota tháng kể cả khi bị bọc trong HTTP 503.
- Quota/auth/model không hợp lệ: bỏ retry vô ích, tạm ngưng tầng 1 giờ trong tracker của run.
- Rate limit: tôn trọng Retry-After dạng giây hoặc reset-after trong thông báo.
- Chia thời gian giữa các tầng, gồm cả đọc response và thương lượng response_format. Tổng bước tối đa 480 giây, thay vì để một tầng ăn hết 240 giây.
- Lỗi tạm thời được một vòng hồi phục cuối sau khi chờ tối thiểu 15 giây. Mỗi vòng tối đa 1 lần gọi + 3 retry/tầng; giới hạn thời gian có thể kết thúc sớm hơn. Không chờ vô hạn.
- Retry đầu ra sai có thông báo lỗi kiểm tra và yêu cầu trả lại đúng batch/ID/OCR.
- Khi vẫn thất bại, lỗi chứa từng tầng, vòng, lần gọi, thời gian và loại lỗi; giữ partial results/checkpoint theo cơ chế engine hiện tại.
- Session Gemini trên Hub dùng chung trong cùng Story Art/provider/vai trò khi đổi model. Vision và Writer riêng. Không áp dụng giả định này cho provider khác.
- Sửa ngoặc trong ví dụ JSON của Writer; giữ nguyên các hướng dẫn văn phong/nối mạch hiện tại. Chưa tích hợp toàn bộ prompt benchmark.
- Sửa key hàng session UI để các model dùng cùng session không trùng key React.

## Kiểm tra
- TypeScript typecheck: đạt.
- Frontend: 7 file / 44 test đạt.
- Rust --lib: 123 test đạt; sau bổ sung hard timeout, 14 test router chạy lại đạt.
- Test gồm quota 503 bọc 429, output retry có feedback, retry ba lần trước fallback, primary chậm vẫn fallback, chờ hồi phục giữ batch, ngân sách toàn bước, session đổi model và cách ly vai trò/provider.
- Test Story DB: 13 test đạt, gồm resume/rewind/lineage, giữ checkpoint trước và xoay phiên khi cần.
- Vite production build đạt (các cảnh báo chunk/import hiện có).

## Hub production: kiểm tra chỉ đọc ngày 05/10/2026
- sever-provider là user service, process đang chạy, không restart trong đợt này.
- Log có request Gemini Pro bị context canceled. Chưa xác định duy nhất nguyên nhân upstream.
- Gemini: SESSION 3 HEALTHY (12 slots), 1 DEGRADED (4 slots); WORKER 5 HEALTHY (20 slots).
- Snapshot binding Gemini được đếm đều gắn credential HEALTHY. Vì vậy không kết luận credential DEGRADED là nguyên nhân của các phiên đang lỗi.
- Máy chủ: root filesystem 97%, còn khoảng 16GB; swap dùng khoảng 6.2GB. Đây là tình trạng tài nguyên cần theo dõi, chưa chứng minh là nguyên nhân timeout.
- Probe session sau đó: Pro HTTP200 JSON ok 9.31s; đổi cùng session sang Flash HTTP200 JSON ok 9.47s. Chỉ chứng minh phục vụ hai request ngắn tại thời điểm kiểm tra.

## Giới hạn
Bản sửa phục hồi lỗi tạm thời có giới hạn, không khắc phục quota tháng hay đảm bảo upstream luôn phản hồi. Chưa chứng minh lại hàng nghìn frame trên bản mới. Nếu outage kéo dài hết ngân sách, app vẫn dừng có chi tiết để Resume; không tạo text giả để vượt gate. Tầng và dự án trên máy được giữ nguyên. Không restart profile/provider hoặc app đang chạy.
