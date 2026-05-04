# Spec Review: Những điểm cần xác nhận

## 1. Timeline Assessment

### Hiện tại: 7 ngày
```
Day 1-2: Backend Foundation (Vision + RAG)
Day 3-4: Quality Layer (Character lock + Outline + Validation)
Day 5:   Writer Batch
Day 6-7: Settings + UI + Testing
```

### ⚠️ Concerns:

**Day 1-2 có thể quá tải:**
- Vision streaming concurrent là logic phức tạp
- RAG integration cần test kỹ
- Async/await error handling
- **Đề xuất**: Tách thành 3 ngày thay vì 2

**Day 3-4 Quality Layer:**
- Character reference lock cần logic phức tạp
- Chapter outline cần scene detection
- Validation rules nhiều edge cases
- **Đề xuất**: OK, nhưng cần focus vào core logic trước

**Day 5 Writer Batch:**
- Batch writer là core nhất
- Cần integrate tất cả quality enhancements
- **Đề xuất**: Có thể cần thêm 0.5 ngày buffer

**Day 6-7 UI + Testing:**
- Frontend tương đối đơn giản
- Testing có thể mất nhiều thời gian hơn dự kiến
- **Đề xuất**: OK nếu backend đã stable

### 💡 Revised Timeline: 8-9 ngày
```
Day 1-3: Backend Foundation (thêm 1 ngày)
Day 4-5: Quality Layer
Day 6:   Writer Batch
Day 7:   Settings + UI
Day 8-9: Testing + Bug fixes
```

---

## 2. Task Dependencies

### Critical Path:
```
Vision Streaming (1.1, 1.2)
    ↓
RAG Integration (1.3)
    ↓
Character Lock (2.1) + Chapter Outline (2.2)
    ↓
Validation (2.3)
    ↓
Batch Writer (3.1, 3.2)
    ↓
Settings (4.1) + UI (4.2, 4.3, 4.4)
    ↓
Testing (5.1, 5.2, 5.3)
```

### ⚠️ Bottlenecks:

**Task 1.2 → 1.3:**
- RAG phụ thuộc hoàn toàn vào Vision output
- Nếu Vision schema thay đổi → RAG phải sửa
- **Mitigation**: Define schema contract rõ ràng trước

**Task 2.1, 2.2 → 3.1:**
- Writer batch cần cả character lock + outline
- Nếu 1 trong 2 chưa xong → Writer bị block
- **Mitigation**: Có thể làm song song 2.1 và 2.2

**Task 3.2 → 4.1:**
- Settings cần writer batch hoạt động
- Không thể test UI nếu backend chưa xong
- **Mitigation**: Mock API cho frontend development

---

## 3. Missing Details

### 3.1. Error Handling Strategy

**Hiện tại**: Spec chỉ nói "auto-retry"

**Cần rõ hơn:**
```python
# Vision chunk retry
- Max retries: 3
- Backoff: exponential (1s, 2s, 4s)
- Fallback: Nếu chunk fail → retry từng frame riêng
- Timeout: 30s per chunk

# Writer batch retry
- Max retries: 2
- Backoff: linear (2s, 4s)
- Fallback: Nếu batch fail → chia nhỏ thành 2 batches
- Timeout: 60s per batch

# RAG save retry
- Max retries: 3
- Backoff: none (immediate)
- Fallback: Skip frame nếu fail (log warning)
- Timeout: 5s per frame
```

### 3.2. Schema Contracts

**Cần define trước:**

**Vision Output Schema:**
```typescript
interface VisionResult {
  frame_index: number;
  page_visual_reading: {
    visual_summary: string;
    setting: string;
    mood: string;
    characters_visible: string[];
    focus_point: string;
    visual_only_action: string;
  };
  classified_text_blocks: Array<{
    block_id: string;
    raw_text: string;
    translated_text: string;
    story_role: "dialogue" | "narration" | "thought" | "system" | "sfx";
    speaker_char_id: string;
    importance: "high" | "medium" | "low";
    narrative_weight: number;
    is_story_relevant: boolean;
    keep_as_quote: boolean;
    tts_include: boolean;
  }>;
  evidence_packet: {
    // ... existing fields
  };
}
```

**Writer Output Schema:**
```typescript
interface WriterResult {
  frame_index: number;
  narration_text: string;
  chapter_line: string;
  episodic_fact: string;
  selected_text_extracts: string[];
  used_character_refs: Record<string, string>;
  scene_transition: boolean;
  validation_errors: string[];
}
```

### 3.3. Performance Targets

**Cần cụ thể hơn:**

| Metric | Target | Measurement |
|--------|--------|-------------|
| Vision chunk (5 frames) | < 15s | `time.time()` |
| Vision streaming (100 frames) | < 30s | Total elapsed |
| RAG save (100 frames) | < 5s | Total elapsed |
| Writer batch (50 frames) | < 30s | `time.time()` |
| Full pipeline (100 frames) | < 2 min | End-to-end |
| Memory usage | < 2GB | `psutil.Process().memory_info()` |
| Token usage (100 frames) | < 500k tokens | API response |

### 3.4. Test Data

**Cần chuẩn bị:**
- [ ] 20 frames test set (small)
- [ ] 50 frames test set (medium)
- [ ] 100 frames test set (large)
- [ ] Edge cases:
  - [ ] Frames không có text
  - [ ] Frames có nhiều characters
  - [ ] Scene changes nhiều
  - [ ] Text rất dài
  - [ ] Text rất ngắn

---

## 4. Risk Analysis

### High Risk Items:

**1. Model không trả đủ frames trong batch**
- **Probability**: Medium (30%)
- **Impact**: High (block writer phase)
- **Current Mitigation**: Auto-retry missing frames
- **Additional Mitigation**: 
  - Thêm validation trong prompt
  - Giảm batch size nếu fail nhiều lần
  - Fallback về single-frame writer

**2. Quality regression so với hiện tại**
- **Probability**: Medium (40%)
- **Impact**: High (user không chấp nhận)
- **Current Mitigation**: Validation logic
- **Additional Mitigation**:
  - A/B testing với 10 chapters
  - User acceptance testing
  - Rollback plan rõ ràng

**3. Performance không đạt target**
- **Probability**: Low (20%)
- **Impact**: Medium (vẫn nhanh hơn hiện tại)
- **Current Mitigation**: Benchmarks
- **Additional Mitigation**:
  - Profile code để tìm bottlenecks
  - Optimize hot paths
  - Cache khi có thể

**4. RAG database quá lớn**
- **Probability**: Low (15%)
- **Impact**: Low (chỉ ảnh hưởng disk space)
- **Current Mitigation**: Cleanup old docs
- **Additional Mitigation**:
  - TTL cho frame_vision docs (7 days)
  - Compression cho embeddings
  - Periodic vacuum

### Medium Risk Items:

**5. UI/UX không intuitive**
- **Probability**: Medium (30%)
- **Impact**: Low (dễ fix)
- **Mitigation**: User testing, iterate

**6. Settings migration issues**
- **Probability**: Low (10%)
- **Impact**: Medium (user phải re-config)
- **Mitigation**: Migration script + backup

---

## 5. Testing Strategy Review

### Current Strategy:
- Unit tests cho mỗi component
- Integration tests cho phases
- E2E test cho full pipeline
- Performance benchmarks
- Quality validation

### ⚠️ Missing:

**1. Regression Tests:**
```python
def test_quality_vs_baseline():
    """Compare new system vs current system."""
    baseline_results = load_baseline_results()
    new_results = run_new_system()
    
    assert new_results.character_consistency >= baseline_results.character_consistency
    assert new_results.coherence >= baseline_results.coherence
    assert new_results.text_coverage >= baseline_results.text_coverage
```

**2. Stress Tests:**
```python
def test_large_chapter_500_frames():
    """Test với chapter rất lớn."""
    pass

def test_concurrent_projects():
    """Test nhiều projects chạy đồng thời."""
    pass

def test_memory_leak_long_running():
    """Test memory leak sau 10 batches."""
    pass
```

**3. Edge Case Tests:**
```python
def test_all_frames_no_text():
    """Test chapter không có text nào."""
    pass

def test_single_character_100_frames():
    """Test 1 character xuất hiện suốt."""
    pass

def test_rapid_scene_changes():
    """Test scene đổi mỗi 2-3 frames."""
    pass
```

---

## 6. Documentation Gaps

### Cần thêm:

**1. API Documentation:**
- [ ] `/settings/writer-batch-size` API spec
- [ ] Request/response examples
- [ ] Error codes

**2. User Guide:**
- [ ] Cách chọn batch size phù hợp
- [ ] Khi nào dùng 25 vs 50 vs 100
- [ ] Troubleshooting common issues

**3. Developer Guide:**
- [ ] Architecture diagrams
- [ ] Code flow diagrams
- [ ] How to add new validation rules
- [ ] How to tune performance

---

## 7. Deployment Checklist

### Pre-deployment:
- [ ] Backup current settings.json
- [ ] Backup current database
- [ ] Tag current version in git
- [ ] Document rollback procedure

### Deployment:
- [ ] Run migration script
- [ ] Verify settings migrated correctly
- [ ] Test with 1 small project first
- [ ] Monitor performance metrics
- [ ] Monitor error logs

### Post-deployment:
- [ ] User acceptance testing
- [ ] Collect feedback
- [ ] Monitor for 24 hours
- [ ] Fix critical bugs immediately

---

## 8. Questions for User

### Timeline:
1. **8-9 ngày có OK không?** (thay vì 7 ngày)
2. **Có deadline cứng không?** (nếu có thì cần adjust scope)

### Scope:
3. **Có cần implement tất cả quality enhancements ngay?** 
   - Option A: Full implementation (8-9 ngày)
   - Option B: Core batch first, quality sau (5-6 ngày)

4. **Batch size nào là priority?**
   - Option A: Chỉ 25 và 50 (đơn giản hơn)
   - Option B: Cả 4 mốc 25/50/75/100 (như spec)

### Testing:
5. **Có test data sẵn không?**
   - Cần 20/50/100 frames test sets
   - Nếu chưa có, cần thêm 0.5 ngày để chuẩn bị

6. **Quality baseline là gì?**
   - Cần output hiện tại để so sánh
   - Nếu chưa có, cần chạy baseline trước

### Risk Tolerance:
7. **Chấp nhận quality regression tạm thời không?**
   - Nếu có regression nhỏ, có thể iterate sau?
   - Hay phải perfect ngay từ đầu?

8. **Rollback threshold là gì?**
   - Nếu performance chỉ cải thiện 10x thay vì 19x?
   - Nếu quality giảm 5%?

---

## 9. Recommended Adjustments

### Priority 1: Must Have
✅ Vision streaming concurrent  
✅ RAG integration  
✅ Batch writer (25 và 50 frames)  
✅ Basic validation  
✅ Settings + UI  

### Priority 2: Should Have
⚠️ Character reference lock (quality)  
⚠️ Chapter outline (coherence)  
⚠️ Length validation (verbosity)  
⚠️ Batch size 75 và 100  

### Priority 3: Nice to Have
💡 Advanced validation rules  
💡 Stress tests  
💡 Performance optimization  
💡 Comprehensive docs  

### Suggested Approach:

**Phase 1 (5-6 days): Core Batch System**
- Vision streaming + RAG
- Basic batch writer (25/50 frames)
- Basic validation
- Settings + UI
- Core tests

**Phase 2 (2-3 days): Quality Enhancements**
- Character reference lock
- Chapter outline
- Advanced validation
- Batch size 75/100
- Quality tests

**Total: 7-9 days** (có buffer)

---

## 10. Final Checklist Before Starting

- [ ] User confirms timeline (8-9 ngày OK?)
- [ ] User confirms scope (Full vs Core first?)
- [ ] Test data prepared
- [ ] Baseline results collected
- [ ] Backup created
- [ ] Git branch created
- [ ] Development environment ready
- [ ] All dependencies installed

---

## Recommendation

**Tôi đề xuất:**

1. **Timeline**: 8-9 ngày (thêm buffer)
2. **Approach**: Core first (5-6 days), Quality sau (2-3 days)
3. **Batch sizes**: Start với 25/50, thêm 75/100 sau
4. **Testing**: Focus vào core functionality trước, edge cases sau

**Lý do:**
- Giảm risk bằng cách chia nhỏ
- Có working system sớm hơn
- Dễ rollback nếu có vấn đề
- Có thể ship core trước, iterate quality sau

Bạn đồng ý với approach này không?
