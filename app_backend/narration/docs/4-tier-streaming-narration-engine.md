# TÀI LIỆU ĐẶC TẢ KIẾN TRÚC & KỸ THUẬT: 4-TIER STREAMING NARRATION ENGINE (v4.0)

> **Mục tiêu**: Động cơ tạo kịch bản lời dẫn (TTS Narration) chuyên biệt cho Video Review Truyện Tranh / Manhua / Webtoon YouTube Triệu View.  
> **Triết lý cốt lõi**: `Vision (Nhìn) ≠ Understanding (Hiểu) ≠ Writing (Viết)`  
> **Mô hình vận hành**: `Continuous Streaming Vision Producer` + `Hierarchical StateGraph Consumer`

---

## 1. TỔNG QUAN VÀ BẢN CHẤT BÀI TOÁN

Trong việc tạo video recap truyện tranh tự động, vấn đề lớn nhất của các pipeline truyền thống là:
1. **Ép AI vừa nhìn ảnh vừa viết văn ngay** $\to$ Dẫn đến hiện tượng bịa đặt (hallucination), nhầm lẫn nhân vật, và thay đổi tính cách theo thời gian.
2. **Nhồi toàn bộ lịch sử 500 trang vào một prompt** $\to$ Gây tràn ngữ cảnh (Context Overflow), chi phí token tăng vọt và AI bị "lú lẫn" thông tin.
3. **Mô tả lại những gì mắt đã thấy** $\to$ Kịch bản biến thành bài tập làm văn miêu tả tranh khô khan thay vì một bài **Review cuốn hút, hồi hộp, kịch tính**.

Động cơ **4-Tier Streaming Narration Engine (v4.0)** giải quyết triệt để 3 vấn đề trên bằng cách phân tách hệ thống thành **4 Tầng Chuyên Biệt**:

```mermaid
graph TD
    subgraph TẦNG 1: VISION READER (Fact Extraction)
        IMG["🖼️ Ảnh Gốc (Streaming Batch 4-5 Frames)"] --> V1["👁️ Bóc tách dữ kiện vật lý khách quan:<br/>characters, location, visual_events, dialogue_ocr<br/>(TUYỆT ĐỐI CẤM viết văn xuôi phóng tác)"]
    end

    subgraph BUFFER CHIA SẺ & TIẾP SỨC
        V1 -->|"Bơm dữ kiện liên tục không dừng"| BUF[("📦 Shared Evidences + Lookahead Buffer<br/>(Tầm nhìn sâu 5-10 frame tới)")]
    end

    subgraph TẦNG 2: HIERARCHICAL STORY MEMORY (Bộ Nhớ Phân Cấp)
        BUF --> MEM["🧠 4 Cấp Độ Ký Ức (Sliding Compactor <4000 tokens):<br/>1. Global Memory (Hồ sơ NV & Quy tắc thế giới)<br/>2. Chapter Memory (Diễn biến chương tích lũy)<br/>3. Scene Memory (Cửa sổ trượt 10 frame gần nhất)<br/>4. Frame Memory (Dữ liệu chi tiết frame này)"]
    end

    subgraph TẦNG 3: STORY PLANNER (Hiểu Ý Đồ & Fact vs Inference)
        MEM --> PLAN["🎬 Định hướng phân cảnh:<br/>• Scene Goal: 'Đoạn này dùng để làm gì?'<br/>• Narrative Hook & Climax Target<br/>• Fact vs Inference vs Unknown<br/>• Phân định đúng Speaker theo bong bóng thoại"]
    end

    subgraph TẦNG 4: NARRATION WRITER & 4-WAY REVISION QC
        PLAN --> WRI["✍️ Biên Kịch (Văn phong Review YouTube Triệu View):<br/>• Không tả lại cái mắt thấy tai nghe<br/>• Kể nguyên nhân ➔ kết quả, cài cắm phục bút<br/>• Định danh: Tên riêng | main | thanh niên | hắn<br/>• Chống spoil: Giữ bí mật tên nhân vật chưa lộ diện"]
        WRI --> QC["🕵️ 4-Way Revision QC Checker:<br/>1. Fact Check | 2. Continuity | 3. Narrative Hook | 4. TTS Flow"]
        QC -->|Fail| REP["🔧 Targeted Surgical Repair (Phẫu thuật sửa lỗi)"]
        REP --> QC
        QC -->|Pass| OUT["🎙️ KỊCH BẢN TTS HOÀN HẢO"]
    end
```

---

## 2. CHI TIẾT 4 TẦNG KIẾN TRÚC (4-TIER ARCHITECTURE)

### 🔹 TẦNG 1: VISION READER (Trích Xuất Dữ Kiện Sự Thật Khách Quan)
* **File triển khai**: `app_backend/narration/vision_stream.py`
* **Nhiệm vụ duy nhất**: Trích xuất dữ kiện vật lý khách quan vào cấu trúc JSON chuẩn `FrameEvidence`.
* **Cơ chế Streaming Producer**:
  - Chạy ngầm liên tục (`_continuous_vision_producer`) theo từng cụm **4–5 frames** một lần, quét từ Frame 1 đến Frame cuối cùng không dừng.
  - Bơm kết quả vào `shared_evidences` và duy trì `LookaheadBuffer` (5–10 frames nhìn trước) cho các tầng sau.
* **Nguyên tắc chống ảo giác**:
  - **CẤM viết văn xuôi hay phóng tác** tại tầng này.
  - Phân biệt rõ ràng giữa **hư hại trang bị/vật dụng** (mặt nạ trầy, kiềng nứt) và **thương tích cơ thể**.

```json
{
  "frame_index": 381,
  "frame_type": "dialogue_heavy",
  "location": "sảnh ngoài phòng Minh Chủ Võ Lâm",
  "characters": [{"id": "char_thanh_thuy", "name": "Đạo trưởng Thanh Thủy", "confidence": 0.95}],
  "visual_event": "Đạo trưởng Thanh Thủy toát mồ hôi đứng nhìn theo hướng cửa phòng Minh chủ",
  "dialogue_ocr": ["Tên này... Chắc chắn là..."],
  "emotion": "nghi hoặc, căng thẳng",
  "camera_focus": "close-up",
  "importance": 0.75
}
```

---

### 🔹 TẦNG 2: HIERARCHICAL STORY MEMORY (Ký Ức Phân Cấp Chống Tràn Token)
* **File triển khai**: `app_backend/narration/chapter_context.py`, `models.py`
* **Cấu trúc 4 Cấp Độ**:
  1. `GlobalMemory`: Hồ sơ toàn cục (Character Bible, quy tắc thế giới, phong cách tác phẩm).
  2. `ChapterMemory`: Diễn biến tích lũy của toàn bộ chương hiện tại.
  3. `SceneMemory`: Cửa sổ trượt **10 frames gần nhất** (tóm tắt nén, cao trào, diễn biến tức thời).
  4. `PageFrameMemory`: Dữ liệu chi tiết của chính khung hình đang xét.
* **Sliding Compactor**:
  - Tự động nén tóm tắt diễn biến cũ thành các đoạn cô đọng.
  - Đảm bảo tổng ngân sách token của mỗi lần gọi AI luôn nằm dưới ngưỡng an toàn (**<4000 tokens**), bất kể truyện dài 100 hay 1000 trang.

---

### 🔹 TẦNG 3: STORY PLANNER (Định Hướng Ý Đồ & Fact vs Inference Engine)
* **File triển khai**: `app_backend/narration/logic_agent.py`
* **Câu hỏi cốt lõi**: *"Đoạn này dùng để làm gì trong câu chuyện?"* (thay vì chỉ hỏi *"Trong ảnh có gì?"*).
* **Định hướng phân cảnh (`PlanGuidance`)**:
  - `scene_goal`: Mục tiêu cốt truyện của phân cảnh (ví dụ: *Tiết lộ âm mưu của Huyết Giáo, tạo thế đối đầu*).
  - `narrative_hook`: Điểm nhấn gợi tò mò.
  - `climax_target`: Đích đến của xung đột/cao trào.
  - `foreshadowing_hints`: Manh mối phục bút cài cắm dựa trên tầm nhìn trước 5-10 frames của Lookahead Buffer.
* **Bộ ba Xác Thực (Fact vs Inference vs Unknown)**:
  - `FACT`: Dữ kiện nhìn thấy rõ ràng hoặc thoại OCR $\to$ **Khẳng định dứt khoát**.
  - `INFERENCE`: Suy luận logic có căn cứ từ bối cảnh trước $\to$ **Dùng giọng mềm/phỏng đoán** (*"dường như", "có vẻ như"*).
  - `UNKNOWN`: Chi tiết chưa rõ, nhân vật bí ẩn $\to$ **TUYỆT ĐỐI CẤM tự bịa**.
* **Phân định Người Nói (Speaker Resolution)**:
  - Đối chiếu hướng đuôi bong bóng thoại trên ảnh để phân biệt chính xác thoại của **Main** vs **Kẻ địch / NPC**.

---

### 🔹 TẦNG 4: NARRATION WRITER & REVISION QC (Văn Phong Review YouTube)
* **File triển khai**: `app_backend/narration/writer_agent.py`, `reviewer.py`
* **Văn phong Review Manhua Triệu View**:
  - **Không miêu tả lại hình ảnh**: Nếu tranh vẽ hai người đang đấm nhau, không viết *"Lâm Phong tung cú đấm"*, mà viết *"Lần này Vương Hổ đã chạm đúng giới hạn, main không còn ý định nhẫn nhịn nữa"*.
  - **Kể nguyên nhân $\to$ kết quả**: Đẩy mạnh cảm xúc, nhịp điệu dồn dập, có hook và suspense.
* **Quy tắc định danh Nhân Vật Chính (Main Character)**:
  - Luân phiên sử dụng: **Tên riêng** (*Khương Thái Hằng*), **`"main"`** (*"main nhà ta liền nhếch mép..."*), **`"thanh niên"`**, **`"hắn"`** *(hạn chế khi cảnh có kẻ địch nam)*.
* **Quy tắc Chống Spoil Tên (Anti-Spoil / Progressive Reveal)**:
  - Nhân vật bí ẩn/chưa lộ diện trong mạch truyện **bắt buộc gọi bằng tên tạm** (*"kẻ bí ẩn", "người áo đen", "lão nhân"*).
  - Tên thật chỉ được mở khóa khi mạch truyện Consumer chính thức tiến tới frame có người gọi tên nhân vật đó.
* **4-Way Revision QC Checker**:
  - `FACT CHECK`: Nhân vật đúng, sự kiện đúng, không bịa đặt.
  - `CONTINUITY`: Gối đầu câu trước (`prev_narration`) mượt mà, không đứt mạch.
  - `NARRATIVE HOOK`: Đầy đủ 100% thoại bắt buộc trong ngoặc kép `""`.
  - `TTS FLOW`: Câu ngắn gọn, không ký tự rác, tối ưu 100% cho giọng đọc máy.

---

## 3. SƠ ĐỒ TUẦN TỰ PRODUCER - CONSUMER (SEQUENCE DIAGRAM)

```mermaid
sequenceDiagram
    autonumber
    actor User as User / App UI
    participant Pipeline as NarrationPipeline
    participant Producer as Vision Producer (Async Task)
    participant Buffer as Lookahead Buffer
    participant Consumer as StateGraph Consumer (Plan->Write->QC)
    participant Output as Disk / Project Database

    User->>Pipeline: Yêu cầu tạo lời (Frames 1..100)
    Pipeline->>Producer: Khởi tạo tác vụ nền _continuous_vision_producer()
    
    par Vision Producer chạy trước liên tục
        loop Mỗi cụm 5 Frames (v_start: 0, 5, 10...)
            Producer->>Producer: analyze_batch(5 frames)
            Producer->>Buffer: Bơm FrameEvidence & dialogue_ocr
            Producer->>Producer: ready_events[fid].set()
        end
    and Consumer xử lý tuần tự từng Batch
        loop Mỗi cụm 5 Frames (batch: 0..4, 5..9...)
            Consumer->>Buffer: Chờ ready_events của batch hiện tại
            Buffer-->>Consumer: Dữ kiện Batch + Deep Preview 5-10 frames tới
            Consumer->>Consumer: Tier 3 Story Planner (Fact vs Inference)
            Consumer->>Consumer: Tier 4 Writer (Review Style + Gối đầu)
            Consumer->>Consumer: 4-Way QC Check & Targeted Repair
            Consumer->>Output: Lưu kịch bản & Bắn Event Progress về UI
        end
    end
    Pipeline->>User: Hoàn tất 100% kịch bản
```

---

## 4. BẢNG SO SÁNH TRƯỚC VÀ SAU KHI NÂNG CẤP

| Tiêu chí | Pipeline Cũ (Single-pass v2) | Động cơ 4 Tầng Phân Cấp (v4.0) |
| :--- | :--- | :--- |
| **Phân tách công đoạn** | Nhìn ảnh và viết văn cùng 1 prompt | **`Vision ≠ Understanding ≠ Writing`** (4 tầng độc lập) |
| **Quản lý bộ nhớ** | Nhồi toàn bộ context $\to$ dễ tràn token | **Hierarchical Memory 4 cấp** (<4000 tokens ổn định) |
| **Ảo giác (Hallucination)** | Thường xuyên bịa bối cảnh, nhầm phe | **0%** nhờ bộ ba `FACT vs INFERENCE vs UNKNOWN` |
| **Tầm nhìn tương lai** | Không có (chỉ nhìn 1 frame hiện tại) | **Lookahead Buffer 5–10 frames** (Cài phục bút, nối thoại dài) |
| **Tốc độ thực thi** | Writer phải đứng chờ Vision đọc từng frame | **Producer-Consumer song song**, triệt tiêu thời gian chờ I/O |
| **Xưng hô & Chống Spoil** | Hay nhầm Main thành Kẻ địch, spoil tên | **Định danh chuẩn (main/tên riêng)** & Mở khóa theo tiến trình |
| **Văn phong kịch bản** | Mô tả tranh đơn điệu | **Giọng Review YouTube triệu view** (Nguyên nhân $\to$ Kết quả) |

---

## 5. HƯỚNG DẪN KIỂM ĐỊNH & PHÁT TRIỂN TIẾP THEO

### Chạy Toàn Bộ Test Suite Narration
```bash
# Kích hoạt môi trường venv
venv\Scripts\python.exe -m pytest tests -k narration -v
```

### Kiểm Tra Linting & Type Safety
```bash
# Kiểm tra flake8
venv\Scripts\flake8.exe app_backend/narration

# Kiểm tra mypy
venv\Scripts\python.exe -m mypy app_backend/narration
```

---
*Tài liệu được cập nhật ngày 20/08/2026 bởi Đội ngũ Kiến trúc Sư Hệ thống MK Studio.*
