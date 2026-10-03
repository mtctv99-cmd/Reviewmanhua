# Narra 2.0.29 — sửa độ ổn định và kiểm tra thật

## Kết quả

- Regression gate: TypeScript noEmit pass; frontend 29/29; Rust library 100/100; diff check pass.
- Lượt đầu trước các chỉnh sửa prompt/validator cuối: 50/50, 172.8s, hai session.
- Lượt cuối cùng: 50/50 frame 67–116 của project “Chuyển chức! Pháp sư tử linh!”, 227.80s. Hai project 25+25 dùng cùng Story Art từ bản sao DB.
- Không text trống; không kết quả có error; không dùng lời dự phòng dựng từ facts.
- Writer: {'gemini-3.8-flash': 44, 'gpt-5.6': 3, 'AGY': 3}. Năm session thực tế: một Vision và bốn Writer. DeepSeek và GPT có lần gọi cuối thất bại; không đủ dữ liệu response trong harness để kết luận nguyên nhân upstream.
- Kiểm tra văn bản: 126 mục OCR bắt buộc; 0 frame thiếu theo so khớp chuỗi chuẩn hóa. Đây là kiểm tra bảo toàn text Vision đã trích, không chứng minh Vision đọc đúng mọi chữ trong ảnh.
- Pipeline thật: sáu frame qua hai chương, Narra + lưu .mk/provenance + TTS + video trong 45.03s; resume 26.13s.
- Video smoke: 1280×720, 24 fps, H.264 + AAC 48kHz stereo, 53.125s. Không chứng minh mọi cấu hình GPU/codec hoặc máy khác.

## Đánh giá lời kể

Đã đọc mẫu lời kể của cả hai nửa và đối chiếu trực tiếp ảnh 67, 70, 75. Main và Cao Dương được tách ở đoạn 73–75; đoạn 75–79 theo nhận thức của main; nối project A→B đi từ hiệu trưởng sang cảnh đêm. Lượt cuối không còn gán âm thanh tia sáng ở frame 67 thành lời nói như lượt đầu.

Vẫn có câu chưa tự nhiên: “Trợ lớn đôi mắt” ở frame 94; cách dịch tên sinh vật/kỹ năng thay đổi giữa các batch/model (“Chiến Sĩ Khô Lâu”, “Chiến sĩ Khung Xương”, “Chuyển Dời/Chuyển Dịch Sát Thương”); caption như “Xuất hiện” có lúc được Vision xếp vào âm thanh. Không chấm đạt toàn bộ chất lượng truyện chỉ từ tỷ lệ JSON/text thành công. Character Bible và glossary riêng của truyện vẫn quyết định độ nhất quán; semantic identity confidence không phải bằng chứng tuyệt đối.

## Thay đổi đã làm

- Commit batch gắn project ID, story ID và mapping chapter/scene/image; lưu thành công trước progress. Cập nhật project/path được giữ cùng khóa.
- Hai luồng dùng flattened scene order. Chặn hai job cùng project và khóa cùng StoryDb giữa process.
- Writer hết tier hoặc text không hợp lệ dừng với partial results. Dữ kiện/translation Vision không hợp lệ tham gia retry/fallback.
- Registry dùng provider ID thực; tier cấu hình không hợp lệ bị loại rõ, không âm thầm thay credential.
- Rewind, run chưa hoàn tất, đổi nhánh hoặc fingerprint context/prompt/image metadata: retire session, lấy checkpoint trước frame đích. Có lịch sử session đã retire.
- Chương tiền nhiệm được chọn trong Story Art, lưu theo project, không tự lấy project cập nhật gần nhất. Chặn vòng lặp/cross-story.
- .mk lưu model/provider thực tế, prompt version, character confidence và OCR gốc/dịch.
- Giữ thán từ và sound effect; chống gán sound effect thành speech; tránh alias xung đột.
- Chuẩn bị text TTS theo ghi chú hồ sơ; UI giới hạn ngôn ngữ hỗ trợ là tiếng Việt. Cache TTS kiểm tra text/engine/voice và metadata của batch.
- ID hồ sơ mới dùng UUID tránh trùng millisecond.
- Script regression và workflow GitHub để kiểm tra trước các thay đổi tiếp theo. Remote CI cần xem trạng thái riêng.

## Giới hạn thực tế

Story Art vẫn ở DB local; chưa thêm đồng bộ nhiều máy. Khóa OS chỉ bảo vệ process cùng DB local. Fingerprint ảnh dựa path/size/mtime. Không xác nhận GUI bản cài hay máy 192.168.1.211. Pipeline smoke dùng bản sao project và DB; không ghi kết quả vào project gốc hoặc DB phiên đang dùng.
