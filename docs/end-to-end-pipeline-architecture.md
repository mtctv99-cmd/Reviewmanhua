# Tài Liệu Kỹ Thuật Chi Tiết: Luồng Xử Lý Toàn Diện (End-to-End Pipeline)
### Từ Text (Kịch bản AI) -> TTS (Giọng đọc) -> Dựng/Ghép Video -> Hậu Kỳ (Post-Processing)

---

## 1. Tổng Quan Kiến Trúc Luồng Pipeline

Hệ thống **MK Studio v1** tự động hóa quá trình sản xuất video từ bộ ảnh truyện (Manhwa / Comic) và văn bản theo mô hình 4 giai đoạn độc lập nhưng liên kết chặt chẽ:

```
[ Giai đoạn 1: AI Text Pipeline ] 
          │  (Sinh kịch bản thoại / OCR lời thoại)
          ▼
[ Giai đoạn 2: TTS Audio Pipeline ] 
          │  (Tạo file MP3 thoại + Cache MD5 Hash)
          ▼
[ Giai đoạn 3: Video Render Pipeline (Single Pass Chunking) ] 
          │  (Pre-render 720p static + Subpixel Ken Burns Zoom)
          ▼
[ Giai đoạn 4: Hậu Kỳ & Hoàn Thiện (Post-Processing) ]
             (Ghép BGM, Overlay Logo, Subtitle SRT, Speed)
```

---

## 2. Chi Tiết Giai Đoạn 1: Text Pipeline (Kịch Bản & AI Narration)

### A. Nhiệm Vụ & Điểm Kích Hoạt
- **Input:** Danh sách các frame ảnh trong project.
- **Kích hoạt khi:** 
  - Người dùng chọn "Chạy mới từ Text" (`force_text: true`).
  - Hoặc hệ thống kiểm tra thấy có frame chưa có văn bản thoại.

### B. Logic Xử Lý (`LogicAgent` & `WriterAgent`)
1. **OCR / Vision Context:** Quét hình ảnh frame để nhận diện nhân vật, bối cảnh, bong bóng thoại.
2. **AI Writer:** Gửi prompt tới LLM (OpenAI / Claude / Custom API) để sinh kịch bản thuyết minh hoặc lời thoại nhân vật phù hợp.
3. **Cập nhật State:** Ghi nhận văn bản vào `frame["text"]` và lưu lịch sử vào Project Manager.

---

## 3. Chi Tiết Giai Đoạn 2: TTS Pipeline (Chuyển Văn Bản Thành Giọng Nói)

### A. Cơ Chế Chuyển Đổi & Provider
- **Engine Hỗ Trợ:** Vbee, Edge-TTS, OmniVoice, CoquiTTS...
- **Tham Số:** `voice_id`, `speed`, `frame_silence_seconds` (mặc định 0.35s).

### B. Cơ Chế Cache MD5 Hash & Bỏ Qua Thoại Trùng (Skip Re-rendering)
Để tránh tốn chi phí API và thời gian tạo lại âm thanh đã có:
1. Tính hash từ cặp: `text_hash = MD5(text + voice_id + speed)`.
2. Kiểm tra file âm thanh trong folder `tts/frame_XXXXX.mp3`:
   - Nếu file âm thanh tồn tại và hash trùng khớp $ightarrow$ **Re-use (sử dụng lại tức thì)**.
   - Nếu chưa có hoặc văn bản bị sửa $ightarrow$ Gọi TTS API sinh file `.mp3` mới.

---

## 4. Chi Tiết Giai Đoạn 3: Dựng/Ghép Video (Video Render Pipeline)

Giai đoạn này quyết định chất lượng hình ảnh và chuyển động mượt mà của video.

### A. Pre-render Khung Hình Tĩnh 720p Ngầm (Background Thread Pool)
Ngay khi mở hoặc import project, `ProjectService` khởi chạy ngầm 3 workers (`ThreadPoolExecutor`):
- Resize ảnh dọc về kích thước `contain` ($394 	imes 720$).
- Tạo nền mờ `Fast Boxblur` ($1280 	imes 720$).
- Ghép ảnh contain lên giữa nền mờ và lưu vào cache `draft_frames/static_<stem>_<hash>.jpg`.
- **Hiệu quả:** UI Electron preview tức thì không bị đơ giật.

### B. Ánh Xạ Tâm Zoom Canvas (`scene_cx, scene_cy`)
Chuyển đổi vị trí chấm đỏ người dùng chọn từ ảnh gốc sang canvas 720p:
$$	ext{scene\_cx} = rac{rac{W_{	ext{out}} - W_{	ext{fit}}}{2} + cx 	imes W_{	ext{fit}}}{W_{	ext{out}}}$$
$$	ext{scene\_cy} = rac{rac{H_{	ext{out}} - H_{	ext{fit}}}{2} + cy 	imes H_{	ext{fit}}}{H_{	ext{out}}}$$

### C. Kỹ Thuật Subpixel Ken Burns Zoom (0% Giật - 0% Trôi Dạt)
- **Scale:** Bộ lọc `zoompan` của FFmpeg nội suy điểm ảnh dạng floating-point ở $25	ext{ FPS}$:
  $$z = z_{	ext{start}} + rac{z_{	ext{delta}} \cdot 	ext{on}}{	ext{total\_frames}}$$
  $$x = 	ext{iw} \cdot 	ext{scene\_cx} - rac{	ext{iw}}{2 \cdot z}$$
- **Khóa `base_zoom = 1.0`:** Khung hình bắt đầu chuẩn từ 100% canvas, loại bỏ cú giật 211% zoom trong 0.4s đầu.

### D. Kiến Trúc Chunk Single-Pass ($N = 10$ frames / câu lệnh FFmpeg)
- Gom $10$ frames vào trong **1 lệnh FFmpeg duy nhất** qua `-filter_complex`:
  ```
  [loop_0] -> zoompan -> [v0]; [a0] -> atrim -> [a0]
  [loop_1] -> zoompan -> [v1]; [a1] -> atrim -> [a1]
  ...
  [v0][a0]...[v9][a9] concat=n=10:v=1:a=1 [vbase][aout]
  ```
- **Ưu điểm:** Giảm 90% overhead đọc/ghi đĩa cứng đệm tạm, render 20 frames chỉ mất **~109 giây** (hoặc 5 frames trong **29 giây**).

---

## 5. Chi Tiết Giai Đoạn 4: Hậu Kỳ & Hoàn Thiện (Post-Processing)

Sau khi các chunk MP4 được tạo ra:

1. **Concat Các Chunk MP4:** Ghép nối các file chunk MP4 thành file video thô `raw_concat.mp4`.
2. **Sinh Phụ Đề Tự Động (Subtitle SRT):**
   - Đọc chính xác độ dài thời gian của từng thoại từ ffprobe.
   - Tạo file `.srt` với timestamp khớp 100% nhịp đọc.
   - Thêm bộ lọc `subtitles=...` với định dạng font/color/stroke tùy chỉnh.
3. **Chèn Nhạc Nền (BGM & Audio Ducking):**
   - Đè file BGM (`bgm_path`) với âm lượng tùy chỉnh (vd: 0.3).
   - Áp dụng `sidechaincompress` (Audio Ducking): Âm lượng nhạc nền tự động giảm xuống khi có giọng thuyết minh và tự động tăng lại khi có khoảng lặng.
4. **Overlay Logo Thương Hiệu:**
   - Scale logo PNG (transparent) và đặt vào góc (`br`, `bl`, `tr`, `tl`) theo lề `margin_px`.
5. **Mã Hóa Phần Cứng (Hardware Encoding Acceleration):**
   - Tự động ưu tiên GPU Hardware Encoders (`h264_qsv` Intel / `h264_nvenc` NVIDIA / `h264_amf` AMD) để tối ưu thời gian render.

---

## 6. Kết Luận

Kiến trúc luồng 4 giai đoạn đảm bảo tính mô-đun cao, khả năng khôi phục (Resume) từ bất kỳ bước nào mà không phải chạy lại từ đầu, đồng thời duy trì chất lượng hình ảnh Zoom mượt mà 100% subpixel và tốc độ render tối đa.
