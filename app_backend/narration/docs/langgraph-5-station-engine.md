# LangGraph 5-Station Narration Engine (v3.2)

> Tài liệu kỹ thuật chi tiết về kiến trúc Đồ thị Trạng thái (StateGraph), quy trình tạo kịch bản tạo lời video recap truyện tranh (Manhwa/Webtoon/Manga).

---

## 1. Tổng quan Kiến trúc

Hệ thống được xây dựng trên nền tảng **Đồ thị Trạng thái (StateGraph)** kết hợp giữa **Kiểm định đa tầng (Multi-layered QC & Self-Healing)** và **Quản lý bộ nhớ phân cấp (Hierarchical Memory Management)**.

\                            [START (Input Frame Batch)]
                                         │
                                         ▼
                             [Trạm 1: vision_station]
                             • Hybrid Vision / OCR
                             • Auto-Unlock Tên Nhân Vật
                                         │
                                         ▼
                             [Trạm 2: logic_station]
                             • Dịch OCR tiếng Việt
                             • Speaker Attribution
                             • Soạn WriterGuidance
                                         │
                                         ▼
                             [Trạm 3: writer_station]
                             • Sequential Chained Writer
                             • Lookahead Preview
                             • Regex Self-Review
                                         │
                                         ▼
                   ┌────────►[Trạm 4: qc_station]
                   │         • Batch Quality Review
                   │                     │
                   │           [qc_router Decision]
                   │           /                  \
         (FAIL & retries < 2) /                    \ (PASS hoặc retries >= 2)
                   │         ▼                      ▼
         [Trạm 5: repair_station]       [Trạm 6: memory_manager]
         • Phẫu thuật frame lỗi         • Compact rolling_summary (<=5000 chars)
         • Tăng repair_count            • Reset transient state
                   │                                │
                   └────────────────────────────────┤
                                                    ▼
                                            [END (Final Scripts)]
\
---

## 2. Đặc tả Chi tiết 6 Nút Trạm

### 🔹 Trạm 1: vision_station (Hybrid Vision & OCR)
* **Nhiệm vụ**: Phân tích thị giác, trích xuất dữ kiện vật lý, bounding boxes và nhận diện văn bản OCR.
* **Cơ chế**:
  - Hỗ trợ mô hình thị giác chuyên biệt truyện tranh hoặc Fallback qua Vision LLM API (nén ảnh 768px JPEG q=70).
  - Tự động mở khóa tên nhân vật (unlocked_characters) khi phát hiện tên xuất hiện trong OCR kèm bộ lọc đại từ stopwords.

### 🔹 Trạm 2: logic_station (Text-Only Reasoning & Planning)
* **Nhiệm vụ**: Đạo diễn kịch bản. Chạy Text-Only tiết kiệm 50% Vision token.
* **Cơ chế**:
  - Dịch OCR sát nghĩa sang tiếng Việt.
  - Phân vai phát ngôn (speaker_id).
  - Lập chỉ đạo WriterGuidance phân tách rõ thoại bắt buộc (must_include_lines) và chính sách chữ bối cảnh (ocr_plan summarize/bridge/skip).

### 🔹 Trạm 3: writer_station (Sequential Chained Writer & Regex Review)
* **Nhiệm vụ**: Viết lời dẫn TTS phong cách YouTube triệu view (Kịch tính, Dồn dập, Cuốn hút).
* **Cơ chế**:
  - Vòng lặp tuần tự (Chained loop) truyền prev_narration từ Frame N-1 sang Frame N để câu văn nối tiếp tự nhiên.
  - 3 chế độ kịch bản: Có thoại, Hành động (1 câu mạnh 10-18 từ), Bối cảnh/Hệ thống.
  - Luôn khởi tạo final_scripts = draft_scripts.copy() để đảm bảo dữ liệu không bao giờ bị rỗng.
  - Nhúng bộ lọc sanitize_narration_script: xóa sạch ký tự CJK, xóa từ mô tả tranh, gỡ rò rỉ ID hệ thống và bảo vệ tên chưa unlock.

### 🔹 Trạm 4: qc_station (Batch Consistency Inspector)
* **Nhiệm vụ**: Đánh giá chéo chất lượng kịch bản của cả batch 5 frames.
* **Cơ chế**:
  - Soát 5 lỗi: Sót thoại bắt buộc (missing_ocr), gọi sai tên (character_mismatch), lặp từ mở đầu (repetition), ngắt mạch văn (flow_break), lỗi đại từ (pronoun_error).
  - Trả về QCReport với trạng thái pass hoặc fail kèm suggested_fix.

### 🔹 Trạm 5: repair_station (Targeted Surgical Patching)
* **Nhiệm vụ**: Vá chính xác các frame bị QC đánh trượt.
* **Cơ chế**:
  - Chỉ sửa các frame lỗi theo suggested_fix, giữ nguyên 100% các frame đã pass.
  - Chạy lại bộ lọc Regex Sanitizer.
  - Tăng biến đếm repair_count. Có re-evaluation edge quay lại qc_station kiểm định lại.

### 🔹 Trạm 6: memory_manager (Hierarchical Memory Compactor)
* **Nhiệm vụ**: Nén bộ nhớ trượt diễn biến (rolling_summary) và dọn dẹp trạng thái tạm của batch.
* **Cơ chế**:
  - Đóng gói kịch bản hoàn chỉnh thành các dòng F{index}: {script}.
  - Duy trì cửa sổ trượt tối đa 5000 ký tự (FIFO sliding window compaction) để không bao giờ bị tràn context window khi chạy các chapter dài 100-200 frames.
  - Reset repair_count = 0 cho batch tiếp theo.

---

## 3. Quản lý Phiên & Lưu Checkpoint với SQLite

Hệ thống tích hợp SqliteCheckpointer lưu trữ trạng thái đồ thị vào file SQLite cục bộ theo thread_id của từng chapter/session:
* Cho phép tạm dừng (Pause) và tiếp tục (Resume) tiến trình tạo kịch bản bất kỳ lúc nào.
* Bảo vệ trạng thái pipeline chống mất điện, treo máy hoặc sự cố ngoài ý muốn.
* Cung cấp bộ chạy NativeStateGraph dự phòng độc lập, không phụ thuộc thư viện bên ngoài.
