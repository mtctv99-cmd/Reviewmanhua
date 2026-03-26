## Story Agent Runtime

Date: 2026-03-22

### Goal

Thay thế tư duy `pipeline cứng` bằng một `story agent` chạy tuần tự theo từng frame, bám đúng UI hiện tại của `MK Studio v1` và giữ mạch kể liền nhau cho cả chapter.

### Approved Direction

- Generator xử lý tuần tự từ trên xuống dưới.
- Mỗi lần chỉ xử lý một frame và ghi kết quả vào đúng ô text của frame đó.
- Sau mỗi frame, agent cập nhật `rolling summary` nội bộ để frame kế tiếp dùng tiếp.
- `story context` gắn theo project là nguồn bộ nhớ dài hạn.
- `vision / summary / embedding / judge` không còn là pipeline bắt buộc; chúng trở thành skill/tool nội bộ mà agent có thể dùng.

### Runtime Model

Agent runtime bản đầu có 5 skill tối thiểu:

- `load_story_context`
- `retrieve_story_memory`
- `analyze_image`
- `write_frame_text`
- `update_rolling_summary`

### Execution Rules

1. Xác định `story context` của project hiện tại. Nếu project chưa có binding, tạo story mặc định từ tên project và bind lại.
2. Duyệt từng frame theo thứ tự.
3. Với mỗi frame:
   - đọc session window từ các ô text trước đó
   - đọc rolling summary hiện tại
   - phân tích ảnh bằng vision model
   - nếu có embedding và memory, truy hồi story memory
   - sinh caption/text cho đúng ô frame hiện tại
   - cập nhật state của frame
   - cập nhật rolling summary
4. Khi chạy batch, kết quả frame trước luôn là ngữ cảnh cho frame sau.

### Data Rules

- `story context`: lưu trong `project_settings.story`
- `rolling summary`: lưu trong `story_context` storage theo chapter
- `frame state`: lưu trong `project_settings.pipeline.frames`
- `generator config`: tiếp tục nằm trong `project_settings.pipeline.generator`

### Non-Goals For First Pass

- Chưa cố refactor toàn bộ `pipeline_engine.py`.
- Chưa xây planner nhiều agent con.
- Chưa bắt buộc phải có `judge` hay `rewrite` trong vòng lặp đầu tiên.
- Chưa thay đổi endpoint frontend; vẫn dùng `/pipeline/run-frame` và `/pipeline/run-batch`.

### Validation

- Phải chạy được `run-frame` và `run-batch` qua `PipelineService`.
- Khi chạy batch, frame sau phải đọc được text và rolling summary mới từ frame trước.
- Nếu context project chưa có `story_id`, runtime phải tự bind story an toàn thay vì crash.
