# Pipeline Specification - MK Studio v1

**Version**: 2.0  
**Date**: 2026-05-04  
**Status**: Implementation Complete

---

## Tổng quan

Pipeline mới được thiết kế để đơn giản, nhanh và mạnh hơn phiên bản cũ:
- **Ít bước hơn**: 2 bước chính (Vision → Writer) thay vì 4-5 bước
- **Context-aware**: Writer có RAG context từ frames trước
- **Linh hoạt**: User có thể điều chỉnh chunk size và batch size
- **Tự nhiên**: Character naming linh hoạt, TTS quality tích hợp sẵn

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────┐
│                         USER INPUT                               │
│  - Project với frames (ảnh manhwa/comic)                        │
│  - Story context (tên truyện, bối cảnh)                         │
│  - Settings: vision_chunk_size (3/5/10), writer_batch_size      │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                    PHASE 1: VISION ANALYSIS                      │
│                                                                   │
│  Input: Frames (images)                                          │
│  Chunk size: 3/5/10 ảnh (configurable via dropdown)             │
│  Processing: Streaming concurrent                                │
│                                                                   │
│  For each chunk:                                                 │
│    1. Send images to Vision Observer AI                         │
│    2. Receive:                                                   │
│       - scene_context (setting, visual_action, mood, chars)     │
│       - text_blocks (OCR + classification)                      │
│    3. Save to frame data                                        │
│    4. Save to RAG (frame_vision doc)                            │
│                                                                   │
│  Output: All frames với vision data + RAG populated             │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                    PHASE 2: RAG RETRIEVAL                        │
│                                                                   │
│  Query: "" (empty = get recent context)                         │
│  Top K: 10 docs                                                  │
│  Include: frame_vision, story_fact, character_registry          │
│                                                                   │
│  Output: chapter_rag_context (10 docs gần nhất)                 │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                   PHASE 3: BATCH NARRATION WRITER                │
│                                                                   │
│  Input:                                                          │
│    - Frames với vision data                                     │
│    - chapter_rag_context (10 docs)                              │
│    - character_reference_lock                                   │
│    - story_context                                              │
│                                                                   │
│  Batch size: 25/50/75/100 frames (configurable via dropdown)    │
│  Processing: Batch concurrent                                    │
│                                                                   │
│  For each batch:                                                 │
│    1. Build system prompt với rules:                            │
│       - Character naming linh hoạt                              │
│       - Coherence với frames trước                              │
│       - Text coverage đầy đủ                                    │
│       - TTS quality                                             │
│    2. Build user payload với:                                   │
│       - Frames data                                             │
│       - RAG context                                             │
│       - Character lock                                          │
│    3. Send to Batch Writer AI                                   │
│    4. Receive narration_text cho từng frame                     │
│    5. Save story_fact vào RAG                                   │
│                                                                   │
│  Output: All frames với narration_text                          │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                         FINAL OUTPUT                             │
│  - Frames với narration_text đầy đủ                            │
│  - RAG database updated với story_facts                         │
│  - Ready for TTS/Video rendering                                │
└─────────────────────────────────────────────────────────────────┘
```

---

## Phase 1: Vision Analysis

### Objective
Phân tích từng frame để:
1. Mô tả cảnh đang diễn ra (visual context)
2. OCR toàn bộ text trong ảnh
3. Phân loại text blocks (dialogue/thought/narration/system/sfx)

### Configuration
- **vision_chunk_size**: 3/5/10 ảnh
  - 3: An toàn, ít token, phù hợp model thường
  - 5: Cân bằng (default)
  - 10: Nhanh, cần model mạnh và nhiều token

### Processing Mode
**Streaming Concurrent**:
- Gửi chunk liên tục không chờ kết quả
- Nhiều chunks xử lý song song
- Progress update realtime qua SSE

### AI Model Call

**Tool**: `unified_vision_analyzer`

**System Prompt**:
```
Bạn là Vision Observer chuyên phân tích trang truyện tranh/manhwa.
Nhiệm vụ: (1) Mô tả CHI TIẾT cảnh đang diễn ra, 
(2) OCR toàn bộ text trong ảnh, 
(3) Phân loại CHÍNH XÁC từng block text.

QUY TẮC PHÂN LOẠI TEXT (DỰA TRÊN HÌNH DÁNG KHUNG):
• narration: Khung chữ nhật/vuông đơn giản, viền mỏng hoặc không viền
• dialogue: Bong bóng thoại có đuôi nhọn chỉ vào nhân vật
• thought: Bong bóng dạng đám mây hoặc có bong bóng nhỏ nối đuôi
• system: Khung có thiết kế UI game/hệ thống, viền dày, màu sắc nổi bật
• sfx: Chữ hiệu ứng âm thanh không nằm trong khung, bay tự do

QUY TẮC MÔ TẢ CẢNH:
• Mô tả nhân vật đang làm gì, biểu cảm, tư thế
• Cách gọi người phải tự nhiên: người đàn ông, cô gái, thanh niên, ông lão
• Ghi rõ bối cảnh: trong nhà/ngoài trời, ban ngày/đêm
• Nếu có hành động mà KHÔNG có text → ghi visual_only_action

QUY TẮC DỊCH TÊN RIÊNG:
• Tên tiếng Anh/Latin giữ nguyên dạng gốc
• Tên Trung/Hàn/Nhật/CJK chuyển sang Hán Việt sát nhất
```

**User Payload**:
```json
{
  "stage": "vision_observer",
  "task": "Phân tích ảnh truyện tranh: mô tả cảnh + OCR + phân loại text",
  "frame_info": "Frame 1/100 - 'Tên truyện'",
  "known_characters": ["char_1: visual signature", "char_2: ..."],
  "proper_name_policy": "Tên Anh/Latin giữ nguyên. Tên CJK → Hán Việt.",
  "schema_output": {
    "scene_context": {
      "setting": "Bối cảnh/địa điểm cụ thể",
      "visual_action": "Hành động chính đang diễn ra",
      "mood": "Không khí/cảm xúc chung của cảnh",
      "characters_visible": ["Mô tả ngắn từng nhân vật"]
    },
    "text_blocks": [
      {
        "raw": "Text gốc",
        "content": "Bản dịch tiếng Việt",
        "type": "narration|dialogue|thought|system|sfx",
        "speaker": "Người nói (nếu có)",
        "emotion_cue": "Cảm xúc/giọng",
        "importance": "high|medium|low"
      }
    ],
    "focus_point": "Điểm nhấn quan trọng nhất",
    "visual_only_action": "Hành động chỉ thấy qua hình"
  }
}
```

**Images**: Kèm theo ảnh frames (1-10 ảnh tùy chunk size)

**Temperature**: 0.2 (lần 1), 0.05 (retry)

**Max Tokens**: 2500

### Output Processing

1. **Parse response** → extract scene_context + text_blocks
2. **Normalize data** → validate và clean
3. **Save to frame**:
   ```python
   frame.page_visual_reading = {
       "visual_summary": visual_action,
       "setting": setting,
       "mood": mood,
       "characters_visible": characters,
       "focus_point": focus_point
   }
   frame.classified_text_blocks = text_blocks
   ```

4. **Save to RAG**:
   ```python
   content_text = f"Cảnh: {visual_summary}. Bối cảnh: {setting}. Không khí: {mood}. Nhân vật: {characters}. Điểm nhấn: {focus_point}"
   
   story_context.add_story_memory_doc(
       story_id=story_id,
       doc_type="frame_vision",
       content_text=content_text,
       metadata={
           "source": pipeline_version,
           "frame_index": frame_index,
           "setting": setting,
           "mood": mood
       },
       frame_id=f"frame_{frame_index}"
   )
   
   # Embed và lưu vector
   embedding = embedding_model.embed_texts([content_text])[0]
   story_context.upsert_vector_for_doc(doc_id, content_text, embedding)
   ```

### Progress Tracking
- Event: `job.updated` qua SSE
- Payload:
  ```json
  {
    "phase": "vision",
    "current": 15,
    "total": 100,
    "message": "Đã phân tích 15/100 frames"
  }
  ```

---

## Phase 2: RAG Retrieval

### Objective
Lấy context từ frames trước đó để Writer có thông tin liên kết.

### Configuration
- **top_k**: 10 docs
- **include_frame_vision**: true
- **prefer_recent_frames**: true

### Query Logic
```python
story_id = story_runtime.get('story_id', '')
chapter_rag = self._retrieve_memory(
    story_id=story_id,
    query_text="",  # Empty = get recent context
    top_k=10,
    include_frame_vision=True,
) if story_id else []
```

### Retrieval Process

1. **Check if enabled**:
   ```python
   memory_rag = runtime.get("memory_rag", {
       "enabled": True,
       "mode": "story",
       "top_k": 10,
       "prefer_recent_frames": True
   })
   
   if not memory_rag.get("enabled"):
       return []
   ```

2. **Embed query** (nếu có query_text):
   ```python
   vectors = embedding_model.embed_texts([query_text])
   query_embedding = vectors[0]
   ```

3. **Retrieve from database**:
   ```python
   docs = story_context.retrieve_story_context(
       story_id=story_id,
       query_text=query_text,
       query_embedding=query_embedding,
       top_k=10,
       prefer_recent_frames=True,
       allowed_doc_types=("manual_note", "character_registry", "story_fact", "frame_vision")
   )
   ```

4. **Format results**:
   ```python
   formatted = [
       {
           "doc_type": doc.doc_type,
           "content_text": doc.content_text,
           "metadata": doc.metadata,
           "score": doc.final_score
       }
       for doc in docs
   ]
   ```

### Output
```python
chapter_rag = [
    {
        "doc_type": "frame_vision",
        "content_text": "Cảnh: Thanh niên bước vào phòng...",
        "metadata": {"frame_index": 5, "setting": "Phòng khách"},
        "score": 0.85
    },
    # ... 9 docs khác
]
```

---

## Phase 3: Batch Narration Writer

### Objective
Viết narration cho nhiều frames cùng lúc, đảm bảo:
1. Nhất quán về character naming
2. Liên kết mượt mà giữa các frames
3. Giữ nguyên văn text từ text_blocks
4. Chất lượng TTS tốt

### Configuration
- **writer_batch_size**: 25/50/75/100 frames
  - 25: An toàn (default)
  - 50: Cân bằng
  - 75: Nhanh
  - 100: Rất nhanh, cần model mạnh

### Processing Mode
**Batch Concurrent**:
- Chia frames thành batches
- Mỗi batch gửi 1 lần
- Các batches xử lý song song

### AI Model Call

**Tool**: `batch_narration_writer`

**System Prompt**:
```
Bạn là AI writer chuyên viết narration cho video truyện tranh/manhwa. 
Nhiệm vụ: Viết narration cho NHIỀU frames cùng lúc, đảm bảo nhất quán và mượt mà.

QUY TẮC QUAN TRỌNG:
1. CHARACTER NAMING: Linh hoạt và tự nhiên theo ngữ cảnh.
   - Nhân vật chính: Xen kẽ giữa tên (first_reference) và đại từ phù hợp (anh ta, cô ấy, nhà ta).
   - Nhân vật phụ: Dùng mô tả vai trò (thanh niên, cô gái, ông lão) hoặc tên nếu đã giới thiệu.
   - TRÁNH lặp cùng một cách gọi liên tục - điều này rất chán và không tự nhiên.
   - Không dùng forbidden_refs trong character_reference_lock.
   - Ví dụ tốt: 'Thanh niên bước vào. Anh ta nhìn quanh. Main đứng dậy chào.'
   - Ví dụ tệ: 'Thanh niên bước vào. Thanh niên nhìn quanh. Thanh niên đứng dậy.'

2. COHERENCE: Frame sau nối mượt với frame trước. 
   Nếu is_scene_start=true thì thêm transition cue như 'Lúc này...', 'Cùng lúc đó...'.

3. TEXT COVERAGE: Bắt buộc giữ nguyên văn text từ text_blocks (dialogue, thought). 
   Không được bỏ sót hoặc thay đổi. Kể đủ hành động và chi tiết quan trọng để câu chuyện liền mạch.

4. PROPER NAMES: Tên tiếng Anh/Latin giữ nguyên. Tên CJK chuyển Hán Việt sát nhất.

5. TTS QUALITY: Viết câu tự nhiên, dễ đọc. Tránh câu quá dài (>25 từ). 
   Không lặp từ liên tiếp. Dùng dấu câu đúng. Tránh viết tắt khó đọc.

OUTPUT: Trả JSON array với đúng số lượng frames. 
Mỗi frame phải có frame_index, narration_text, chapter_line, episodic_fact.
```

**User Payload**:
```json
{
  "task": "Viết narration cho 25 frames",
  "story_name": "Tên truyện",
  "story_context": "Bối cảnh tổng quan của truyện",
  "chapter_rag_context": [
    {
      "content": "Cảnh: Thanh niên bước vào phòng...",
      "type": "frame_vision"
    },
    {
      "content": "Main đối mặt với kẻ thù...",
      "type": "story_fact"
    }
  ],
  "character_reference_lock": {
    "char_1": {
      "first_reference": "Lý Minh",
      "short_reference": "Minh",
      "forbidden_refs": ["Lý", "Anh Lý"]
    }
  },
  "frames": [
    {
      "frame_index": 0,
      "visual_summary": "Thanh niên bước vào phòng khách",
      "text_blocks": [
        {
          "raw": "안녕하세요",
          "translated": "Xin chào",
          "role": "dialogue"
        }
      ],
      "is_scene_start": false,
      "scene_setting": "Phòng khách"
    }
  ],
  "quality_rules": {
    "character_naming": "Dùng đúng first_reference hoặc short_reference từ lock. Không dùng forbidden_refs.",
    "coherence": "Frame sau nối mượt với frame trước. Scene start cần transition cue.",
    "text_coverage": "Giữ nguyên văn text từ text_blocks. Không bỏ sót."
  },
  "output_schema": {
    "frames": [
      {
        "frame_index": "int - frame index",
        "narration_text": "str - câu narration cuối cùng",
        "chapter_line": "str - câu để nối chapter",
        "episodic_fact": "str - fact ngắn để lưu RAG",
        "selected_text_extracts": ["list - text blocks đã dùng"]
      }
    ]
  }
}
```

**Temperature**: 0.3 (lần 1), 0.15 (retry)

**Max Tokens**: batch_size * 100 (VD: 25 frames = 2500 tokens)

**Allow Fallback**: true

### Output Processing

1. **Parse response**:
   ```python
   frames_output = raw_response.get('frames', [])
   ```

2. **Validate**:
   - Đúng số lượng frames
   - Mỗi frame có đủ fields: frame_index, narration_text, chapter_line, episodic_fact

3. **Save to frame**:
   ```python
   frame.narration_text = narration_text
   frame.chapter_line = chapter_line
   ```

4. **Save to RAG**:
   ```python
   story_context.add_story_memory_doc(
       story_id=story_id,
       doc_type="story_fact",
       content_text=episodic_fact,
       metadata={"source": pipeline_version},
       frame_id=f"frame_{frame_index}"
   )
   
   # Embed và lưu vector
   embedding = embedding_model.embed_texts([episodic_fact])[0]
   story_context.upsert_vector_for_doc(doc_id, episodic_fact, embedding)
   ```

### Progress Tracking
- Event: `job.updated` qua SSE
- Payload:
  ```json
  {
    "phase": "writer",
    "current": 25,
    "total": 100,
    "message": "Đã viết 25/100 frames"
  }
  ```

---

## Settings & Configuration

### Backend Settings

**File**: `app_backend/core/settings.py`

```python
# Default AI settings
{
    "vision_chunk_size": 5,  # 3, 5, or 10
    "writer_batch_size": 25,  # 25, 50, 75, or 100
    "models": {
        "main_model": "gpt-4o",
        "crop_model": "gpt-4o-mini"
    }
}
```

**API Endpoints**:
- `GET /settings/vision-chunk-size` - Lấy chunk size
- `POST /settings/vision-chunk-size` - Cập nhật chunk size
- `GET /settings/writer-batch-size` - Lấy batch size
- `POST /settings/writer-batch-size` - Cập nhật batch size

### Frontend Settings

**File**: `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`

**State**:
```typescript
const [visionChunkSize, setVisionChunkSize] = useState<3 | 5 | 10>(5);
const [writerBatchSize, setWriterBatchSize] = useState<25 | 50 | 75 | 100>(25);
```

**UI Components**:
- `VisionChunkSelector` - Dropdown chọn 3/5/10 ảnh
- `BatchSizeSelector` - Dropdown chọn 25/50/75/100 frames

**Location**: Ribbon UI, tab "Home"

---

## RAG Database Schema

### Tables

#### 1. stories
```sql
CREATE TABLE stories (
    story_id TEXT PRIMARY KEY,
    story_name TEXT NOT NULL,
    style_profile TEXT,  -- JSON
    created_at TIMESTAMP,
    updated_at TIMESTAMP
);
```

#### 2. project_story_bindings
```sql
CREATE TABLE project_story_bindings (
    project_uid TEXT PRIMARY KEY,
    project_name TEXT,
    story_id TEXT,
    project_path TEXT,
    created_at TIMESTAMP,
    FOREIGN KEY (story_id) REFERENCES stories(story_id)
);
```

#### 3. story_memory_docs
```sql
CREATE TABLE story_memory_docs (
    doc_id TEXT PRIMARY KEY,
    story_id TEXT,
    doc_type TEXT,  -- frame_vision, story_fact, character_registry, manual_note
    content_text TEXT,
    metadata TEXT,  -- JSON
    frame_id TEXT,
    created_at TIMESTAMP,
    FOREIGN KEY (story_id) REFERENCES stories(story_id)
);
```

#### 4. story_vectors
```sql
CREATE TABLE story_vectors (
    vector_id TEXT PRIMARY KEY,
    story_id TEXT,
    doc_id TEXT,
    chunk_text TEXT,
    embedding BLOB,  -- Vector embedding
    chunk_meta TEXT,  -- JSON
    created_at TIMESTAMP,
    FOREIGN KEY (story_id) REFERENCES stories(story_id),
    FOREIGN KEY (doc_id) REFERENCES story_memory_docs(doc_id)
);
```

### Document Types

1. **frame_vision**: Vision analysis results
   - Content: Scene description, setting, mood, characters, focus point
   - Metadata: frame_index, setting, mood, source

2. **story_fact**: Episodic facts từ Writer
   - Content: Short fact about what happened
   - Metadata: source

3. **character_registry**: Character info
   - Content: Character description, visual signature
   - Metadata: char_id, first_reference, short_reference

4. **manual_note**: User-added notes
   - Content: User's note
   - Metadata: user-defined

---

## Error Handling

### Vision Phase Errors

**Retry Logic**:
- Max attempts: 3
- Temperature: 0.2 → 0.05 (giảm dần)
- Backoff: Exponential

**Common Errors**:
1. **OCR failed**: Retry với temperature thấp hơn
2. **Invalid JSON**: Parse lại hoặc skip frame
3. **API timeout**: Retry với timeout dài hơn

### Writer Phase Errors

**Retry Logic**:
- Max attempts: 3
- Temperature: 0.3 → 0.15 (giảm dần)
- Allow fallback: true (dùng model nhỏ hơn nếu main model fail)

**Common Errors**:
1. **Missing frames**: Retry với explicit frame list
2. **Invalid output**: Validate và request lại
3. **Token limit**: Giảm batch size tự động

### RAG Errors

**Fallback**:
- Nếu RAG retrieval fail → continue với empty context
- Nếu embedding fail → skip vector save, chỉ lưu text

---

## Performance Metrics

### Vision Phase
- **Throughput**: ~5-10 frames/second (tùy chunk size và model)
- **Latency**: 2-5 seconds/chunk
- **Token usage**: ~500-1000 tokens/frame

### Writer Phase
- **Throughput**: ~10-20 frames/second (tùy batch size)
- **Latency**: 5-15 seconds/batch
- **Token usage**: ~100-150 tokens/frame

### RAG
- **Retrieval latency**: <100ms
- **Embedding latency**: ~50ms/doc
- **Storage**: ~1KB/doc

---

## Testing

### Unit Tests

**Vision**:
- `test_vision_observer_parses_scene_context`
- `test_vision_observer_classifies_text_blocks`
- `test_vision_observer_saves_to_rag`

**Writer**:
- `test_batch_writer_sends_rag_context`
- `test_batch_writer_applies_character_naming_rules`
- `test_batch_writer_applies_tts_quality_rules`
- `test_batch_writer_saves_story_facts`

**RAG**:
- `test_rag_retrieval_returns_recent_docs`
- `test_rag_retrieval_filters_by_doc_type`
- `test_rag_embedding_saves_vector`

### Integration Tests

**Full Pipeline**:
- `test_pipeline_vision_to_writer_with_rag`
- `test_pipeline_handles_large_batch`
- `test_pipeline_recovers_from_errors`

### E2E Tests

**User Workflow**:
1. Create project với story_id
2. Import frames
3. Run pipeline với custom settings
4. Verify narration quality
5. Check RAG database

---

## Migration from Old Pipeline

### Breaking Changes
1. **Character Registry step removed** - Info now in RAG
2. **TTS Guard step removed** - Rules integrated into Writer
3. **Length constraint removed** - No more 150 chars limit

### Data Migration
- Old projects: Compatible, no migration needed
- Old RAG data: Compatible, will be used by new pipeline
- Old settings: Auto-migrate to new format

### Rollback Plan
- Keep old pipeline code in `_legacy/` folder
- Feature flag: `use_legacy_pipeline` in settings
- Can switch back if issues found

---

## Future Improvements

### Short-term (1-2 weeks)
1. Add progress bar cho từng phase
2. Add cancel button cho running jobs
3. Add preview mode để xem narration trước khi save

### Mid-term (1-2 months)
1. Add A/B testing cho different prompts
2. Add quality metrics (coherence score, TTS score)
3. Add auto-tuning cho chunk/batch sizes

### Long-term (3-6 months)
1. Add multi-language support
2. Add custom prompt templates
3. Add fine-tuned models cho specific genres

---

## Appendix

### A. Prompt Templates

**Vision Observer**: See `app_backend/services/story_agent/_vision.py:344-375`

**Batch Writer**: See `app_backend/services/story_agent/_narration.py:611-625`

### B. API Reference

**Vision API**: See `app_backend/api/routes/pipeline.py`

**Settings API**: See `app_backend/api/routes/settings.py`

**Memory API**: See `app_backend/api/routes/memory.py`

### C. Database Schema

**Full schema**: See `app_backend/core/adapters/story_db.py`

### D. Configuration Files

**Backend**: `.env`, `settings.json`

**Frontend**: `app_desktop/src/config/`

---

**End of Specification**
