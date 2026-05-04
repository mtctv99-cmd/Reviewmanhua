# Tổng hợp: Batch Processing System với Quality Enhancements

## 📚 Tài liệu đã tạo

1. **BATCH_ARCHITECTURE_PROPOSAL.md** - Tổng quan kiến trúc batch
2. **STREAMING_CONCURRENT_VISION.md** - Chi tiết vision streaming
3. **UI_BATCH_SETTINGS_DESIGN.md** - Thiết kế UI và settings
4. **FINAL_ARCHITECTURE.md** - Kiến trúc hoàn chỉnh + checklist
5. **QUALITY_IMPROVEMENTS.md** - Cải thiện chất lượng narration

---

## 🎯 Mục tiêu chính

### 1. Tốc độ (19-27x nhanh hơn)
- **Hiện tại**: 100 frames = 30 phút
- **Đề xuất**: 100 frames = 1.6 phút

### 2. Chất lượng (tốt hơn hiện tại)
- ✅ **Character naming**: Nhất quán xuyên suốt chapter
- ✅ **Coherence**: Mượt mà giữa các frame
- ✅ **Conciseness**: Ngắn gọn, không dài dòng

---

## 🏗️ Kiến trúc 3 Phase

### Phase 1: Vision Streaming Concurrent
```
Gửi liên tục với delay 500ms, không chờ:
├─ Chunk 1 [5 ảnh] → 0.0s
├─ Chunk 2 [5 ảnh] → 0.5s
├─ Chunk 3 [5 ảnh] → 1.0s
└─ Chunk 4 [5 ảnh] → 1.5s
   
Xử lý song song → ~20s cho 20 chunks
```

### Phase 2: RAG Save
```
Lưu tất cả vision results vào database:
├─ doc_type="frame_vision"
├─ Content: visual_summary + mood + characters
└─ Embed với vector model

Writer có thể query full chapter context
```

### Phase 3: Writer Batch
```
Batch size linh hoạt (25/50/75/100):
├─ Query RAG: top 20 docs
├─ Build chapter outline (scene structure)
├─ Lock character references (chapter-level)
├─ Send batch to AI
├─ Validate: character naming, coherence, length
└─ Auto-retry missing/invalid frames
```

---

## 🎨 UI Changes

### Ribbon Button với Dropdown
```
┌─────────────────────────────────┐
│ [Run all] [50 frames/batch ▼]  │
│           ├─ 25 frames          │
│           │  An toàn, chất      │
│           │  lượng cao          │
│           ├─ 50 frames ← Active │
│           │  Cân bằng tốc độ   │
│           ├─ 75 frames          │
│           │  Nhanh, cần model   │
│           └─ 100 frames         │
│              Tối đa, model mạnh │
└─────────────────────────────────┘
```

### AI Settings Modal
**Bỏ**: frame settings cũ  
**Giữ**: provider, models, memory RAG, reviewer chars

---

## 🔧 Quality Enhancements

### 1. Character Naming Consistency

**Vấn đề hiện tại:**
```
Frame 1: "Anh ta đứng im..."
Frame 2: "Người đàn ông nhìn..."
Frame 3: "Hắn ta cười lạnh..."  ← Không nhất quán
```

**Giải pháp:**
```python
# Chapter-level reference lock
character_reference_lock = {
    "char_1": {
        "first_reference": "người đàn ông áo đen",
        "short_reference": "anh ta",
        "forbidden_refs": ["hắn ta", "lão ta"],
    }
}

# Validation
def _validate_character_reference_consistency(
    narration_text: str,
    character_reference_lock: dict,
    frame_index: int,
) -> list[str]:
    errors = []
    for char_id, lock in character_reference_lock.items():
        # Check forbidden refs
        for forbidden in lock["forbidden_refs"]:
            if forbidden in narration_text:
                errors.append(f"used_forbidden_ref:{char_id}")
    return errors
```

**Kết quả:**
```
Frame 1: "Người đàn ông áo đen đứng im."  ← First reference
Frame 2: "Anh ta nhìn về phía cô."  ← Short reference
Frame 3: "Anh ta cười lạnh."  ← Consistent ✅
```

---

### 2. Frame Coherence

**Vấn đề hiện tại:**
```
Frame 5: "Cô gái hét lên: Đừng!"
Frame 6: "Trong phòng tối, ánh đèn le lói."  ← Nhảy cảnh đột ngột
Frame 7: "Anh ta quay đầu lại."  ← Ai? Đang ở đâu?
```

**Giải pháp:**
```python
# Chapter outline
chapter_outline = {
    "scenes": [
        {
            "start_frame": 0,
            "end_frame": 5,
            "setting": "phòng khách",
            "characters": ["char_1", "char_2"],
        },
        {
            "start_frame": 6,
            "end_frame": 10,
            "setting": "hành lang",  ← Scene change
            "characters": ["char_1"],
        },
    ]
}

# Transition cues
if is_scene_start:
    prompt += "Thêm transition cue: 'Lúc này...', 'Cùng lúc đó...'"
```

**Kết quả:**
```
Frame 5: "Cô gái hét lên: Đừng!"
Frame 6: "Lúc này, trong hành lang bên cạnh..."  ← Transition cue ✅
Frame 7: "Anh ta quay đầu lại."  ← Clear context ✅
```

---

### 3. Verbosity Control

**Vấn đề hiện tại:**
```
Frame 8: "Trong bóng tối của căn phòng lạnh lẽo, người đàn ông trung niên 
         mặc áo đen đứng im lặng, ánh mắt sắc lạnh nhìn về phía cô gái 
         đang run rẩy ở góc phòng."  ← Quá dài
```

**Giải pháp:**
```python
# Hard length limit
def _validate_narration_length(
    narration_text: str,
    max_chars: int,
) -> list[str]:
    actual_length = len(narration_text)
    hard_limit = int(max_chars * 1.2)
    
    if actual_length > hard_limit:
        return [f"too_long:{actual_length}/{hard_limit}"]
    return []

# Sentence structure guidance
length_policy = {
    "rules": [
        "Mỗi frame = 1 câu ngắn hoặc 2 câu rất ngắn.",
        "Ưu tiên: Chủ ngữ + Động từ + Tân ngữ ngắn.",
        "Tránh: Mệnh đề phụ dài, liệt kê nhiều chi tiết.",
        "Chọn 1-2 detail quan trọng nhất.",
    ]
}
```

**Kết quả:**
```
Frame 8: "Người đàn ông áo đen đứng im."  ← Ngắn gọn ✅
Frame 9: "Ánh mắt anh ta lạnh lẽo."  ← 1 detail/frame ✅
```

---

## 📊 So sánh Before/After

### Tốc độ (100 frames)

| Metric | Hiện tại | Đề xuất | Cải thiện |
|--------|----------|---------|-----------|
| Vision | 25 phút | 30 giây | **50x** |
| Writer | 5 phút | 60 giây | **5x** |
| **Tổng** | **30 phút** | **1.6 phút** | **19x** |

### Chất lượng

| Metric | Hiện tại | Đề xuất |
|--------|----------|---------|
| Character naming | ❌ Không nhất quán | ✅ Nhất quán xuyên chapter |
| Frame coherence | ❌ Nhảy cảnh đột ngột | ✅ Transition cues mượt mà |
| Verbosity | ❌ Dài dòng | ✅ Ngắn gọn, 1-2 câu/frame |
| Text coverage | ⚠️ Đôi khi mất text | ✅ Validation + auto-retry |

---

## 📋 Implementation Checklist

### Backend Core (2 days)
- [ ] Vision streaming concurrent
  - [ ] `_process_vision_chunk_with_retry()`
  - [ ] `_run_vision_phase_streaming()`
- [ ] RAG integration
  - [ ] `_save_vision_to_rag()`
  - [ ] `_retrieve_memory()` với `include_frame_vision`
- [ ] Chapter outline
  - [ ] `_build_chapter_outline()`
  - [ ] Scene detection logic

### Quality Enhancements (1.5 days)
- [ ] Character reference lock
  - [ ] Chapter-level lock in working_state
  - [ ] `_validate_character_reference_consistency()`
- [ ] Coherence improvements
  - [ ] Transition cues detection
  - [ ] Scene-aware prompting
- [ ] Length control
  - [ ] `_validate_narration_length()`
  - [ ] Hard limit enforcement

### Writer Batch (1 day)
- [ ] `_run_batch_narration_writer()`
- [ ] Validation logic
- [ ] Auto-retry missing frames

### Settings & UI (1.5 days)
- [ ] Backend settings
  - [ ] `writer_batch_size` field
  - [ ] API endpoints
- [ ] Frontend UI
  - [ ] `BatchSizeSelector` component
  - [ ] Ribbon integration
  - [ ] Remove old frame settings

### Testing (1 day)
- [ ] End-to-end test 100 frames
- [ ] Quality validation
- [ ] Performance benchmarks

**Total: ~7 days**

---

## 🚀 Migration Strategy

### Phase 1: Backend Foundation (Days 1-2)
1. Implement vision streaming
2. Implement RAG save/query
3. Test với 20 frames

### Phase 2: Quality Layer (Days 3-4)
1. Character reference lock
2. Chapter outline
3. Validation logic
4. Test quality improvements

### Phase 3: Writer Batch (Day 5)
1. Batch writer implementation
2. Integration với quality layer
3. Test với 50 frames

### Phase 4: UI & Settings (Days 6-7)
1. Settings API
2. BatchSizeSelector component
3. Integration testing
4. Bug fixes

---

## ⚠️ Risks & Mitigation

### Risk 1: Quality regression
**Mitigation**: 
- Extensive validation
- A/B testing với hiện tại
- Rollback plan

### Risk 2: Model không handle batch lớn
**Mitigation**:
- Start với 25 frames (safe)
- Gradual increase to 50/75/100
- Warning cho batch size lớn

### Risk 3: Token cost tăng
**Mitigation**:
- Batch giảm overhead
- Ít lần gọi hơn
- Tổng cost vẫn thấp hơn

### Risk 4: Implementation complexity
**Mitigation**:
- Phân chia thành phases nhỏ
- Test từng phase riêng
- Incremental rollout

---

## 🎯 Success Metrics

### Performance
- ✅ 100 frames: 30 phút → 1.6 phút (19x)
- ✅ Vision: 50x nhanh hơn
- ✅ Writer: 5x nhanh hơn

### Quality
- ✅ Character naming: 95%+ consistent
- ✅ Frame coherence: 90%+ smooth transitions
- ✅ Length: 95%+ trong giới hạn
- ✅ Text coverage: 98%+ không mất text

### UX
- ✅ UI đơn giản (dropdown ngay trên button)
- ✅ Linh hoạt (4 mốc batch size)
- ✅ Progress realtime
- ✅ Settings persistent

---

## 💡 Recommendation

**NÊN TRIỂN KHAI** vì:

1. **Tốc độ**: Cải thiện 19x là rất lớn
2. **Chất lượng**: Giải quyết 3 vấn đề chính:
   - Character naming consistency
   - Frame coherence
   - Verbosity control
3. **UX**: Đơn giản, dễ dùng
4. **Risk**: Có thể kiểm soát được

**Bắt đầu với**: Phase 1 (Backend Foundation) để verify concept trước khi đầu tư full.

---

## 📞 Next Steps

Bạn muốn:
1. **Bắt đầu implement Phase 1** (Vision streaming + RAG)?
2. **Tạo prototype nhỏ** để test quality improvements trước?
3. **Review thiết kế thêm** về phần nào?

Tôi sẵn sàng bắt đầu khi bạn xác nhận! 🚀
