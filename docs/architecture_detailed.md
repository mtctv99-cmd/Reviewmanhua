# Tài Liệu Kiến Trúc & Luồng Xử Lý MK Studio

Tài liệu này mô tả chi tiết cơ chế hoạt động của toàn bộ ứng dụng, cấu trúc dữ liệu, luồng đồng bộ trạng thái và quy trình xử lý đa tác vụ song song (Pipelining). Đây là kim chỉ nam bắt buộc phải tuân theo, cấm tự ý thay đổi thiết kế khi chưa có sự đồng ý của người dùng.

---

## 1. Cấu Trúc Dữ Liệu Project & Frame

### 1.1. Bảng Dữ Liệu Dòng (Row Data)
Mỗi dự án MK Studio được biểu diễn bằng một danh sách các dòng (rows), mỗi dòng đại diện cho một Frame:
`row = (image_new, video_reup, text_reup, text_export, zin)`

- `image_new` (`row[0]`): Đường dẫn tương đối của file ảnh tĩnh đã cắt.
- `video_reup` (`row[1]`): Đường dẫn file video gốc nếu dùng chế độ Reup.
- `text_reup` (`row[2]`): Ô nhập kịch bản/thoại thủ công hiển thị chính trên giao diện UI (`frame.text`).
- `text_export` (`row[3]`): Chứa văn bản OCR trích xuất được từ hình ảnh.
- `zin` (`row[4]`): Zoom indicator cấu hình góc nhìn zoom.

### 1.2. Pipeline State
Lưu trữ các trạng thái tính toán, thuộc tính của frame được sinh ra hoặc chỉnh sửa:
- `status`: Trạng thái xử lý của frame (`"running"`, `"completed"`, `"failed"`, `""`).
- `stage`: Trạm xử lý hiện tại của AI (`"detector"`, `"writer"`, `"critic"`, `""`).
- `narration_text`: Câu kịch bản AI do Writer Agent viết ra.
- `caption`: Bản sao câu kịch bản đồng bộ cho phụ đề.
- `tts`: Thông tin chi tiết về file âm thanh TTS sinh ra (đường dẫn `audio_path`, `engine`, `voice_id`, `char_count`, `hash`...).
- `sync`: Trạng thái đồng bộ giữa âm thanh, video segment đã kết xuất và nội dung văn bản.

---

## 2. Luồng Đồng Bộ & Quét Trạng Thái Trực Quan (Sync Status)

Khi người dùng bấm **Render** từ Studio, Frontend React sẽ thực hiện quét toàn bộ danh sách Frame thông qua thuộc tính `frame.sync_status` để phân loại:

1. **`hasAnyEmptyText`**:
   - Điều kiện: Dự án mới toanh hoặc tồn tại ít nhất một frame có cả `text_reup` và `narration_text` đều trống rỗng.
   - Hành động: Tự động chạy **Render Full** (Narration V4 ➜ TTS ➜ Ghép Video).
2. **`stale_audio`**:
   - Điều kiện: Có frame đã có âm thanh nhưng text của frame vừa bị thay đổi so với lúc sinh âm thanh (không khớp hash văn bản).
   - Hành động: Hiện popup hỏi người dùng xử lý thế nào.
3. **`missing_audio`**:
   - Điều kiện: Có frame đã điền text nhưng chưa được sinh file âm thanh tương ứng.
   - Hành động: Hiện popup hỏi người dùng xử lý thế nào.
4. **`all_audio_matching`**:
   - Điều kiện: Tất cả các frame đã có đầy đủ âm thanh trùng khớp hoàn toàn với nội dung text hiện tại.
   - Hành động: Hiện popup xác nhận Render video ngay lập tức.

### Cơ Chế Lựa Chọn Trên Popup Giao Diện:
- **Tiếp tục (Continue/Only Stale/Missing)**: Chỉ chạy sinh những kịch bản còn thiếu, sinh những file TTS còn thiếu, và kết xuất những segment video bị thiếu hoặc lỗi thời. Giữ nguyên những phân đoạn đã xử lý thành công trước đó để tối ưu tốc độ.
- **Làm lại từ đầu (Rerun All/Force Re-render)**: Xóa sạch cache, buộc AI sinh lại toàn bộ kịch bản từ frame 0, tạo lại toàn bộ file âm thanh TTS mới và dựng lại toàn bộ video segment.

---

## 3. Kiến Trúc Pipelining Gối Đầu (Narration ➜ TTS ➜ Segment Render)

Để tối ưu hóa thời gian chờ đợi của người dùng, tiến trình kết xuất đa nhiệm được vận hành theo mô hình gối đầu song song (Non-blocking Queue / Pipeline):

```mermaid
graph TD
    Frame_N[Xử lý Frame N] -->|Vision AI| Agent_V4[Narration V4 Writer]
    Agent_V4 -->|1. Lưu DB| DB_Save[(Lưu Project)]
    Agent_V4 -->|2. Phát Event Realtime| SSE[SSE Event Hub]
    SSE -->|Hiển thị chữ lập tức| React_UI[React UI Update]
    
    Agent_V4 -->|3. Gọi Background Task| TTS_Prefetch[Prefetch TTS Frame N]
    TTS_Prefetch -->|Sinh Audio MP3| Audio_Saved[Lưu file tts/frame_0000N.mp3]
    
    %% Tiến trình tiếp tục song song
    Agent_V4 -->|Chuyển tiếp song song| Frame_N_1[Xử lý Frame N+1]
```

### Các bước hoạt động:
1. **Narration V4 Agent** viết xong kịch bản cho Frame $i$.
2. Kịch bản được ghi xuống tệp tin dự án, đồng thời phát tín hiệu sự kiện `streaming_pipeline.frame.completed` để giao diện hiển thị kịch bản tức thì.
3. Kích hoạt task chạy ngầm **Prefetch TTS** sinh giọng đọc cho Frame $i$ bằng API.
4. Trong lúc TTS của Frame $i$ đang hoạt động, Narration Agent lập tức chuyển sang phân tích Frame $i+1$.
5. Khi toàn bộ kịch bản được viết xong, toàn bộ file âm thanh đã được tải về sẵn sàng. FFmpeg chỉ việc ghép các phân đoạn clip lại thành video trong chớp mắt.
