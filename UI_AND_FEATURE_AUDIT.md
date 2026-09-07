# AUDIT CHI TIẾT THÀNH PHẦN GIAO DIỆN & CHỨC NĂNG (V1 VS V2)

Bảng rà soát chi tiết tất cả các màn hình (Windows), Modal popup, Tab cấu hình và Chức năng UI của **MK Studio v1** đối chiếu với **MK Studio v2**.

---

## 1. SO SÁNH CÁC MÀN HÌNH VÀ CỬA SỔ (WINDOWS & ROUTES)

| Màn hình / Cửa sổ (v1) | V1 (Electron) | V2 (Rust + Tauri) | Trạng thái v2 & Kế hoạch tái tạo |
| :--- | :--- | :--- | :--- |
| **Màn hình Khởi động (`StartScreenPage.tsx`)** | Chọn/tạo dự án gần đây, xem thống kê | Đang gộp vào Workspace | ⏳ **Cần tách màn hình Start Screen độc lập** |
| **Màn hình Editor Chính (`EditorWorkspacePage.tsx`)** | Workspace làm việc full ribbon + frame list + stage | Đã có layout cơ bản | 🟡 **Cần thêm Tabs Profile Render & Controls chi tiết** |
| **Cửa sổ Crop Tool riêng (`CropToolWindowRoot.tsx`)** | Cửa sổ Electron riêng chuyên cắt ảnh truyện | Đang dạng Component lồng | ⏳ **Cần tách Cửa sổ Tauri riêng (`tauri::WebviewWindow`)** |
| **Cửa sổ Download Scraper (`DownloadToolWindowRoot.tsx`)** | Tải ảnh từ URL truyện tranh | Đang là hàm backend `download_image` | ⏳ **Cần tạo Modal/Window Download Scraper UI** |
| **Cửa sổ Ghép Video (`MergeToolWindowRoot.tsx`)** | Ghép các file video mp4 đã render | Chưa có UI | ⏳ **Cần tạo Modal Ghép Video (Merge Videos)** |

---

## 2. AUDIT CÁC MODAL & TAB CẤU HÌNH DỰ ÁN (PROJECT & RENDER MODALS)

### 2.1 Modal Cấu Hình Render (Render Settings Modal - 14 Tabs)
- [x] **Output Tab**: Cấu hình resolution (720p, 1080p, 4K), FPS (24/30/60).
- [ ] **Animation / Zoom Tab**: Chỉnh `zoom_headroom` (1.15), `zoom_delta_max` (0.18), `zoom_speed`.
- [ ] **Audio & TTS Tab**: Chọn Voice ID, Speed, Pitch, Silence Padding (0.35s).
- [ ] **BGM (Nhạc nền) Tab**: Chọn file nhạc nền, chỉnh âm lượng (volume ducking khi có voice).
- [ ] **Subtitle Tab**: Cấu hình Subtitle ASS/SRT (Font, màu chữ, viền, vị trí).
- [ ] **Logo Overlay Tab**: Chọn ảnh logo, vị trí góc (Top-Left, Top-Right, Bottom-Left, Bottom-Right), opacity.
- [ ] **Transition Tab**: Loại hiệu ứng chuyển cảnh (Crossfade, Fade to Black, Wipe).
- [ ] **Background Tab**: Chỉnh kiểu nền Blur Contain (Scale 1/8, Boxblur Luma 20/Chroma 4).
- [ ] **Intro / Outro / Midroll Tab**: Chèn video đầu/cuối/giữa dự án.

### 2.2 Modal AI & Story Memory (AI & Story Context Modals)
- [x] **AI Settings Modal**: Cấu hình API Key (OpenAI, Gemini, Vbee).
- [ ] **Story Memory Modal (`StoryMemoryModal.tsx`)**: 
  - Xem/sửa tóm tắt diễn biến câu chuyện (`summary_so_far`).
  - Quản lý hồ sơ nhân vật (Tên, tính cách, ngoại hình).
  - Gợi ý prompt tự động dựa trên ngữ cảnh nhân vật.

---

## 3. AUDIT BẢNG TÍNH NĂNG THAO TÁC TRÊN FRAME (FRAME CONTROL ACTIONS)

| Tính năng thao tác Frame | v1 Status | v2 Status | Phương án xử lý v2 |
| :--- | :--- | :--- | :--- |
| **Đổi góc Zoom Ken Burns thủ công (`[cx, cy]`)** | Có | Đã có chỉ số | Cần thêm điểm kéo thả (Draggable Center Dot) trên Preview |
| **Chỉnh sửa lời thoại (Narration Textarea)** | Có | Đã có | Đã hoạt động mượt mà |
| **Thêm / Xóa / Nhân bản Frame (Duplicate)** | Có | Mới có Thêm Frame | Cần thêm nút Xóa / Duplicate Frame trên Toolbar |
| **Tự động lưu tiến độ (Frame Auto-save)** | Có | Đã có | Lưu qua Tauri `save_project` |
| **Sắp xếp lại thứ tự Frame (Drag & Drop)** | Có | Chưa có | Cần thêm thư viện `@hello-pangea/dnd` hoặc HTML5 Drag |

---

## 4. LỘ TRÌNH HOÀN THIỆN Y HỆT V1 DÀNH CHO V2

1. **Bước 1**: Tạo màn hình `StartScreenPage` độc lập cho phép chọn mở dự án gần đây hoặc tạo dự án mới.
2. **Bước 2**: Tách cửa sổ Crop Tool và Download Scraper thành **Tauri WebviewWindow** riêng.
3. **Bước 3**: Hoàn thiện Modal Cấu hình Render với 14 Tabs đầy đủ (BGM, Subtitle, Logo Overlay, Transition, Intro/Outro).
4. **Bước 4**: Thêm `StoryMemoryModal` xem tóm tắt truyện & hồ sơ nhân vật.
5. **Bước 5**: Thêm điểm kéo thả Zoom Center (`Draggable Center Dot`) trên màn hình xem trước (Stage Viewport).
