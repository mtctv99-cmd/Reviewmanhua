# Download & Crop Design

## Mục tiêu

Thay tool `image-crop` hiện tại trong `MK Studio v1` bằng một workflow thống nhất tên `Download & Crop`.

Workflow mới phải:

- Giữ lại tinh thần chức năng của tool cũ:
  - tải ảnh comic/manhua theo URL
  - hỗ trợ nhiều chap liên tiếp
  - crop batch ảnh theo thư mục
  - cut lines
  - blur vùng cần che
  - loại bỏ section không cần
- Đổi UI sang phong cách đơn giản, gọn và cùng visual language với `MK Studio v1`
- Tự chuyển từ bước download sang crop
- Nếu đang ở editor và có project đang mở, tự append ảnh đã crop vào cuối project hiện tại
- Nếu chưa có project, cho user chọn:
  - lưu ra thư mục
  - tạo project mới
  - import project có sẵn

## Quyết định UX đã chốt với user

- Tên hiển thị tool: `Download & Crop`
- Nếu chưa có project, lựa chọn mặc định trong bước cuối là `Lưu ra thư mục`
- Nếu đang có project mở trong editor, ảnh sau crop sẽ được append vào cuối danh sách ảnh hiện tại
- Tool mới thay vai trò của `image-crop` trên UI, không thêm một tool riêng nữa

## Kiến trúc tổng quan

Workflow được tổ chức thành 3 phase:

1. `Download`
2. `Crop`
3. `Finish`

Frontend coi đây là một tool duy nhất, nhưng backend giữ state dạng workflow session để quản lý tiến trình, retry và finalize.

## Session model

Mỗi lần chạy workflow tạo một `session_id` riêng.

Session cần lưu:

- `session_id`
- `status`
  - `idle`
  - `downloading`
  - `downloaded`
  - `cropping`
  - `cropped`
  - `finalizing`
  - `completed`
  - `failed`
- `launch_origin`
  - `start_screen`
  - `editor`
- `has_open_project`
- `project_path`
- `source_url`
- `download_dir`
- `cropped_dir`
- `downloaded_files`
- `cropped_files`
- `download_config`
- `finalize_target`
- `error`
- `created_at`
- `updated_at`

## Thư mục làm việc

Mỗi session có thư mục riêng, ví dụ:

```text
data/tool_sessions/download_crop/<session_id>/
|-- downloaded/
|-- cropped/
`-- session.json
```

Lý do:

- không phụ thuộc vào temp dir dễ bị xóa sớm
- crop có thể mở lại mà không phải tải lại
- nếu import thất bại thì output vẫn còn để retry

## API backend đề xuất

### 1. Tool catalog

`GET /tools`

- đổi `image-crop` thành `download-crop`
- title: `Download & Crop`
- kind: `contextual`

### 2. Workflow endpoints

`POST /workflows/download-crop/session`

- tạo session mới
- nhận `launch_origin`
- backend tự đọc trạng thái project hiện tại

`POST /workflows/download-crop/{session_id}/download`

- nhận URL và config download
- chạy downloader thật ở backend
- ghi output vào `download_dir`

`GET /workflows/download-crop/{session_id}`

- lấy state để restore UI

`POST /workflows/download-crop/{session_id}/crop/save`

- lưu output crop vào `cropped_dir`
- nhận metadata crop hoặc payload crop state từ frontend

`POST /workflows/download-crop/{session_id}/finalize`

- nhận `target_mode`
  - `append_current_project`
  - `save_only`
  - `create_project`
  - `open_existing_project`
- nếu cần thì nhận thêm `save_dir`, `project_name`, `project_path`

## Download phase

Phase download giữ tinh thần tool cũ:

- URL chapter/comic
- tự qua chap nhiều lần
- headless
- advanced mode

Để giảm scope cho `v1`, bản đầu có thể tập trung vào Playwright path trước.

UI phase này chỉ cần:

- URL
- số chap tiếp theo
- headless
- advanced mode
- nút `Start Download`
- status/log rút gọn

Không nhồi quá nhiều control ở cùng một bước.

## Crop phase

Crop phase dùng canvas batch theo thư mục, không dùng `CropDialog` từng ảnh đơn.

Tính năng giữ lại:

- load batch ảnh từ `download_dir`
- add/remove cut lines
- blur areas
- exclude sections
- zoom
- save crops

Tính năng không ưu tiên bê nguyên:

- layout dialog cũ nhiều panel
- log chi tiết luôn mở
- quá nhiều button song song

UI target:

- canvas lớn
- toolbar nhỏ bên cạnh hoặc phía trên
- một CTA chính là `Save Crop`

## Finish phase

### Nếu đang có project mở

- không hỏi thêm
- tự append ảnh đã crop vào cuối project hiện tại
- refresh editor
- focus tới frame mới import đầu tiên của batch

### Nếu chưa có project

Hiện action/dropdown:

- `Lưu ra thư mục` mặc định
- `Tạo project mới`
- `Import project có sẵn`

Mỗi mode chỉ hiện đúng form phụ cần thiết.

## Mapping với code hiện tại của v1

- import ảnh có thể tận dụng route project hiện có với `append_mode=true`
- tạo project mới tận dụng `POST /projects/create`
- mở project sẵn có tận dụng `POST /projects/open`
- assets có thể dùng route `/assets/{file_path:path}` để preview ảnh output

## Hướng đặt UI

Tool phải dùng được từ cả:

- `StartScreen`
- `EditorWorkspace`

Giải pháp:

- giữ workflow modal/panel ở tầng `App`
- `StartScreen` và `EditorWorkspace` chỉ phát lệnh mở tool
- state workflow sống ở App-level để chuyển view hoặc import xong có thể điều hướng editor

## Error handling

- download fail thì không mở crop
- download ra 0 ảnh thì báo lỗi rõ
- crop cancel không xóa session
- finalize fail không xóa `cropped_dir`
- import fail vẫn cho retry
- cleanup session chỉ chạy khi user hoàn tất hoặc xóa thủ công

## Kiểm thử

### Backend

- test tạo session
- test finalize append vào project hiện tại
- test finalize save-only
- test finalize create project mới
- test finalize open project có sẵn
- test import fail không mất output crop

### Frontend

- start screen mở được workflow
- editor mở được workflow
- download xong tự qua crop
- crop xong append đúng vào project hiện tại
- chưa có project thì dropdown mặc định là `Lưu ra thư mục`

## Phân kỳ triển khai

### Phase 1

- đổi tên tool
- thêm session workflow backend
- thêm UI shell `Download & Crop`
- support finish flow và append vào project
- downloader có guard rõ nếu thiếu dependency

### Phase 2

- port downloader cũ đầy đủ hơn
- polish crop UX
- thêm resume/reopen session
- thêm preview output và cleanup tools
