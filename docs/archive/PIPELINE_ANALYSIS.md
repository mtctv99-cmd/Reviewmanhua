# PIPELINE ANALYSIS - Current Implementation Review

**Date:** 2026-05-05  
**Status:** CRITICAL ISSUES FOUND

---

## 🔴 CRITICAL PROBLEMS

### 1. **Provider Timeout (120 seconds)**
```
HTTPConnectionPool(host='localhost', port=20128): Read timed out. (read timeout=120)
```

**Root Cause:**
- Vision chunks gửi đồng thời 100+ requests
- Provider không kịp xử lý → timeout
- Không có rate limiting

**Impact:**
- Pipeline fail sau 2 phút
- Mất công xử lý
- UX rất tệ

---

## 📊 CURRENT ARCHITECTURE

### Phase 1: Vision + Writer (Pipelined)

```
┌─────────────────────────────────────────────────────────┐
│ VISION PHASE                                            │
├─────────────────────────────────────────────────────────┤
│ 1. Prepare frames (skip completed)                     │
│ 2. Split into chunks of 5 frames                       │
│ 3. Dispatch ALL chunks concurrently (NO DELAY)         │
│    → 100 chunks = 100 concurrent requests               │
│ 4. Collect results with asyncio.as_completed()         │
│ 5. Batch state update (1 save at end)                  │
└─────────────────────────────────────────────────────────┘
                    ↓
┌─────────────────────────────────────────────────────────┐
│ WRITER PHASE (spawned in parallel)                     │
├─────────────────────────────────────────────────────────┤
│ 1. Wait for writer_batch_size (25) vision results      │
│ 2. Spawn writer task (non-blocking)                    │
│ 3. Continue collecting vision while writer runs        │
│ 4. Wait for all writer tasks at end                    │
└─────────────────────────────────────────────────────────┘
```

### Phase 2: Zoom

```
┌─────────────────────────────────────────────────────────┐
│ ZOOM PHASE                                              │
├─────────────────────────────────────────────────────────┤
│ 1. Process in batches of 10 frames                     │
│ 2. Sequential batch processing (await each batch)      │
│ 3. AI detect zoom points                               │
│ 4. Fallback to center (0.5, 0.5) if fail              │
└─────────────────────────────────────────────────────────┘
```

### Phase 3: TTS

```
┌─────────────────────────────────────────────────────────┐
│ TTS PHASE                                               │
├─────────────────────────────────────────────────────────┤
│ 1. Process in batches of 5 frames                      │
│ 2. Sequential batch processing                         │
│ 3. Generate audio with librosa duration detection      │
└─────────────────────────────────────────────────────────┘
```

---

## 🐛 IDENTIFIED ISSUES

### Issue 1: **No Rate Limiting on Vision Dispatch**

**Problem:**
```python
# Line 1154-1166: Dispatch ALL chunks at once
for ci, chunk in enumerate(vision_chunks):
    task = asyncio.create_task(...)  # NO DELAY
    vision_tasks.append(task)
```

**Impact:**
- 500 frames = 100 chunks = 100 concurrent API calls
- Provider overwhelmed → timeout
- No backpressure mechanism

**Solution:**
```python
# Option A: Semaphore (limit concurrent requests)
semaphore = asyncio.Semaphore(10)  # Max 10 concurrent

async def _process_with_semaphore(chunk):
    async with semaphore:
        return await self._process_vision_chunk_with_retry(chunk)

# Option B: Batch dispatch with delay
for ci, chunk in enumerate(vision_chunks):
    if ci > 0 and ci % 10 == 0:
        await asyncio.sleep(1)  # Pause every 10 chunks
    task = asyncio.create_task(...)
```

---

### Issue 2: **State I/O Still Heavy**

**Current:**
```python
# Line 1121-1129: Load + save state once at start
state = self.state_manager.load_state()
for row_index in frames_to_mark_processing:
    frame["phases"]["vision"]["status"] = "processing"
self.state_manager.save_state(state)

# Line 1272-1288: Load + save state once at end
st = self.state_manager.load_state()
for idx in vision_completed_indices:
    self.state_manager.update_frame_phase(idx, "vision", "completed", save=False)
self.state_manager.save_state(st)
```

**Good:** Reduced from 100+ saves to 2 saves
**Problem:** Still 2 full JSON load/save operations

**Better Solution:**
```python
# Use in-memory state, flush periodically
self._state_cache = {}
self._state_dirty = False

def _mark_frame_completed(self, idx):
    self._state_cache[idx] = "completed"
    self._state_dirty = True

async def _flush_state_periodically(self):
    while True:
        await asyncio.sleep(5)
        if self._state_dirty:
            self._save_state_cache()
            self._state_dirty = False
```

---

### Issue 3: **Memory Context Not Refreshed**

**Current:**
```python
# Line 1187-1197: Retrieve memory ONCE before vision starts
chapter_rag = self._retrieve_memory(
    story_id=story_id,
    query_text="",
    include_frame_vision=True,
)

# All writer batches use SAME stale memory
for batch in writer_batches:
    await self._run_single_writer_batch(..., chapter_rag=chapter_rag)
```

**Problem:**
- Writer batch #5 doesn't see vision results from batch #1-4
- Context becomes stale as pipeline progresses
- Quality degrades for later frames

**Solution:**
```python
# Refresh memory every N frames
MEMORY_REFRESH_INTERVAL = 50

if len(all_vision_results) % MEMORY_REFRESH_INTERVAL == 0:
    chapter_rag = self._retrieve_memory(...)
```

---

### Issue 4: **No Timeout Per Request**

**Current:**
```python
# OpenAICompatibleClient timeout is 300s (5 minutes)
client = OpenAICompatibleClient(
    base_url=base_url,
    api_key=api_key,
    timeout_sec=300,  # Too long!
)
```

**Problem:**
- One stuck request blocks entire batch for 5 minutes
- No per-request timeout

**Solution:**
```python
# Add per-request timeout
async with asyncio.timeout(30):  # 30s per request
    response = await client.chat_completion(...)
```

---

### Issue 5: **Error Handling Stops Entire Pipeline**

**Current:**
```python
# Line 1201-1206: Exception in one chunk stops collection
for future in asyncio.as_completed(vision_tasks):
    try:
        chunk_result = await future
    except Exception as exc:
        self.logger.error(f"pipelined:vision_chunk_failed error={exc}")
        continue  # Skip this chunk, but pipeline continues
```

**Good:** Pipeline continues on error
**Problem:** No retry mechanism for failed chunks

**Better:**
```python
# Collect failed chunks and retry at end
failed_chunks = []

for future in asyncio.as_completed(vision_tasks):
    try:
        chunk_result = await future
    except Exception as exc:
        failed_chunks.append(chunk)
        continue

# Retry failed chunks with exponential backoff
if failed_chunks:
    await self._retry_failed_chunks(failed_chunks)
```

---

## 📈 PERFORMANCE ANALYSIS

### Current Timing (500 frames):

```
Vision dispatch:     ~0.1s  (removed sleep)
Vision collection:   ~120s  (TIMEOUT!)
Vision state save:   ~0.5s  (batch update)
Writer wait:         ???    (never reached due to timeout)
Total:               FAIL after 120s
```

### Expected Timing (with fixes):

```
Vision dispatch:     ~10s   (with rate limiting)
Vision collection:   ~60s   (10 concurrent, 6s per chunk)
Vision state save:   ~0.5s  (batch update)
Writer wait:         ~40s   (parallel with vision)
Zoom:                ~30s   (10 frames/batch)
TTS:                 ~50s   (5 frames/batch)
Total:               ~150s  (2.5 minutes for 500 frames)
```

---

## 🎯 RECOMMENDED FIXES (Priority Order)

### 1. **HIGH: Add Rate Limiting to Vision Dispatch**

```python
# Use semaphore to limit concurrent requests
MAX_CONCURRENT_VISION = 10
semaphore = asyncio.Semaphore(MAX_CONCURRENT_VISION)

async def _process_vision_chunk_with_limit(self, chunk, ...):
    async with semaphore:
        return await self._process_vision_chunk_with_retry(chunk, ...)
```

**Impact:** Prevents provider timeout, stable throughput

---

### 2. **HIGH: Add Per-Request Timeout**

```python
async def _process_vision_chunk_with_retry(self, chunk, ...):
    try:
        async with asyncio.timeout(30):  # 30s timeout
            return await self._process_vision_chunk(chunk, ...)
    except asyncio.TimeoutError:
        self.logger.error(f"vision_chunk_timeout chunk={chunk}")
        raise
```

**Impact:** Fail fast, don't block entire pipeline

---

### 3. **MEDIUM: Refresh Memory Context Periodically**

```python
MEMORY_REFRESH_INTERVAL = 50

if len(all_vision_results) % MEMORY_REFRESH_INTERVAL == 0:
    chapter_rag = self._retrieve_memory(
        story_id=story_id,
        query_text="",
        include_frame_vision=True,
    )
```

**Impact:** Better quality for later frames

---

### 4. **MEDIUM: Add Retry Mechanism for Failed Chunks**

```python
failed_chunks = []

# Collect failures
for future in asyncio.as_completed(vision_tasks):
    try:
        chunk_result = await future
    except Exception as exc:
        failed_chunks.append((chunk, exc))
        continue

# Retry with exponential backoff
if failed_chunks:
    retry_results = await self._retry_failed_chunks(failed_chunks, max_retries=3)
    all_vision_results.extend(retry_results)
```

**Impact:** Higher success rate, fewer manual retries

---

### 5. **LOW: In-Memory State Cache**

```python
# Flush state every 10 seconds instead of every batch
self._state_flush_task = asyncio.create_task(self._flush_state_periodically())
```

**Impact:** Marginal performance gain (~1-2s)

---

## 🔄 ALTERNATIVE ARCHITECTURE

### Option: Sequential Batching (Simpler, More Stable)

```python
# Process vision in small batches sequentially
VISION_BATCH_SIZE = 10

for batch_index, batch in enumerate(vision_batches):
    # Process 10 frames at a time
    batch_results = await asyncio.gather(*[
        self._process_vision_chunk(chunk)
        for chunk in batch
    ])
    
    all_vision_results.extend(batch_results)
    
    # Spawn writer if enough results
    if len(all_vision_results) >= writer_batch_size:
        writer_task = asyncio.create_task(...)
        writer_tasks.append(writer_task)
```

**Pros:**
- Simpler to understand
- Natural rate limiting
- Easier to debug

**Cons:**
- Slightly slower (but more stable)
- Less "fancy"

---

## 📝 CONCLUSION

**Current Implementation:**
- ❌ Too aggressive (100 concurrent requests)
- ❌ No rate limiting
- ❌ Provider timeout after 120s
- ✅ Good state batching
- ✅ Good pipelined architecture

**Recommendation:**
1. **Immediate:** Add semaphore rate limiting (10 concurrent)
2. **Immediate:** Add per-request timeout (30s)
3. **Short-term:** Add retry mechanism
4. **Short-term:** Refresh memory context
5. **Optional:** Consider sequential batching for stability

**Expected Result:**
- Stable pipeline execution
- No timeouts
- ~2.5 minutes for 500 frames
- Better quality output

---

**Next Steps:**
1. Implement semaphore rate limiting
2. Test with 100 frames
3. Measure timing improvements
4. Deploy to production
