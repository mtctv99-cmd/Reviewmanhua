# Resume/Checkpoint Support Analysis

**Date**: 2026-05-04  
**Issue**: Pipeline không hỗ trợ resume từ điểm dừng khi fail giữa chừng

---

## Vấn đề hiện tại

### Scenario 1: Vision phase fail ở 50%
```
User chạy batch 100 frames
→ Vision phase xử lý 50/100 frames (50%)
→ Crash/timeout/error
→ User nhấn "Chạy hàng loạt" lại
→ ❌ Vision phase chạy lại từ đầu (0/100)
→ Mất công xử lý 50 frames đã có kết quả
```

### Scenario 2: Writer phase fail ở 75%
```
User chạy batch 100 frames
→ Vision phase hoàn thành 100/100 frames ✅
→ Writer phase xử lý 75/100 frames (75%)
→ Crash/timeout/error
→ User nhấn "Chạy hàng loạt" lại
→ ❌ Vision phase chạy lại 100 frames (không cần thiết)
→ ❌ Writer phase chạy lại từ đầu (0/100)
→ Mất công xử lý 75 frames đã có narration
```

---

## Root Cause Analysis

### 1. Vision Phase (`_run_vision_phase_streaming`)

**Current code** (`story_agent_runtime.py:1047-1160`):
```python
async def _run_vision_phase_streaming(self, *, rows: list, ...):
    # Prepare all frames
    frames_data = []
    for row_index, row in enumerate(rows):
        image_path = row[0] if len(row) > 0 else None
        if not image_path:
            continue
        frames_data.append({  # ❌ Không check frame đã có vision result
            'frame_index': row_index,
            'image_path': image_path,
            ...
        })
```

**Problem**: Không có logic skip frames đã có vision result trong RAG.

---

### 2. Writer Phase (`_run_writer_phase_batch`)

**Current code** (`story_agent_runtime.py:1323-1450`):
```python
async def _run_writer_phase_batch(self, *, vision_results: list[dict], ...):
    # Split into batches
    batches = [
        vision_results[i:i + batch_size]
        for i in range(0, len(vision_results), batch_size)
    ]
    
    # Process each batch
    for batch_index, batch_frames in enumerate(batches):
        # ❌ Không check frame đã có narration_text
        frames_data = []
        for vision_result in batch_frames:
            frames_data.append({...})
```

**Problem**: Không có logic skip frames đã có `narration_text` trong project data.

---

### 3. run_batch() Entry Point

**Current code** (`story_agent_runtime.py:878-1000`):
```python
def run_batch(self, *, force: bool = False, start_frame_index: int = 0, ...):
    rows = self.project_manager.get_project_data()
    
    # Filter frames to process
    rows_to_process = rows[max(0, start_frame_index):]  # ✅ Có start_frame_index
    
    # Phase 1: Vision
    vision_results = asyncio.run(
        self._run_vision_phase_streaming(
            rows=rows_to_process,  # ❌ Nhưng không skip frames đã có vision
            ...
        )
    )
    
    # Phase 2: Writer
    writer_results = asyncio.run(
        self._run_writer_phase_batch(
            vision_results=vision_results,  # ❌ Không skip frames đã có narration
            ...
        )
    )
```

**Problem**: 
- `start_frame_index` chỉ skip frames ở đầu, không phải frames đã xử lý
- `force=False` không được dùng để skip frames đã có kết quả

---

## Giải pháp đề xuất

### Solution 1: Smart Resume với Checkpoint Detection

#### 1.1 Vision Phase Resume

**Logic**:
```python
async def _run_vision_phase_streaming(self, *, rows: list, force: bool = False, ...):
    frames_data = []
    for row_index, row in enumerate(rows):
        image_path = row[0] if len(row) > 0 else None
        if not image_path:
            continue
        
        # ✅ Check if frame already has vision result in RAG
        if not force:
            frame_id = self._compute_frame_id(row_index, row)
            has_vision = self._check_frame_has_vision_in_rag(
                story_id=story_runtime.get('story_id', ''),
                frame_id=frame_id,
            )
            if has_vision:
                self.logger.info(f"vision:skip frame={row_index} reason=already_processed")
                continue
        
        frames_data.append({
            'frame_index': row_index,
            'image_path': image_path,
            ...
        })
```

**New helper method**:
```python
def _check_frame_has_vision_in_rag(self, story_id: str, frame_id: str) -> bool:
    """Check if frame already has vision result saved in RAG."""
    if not story_id or not hasattr(self, 'story_context'):
        return False
    
    try:
        # Query RAG for frame_vision doc
        docs = self.story_context.retrieve_story_context(
            query_text="",
            query_embedding=None,
            story_id=story_id,
            top_k=1,
            allowed_doc_types=('frame_vision',),
            metadata_filter={'frame_id': frame_id},
        )
        return len(docs) > 0
    except Exception as e:
        self.logger.warning(f"check_vision_in_rag:failed error={e}")
        return False
```

**Impact**:
- ✅ Vision phase tự động skip frames đã có vision result
- ✅ Chỉ xử lý frames chưa có kết quả
- ✅ Resume từ điểm dừng khi fail

---

#### 1.2 Writer Phase Resume

**Logic**:
```python
async def _run_writer_phase_batch(self, *, vision_results: list[dict], force: bool = False, ...):
    # ✅ Filter out frames already have narration_text
    frames_to_write = []
    for vision_result in vision_results:
        frame_index = vision_result.get('frame_index', 0)
        
        if not force:
            # Check if frame already has narration_text in project
            row = self.project_manager.get_project_data()[frame_index]
            narration_text = row[1] if len(row) > 1 else ""
            
            if narration_text and narration_text.strip():
                self.logger.info(f"writer:skip frame={frame_index} reason=already_has_text")
                continue
        
        frames_to_write.append(vision_result)
    
    if not frames_to_write:
        self.logger.info("writer_phase_batch:all_frames_already_processed")
        return []
    
    # Split into batches
    batches = [
        frames_to_write[i:i + batch_size]
        for i in range(0, len(frames_to_write), batch_size)
    ]
    
    # ... rest of code
```

**Impact**:
- ✅ Writer phase tự động skip frames đã có narration_text
- ✅ Chỉ xử lý frames chưa có text
- ✅ Resume từ điểm dừng khi fail

---

#### 1.3 Update run_batch() để pass force parameter

**Current**:
```python
def run_batch(self, *, force: bool = False, ...):
    vision_results = asyncio.run(
        self._run_vision_phase_streaming(
            rows=rows_to_process,
            # ❌ Không pass force parameter
            ...
        )
    )
```

**Fixed**:
```python
def run_batch(self, *, force: bool = False, ...):
    vision_results = asyncio.run(
        self._run_vision_phase_streaming(
            rows=rows_to_process,
            force=force,  # ✅ Pass force parameter
            ...
        )
    )
    
    writer_results = asyncio.run(
        self._run_writer_phase_batch(
            vision_results=vision_results,
            force=force,  # ✅ Pass force parameter
            ...
        )
    )
```

---

### Solution 2: Progress Persistence (Optional Enhancement)

**Idea**: Save progress state to disk để survive app restart.

**Implementation**:
```python
# Save progress after each phase
def _save_pipeline_progress(self, phase: str, completed_frames: list[int]):
    """Save pipeline progress to disk."""
    progress_file = self.project_manager.project_dir / '.pipeline_progress.json'
    progress = {
        'phase': phase,
        'completed_frames': completed_frames,
        'timestamp': datetime.now().isoformat(),
    }
    with open(progress_file, 'w') as f:
        json.dump(progress, f)

def _load_pipeline_progress(self) -> dict | None:
    """Load pipeline progress from disk."""
    progress_file = self.project_manager.project_dir / '.pipeline_progress.json'
    if not progress_file.exists():
        return None
    try:
        with open(progress_file, 'r') as f:
            return json.load(f)
    except Exception:
        return None
```

**Usage**:
```python
def run_batch(self, *, force: bool = False, ...):
    # Load previous progress
    if not force:
        progress = self._load_pipeline_progress()
        if progress:
            self.logger.info(f"resume:found_progress phase={progress['phase']}")
    
    # Phase 1: Vision
    vision_results = asyncio.run(...)
    self._save_pipeline_progress('vision_complete', [r['frame_index'] for r in vision_results])
    
    # Phase 2: Writer
    writer_results = asyncio.run(...)
    self._save_pipeline_progress('writer_complete', [r['frame_index'] for r in writer_results])
```

**Impact**:
- ✅ Survive app restart
- ✅ User có thể thấy progress từ lần chạy trước
- ⚠️ Cần cleanup progress file khi hoàn thành

---

## Implementation Priority

### Priority 1: Smart Resume (High Impact, Medium Effort)
- ✅ Implement vision phase skip logic
- ✅ Implement writer phase skip logic
- ✅ Pass force parameter through pipeline
- ✅ Add logging để user biết frames nào được skip

**Estimated Time**: 2-3 hours

**Files to modify**:
- `app_backend/services/story_agent_runtime.py`
  - `_run_vision_phase_streaming()` - Add skip logic
  - `_run_writer_phase_batch()` - Add skip logic
  - `_check_frame_has_vision_in_rag()` - New helper method
  - `run_batch()` - Pass force parameter

**Testing**:
1. Chạy batch 50 frames
2. Kill process ở 50%
3. Chạy lại → Verify chỉ xử lý 25 frames còn lại

---

### Priority 2: Progress Persistence (Medium Impact, Low Effort)
- ✅ Save progress to `.pipeline_progress.json`
- ✅ Load progress on resume
- ✅ Cleanup progress file on completion

**Estimated Time**: 1 hour

**Files to modify**:
- `app_backend/services/story_agent_runtime.py`
  - `_save_pipeline_progress()` - New method
  - `_load_pipeline_progress()` - New method
  - `run_batch()` - Save/load progress

---

## User Experience Improvements

### Before (Current)
```
User: Chạy batch 100 frames
→ Vision 50% → Crash
User: Chạy lại
→ ❌ Vision chạy lại từ đầu (mất 50 frames đã xử lý)
→ ❌ Mất thời gian và tiền AI API
```

### After (With Smart Resume)
```
User: Chạy batch 100 frames
→ Vision 50% → Crash
User: Chạy lại
→ ✅ Vision skip 50 frames đã có kết quả
→ ✅ Chỉ xử lý 50 frames còn lại
→ ✅ Tiết kiệm thời gian và tiền
```

### UI Enhancement (Optional)
```
Khi user nhấn "Chạy hàng loạt":
- Detect frames đã có vision/narration
- Show dialog:
  "Phát hiện 50/100 frames đã xử lý.
   □ Chạy tiếp từ frame 51 (khuyến nghị)
   □ Chạy lại toàn bộ (force)"
```

---

## Risks & Mitigation

### Risk 1: RAG query performance
**Mitigation**: Cache vision check results trong memory

### Risk 2: Stale vision results
**Mitigation**: Add timestamp check, skip nếu > 24h

### Risk 3: Partial batch results
**Mitigation**: Writer phase vẫn cần full vision results để build chapter outline

---

## Recommendation

**Implement Priority 1 (Smart Resume) ngay**:
- High impact: Tiết kiệm thời gian và tiền khi fail
- Medium effort: ~2-3 hours
- Low risk: Logic đơn giản, dễ test

**Priority 2 có thể skip** vì:
- Smart Resume đã đủ cho hầu hết use cases
- Progress persistence chỉ cần khi app restart (ít xảy ra)

---

**End of Analysis**
