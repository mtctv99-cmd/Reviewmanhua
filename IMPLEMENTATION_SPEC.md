# Implementation Spec: Batch Processing System

## Project Information
- **Project**: MK Studio Batch Processing System
- **Start Date**: 2026-05-04
- **Estimated Duration**: 7 days
- **Status**: Planning → Implementation

---

## Phase 1: Backend Foundation (Days 1-2)

### Task 1.1: Vision Streaming Concurrent
**File**: `app_backend/services/story_agent/_vision.py`

**Deliverables**:
```python
async def _process_vision_chunk_with_retry(
    self,
    *,
    chunk: list[dict],  # 5 frames
    story_runtime: dict,
    registry: dict,
    working_state: dict,
    max_retries: int = 3,
) -> list[dict]:
    """
    Process 5 frames with auto-retry.
    Returns: List of vision results
    """
    pass

def _parse_vision_result(
    self,
    raw_data: dict,
    frame_index: int,
    registry: dict,
) -> tuple[dict, list[dict], dict]:
    """
    Parse vision JSON from model.
    Returns: (page_visual_reading, classified_blocks, evidence_packet)
    """
    pass
```

**Acceptance Criteria**:
- [ ] Xử lý được 5 ảnh cùng lúc
- [ ] Auto-retry tối đa 3 lần nếu lỗi
- [ ] Parse đúng schema từ model
- [ ] Handle missing frames trong response
- [ ] Test với 20 frames (4 chunks)

**Test Command**:
```bash
python -m pytest tests/test_vision_batch.py -v
```

---

### Task 1.2: Vision Streaming Orchestrator
**File**: `app_backend/services/story_agent_runtime.py`

**Deliverables**:
```python
async def _run_vision_phase_streaming(
    self,
    *,
    rows: list,
    story_runtime: dict,
    registry: dict,
    working_state: dict,
    progress_callback=None,
) -> list[dict]:
    """
    Gửi tất cả chunks liên tục với delay 500ms.
    Returns: List of all vision results sorted by frame_index
    """
    pass
```

**Acceptance Criteria**:
- [ ] Chia frames thành chunks 5
- [ ] Gửi liên tục với delay 500ms
- [ ] Không chờ, xử lý song song
- [ ] Progress callback mỗi chunk
- [ ] Handle errors gracefully
- [ ] Test với 100 frames (20 chunks)

**Test Command**:
```bash
python -m pytest tests/test_vision_streaming.py -v
```

---

### Task 1.3: RAG Integration
**File**: `app_backend/services/story_agent/_memory.py`

**Deliverables**:
```python
def _save_vision_to_rag(
    self,
    *,
    story_id: str,
    frame_index: int,
    vision_data: dict,
) -> None:
    """Save single vision result to RAG."""
    pass

async def _save_all_vision_to_rag(
    self,
    *,
    story_id: str,
    vision_results: list[dict],
    progress_callback=None,
) -> None:
    """Save all vision results to RAG."""
    pass

def _retrieve_memory(
    self,
    *,
    story_id: str,
    query_text: str,
    stage: str = "",
    frame_index: int | None = None,
    active_char_ids: list[str] | None = None,
    include_frame_vision: bool = False,  # ← NEW
) -> list[dict[str, Any]]:
    """Retrieve memory with optional frame_vision docs."""
    pass
```

**Acceptance Criteria**:
- [ ] Lưu được doc_type="frame_vision"
- [ ] Embed với vector model
- [ ] Query được frame_vision docs
- [ ] Cleanup old docs khi re-run
- [ ] Test với 100 frames

**Test Command**:
```bash
python -m pytest tests/test_rag_integration.py -v
```

---

## Phase 2: Quality Layer (Days 3-4)

### Task 2.1: Character Reference Lock
**File**: `app_backend/services/story_agent/_state.py`

**Deliverables**:
```python
def _default_working_state() -> dict[str, Any]:
    return {
        ...
        "character_reference_lock": {},  # ← NEW
        ...
    }

def _build_chapter_reference_lock(
    self,
    vision_results: list[dict],
    registry: dict,
) -> dict[str, dict]:
    """
    Build chapter-level character reference lock.
    Returns: {
        "char_1": {
            "first_reference": "người đàn ông áo đen",
            "short_reference": "anh ta",
            "forbidden_refs": ["hắn ta", "lão ta"],
            "locked_at_frame": 0,
        }
    }
    """
    pass
```

**Acceptance Criteria**:
- [ ] Detect characters từ vision results
- [ ] Generate first_reference
- [ ] Generate short_reference
- [ ] Generate forbidden_refs
- [ ] Test với 50 frames

**Test Command**:
```bash
python -m pytest tests/test_character_lock.py -v
```

---

### Task 2.2: Chapter Outline
**File**: `app_backend/services/story_agent_runtime.py`

**Deliverables**:
```python
def _build_chapter_outline(
    self,
    vision_results: list[dict],
) -> dict:
    """
    Build chapter outline from vision results.
    Returns: {
        "total_frames": 100,
        "total_scenes": 5,
        "scenes": [
            {
                "start_frame": 0,
                "end_frame": 20,
                "setting": "phòng khách",
                "characters": ["char_1", "char_2"],
                "key_events": [...],
            }
        ]
    }
    """
    pass

def _get_scene_index(
    self,
    frame_index: int,
    chapter_outline: dict,
) -> int:
    """Get scene index for frame."""
    pass

def _is_scene_start(
    self,
    frame_index: int,
    chapter_outline: dict,
) -> bool:
    """Check if frame is scene start."""
    pass
```

**Acceptance Criteria**:
- [ ] Detect scene changes (setting thay đổi)
- [ ] Group frames into scenes
- [ ] Extract key events per scene
- [ ] Test với 100 frames

**Test Command**:
```bash
python -m pytest tests/test_chapter_outline.py -v
```

---

### Task 2.3: Validation Logic
**File**: `app_backend/services/story_agent/_narration.py`

**Deliverables**:
```python
def _validate_character_reference_consistency(
    self,
    narration_text: str,
    character_reference_lock: dict,
    frame_index: int,
) -> list[str]:
    """Validate character references theo lock."""
    pass

def _validate_narration_length(
    self,
    narration_text: str,
    max_chars: int,
    required_texts: list[str],
) -> list[str]:
    """Validate độ dài narration."""
    pass
```

**Acceptance Criteria**:
- [ ] Detect forbidden refs
- [ ] Detect inconsistent naming
- [ ] Detect too long narration
- [ ] Return clear error messages
- [ ] Test với 50 samples

**Test Command**:
```bash
python -m pytest tests/test_validation.py -v
```

---

## Phase 3: Writer Batch (Day 5)

### Task 3.1: Batch Narration Writer
**File**: `app_backend/services/story_agent/_narration.py`

**Deliverables**:
```python
def _run_batch_narration_writer(
    self,
    *,
    frames_data: list[dict],
    chapter_rag: list[dict],
    chapter_outline: dict,
    chapter_reference_lock: dict,
    batch_size: int,
    story_name: str,
    story_context: dict,
    project_context: dict,
    identity_sheet: dict,
    working_state: dict,
) -> dict[str, Any]:
    """
    Write narration for N frames at once.
    Returns: {
        "results": [...],
        "missing_frames": [...],
    }
    """
    pass
```

**Acceptance Criteria**:
- [ ] Handle 25/50/75/100 frames
- [ ] Include quality rules in prompt
- [ ] Validate all results
- [ ] Detect missing frames
- [ ] Test với 50 frames

**Test Command**:
```bash
python -m pytest tests/test_batch_writer.py -v
```

---

### Task 3.2: Writer Phase Integration
**File**: `app_backend/services/story_agent_runtime.py`

**Deliverables**:
```python
async def _run_writer_phase_batch(
    self,
    *,
    vision_results: list[dict],
    story_runtime: dict,
    registry: dict,
    project_context: dict,
    working_state: dict,
    progress_callback=None,
) -> list[dict]:
    """
    Writer phase với dynamic batch size.
    Returns: List of writer results
    """
    pass
```

**Acceptance Criteria**:
- [ ] Read batch_size từ settings
- [ ] Chia thành chunks theo batch_size
- [ ] Query RAG cho mỗi chunk
- [ ] Build chapter outline
- [ ] Build character lock
- [ ] Auto-retry missing frames
- [ ] Test với 100 frames

**Test Command**:
```bash
python -m pytest tests/test_writer_phase.py -v
```

---

## Phase 4: Settings & UI (Days 6-7)

### Task 4.1: Backend Settings
**File**: `app_backend/core/settings.py`

**Deliverables**:
```python
@staticmethod
def _default_ai_settings() -> dict:
    return {
        ...
        "writer_batch_size": 25,  # ← NEW
        # Remove: "frames_per_request": 1,
        ...
    }

@staticmethod
def get_writer_batch_size() -> int:
    """Get writer batch size (25/50/75/100)."""
    pass

@staticmethod
def set_writer_batch_size(size: int):
    """Set writer batch size."""
    pass
```

**File**: `app_backend/api/routes/settings.py`

**Deliverables**:
```python
@router.get("/writer-batch-size")
async def get_writer_batch_size():
    """Get current writer batch size."""
    pass

@router.post("/writer-batch-size")
async def set_writer_batch_size(request: Request):
    """Set writer batch size."""
    pass
```

**Acceptance Criteria**:
- [ ] Default 25 frames
- [ ] Validate 25/50/75/100
- [ ] API GET/POST working
- [ ] Settings persistent
- [ ] Test API endpoints

**Test Command**:
```bash
python -m pytest tests/test_settings_api.py -v
```

---

### Task 4.2: Frontend BatchSizeSelector
**File**: `app_desktop/src/features/editor/BatchSizeSelector.tsx`

**Deliverables**:
```tsx
export function BatchSizeSelector({
  currentSize,
  onSelect,
  disabled,
}: BatchSizeSelectorProps) {
  // Dropdown với 4 options: 25/50/75/100
  // Hiển thị description cho mỗi option
  // Warning cho batch size lớn
}
```

**File**: `app_desktop/src/features/editor/BatchSizeSelector.css`

**Acceptance Criteria**:
- [ ] Dropdown UI hoạt động
- [ ] 4 options: 25/50/75/100
- [ ] Description rõ ràng
- [ ] Warning cho 75/100
- [ ] Responsive design
- [ ] Test UI manually

---

### Task 4.3: Ribbon Integration
**File**: `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`

**Deliverables**:
```tsx
// Load batch size on mount
useEffect(() => {
  fetchJson<{ batch_size: number }>("/settings/writer-batch-size")
    .then((res) => {
      if (res.ok && res.data) {
        setWriterBatchSize(res.data.batch_size);
      }
    });
}, []);

// Save batch size on change
const handleBatchSizeChange = async (size: 25 | 50 | 75 | 100) => {
  const res = await fetchJson("/settings/writer-batch-size", {
    method: "POST",
    body: JSON.stringify({ batch_size: size }),
  });
  if (res.ok) {
    setWriterBatchSize(size);
    showToast(`Đã đặt batch size: ${size} frames`, "success");
  }
};

// Render in ribbon
<BatchSizeSelector
  currentSize={writerBatchSize}
  onSelect={handleBatchSizeChange}
  disabled={generatorBusy}
/>
```

**Acceptance Criteria**:
- [ ] Load batch size on mount
- [ ] Save on change
- [ ] Toast notification
- [ ] Disable khi busy
- [ ] Test UI flow

---

### Task 4.4: Remove Old Settings
**File**: `app_desktop/src/pages/editor/EditorAISettingsModal.tsx`

**Deliverables**:
- Remove old frame settings fields
- Keep: provider, models, memory RAG, reviewer chars

**Acceptance Criteria**:
- [ ] No frame settings in modal
- [ ] All other settings working
- [ ] Test save/load

---

## Phase 5: Integration & Testing (Day 7)

### Task 5.1: End-to-End Test
**File**: `tests/test_batch_e2e.py`

**Test Cases**:
```python
def test_batch_100_frames_full_flow():
    """Test full flow: vision → RAG → writer với 100 frames."""
    pass

def test_batch_quality_character_naming():
    """Test character naming consistency."""
    pass

def test_batch_quality_coherence():
    """Test frame coherence với transitions."""
    pass

def test_batch_quality_length():
    """Test narration length control."""
    pass

def test_batch_different_sizes():
    """Test với 25/50/75/100 frames."""
    pass
```

**Acceptance Criteria**:
- [ ] All tests pass
- [ ] Performance < 2 phút cho 100 frames
- [ ] Quality metrics đạt target
- [ ] No memory leaks
- [ ] No crashes

---

### Task 5.2: Performance Benchmarks
**File**: `tests/benchmark_batch.py`

**Metrics**:
```python
def benchmark_vision_streaming():
    """Benchmark vision phase."""
    # Target: 100 frames < 30s
    pass

def benchmark_rag_save():
    """Benchmark RAG save."""
    # Target: 100 frames < 5s
    pass

def benchmark_writer_batch():
    """Benchmark writer phase."""
    # Target: 100 frames < 60s (batch_size=50)
    pass

def benchmark_full_pipeline():
    """Benchmark full pipeline."""
    # Target: 100 frames < 2 phút
    pass
```

**Acceptance Criteria**:
- [ ] Vision: < 30s cho 100 frames
- [ ] RAG: < 5s cho 100 frames
- [ ] Writer: < 60s cho 100 frames (batch_size=50)
- [ ] Total: < 2 phút cho 100 frames

---

### Task 5.3: Quality Validation
**File**: `tests/validate_quality.py`

**Metrics**:
```python
def validate_character_naming_consistency():
    """Validate character naming across 100 frames."""
    # Target: 95%+ consistent
    pass

def validate_frame_coherence():
    """Validate transitions between frames."""
    # Target: 90%+ smooth
    pass

def validate_narration_length():
    """Validate narration length."""
    # Target: 95%+ trong giới hạn
    pass

def validate_text_coverage():
    """Validate OCR text coverage."""
    # Target: 98%+ không mất text
    pass
```

**Acceptance Criteria**:
- [ ] Character naming: 95%+ consistent
- [ ] Coherence: 90%+ smooth
- [ ] Length: 95%+ trong giới hạn
- [ ] Text coverage: 98%+

---

## Success Criteria

### Performance
- ✅ 100 frames: < 2 phút (target: 1.6 phút)
- ✅ Vision: < 30s
- ✅ Writer: < 60s (batch_size=50)

### Quality
- ✅ Character naming: 95%+ consistent
- ✅ Coherence: 90%+ smooth
- ✅ Length: 95%+ trong giới hạn
- ✅ Text coverage: 98%+

### Stability
- ✅ No crashes trong 10 runs
- ✅ No memory leaks
- ✅ Error rate < 1%

---

## Rollback Plan

Nếu có vấn đề nghiêm trọng:

1. **Revert code** về commit trước khi bắt đầu
2. **Restore settings.json** backup
3. **Clear RAG database** nếu cần
4. **Notify user** về rollback

---

## Daily Checklist

### Day 1
- [ ] Task 1.1: Vision chunk processor
- [ ] Task 1.2: Vision streaming orchestrator
- [ ] Test với 20 frames

### Day 2
- [ ] Task 1.3: RAG integration
- [ ] Test với 100 frames
- [ ] Performance check

### Day 3
- [ ] Task 2.1: Character reference lock
- [ ] Task 2.2: Chapter outline
- [ ] Test quality improvements

### Day 4
- [ ] Task 2.3: Validation logic
- [ ] Integration test quality layer
- [ ] Fix bugs

### Day 5
- [ ] Task 3.1: Batch narration writer
- [ ] Task 3.2: Writer phase integration
- [ ] Test với 50 frames

### Day 6
- [ ] Task 4.1: Backend settings
- [ ] Task 4.2: Frontend BatchSizeSelector
- [ ] Task 4.3: Ribbon integration

### Day 7
- [ ] Task 4.4: Remove old settings
- [ ] Task 5.1: E2E test
- [ ] Task 5.2: Performance benchmarks
- [ ] Task 5.3: Quality validation
- [ ] Final review

---

## Notes

- Commit sau mỗi task hoàn thành
- Test trước khi chuyển task tiếp theo
- Document issues trong ISSUES.md
- Update progress trong PROGRESS.md
