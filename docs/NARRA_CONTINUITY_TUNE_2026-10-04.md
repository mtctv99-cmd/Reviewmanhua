# Narra 2.0.32 — tune nối mạch Writer (2026-10-04)

## Phạm vi

Sửa hướng dẫn Writer trong narration_v2/narrator.rs. Bỏ hạn chế chỉ thêm từ nối khi scene_break/time_skip. Hướng dẫn xác định quan hệ từng frame, nối đầu batch bằng recent narration và previous_events, không lặp từ nối theo quota, không tự tạo lệnh/quan hệ nhân quả. Thêm ví dụ đúng/sai và checklist trước khi trả JSON. Không tự chèn prefix vào text sau sinh.

Đã đối chiếu nguồn: engine xây ContextPack từ RollingState.narrations và truyền previous_events của batch vừa hoàn tất. Knowledge graph af43c31 đã cũ (68 file có thay đổi); chỉ dùng định vị rồi kiểm tra source hiện hành.

## Kiểm chứng

- 118 Rust lib tests pass; test mới kiểm tra hướng dẫn nối tiếp/đổi cảnh, nguồn recent/previous events và bảo toàn text truyện.
- TypeScript typecheck pass; 44 frontend tests pass.
- Lượt thử đầu 18 frame phát hiện câu nối tự thêm lệnh xuất kích. Bổ sung ví dụ cấm lệnh không có evidence; chạy lại toàn bộ 18 frame với prompt cuối.
- Lượt cuối: frame 117–134, 18/18 text, 80.270 giây, 6 batch cỡ 3; Writer gemini-3.8-flash qua provider server_hub_cloud; 2 session trong snapshot. Vision và Writer đều chạy lại thật, vì vậy OCR khác lượt baseline, không phải so sánh chỉ thay prompt trên cùng evidence.
- 117→118: tăng quân số rồi “Ngay sau đó, đám xương lao vây quét quái vật…”; không thêm lệnh xuất kích.
- 119→120 (ranh giới batch): từ theo dõi bản đồ sang phát hiện quái bị bỏ sót. Câu nối dựa trên tầm mắt quan sát, không mở lại nhân vật.
- 125→126 (ranh giới hai project thử): giữ Lâm Mặc Ngữ trong phó bản, tiếp số kinh nghiệm bằng trạng thái cấp 4. Không có từ nối rõ ở đầu 126, cần tiếp tục cải thiện nhịp ở ranh giới này.
- 131→132 (ranh giới batch): “Tiếp tục câu chuyện ngoài phó bản…”; giữ cuộc trò chuyện đang diễn ra.

## Các hạn chế còn quan sát được

- Frame 127/133 còn mở bằng “Chuyển cảnh…”, mang giọng mô tả dựng phim; 129 dùng “Trở lại…” dù vẫn ở ngoài phó bản. Nối mạch đã cải thiện nhưng chưa đồng đều.
- Frame 121 dùng “Dứt lời” sau một đoạn suy nghĩ; 122 gán Phù thành tiếng gió; 128 mô tả uống trà cần đối chiếu ảnh. Đây là điểm cần audit grounding, không coi là đã hết lỗi.
- Snapshot ghi 3 conflict do cùng ý được lưu bằng câu dài/ngắn khác nhau (bản đồ, phòng ngự, 500 mét). Không phải bằng chứng nhân vật đổi thông tin; bộ so sánh memory còn báo khác chuỗi dù gần nghĩa.
- evaluation.json ghi số lần xuất hiện OCR theo literal; không tuyên bố mọi lần lặp OCR đã được giữ đủ. Quy tắc prompt vẫn giữ nguyên text truyện; không sửa tay đầu ra để tạo báo cáo đẹp.
- Thử engine trên SQLite snapshot, không thay .mk / Story Art live. Chưa chứng minh bằng thao tác render trong EXE đã cài.

## Artifacts

CONTINUITY_REVIEW.html chứa 18 ảnh thật và text trước/sau nguyên đầu ra. CONTINUITY_REVIEW.md, results.json, metrics.json, evaluation.json, memory_after.json và run.log nằm trong thư mục thử narra_continuity_final_1791097564.

Bản cài phát hành 2.0.32: build sản xuất Tauri, EXE setup và MSI; manifest version đồng bộ. SHA256.txt được tạo lúc copy Drive. Local Drive copy không chứng minh cloud sync hoàn tất.
