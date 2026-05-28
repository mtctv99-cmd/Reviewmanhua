## AI Settings Modal

> Historical note: tài liệu này đã cũ và bị supersede bởi AI settings mental model hiện tại (`main_model`, `embedding`, `crop_model`). Chỉ giữ lại để tham chiếu lịch sử refactor.


Date: 2026-03-22

### Goal

Bổ sung `Settings -> AI Settings` cho `MK Studio v1` để app có một cấu hình AI global ổn định, sẵn sàng cho generator dùng lại về sau.

### Approved Direction

- Mở từ tab `Settings` bằng modal popup, cùng ngôn ngữ giao diện với `New Project`.
- Dữ liệu lưu global trong `settings.json`, không theo từng project.
- Chỉ có một provider active tại một thời điểm.
- Người dùng nhập:
  - `Provider Name`
  - `Base URL`
  - `API Key`
  - `Chat/Main Model`
  - `Vision Model`
  - `Summary Model`
  - `Embedding Model`
- Có nút `Load Models` để thử lấy danh sách model từ provider.
- Nếu provider không hỗ trợ hoặc request lỗi, người dùng vẫn nhập tay bình thường.

### Backend Contract

- `GET /settings/ai`
- `POST /settings/ai`
- `POST /settings/ai/load-models`

### Persistence Rules

- Dùng `settings.json` ở root repo.
- Giữ lại `prompts` hiện có trong AI settings để pipeline không gãy.
- Chuẩn hóa dữ liệu cũ sang shape mới khi load để không làm mất cấu hình đã lưu.

### Runtime Mapping

- `PipelineService` tiếp tục đọc runtime từ `Settings.resolve_ai_runtime()`.
- Runtime phải luôn trả đủ:
  - `provider`
  - `provider_name`
  - `base_url`
  - `api_key`
  - `models.chat_main`
  - `models.vision`
  - `models.summary`
  - `models.embedding`
  - `prompts.vision_two_part`
  - `prompts.summary_compose_tts`

### UI Notes

- Dùng `datalist` để model fields vừa có dropdown gợi ý sau khi load, vừa cho nhập tay.
- Chia modal thành 2 cụm:
  - `Connection`
  - `Models`
- Có dòng trạng thái nhỏ báo:
  - đang tải
  - tải thành công
  - hoặc provider không hỗ trợ và phải nhập tay

### Validation

- `Provider Name` và `Base URL` là bắt buộc khi lưu.
- `Load Models` yêu cầu có `Base URL`.
- Sau khi save, mở lại modal phải đọc đúng cấu hình cũ từ `settings.json`.
