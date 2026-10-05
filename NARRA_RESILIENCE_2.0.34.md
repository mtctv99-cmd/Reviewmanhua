# MK Studio v2 2.0.34 — ngữ cảnh Writer và phục hồi session Hub

## Hai lỗi được báo

- Frame 2928 trên máy khác: Gemini trả sai số phần tử scripts; GPT trả content rỗng; các tầng còn lại hết quota. Không có nguyên request và phiên của máy đó để tái hiện chính xác.
- Frame 4743 trên máy này: ba model Hub đều lỗi transport sau khoảng 48–58 giây/lần; 9router/AGY và Ollama hết quota. Log này chứng minh kết nối/upstream không hoàn thành, không chứng minh chất lượng lời văn gây lỗi.

## Sửa trong app

- Story Art giữ toàn bộ dữ liệu trong DB. Phần trạng thái cảnh đưa vào prompt chọn tối đa 24 mục/6.000 ký tự, ưu tiên vị trí, nhân vật hiện diện, sự kiện cuối, project hiện tại và nguồn gần nhất. Không xóa lịch sử, Character Bible, facts người dùng hay checkpoint.
- Đặt số lượng và danh sách ID batch hiện tại ở đầu và cuối prompt. Yêu cầu JSON và source_frame dạng số. Chặn ID trùng/sai; báo rõ ID cần/nhận.
- memory_updates được parse từng mục và chỉ nhận source_frame thuộc batch đang xử lý. Một mục sai không làm mất các mục hợp lệ còn lại; quy tắc kiểm chứng nguồn vẫn áp dụng.
- Với Gemini trên Hub Maika/LAN: transport lỗi hoặc sai batch lặp lại có thể thay session, tối đa một lần mỗi provider/vai trò trong một bước. Thay bằng transaction và kiểm tra session cũ; lưu lịch sử phiên, cách ly Vision/Writer và provider. Request tiếp theo dùng phiên mới với ngữ cảnh có nguồn đã dựng cho batch. Các model Gemini cùng vai trò vẫn dùng chung session.
- Giữ reset-after từ toàn bộ error body trước khi cắt thông báo. Phân loại free/monthly quota để tránh retry vô ích; content rỗng có chẩn đoán model/finish_reason/token thay vì dump JSON.
- Lưu tối đa 20 file chẩn đoán Writer trong config/mk-studio-v2/diagnostics/writer: ID, lý do, phản hồi thô giới hạn 100.000 ký tự; không lưu header hay API key.
- OCR chỉ có dấu câu như “!” được nhận diện sau phục hồi, tránh thêm trùng và cảnh báo thiếu giả.
- Giữ ngân sách toàn bước 480 giây và tối đa 3 retry/tầng/vòng của 2.0.33; giới hạn thời gian có thể kết thúc trước đủ retry. Quota/cấu hình lỗi không retry vô ích. Khi tất cả tầng vẫn lỗi, dừng với phần kết quả đã hoàn thành.

## Thử nghiệm thực

Nguồn: project “2. Chuyển chức! Pháp sư tử linh!”, bản sao DB chỉ đọc, evidence đã lưu của ID 2928–2930. Không sửa project/DB đang chạy và không gửi probe vào phiên của app.

| Dữ liệu | Trước | Sau |
|---|---:|---:|
| Tổng ký tự system + user | 125.346 | 27.288 |
| Prompt token theo Hub | 31.339 | 6.824 |
| Pro, một lượt thử | 24,72 giây | 8,92 giây |
| Flash, một lượt thử | 5,95 giây | 8,98 giây |

Giảm khoảng 78% ký tự; không kết luận mọi model đều nhanh hơn. Pro → Flash → Pro trong cùng phiên thử mới trả đúng ba ID; lượt Pro cuối 5,66 giây. Cả ba phản hồi giống nhau cho cùng một batch, không phải ba batch độc lập hoặc benchmark dài. Parser của app đọc đủ script; gate ban đầu phát hiện lỗi nhận diện dấu câu, đã bổ sung test hồi quy và sửa.

Các request phiên mới trước sửa cũng trả đúng ID: chưa tái hiện lỗi số phần tử của phiên trên máy khác. Prompt phình to là lỗi đo được tại dữ liệu local; chưa chứng minh là nguyên nhân duy nhất của lỗi đó.

## Kiểm tra và giới hạn

- Rust --lib: 130 test đạt, gồm đổi session sau hai phản hồi sai batch, CAS/session history/cách ly vai trò, ngân sách prompt, JSON/ID và OCR dấu câu.
- TypeScript typecheck đạt; frontend 7 file / 44 test đạt. Số liệu đóng gói trong BUILD_INFO đi kèm.
- Provider chỉ được kiểm tra đọc và probe phiên riêng; không restart service/browser/profile. Session header có thể giữ affinity tài khoản và cuộc hội thoại upstream giữa model Gemini. Chưa xác định tài khoản gây timeout ở run 4743.
- Dựng snapshot lịch sử vài nghìn batch trong debug mất khoảng 40–49 giây. Audit thấy nhiều phép tìm tuyến tính khi replay; chưa tối ưu replay hoặc đo thời gian release. Đây là việc hiệu năng còn cần làm, không tuyên bố đã sửa toàn bộ độ chậm.
- Chưa chạy lại toàn bộ 14.033 frame; các probe ngắn không chứng minh ổn định dài hạn. Thay phiên không chữa được mất mạng hay tất cả provider hết quota.
- Sau cài bản mới: đóng app cũ, mở project đã lưu và dùng tiếp tục/resume để giữ text/audio đã hoàn thành. Không chọn tạo lại toàn bộ text nếu muốn giữ kết quả.
- Bản phát hành được chép vào hai thư mục Drive theo version và so SHA-256. Chép local không chứng minh cloud sync.
