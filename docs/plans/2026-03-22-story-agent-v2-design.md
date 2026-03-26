## Story Agent Runtime V2

Date: 2026-03-22

### Goal

Nâng `story agent` bản đầu thành một runtime review truyện liền mạch hơn:

- có `continuity check`
- có `rewrite_for_tts`
- có `rolling summary` giàu trạng thái
- có `chapter script` ghép liền từ chuỗi frame

### Chosen Approach

Giữ runtime mới làm trung tâm và chỉ rút ý tưởng tốt từ `pipeline_engine.py` cũ.

- Không kéo lại pipeline cứng.
- `continuity`, `rewrite`, `chapter script` trở thành skill nội bộ của runtime.
- `Generator` vẫn chạy tuần tự từng frame như hiện tại.

### Runtime Extensions

#### 1. Continuity Check

Chạy sau khi có caption thô của mỗi frame.

Input:

- caption hiện tại
- `session_window`
- `rolling summary state`
- nhân vật/cảnh/cảm xúc hiện tại
- `story_text` vừa OCR/dịch được

Output:

- `pass`
- `rewrite_light`
- `needs_review`

Các lỗi ưu tiên bắt:

- caption trùng frame trước
- mở đầu bị lặp
- đổi cảnh/đổi nhân vật quá gắt mà không có câu nối
- câu quá dài hoặc quá rít cho TTS
- rơi mất `story_text` quan trọng

#### 2. Rewrite For TTS

Chỉ chạy khi continuity yêu cầu hoặc caption đang khó đọc.

Mục tiêu:

- làm câu ngắn hơn
- thêm bridge ngắn khi chuyển cảnh
- giữ nội dung, không bịa thêm
- ưu tiên nhịp đọc tự nhiên cho video/TTS

#### 3. Rich Rolling Summary

Thay `rolling summary` dạng text phẳng bằng state có cấu trúc:

- `current_plot`
- `active_characters`
- `relationship_state`
- `goals_conflicts`
- `emotional_tone`
- `recent_events`
- `open_loops`
- `last_scene`
- `last_caption`
- `last_frame_index`

Runtime vẫn render ra `summary_text` để đưa vào prompt, nhưng logic continuity dùng state có cấu trúc để chính xác hơn.

#### 4. Chapter Script

Sau mỗi frame:

- caption sau `rewrite_for_tts` được dùng làm `chapter_script_line`
- runtime cập nhật `chapter_script` từ toàn bộ các line đã có

Khi batch xong:

- `chapter_script` là kết quả liền mạch để export/generator dùng

### Persistence

- `rolling summary` đầy đủ tiếp tục lưu theo chapter trong story context storage
- `agent_runtime_state` snapshot thêm vào `project_settings.pipeline`
- `chapter_output` lưu trong `project_settings.pipeline`
- trạng thái từng frame tiếp tục ở `project_settings.pipeline.frames`

### Success Criteria

- `run-frame` vẫn trả kết quả đúng vào một ô
- `run-batch` vẫn chạy tuần tự
- frame sau đọc được `rolling summary` đã giàu trạng thái hơn
- batch xong có `chapter_script`
- frame state có thêm thông tin continuity và chapter line
