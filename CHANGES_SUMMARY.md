# Tổng hợp thay đổi - 2026-05-04

## 1. VisionChunkSelector - Dropdown chọn chunk size ✅

### Backend
- **app_backend/core/settings.py**: Thêm `vision_chunk_size` setting (default: 5)
  - Getter: `Settings.get_vision_chunk_size()` - clamp về [3, 5, 10]
  - Setter: `Settings.set_vision_chunk_size(size)` - validate và lưu

- **app_backend/api/routes/settings.py**: Thêm 2 endpoints
  - `GET /settings/vision-chunk-size` - Lấy chunk size hiện tại
  - `POST /settings/vision-chunk-size` - Cập nhật chunk size

- **Tests**: 14 tests (9 settings logic + 5 API) - tất cả pass

### Frontend
- **app_desktop/src/features/editor/VisionChunkSelector.tsx**: Component dropdown
  - 3 options: 3 ảnh (An toàn), 5 ảnh (Cân bằng), 10 ảnh (Nhanh - có warning)
  - Pattern giống BatchSizeSelector

- **app_desktop/src/features/editor/VisionChunkSelector.css**: Styling

- **app_desktop/src/pages/editor/EditorWorkspacePage.tsx**: Tích hợp
  - State: `visionChunkSize`
  - useEffect: Load từ API khi mount
  - Handler: `handleVisionChunkSizeChange` - lưu và toast
  - Render: Trong ribbon UI, bên cạnh BatchSizeSelector

## 2. Cải thiện Writer Prompt ✅

### Character Naming - Linh hoạt hơn
**File**: `app_backend/services/story_agent/_narration.py:611-625`

**Trước:**
```
1. CHARACTER NAMING: Dùng đúng cách gọi đã khóa trong character_reference_lock. 
   Không dùng forbidden_refs. Nhất quán xuyên suốt.
```

**Sau:**
```
1. CHARACTER NAMING: Linh hoạt và tự nhiên theo ngữ cảnh.
   - Nhân vật chính: Xen kẽ giữa tên (first_reference) và đại từ phù hợp (anh ta, cô ấy, nhà ta).
   - Nhân vật phụ: Dùng mô tả vai trò (thanh niên, cô gái, ông lão) hoặc tên nếu đã giới thiệu.
   - TRÁNH lặp cùng một cách gọi liên tục - điều này rất chán và không tự nhiên.
   - Không dùng forbidden_refs trong character_reference_lock.
   - Ví dụ tốt: 'Thanh niên bước vào. Anh ta nhìn quanh. Main đứng dậy chào.'
   - Ví dụ tệ: 'Thanh niên bước vào. Thanh niên nhìn quanh. Thanh niên đứng dậy.'
```

### TTS Quality Rules - Tích hợp vào Writer
**File**: `app_backend/services/story_agent/_narration.py:611-625`

Thêm rule mới:
```
5. TTS QUALITY: Viết câu tự nhiên, dễ đọc. Tránh câu quá dài (>25 từ). 
   Không lặp từ liên tiếp. Dùng dấu câu đúng. Tránh viết tắt khó đọc.
```

**Lợi ích**: Bỏ được bước TTS Guard riêng, giảm số lần gọi AI.

## 3. Enable RAG Retrieval ✅

**File**: `app_backend/services/story_agent_runtime.py:1343-1351`

**Trước:**
```python
# Query RAG for entire chapter - DISABLED per user request
# story_id = story_runtime.get('story_id', '')
# chapter_rag = self._retrieve_memory(
#     story_id=story_id,
#     query_text="",
#     top_k=50,
#     include_frame_vision=True,
# ) if story_id else []
chapter_rag = []  # RAG retrieval disabled
```

**Sau:**
```python
# Query RAG for chapter context
story_id = story_runtime.get('story_id', '')
chapter_rag = self._retrieve_memory(
    story_id=story_id,
    query_text="",
    top_k=10,  # Chỉ lấy 10 docs gần nhất để không tốn nhiều token
    include_frame_vision=True,
) if story_id else []
```

**Lợi ích**:
- Writer có context từ frames trước đó
- Cải thiện coherence và liên kết giữa các frames
- Chỉ lấy 10 docs gần nhất nên không tốn quá nhiều tokens

## 4. Các thay đổi trước đó (đã hoàn thành)

### Frame Status Indicator - Di chuyển sang trái
**File**: `app_desktop/src/features/editor/FrameStatusIndicator.css:1-9`
- Đổi từ `right: 8px` sang `left: 8px`

### Button Styling - Cải thiện UI
**File**: `app_desktop/src/styles/index.css:4468-4493`
- Redesign generator, run-all, render-video buttons
- Gradient background, shadow, hover effects

### Batch Writer - Bỏ length constraint
**File**: `app_backend/services/story_agent/_narration.py:611-625`
- Bỏ "Tối đa 150 chars/frame"
- Thay bằng "Kể đủ hành động và chi tiết quan trọng để câu chuyện liền mạch"

## Pipeline hiện tại

```
Vision (streaming, chunk 3/5/10 - có dropdown) 
  ↓
Lưu vào RAG (frame_vision docs)
  ↓
Khi tất cả frames xong
  ↓
Writer (batch 25/50/75/100 - có dropdown)
  - Retrieve 10 docs gần nhất từ RAG
  - Apply character naming linh hoạt
  - Apply TTS quality rules
  - Kể đủ chi tiết, không cắt ngắn
  ↓
Lưu story_fact vào RAG
  ↓
Kết quả
```

## Các bước đã loại bỏ

- ❌ Character Registry riêng (info đã có trong RAG)
- ❌ TTS Guard riêng (rules đã tích hợp vào Writer)
- ❌ Length constraint cứng nhắc (150 chars)

## Kết quả mong đợi

1. **Text đầy đủ hơn**: Không bị cắt ngắn do length constraint
2. **Liên kết tốt hơn**: Writer có context từ RAG
3. **Tự nhiên hơn**: Character naming linh hoạt, không lặp từ
4. **Dễ đọc hơn**: TTS quality rules tích hợp sẵn
5. **Nhanh hơn**: Ít bước gọi AI hơn
6. **Linh hoạt hơn**: User có thể chọn vision chunk size và writer batch size

## Tests

- ✅ 14 tests cho vision_chunk_size (all pass)
- ✅ 6 tests cho story_agent_narration (all pass)

## Files documentation

- `PROMPT_STRUCTURE.md`: Cấu trúc prompt khi gọi AI
- `RAG_ARCHITECTURE.md`: Kiến trúc RAG và cách hoạt động
- `CHANGES_SUMMARY.md`: File này
