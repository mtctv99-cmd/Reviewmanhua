# Kiến trúc hoàn chỉnh: Batch Processing System

## Tổng quan

Hệ thống xử lý batch mới với 3 phase:
1. **Vision Phase**: Streaming concurrent (5 ảnh/chunk, gửi liên tục)
2. **RAG Phase**: Lưu tất cả vision results vào database
3. **Writer Phase**: Batch writer với size linh hoạt (25/50/75/100 frames)

---

## Architecture Diagram

```
┌─────────────────────────────────────────────────────────────────┐
│                         USER INTERFACE                          │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  Ribbon: [Run all] [50 frames/batch ▼]                        │
│                     ├─ 25 frames (An toàn)                     │
│                     ├─ 50 frames (Cân bằng) ← Selected         │
│                     ├─ 75 frames (Nhanh)                       │
│                     └─ 100 frames (Tối đa)                     │
│                                                                 │
│  Progress: Vision 15/20 chunks → RAG saving → Writer 1/2       │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                      BACKEND PROCESSING                         │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  Phase 1: VISION (Streaming Concurrent)                        │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │ Chunk 1 [Frame 0-4]   ──┐                                │  │
│  │ Chunk 2 [Frame 5-9]   ──┤                                │  │
│  │ Chunk 3 [Frame 10-14] ──┼─→ Gửi liên tục (delay 500ms)  │  │
│  │ Chunk 4 [Frame 15-19] ──┤    Xử lý song song             │  │
│  │ ...                     ──┘    Auto-retry nếu lỗi         │  │
│  └──────────────────────────────────────────────────────────┘  │
│                              ↓                                  │
│  Phase 2: RAG (Save to Database)                               │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │ For each vision result:                                   │  │
│  │   - Extract: visual_summary, mood, characters            │  │
│  │   - Save doc_type="frame_vision"                         │  │
│  │   - Embed with vector model                              │  │
│  │   - Store in SQLite + vector index                       │  │
│  └──────────────────────────────────────────────────────────┘  │
│                              ↓                                  │
│  Phase 3: WRITER (Batch with flexible size)                    │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │ Batch size from settings: 50 frames                       │  │
│  │                                                           │  │
│  │ Chunk 1 [Frame 0-49]:                                    │  │
│  │   - Query RAG: top 15 docs (frame_vision + story_fact)  │  │
│  │   - Send 50 frames to AI                                 │  │
│  │   - Validate: check all 50 returned                      │  │
│  │   - Auto-retry missing frames                            │  │
│  │                                                           │  │
│  │ Chunk 2 [Frame 50-99]:                                   │  │
│  │   - Same process                                          │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
                              ↓
┌─────────────────────────────────────────────────────────────────┐
│                         OUTPUT                                  │
├─────────────────────────────────────────────────────────────────┤
│                                                                 │
│  Frame 0:  [OCR: "Này..."]  [Narration: "Trong bóng tối..."]  │
│  Frame 1:  [OCR: ""]        [Narration: "Ánh mắt anh ta..."]  │
│  Frame 2:  [OCR: "Đừng!"]   [Narration: "Cô gái hét lên..."]  │
│  ...                                                            │
│                                                                 │
│  UI chỉ hiển thị OCR text, không show scene description        │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

## Tốc độ so sánh

### Hiện tại (100 frames):
```
Vision:  100 frames × 15s = 1500s = 25 phút
Writer:  100 frames × 3s  = 300s  = 5 phút
─────────────────────────────────────────────
TỔNG:    30 phút
```

### Đề xuất (100 frames):
```
Vision:  
  - Gửi 20 chunks: 20 × 0.5s = 10s
  - Xử lý song song: ~20s (chunk chậm nhất)
  - Total: 30s

RAG:
  - Save 100 frames: 100 × 50ms = 5s
  - Total: 5s

Writer (batch_size=50):
  - Chunk 1 [0-49]:  30s
  - Chunk 2 [50-99]: 30s
  - Total: 60s
─────────────────────────────────────────────
TỔNG:    95s ≈ 1.6 phút

Cải thiện: 30 phút → 1.6 phút = 19x nhanh hơn
```

### Với batch_size khác nhau (100 frames):

| Batch Size | Writer Time | Total Time | Cải thiện |
|------------|-------------|------------|-----------|
| 25 frames  | 4 × 30s = 120s | 155s ≈ 2.6 phút | 12x |
| 50 frames  | 2 × 30s = 60s  | 95s ≈ 1.6 phút  | 19x |
| 75 frames  | 2 × 30s = 60s  | 95s ≈ 1.6 phút  | 19x |
| 100 frames | 1 × 30s = 30s  | 65s ≈ 1.1 phút  | 27x |

**Recommendation**: 50 frames (cân bằng tốc độ/chất lượng)

---

## Token Budget

### Vision Phase (5 ảnh/chunk):
```
Input:
- 5 images (compressed): ~2000 tokens
- Context (story, characters): ~1000 tokens
- System prompt: ~500 tokens
Total input: ~3500 tokens

Output:
- 5 vision results: ~2500 tokens

Total: ~6000 tokens/chunk
```

### Writer Phase (50 frames/batch):
```
Input:
- 50 frames vision data: 50 × 500 = 25,000 tokens
- RAG context: 15 docs × 200 = 3,000 tokens
- System prompt: 2,000 tokens
Total input: ~30,000 tokens

Output:
- 50 narrations: 50 × 100 = 5,000 tokens

Total: ~35,000 tokens/batch

✅ OK cho GPT-4o (128k), Claude (200k), Gemini (1M)
```

### Writer Phase (100 frames/batch):
```
Input:
- 100 frames vision data: 100 × 500 = 50,000 tokens
- RAG context: 15 docs × 200 = 3,000 tokens
- System prompt: 2,000 tokens
Total input: ~55,000 tokens

Output:
- 100 narrations: 100 × 100 = 10,000 tokens

Total: ~65,000 tokens/batch

⚠️ Cần model mạnh (Claude Opus, Gemini Pro)
```

---

## Implementation Checklist

### Phase 1: Backend Core
- [ ] `app_backend/services/story_agent/_vision.py`
  - [ ] `_process_vision_chunk_with_retry()` - Xử lý 5 ảnh với retry
  - [ ] `_parse_vision_result()` - Parse JSON từ model
  
- [ ] `app_backend/services/story_agent_runtime.py`
  - [ ] `_run_vision_phase_streaming()` - Streaming concurrent orchestrator
  - [ ] `_save_all_vision_to_rag()` - Lưu vision vào RAG
  - [ ] `_run_writer_phase_batch()` - Writer với dynamic batch size
  - [ ] `run_batch()` - Main entry point mới

- [ ] `app_backend/services/story_agent/_memory.py`
  - [ ] `_save_vision_to_rag()` - Save single vision result
  - [ ] `_retrieve_memory()` - Support `include_frame_vision=True`

- [ ] `app_backend/services/story_agent/_narration.py`
  - [ ] `_run_batch_narration_writer()` - Batch writer cho N frames
  - [ ] Validation logic cho missing frames

### Phase 2: Settings & API
- [ ] `app_backend/core/settings.py`
  - [ ] Add `writer_batch_size` field (default: 25)
  - [ ] `get_writer_batch_size()` method
  - [ ] `set_writer_batch_size()` method
  - [ ] Remove old `frames_per_request`

- [ ] `app_backend/api/routes/settings.py`
  - [ ] `GET /settings/writer-batch-size`
  - [ ] `POST /settings/writer-batch-size`

### Phase 3: Frontend UI
- [ ] `app_desktop/src/features/editor/BatchSizeSelector.tsx`
  - [ ] Component với dropdown 25/50/75/100
  - [ ] Warning cho batch size lớn

- [ ] `app_desktop/src/features/editor/BatchSizeSelector.css`
  - [ ] Styling cho dropdown

- [ ] `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`
  - [ ] Tích hợp BatchSizeSelector vào ribbon
  - [ ] Load/save batch size từ API
  - [ ] Update ribbon layout

- [ ] `app_desktop/src/pages/editor/EditorAISettingsModal.tsx`
  - [ ] Bỏ frame settings cũ
  - [ ] Giữ lại: provider, models, memory RAG, reviewer chars

### Phase 4: Database Schema
- [ ] `app_backend/core/adapters/story_db.py`
  - [ ] Verify `memory_docs` table support `doc_type="frame_vision"`
  - [ ] Verify `vector_chunks` table có index tốt

### Phase 5: Testing
- [ ] Test vision streaming với 20 frames
- [ ] Test RAG save/query
- [ ] Test writer batch với 25/50/75/100 frames
- [ ] Test validation & auto-retry
- [ ] Test UI dropdown
- [ ] Test settings persistence

### Phase 6: Documentation
- [x] BATCH_ARCHITECTURE_PROPOSAL.md
- [x] STREAMING_CONCURRENT_VISION.md
- [x] UI_BATCH_SETTINGS_DESIGN.md
- [x] FINAL_ARCHITECTURE.md (this file)

---

## Migration Plan

### Step 1: Backend Foundation (1-2 days)
1. Implement vision streaming concurrent
2. Implement RAG save/query
3. Test với 20 frames

### Step 2: Writer Batch (1 day)
1. Implement batch writer
2. Add validation & retry
3. Test với 25/50 frames

### Step 3: Settings & API (0.5 day)
1. Add writer_batch_size to settings
2. Add API endpoints
3. Test settings persistence

### Step 4: Frontend UI (1 day)
1. Create BatchSizeSelector component
2. Integrate into ribbon
3. Update AI Settings Modal
4. Test UI flow

### Step 5: Integration Testing (1 day)
1. End-to-end test với 100 frames
2. Performance testing
3. Quality testing
4. Bug fixes

### Step 6: Deployment (0.5 day)
1. Migration script cho old settings
2. Update documentation
3. Release notes

**Total: ~5 days**

---

## Risk Mitigation

### Risk 1: Model không trả đủ frames
**Mitigation**: Auto-retry từng frame bị thiếu

### Risk 2: Rate limit khi gửi quá nhanh
**Mitigation**: Delay 500ms giữa các chunk, có thể tăng lên 1000ms

### Risk 3: Quality giảm với batch size lớn
**Mitigation**: 
- Default 25 frames (an toàn)
- Warning cho 75/100 frames
- User tự chọn trade-off

### Risk 4: RAG database quá lớn
**Mitigation**:
- Cleanup old frame_vision docs khi re-run
- Có thể thêm TTL cho frame_vision docs

### Risk 5: Token cost tăng
**Mitigation**:
- Vision batch giảm overhead
- Writer batch giảm số lần gọi
- Tổng cost vẫn thấp hơn nhờ tốc độ

---

## Success Metrics

### Performance:
- ✅ 100 frames: 30 phút → 1.6 phút (19x nhanh hơn)
- ✅ Vision: 25 phút → 30 giây (50x nhanh hơn)
- ✅ Writer: 5 phút → 1 phút (5x nhanh hơn)

### Quality:
- ✅ Vision quality: Không giảm (vẫn 5 ảnh/chunk)
- ✅ Writer quality: Tốt hơn (có full chapter context qua RAG)
- ✅ Text coverage: Tốt hơn (validation + auto-retry)

### UX:
- ✅ UI sạch hơn (bỏ field không cần)
- ✅ Dễ dùng hơn (dropdown ngay trên button)
- ✅ Linh hoạt hơn (4 mốc batch size)
- ✅ Rõ ràng hơn (progress realtime)

---

## Conclusion

Kiến trúc mới mang lại:
1. **Tốc độ**: Nhanh hơn 19-27x
2. **Chất lượng**: Tốt hơn nhờ RAG + full context
3. **Linh hoạt**: User chọn batch size phù hợp
4. **UX**: Đơn giản, rõ ràng, dễ dùng

**Recommendation**: Triển khai theo migration plan 5 ngày.

Bạn muốn tôi bắt đầu implement không?
