# Luồng xử lý: Chạy tiếp (Resume) vs Chạy mới (Fresh Run)

## Tổng quan decision tree

```
User bấm "Dựng video ngay" (nút trong RenderSettingsModal)
                │
                ▼
        RenderSettingsModal.onRenderStarted(profile)
                │
                ▼
   ┌──────────────────────────────────────┐
   │  Resume or Fresh Run? (Modal bước 1) │
   └──────────────────────────────────────┘
        │                      │
   ┌────▼─────┐          ┌─────▼──────┐
   │  Resume  │          │ Fresh Run  │
   └────┬─────┘          └─────┬──────┘
        │                      │
        │                 ┌────▼──────┐
        │                 │ Bước 2:   │
        │                 │ Từ Text   │
        │                 │ hay TTS?  │
        │                 └────┬──────┘
        │                  ┌───┴───┐
        │                  │       │
        ▼                  ▼       ▼
   resume flow        Fresh   Fresh
                    (Text)  (TTS)
```

---

## Bước 1: Resume or Fresh Run

**Điều kiện xuất hiện:** Project đã có dữ liệu kịch bản (text) ở một hoặc nhiều frame.

**File xử lý:** `EditorWorkspaceModals.tsx` — biến `renderChoiceStep === "resume_or_fresh"`

### Resume — "Chạy tiếp"

| Thuộc tính | Giá trị |
|---|---|
| `forceText` | `false` |
| `forceTts` | `false` |
| `startFrameIndex` | `continueReviewStartIndex ?? 0` |

**Luồng backend:**

```
POST /pipeline/render-full
  → _run_render_full()
    → force_text=false, force_tts=false, start_frame_index=X
       (với X = index frame trống đầu tiên)
    │
    ├── Text pipeline:
    │   Nếu không có frame trống nào → skip
    │   Nếu còn frame trống từ index X → chạy AI từ X
    │   (force=false → không ghi đè text cũ)
    │
    └── Render video:
        force_tts=false → dùng lại TTS cũ nếu còn
        start_frame_index=X → chỉ render từ X
```

**Khi nào dùng:**
- Đã có text/TTS ở các frame đầu, chỉ muốn điền tiếp phần còn thiếu
- Không làm mất dữ liệu cũ
- Nhanh nhất (chỉ xử lý phần chưa có)

### Fresh Run — "Chạy mới"

Hiển thị modal bước 2 với 2 lựa chọn:

#### A. Bắt đầu từ Text

| Thuộc tính | Giá trị |
|---|---|
| `forceText` | `true` |
| `forceTts` | `true` |
| `startFrameIndex` | `0` |

**Luồng backend:**

```
POST /pipeline/render-full
  → _run_render_full()
    → force_text=true → xóa hết text cũ (clear_generated_frame_texts(0))
    → force_tts=true → xóa hết TTS cũ (clear_generated_tts_and_video)
    │
    ├── Text pipeline: chạy AI từ frame 0, ghi đè tất cả
    │
    └── Render video: chạy TTS + segment từ đầu
```

**Khi nào dùng:**
- Muốn AI viết lại kịch bản từ đầu (prompt mới, model mới)
- Project bị lỗi text, muốn làm sạch

#### B. Bắt đầu từ TTS

| Thuộc tính | Giá trị |
|---|---|
| `forceText` | `false` |
| `forceTts` | `true` |
| `startFrameIndex` | `0` |

**Luồng backend:**

```
POST /pipeline/render-full
  → _run_render_full()
    → force_text=false → giữ nguyên text cũ
    → force_tts=true → xóa hết TTS cũ
    │
    ├── Text pipeline: skip (tất cả frame đã có text)
    │                     (nếu thiếu text → tự resume)
    │
    └── Render video: TTS mới cho tất cả frame + segment
```

**Khi nào dùng:**
- Text đã ưng ý, chỉ muốn đổi giọng đọc
- Chỉnh sửa text tay → muốn TTS + video mới

---

## Chi tiết logic backend

### _run_render_full (manager.py)

```python
force_text = job.payload.get("force_text", False)
force_tts = job.payload.get("force_tts", False)
start_frame_index = job.payload.get("start_frame_index", 0)
```

**Bước 1: Xác định có cần chạy text pipeline không**

```
if force_text:
    → chạy text pipeline LUÔN (ghi đè)
else:
    → duyệt frames từ start_frame_index
    → tìm frame đầu tiên không có text
    → nếu không tìm thấy → skip text pipeline
    → nếu tìm thấy → start_frame_index = frame đó
```

**Bước 2: Xác định có cần force TTS không**

```
if force_tts:
    → clear_generated_tts_and_video()  # xóa cache TTS
```

### run() — render_video_service.py

```python
async def run(self, on_progress, cancel_check, profile, force_tts, start_frame_index=0):
    frames = self._ps.list_frames()
    if start_frame_index > 0:
        frames = [f for f in frames if int(f.get("index")) >= start_frame_index]
    total_frames = len(frames)
```

Nếu `start_frame_index > 0`, **chỉ render các frame từ index đó trở đi**. Frame trước đó bỏ qua — hoặc đã có segment cũ dùng lại.

### Cache/reuse logic

Khi `force_tts = false` (Resume):

```
for each frame:
    compute_frame_sync() → kiểm tra hash render settings
    nếu segment_valid + file segment tồn tại → dùng lại (reused_segment_count++)
    nếu không → generate TTS + segment mới
```

Khi `force_tts = true` (Fresh Run):

```
clear_generated_tts_and_video() → xóa cache
→ tất cả frame đều generate lại từ đầu
```

---

## Tương tác với batch run (nút Run / Continue Review)

Ngoài render, còn có nút **Run** ở ribbon — gọi `POST /pipeline/run-batch`:

```
queueBatchRun({force, continueReview, startFrameIndex})
```

| Tình huống | force | continueReview | startFrameIndex |
|---|---|---|---|
| "Chạy tiếp" (còn trống) | false | true | undefined → server tự tìm |
| "Chạy lại từ đầu" | true | false | 0 |
| Retry failed | true | false | error frame đầu |

Điểm khác biệt so với render-full:

- `run-batch` chỉ tạo text (narration), không tạo TTS hay video
- `render-full` = `run-batch` → `render-video` (2 bước trong 1 job)
- `render-video` đứng riêng → chỉ TTS + segment (đã có text)

---

## Sơ đồ state chi tiết

```
                  ┌──────────────────────────────────────┐
                  │         RenderSettingsModal           │
                  │  "Dựng + ghép video"                  │
                  │  13 tab cấu hình → profile            │
                  └──────────────┬───────────────────────┘
                                 │ onRenderStarted(profile)
                                 ▼
                  ┌──────────────────────────────────────┐
                  │  Kiểm tra: project có text cũ không? │
                  └──────┬──────────────────┬────────────┘
                    CÓ   │                  │   KHÔNG
                         ▼                  ▼
              ┌────────────────────┐   ┌──────────────────┐
              │ Bước 1:            │   │   Bỏ qua modal    │
              │ Resume or Fresh?   │   │   Chạy thẳng      │
              └──────┬────────┬───┘   │   queueFullRender  │
                     │        │       │   (force=false)    │
              ┌──────▼──┐ ┌───▼────┐  └────────────────────┘
              │ Resume  │ │ Fresh  │
              └────┬────┘ └───┬────┘
                   │          │
            ┌──────▼──────┐   │
            │ queueFull   │   │ Bước 2:
            │ Render:     │   ├── "Từ Text" → force_text=true
            │ force=false │   │                 force_tts=true
            │ start=X     │   │                 start=0
            └──────┬──────┘   │
                   │          ├── "Từ TTS" → force_text=false
                   │          │                 force_tts=true
                   │          │                 start=0
                   │          └── [quay lại] → về bước 1
                   │
                   ▼
          ┌──────────────────────┐
          │  POST /pipeline/     │
          │  render-full         │
          │  {force_text,        │
          │   force_tts,         │
          │   start_frame_index, │
          │   profile}           │
          └──────────┬───────────┘
                     │
                     ▼
          ┌──────────────────────┐
          │  JobManager          │
          │  enqueue_render_full │
          └──────────┬───────────┘
                     │
                     ▼
          ┌──────────────────────┐
          │  _run_render_full    │
          │  (manager.py)        │
          │                      │
          │  1. force_tts?       │
          │     → clear_cache    │
          │                      │
          │  2. force_text?      │
          │     YES → run AI     │
          │     NO  → skip nếu   │
          │            có text    │
          │                      │
          │  3. render_video     │
          │     .run(            │
          │      start_frame)    │
          └──────────────────────┘
```

---

## Những điểm cần nhớ

1. **Đã có text ở tất cả frame + bấm Resume** → text pipeline được skip, chạy thẳng render-video với `start_frame_index=0` (vì `first_empty_index=-1` → `start_frame_index` giữ nguyên từ `continueReviewStartIndex`)

2. **Resume + force_tts=false** → segment cũ được dùng lại nếu còn file + hash khớp. Chỉ render segment mới cho frame chưa có TTS.

3. **Fresh Run từ TTS + thiếu text** → backend tự động resume text (vì `force_text=false` nhưng frame còn trống → `run_text_pipeline=true`)

4. **Nút "Run" trên ribbon ≠ nút "Dựng video ngay"**:
   - Run: chỉ tạo text qua `POST /pipeline/run-batch` (không TTS, không video)
   - Dựng video ngay: tạo text + TTS + video qua `POST /pipeline/render-full`

5. **Render.video (độc lập)** — không có trong UI chính, chỉ dùng nếu gọi API trực tiếp.
