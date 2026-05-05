# Pipeline Optimization Proposal

**Date:** 2026-05-05  
**Current Issues:** State I/O bottleneck, unnecessary sleeps, stale context

---

## 🔴 Critical Issues

### 1. State I/O Storm (100+ load/save per pipeline run)

**Current:**
```python
for future in asyncio.as_completed(vision_tasks):
    chunk_result = await future
    # Update state for each chunk
    for vr in chunk_result:
        self.state_manager.update_frame_phase(vr["frame_index"], "vision", "completed", save=False)
    st = self.state_manager.load_state()      # ❌ LOAD (100x)
    self.state_manager._update_summary(st)
    self.state_manager.save_state(st)         # ❌ SAVE (100x)
```

**Proposed:**
```python
# Batch state updates: collect all vision results first, then save once
vision_completed_indices = []

for future in asyncio.as_completed(vision_tasks):
    chunk_result = await future
    vision_completed_indices.extend([vr["frame_index"] for vr in chunk_result])
    all_vision_results.extend(chunk_result)
    
    # Spawn writer tasks (no state save here)
    while len(pending_vision) >= writer_batch_size:
        # ... spawn writer task ...

# After ALL vision tasks complete: single state update
if vision_completed_indices:
    st = self.state_manager.load_state()      # ✅ LOAD 1x
    for idx in vision_completed_indices:
        self.state_manager.update_frame_phase(idx, "vision", "completed", save=False)
    self.state_manager._update_summary(st)
    self.state_manager.save_state(st)         # ✅ SAVE 1x
```

**Impact:** 100 I/O operations → 1 I/O operation (100x faster)

---

### 2. Unnecessary Sleep Between Vision Chunks

**Current:**
```python
for ci, chunk in enumerate(vision_chunks):
    if ci > 0:
        await asyncio.sleep(0.1)  # ❌ 100 chunks = 10 seconds wasted
    task = asyncio.create_task(...)
```

**Proposed:**
```python
# Remove sleep entirely - asyncio.create_task() is already non-blocking
for ci, chunk in enumerate(vision_chunks):
    task = asyncio.create_task(...)  # ✅ No sleep needed
    vision_tasks.append(task)
```

**Impact:** Save 10+ seconds for 500-frame pipeline

---

### 3. Stale Memory Context for Writer Batches

**Current:**
```python
# Retrieve memory ONCE before vision starts
chapter_rag = self._retrieve_memory(story_id, "", include_frame_vision=True)

# All writer batches use the SAME stale memory
for batch in writer_batches:
    await self._run_single_writer_batch(..., chapter_rag=chapter_rag)
```

**Problem:** Writer batch #5 doesn't see vision results from batch #1-4.

**Proposed Option A (Conservative):**
```python
# Refresh memory after every N vision chunks
MEMORY_REFRESH_INTERVAL = 20  # frames

for future in asyncio.as_completed(vision_tasks):
    chunk_result = await future
    all_vision_results.extend(chunk_result)
    
    # Refresh memory every 20 frames
    if len(all_vision_results) % MEMORY_REFRESH_INTERVAL == 0:
        chapter_rag = self._retrieve_memory(story_id, "", include_frame_vision=True)
```

**Proposed Option B (Aggressive):**
```python
# Each writer batch gets fresh memory snapshot
async def _run_single_writer_batch(...):
    # Retrieve memory inside each batch with current vision results
    chapter_rag = self._retrieve_memory(
        story_id=story_id,
        query_text="",
        include_frame_vision=True,
    )
    # ... rest of writer logic ...
```

**Trade-off:**
- Option A: Fewer memory retrievals (faster), but context still lags
- Option B: Always fresh context (better quality), but more API calls

---

### 4. Pipeline Progress Updates Too Frequent

**Current:**
```python
# Update progress after EVERY vision chunk (100x)
self.state_manager.update_pipeline_progress("vision", frames_processed=len(all_vision_results))
```

**Proposed:**
```python
# Update progress every 10 chunks or at end
if len(all_vision_results) % 50 == 0 or is_last_chunk:
    self.state_manager.update_pipeline_progress("vision", frames_processed=len(all_vision_results))
```

---

## 📊 Expected Performance Gains

| Optimization | Current Time | After Fix | Savings |
|-------------|-------------|-----------|---------|
| State I/O (100 chunks) | ~10-15s | ~0.1s | **10-15s** |
| Sleep delays (100 chunks) | ~10s | 0s | **10s** |
| Progress updates | ~2s | ~0.2s | **1.8s** |
| **Total** | **~22-27s overhead** | **~0.3s overhead** | **~22-27s** |

For a 500-frame pipeline with 100 vision chunks, these optimizations save **20-25 seconds** of pure overhead.

---

## 🎯 Implementation Priority

1. **HIGH:** Remove state I/O storm (biggest bottleneck)
2. **HIGH:** Remove sleep delays (easy win)
3. **MEDIUM:** Reduce progress update frequency
4. **LOW:** Memory refresh strategy (quality vs speed trade-off)

---

## 🧪 Testing Plan

1. Run pipeline with 100 frames
2. Check logs for timing:
   - `pipelined:vision_dispatch_time` should drop from ~10s to ~0.1s
   - `pipelined:vision_collect_time` should drop significantly
3. Verify state file correctness after optimization
4. Compare writer output quality (Option A vs B for memory refresh)

---

## ⚠️ Risks

- **State consistency:** Batching state updates means progress UI updates less frequently
  - Mitigation: Keep separate in-memory progress counter for UI, batch disk writes
- **Memory staleness:** Option A may reduce writer quality if context lags too much
  - Mitigation: Start with Option A, A/B test quality, switch to B if needed

---

**Recommendation:** Implement HIGH priority fixes first (state I/O + sleep removal). This alone saves 20+ seconds with minimal risk.
