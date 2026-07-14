# Workflow contract repair

## Mục tiêu

Sửa 10 lỗi xác minh trong narration, render, Electron tool window và SSE. Không đổi layout editor. Không xóa legacy/dead code; audit chỉ liệt kê.

## Phạm vi

### API, job và narration

- `PipelineRenderFullRequest` nhận `force_tts`; `/pipeline/render-full` chuyển nguyên giá trị tới `JobManager.enqueue_render_full`.
- Vision fail sau retry tạo `FrameResult` có lỗi, persist vào project và phát progress per-frame. Service trả `completed_with_errors`, không `completed` giả.
- Một contract SSE per-frame duy nhất: `pipeline.frame.updated`. Pipeline gửi `frame_result`; JobManager publish event. Renderer cập nhật qua event này. Xóa consumer `streaming_pipeline.frame.completed` không có producer.

### Render video

- `_apply_post_processing` theo dõi index FFmpeg theo từng input, không suy từ độ dài argv. BGM và logo trỏ đúng stream.
- Đọc `audio.master_volume` và thêm filter volume sau trộn audio, áp dụng cho voice lẫn BGM.
- SRT nhận overlap thực tế: `0` khi simple concat, `transition_dur` khi xfade.
- Hậu kỳ thất bại khi có BGM/subtitle/logo/speed phải fail render. Không copy `raw_concat` thành output thành công. Fallback concat đơn giản vẫn giữ khi xfade thất bại.

### Electron và download/crop

- Mở Crop khi cửa sổ đã tồn tại chỉ focus. Không navigation/reload state.
- Download standalone gửi `session-registered` về main sau download; main hook lưu session để resume crop.
- Đóng main đóng crop/download/merge window. Sau đó lifecycle Electron quit backend như hiện tại.

## Điều không làm

- Không đổi layout/UI copy ngoài thông báo lỗi chính xác.
- Không xóa code legacy/dead trong lần sửa này.
- Không tạo event bus/layer abstraction mới.
- Không giữ event `streaming_pipeline.frame.completed` nếu không có producer.

## Kiểm chứng

- Pytest: `force_tts` route-to-job, vision fallback persisted/error, payload per-frame, FFmpeg indices, master volume filter, SRT no-transition.
- Vitest: renderer nhận `pipeline.frame.updated`; download standalone notify session.
- Chạy lint/type/build phù hợp repo và drive Electron flows: reopen Crop, Download-to-Crop, close main with tool windows, render BGM/subtitles/volume/TTS refresh.

## Audit sau sửa

Lập báo cáo không sửa mã: code/import không caller, event producer/consumer lệch, UI field không backend consumer, API schema/route không UI consumer, luồng button-to-state sai. Mỗi mục có file:line, bằng chứng và đề xuất.

## Quyết định

Giữ diff nhỏ, tái dùng `pipeline.frame.updated`, `notifyMainWindow`, profile render và JobManager hiện hữu. Không refactor kiến trúc trong bugfix.
