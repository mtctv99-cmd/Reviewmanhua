# Batch Processing Fix Plan

**Date**: 2026-05-04  
**Issues**: Backend crash + Single frame processing thay vì batch

---

## Vấn đề phát hiện

### 1. Backend crash sau khi POST /pipeline/run-batch
- **Symptom**: Backend im lặng hoàn toàn sau khi nhận request
- **Root cause**: Timeout 60s quá ngắn cho batch 25 frames
- **Evidence**: 
  ```
  backend_stdout INFO: 127.0.0.1:59611 - "POST /pipeline/run-batch HTTP/1.1" 200 OK
  [sau đó không có log nào]
  renderer_console_message: "Không kết nối được tới backend"
  ```

### 2. run_batch() xử lý từng frame thay vì batch
- **Symptom**: "bước writer là 25 frame nhưng nó final từng frame"
- **Root cause**: `run_batch()` loop qua từng frame với `_process_single_frame_with_retry()`
- **Evidence**: `story_agent_runtime.py:886-901`
  ```python
  for row_index in range(max(0, start_frame_index), total):
      result = self._process_single_frame_with_retry(  # ❌ Single frame!
  ```

---

## Giải pháp

### Fix 1: Tăng timeout cho batch requests

**File**: `app_backend/adapters/ai/openai_compatible_adapter.py:416`

**Change**:
```python
# Before
timeout_sec: int = 60,

# After  
timeout_sec: int = 300,  # 5 minutes for batch processing
```

**Rationale**: 
- Batch 25 frames cần ~2-3 phút để AI xử lý
- Batch 50 frames cần ~4-5 phút
- 300s (5 phút) là an toàn cho batch size lớn nhất (100 frames)

### Fix 2: Refactor run_batch() để dùng batch writer

**File**: `app_backend/services/story_agent_runtime.py:853-997`

**Current flow**:
```
run_batch()
  ↓
  for each frame:
    _process_single_frame_with_retry()  # ❌ Single frame
      ↓
      Vision phase (1 frame)
      ↓
      Writer phase (1 frame)
```

**Target flow**:
```
run_batch()
  ↓
  Vision phase: _run_vision_phase_streaming()  # ✅ All frames concurrent
    ↓
  Writer phase: _run_writer_phase_batch()      # ✅ Batch processing
    ↓
    Split into batches (25/50/75/100)
    ↓
    For each batch:
      _run_batch_narration_writer()
```

**Implementation**:
```python
def run_batch(
    self,
    *,
    force: bool = False,
    progress_callback=None,
    start_frame_index: int = 0,
    cancel_check=None,
) -> dict[str, Any]:
    rows = self.project_manager.get_project_data()
    total = len(rows)
    story_runtime = self._ensure_story_binding()
    
    # Character registry
    registry = self._ensure_character_registry(...)
    
    project_context = self._load_project_run_context(story_runtime)
    working_state = self._load_working_state()
    
    # Filter frames to process
    frames_to_process = []
    for row_index in range(max(0, start_frame_index), total):
        if callable(cancel_check) and cancel_check():
            break
        
        row = rows[row_index]
        frame_id = self._compute_frame_id(row_index, row)
        
        # Skip if already processed and not force
        if not force:
            cached = self._get_idempotency_hit(frame_id, row)
            if cached:
                continue
        
        frames_to_process.append({
            'row_index': row_index,
            'row': row,
            'frame_id': frame_id,
        })
    
    if not frames_to_process:
        return {
            "status": "completed",
            "error": "",
            "results": [],
            "summary": {"total": 0, "completed": 0, "skipped": total},
        }
    
    try:
        # Phase 1: Vision analysis (streaming concurrent)
        vision_results = asyncio.run(
            self._run_vision_phase_streaming(
                frames_data=frames_to_process,
                story_runtime=story_runtime,
                progress_callback=progress_callback,
            )
        )
        
        # Phase 2: Batch narration writer
        writer_results = asyncio.run(
            self._run_writer_phase_batch(
                vision_results=vision_results,
                story_runtime=story_runtime,
                registry=registry,
                project_context=project_context,
                working_state=working_state,
                progress_callback=progress_callback,
            )
        )
        
        # Save results to project
        for result in writer_results:
            frame_index = result.get('frame_index')
            row = rows[frame_index]
            frame_id = self._compute_frame_id(frame_index, row)
            
            self._save_frame_result(
                frame_id=frame_id,
                frame_index=frame_index,
                result=result,
            )
        
        # Finalize
        self._finalize_chapter_script(working_state)
        
        return {
            "status": "completed",
            "error": "",
            "results": writer_results,
            "summary": {
                "total": len(frames_to_process),
                "completed": len(writer_results),
                "failed": 0,
                "skipped": total - len(frames_to_process),
            },
        }
        
    except Exception as e:
        self.logger.error(f"run_batch:failed error={e}")
        return {
            "status": "failed",
            "error": str(e),
            "results": [],
            "summary": {"total": len(frames_to_process), "failed": 1},
        }
```

---

## Testing Plan

### 1. Test timeout fix
- Chạy batch 25 frames
- Verify backend không crash
- Check logs có response từ AI

### 2. Test batch writer
- Chạy batch 25 frames
- Verify chỉ gọi AI 1 lần (không phải 25 lần)
- Check output có đủ 25 narration_text

### 3. Test error handling
- Simulate AI timeout
- Verify retry logic hoạt động
- Check batch size reduction

---

## Risks

1. **Breaking change**: `run_batch()` behavior thay đổi hoàn toàn
2. **Idempotency**: Cần đảm bảo cache/skip logic vẫn hoạt động
3. **Progress reporting**: Cần update progress callback format

---

## Rollback Plan

Nếu có vấn đề:
1. Revert timeout về 60s
2. Revert `run_batch()` về single frame loop
3. Keep batch writer code (không ảnh hưởng)

---

**End of Plan**
