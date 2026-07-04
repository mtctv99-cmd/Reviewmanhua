# TÀI LIỆU THIẾT KẾ CHI TIẾT: RECAPENGINE-V4 (MULTI-AGENT MULTI-PASS)

Tài liệu này đặc tả kiến trúc nâng cấp luồng sinh kịch bản V4 (Multi-Agent) chạy song song, không ảnh hưởng đến luồng V3 hiện tại của MK Studio.

---

## 1. MỤC TIÊU & NGUYÊN TẮC
* **Không phá vỡ luồng cũ**: Luồng V3 (Single Pass) hiện tại được giữ nguyên 100%.
* **Kiểm soát xưng hô tuyệt đối**: Phân tách rõ ràng Agent nhận diện hình ảnh/OCR (Trí tuệ thô) và Agent viết kịch bản văn học (Biên kịch).
* **Gác cổng deterministic (Critic)**: Dùng rule cứng kiểm tra quote thoại, số tiền, từ cấm và giới tính để loại bỏ hoàn toàn lỗi "ngáo" của AI.
* **Song song độc lập**: Thêm tùy chọn `agent_mode: "v4"` ở API backend và thêm nút bấm/dropdown kích hoạt trên UI.

---

## 2. CẤU TRÚC THƯ MỤC MỚI (BACKEND)
Tạo thư mục mới `app_backend/narration/v4/` chứa toàn bộ logic xử lý V4:
```text
app_backend/narration/v4/
├── __init__.py
├── detector_agent.py      # Trạm 1: Vision Fact-Extractor (Chỉ soi ảnh & OCR)
├── writer_agent.py        # Trạm 2: Narrative Writer (Viết lời kể, áp xưng hô)
├── critic_agent.py        # Trạm 3: Quality Gate (Kiểm tra deterministic, bắt lỗi)
└── pipeline_v4.py         # Điều phối luồng Multi-Pass tuần tự
```

---

## 3. THIẾT KẾ CÁC TRẠM (AGENTS)

### Trạm 1: Vision Detector Agent (`detector_agent.py`)
* **Nhiệm vụ**: Phân tích ảnh và trích xuất JSON sự thật thô. Không được tự viết lời kể.
* **Đầu vào**: Ảnh hiện tại (Frame N) + 3 ảnh trước + OCR đã glossary-clean.
* **Mẫu prompt**:
  ```text
  Bạn là mắt phân tích ảnh truyện tranh. Chỉ trả về JSON mô tả sự thật vật lý theo định dạng sau:
  {
    "characters": [{"id": "<id>", "desc": "<mô tả trang phục/hành động>", "gender": "male|female|unknown"}],
    "action_summary": "<hành động cốt lõi>",
    "sound_effects": ["Ầm", "Vút"],
    "ocr_mapping": [{"text": "<thoại>", "speaker_id": "<id>", "type": "dialogue|inner_thought"}]
  }
  ```

### Trạm 2: Narrative Writer Agent (`writer_agent.py`)
* **Nhiệm vụ**: Nhận JSON của Trạm 1 + Memory Bus để viết lời dẫn YouTube kịch tính và nhịp nhàng.
* **Đầu vào**:
  * JSON từ Trạm 1.
  * **Memory**: Tóm tắt 3 frame trước, `StoryProfile` (Genre, tone, bối cảnh), `CharacterBible` (aliases, display_names, relationships).
* **Prompt Rule**:
  * ÉP cấu trúc: `[Dẫn dắt cảm xúc/hành động] + [Động từ thoại] + : + "Thoại gốc trong ngoặc kép"`.
  * Ép luật xoay vòng đại từ: Tên riêng -> Hắn/Nàng -> Y/Gã -> Danh từ chung. Cấm lặp từ mở đầu câu.

### Trạm 3: Deterministic Critic Agent (`critic_agent.py`)
* **Nhiệm vụ**: Kiểm soát chất lượng tự động bằng code Python cứng.
* **Quy tắc gác cổng**:
  1. *Bảo toàn thoại*: Mọi thoại trong OCR gốc phải nằm nguyên văn 100% trong dấu ngoặc kép của câu kể.
  2. *Bảo toàn số/tiền*: Kiểm tra xem có đổi `50 tỷ` thành `5 tỷ` không.
  3. *Lọc từ cấm thô*: Xóa bỏ `khung hình này`, `cảnh chuyển`, `trong ảnh`.
  4. *Khớp giới tính*: Đối chiếu `gender_hint` của nhân vật tương ứng từ Bible.
* **Xử lý**: Nếu fail $\rightarrow$ Đẩy phản hồi lỗi về Trạm 2 để retry (tối đa 2 lần).

---

## 4. THAY ĐỔI CẤU TRÚC BACKEND API

### 4.1. Schemas (`app_backend/api/schemas/projects.py`)
Thêm trường `agent_mode` vào payload chạy:
```python
class PipelineRunBatchRequest(BaseModel):
    force: bool = False
    dry_run: bool = False
    continue_review: bool = False
    start_frame_index: int | None = None
    agent_mode: str = "v3"  # "v3" hoặc "v4"
```

### 4.2. Pipeline Service (`app_backend/services/narration_pipeline_service.py`)
Điều phối chọn luồng:
```python
        # Trong _run_agent
        if agent_mode == "v4":
            from app_backend.narration.v4.pipeline_v4 import MultiAgentPipelineV4
            pipeline = MultiAgentPipelineV4(
                project_service=self._project_service,
                event_hub=self._event_hub,
                project_dir=self._get_project_dir(),
            )
        else:
            pipeline = build_pipeline(...)
```

---

## 5. THAY ĐỔI GIAO DIỆN (FRONTEND)

### 5.1. UI Kích Hoạt (`app_desktop/src/pages/editor/EditorWorkspacePage.tsx`)
* Giữ nguyên nút chạy kịch bản hiện tại (luồng V3 tốc độ cao).
* Thêm nút phụ hoặc Dropdown bên cạnh: **"Chạy kịch bản nâng cao (V4 Multi-Agent)"**.
* Gửi payload kèm `{ agent_mode: "v4" }` khi gọi batch/frame.

### 5.2. Hiển thị trạng thái (SSE Progress)
* Trạm V4 sẽ đẩy event `pipeline:progress` theo từng trạm:
  * `Frame N: Soi ảnh (Agent 1)...`
  * `Frame N: Viết kịch bản (Agent 2)...`
  * `Frame N: Kiểm tra chất lượng (Agent 3)...`
* Người dùng theo dõi được tiến trình phân tích chi tiết thời gian thực.
