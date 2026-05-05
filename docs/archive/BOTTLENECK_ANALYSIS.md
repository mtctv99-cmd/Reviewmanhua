# BOTTLENECK ANALYSIS - Pipeline Performance

**Date:** 2026-05-05  
**Time:** 13:49  
**Status:** 🔍 CRITICAL ANALYSIS

---

## 🐛 PROBLEM

User báo: "sao t thấy lâu quá z toàn bộ quy trình làm nhưng gì mà lâu quá"

**Cần phân tích chi tiết từng bước để tìm bottleneck.**

---

## 📊 PIPELINE FLOW ANALYSIS

### Current Pipeline Architecture:

```
┌─────────────────────────────────────────────────────────────┐
│ PHASE 1: VISION + WRITER (PIPELINED)                       │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│ Vision Processing:                                          │
│   1. Split frames into chunks of 5                         │
│   2. Dispatch chunks with semaphore (max 10 concurrent)    │
│   3. Each chunk: 5 frames processed concurrently           │
│   4. Per-frame timeout: 30s                                │
│   5. Retry with exponential backoff: 1s, 2s, 4s           │
│                                                             │
│ Writer Processing (parallel with vision):                   │
│   1. Wait for 25 vision results                            │
│   2. Spawn writer batch (non-blocking)                     │
│   3. Continue collecting vision                            │
│   4. Writer uses memory context (refreshed every 50 frames)│
│                                                             │
└─────────────────────────────────────────────────────────────┘
                            ↓
┌─────────────────────────────────────────────────────────────┐
│ PHASE 2: ZOOM DETECTION                                    │
├─────────────────────────────────────────────────────────────┤
│   1. Process in batches of 10 frames                       │
│   2. Sequential batch processing                           │
│   3. AI detect zoom points                                 │
│   4. Fallback to center (0.5, 0.5) if fail                │
└─────────────────────────────────────────────────────────────┘
                            ↓
┌─────────────────────────────────────────────────────────────┐
│ PHASE 3: TTS GENERATION                                    │
├─────────────────────────────────────────────────────────────┤
│   1. Process in batches of 5 frames                        │
│   2. Sequential batch processing                           │
│   3. Generate audio with librosa duration detection        │
└─────────────────────────────────────────────────────────────┘
```

---

## 🔍 POTENTIAL BOTTLENECKS

### 1. **Vision API Latency** ⚠️ HIGH IMPACT

**Current:**
- 5 frames per chunk
- Max 10 concurrent chunks
- Each frame: 1 API call to vision model

**Timing estimate per frame:**
```
Image encoding:        0.1-0.5s
Network latency:       0.1-0.5s
Model inference:       5-15s  ← BOTTLENECK!
Response parsing:      0.1-0.3s
Total per frame:       5.4-16.3s
```

**For 5 frames:**
```
Best case:  5.4s × 5 = 27s
Worst case: 16.3s × 5 = 81.5s
```

**Problem:**
- Model inference là phần chậm nhất
- Không thể optimize được (phụ thuộc provider)
- Chỉ có thể giảm bằng cách:
  - Dùng model nhanh hơn
  - Tăng concurrent requests
  - Cache results

---

### 2. **Writer API Latency** ⚠️ HIGH IMPACT

**Current:**
- Batch size: 25 frames
- 1 API call per batch
- Uses memory context + chapter outline

**Timing estimate per batch:**
```
Context preparation:   0.5-1s
Memory retrieval:      1-3s    ← POTENTIAL BOTTLENECK
Model inference:       8-20s   ← BOTTLENECK!
Response parsing:      0.5-1s
Total per batch:       10-25s
```

**For 5 frames (1 batch):**
```
Best case:  10s
Worst case: 25s
```

**Problem:**
- Memory retrieval có thể chậm nếu database lớn
- Model inference chậm với context dài
- Không thể optimize nhiều

---

### 3. **Zoom API Latency** ⚠️ MEDIUM IMPACT

**Current:**
- Batch size: 10 frames
- Sequential processing
- AI-based zoom detection

**Timing estimate per frame:**
```
Image encoding:        0.1-0.3s
Model inference:       2-5s    ← BOTTLENECK
Fallback logic:        0.1s
Total per frame:       2.2-5.4s
```

**For 5 frames:**
```
Best case:  2.2s × 5 = 11s
Worst case: 5.4s × 5 = 27s
```

**Optimization potential:**
- Could cache zoom points
- Could use simpler heuristics
- Could skip if not needed

---

### 4. **TTS Generation** ⚠️ MEDIUM IMPACT

**Current:**
- Batch size: 5 frames
- Sequential processing
- Audio generation + duration detection

**Timing estimate per frame:**
```
Text preparation:      0.1s
TTS generation:        3-8s    ← BOTTLENECK
Duration detection:    0.5-1s
File I/O:             0.2-0.5s
Total per frame:       3.8-9.6s
```

**For 5 frames:**
```
Best case:  3.8s × 5 = 19s
Worst case: 9.6s × 5 = 48s
```

**Optimization potential:**
- Could cache common phrases
- Could use faster TTS model
- Could parallelize

---

### 5. **State I/O** ⚠️ LOW IMPACT (đã optimize)

**Current:**
- Batch update (1 save at end)
- JSON file I/O

**Timing estimate:**
```
Load state:    0.1-0.5s
Update state:  0.1-0.3s
Save state:    0.2-0.8s
Total:         0.4-1.6s
```

**Already optimized:**
- ✅ Batch updates instead of per-frame
- ✅ Reduced from 100+ saves to 2-3 saves

---

### 6. **Memory Retrieval** ⚠️ MEDIUM IMPACT

**Current:**
- Retrieved once before vision
- Refreshed every 50 frames
- Vector search in database

**Timing estimate:**
```
Query preparation:     0.1-0.3s
Vector search:         1-5s    ← POTENTIAL BOTTLENECK
Result processing:     0.2-0.5s
Total:                 1.3-5.8s
```

**Problem:**
- Chậm nếu database lớn
- Chậm nếu nhiều documents
- Có thể cache

---

### 7. **Frontend Polling** ✅ FIXED

**Before:**
- Poll every 2s
- Hàng nghìn requests

**After:**
- Poll every 10s
- Cache 2s TTL
- Giảm 80% requests

**Impact:** Minimal now

---

## 📈 TOTAL TIME BREAKDOWN (5 frames)

### Best Case Scenario:
```
Vision:          27s  (5.4s × 5, parallel)
Writer:          10s  (parallel with vision)
Zoom:            11s  (2.2s × 5)
TTS:             19s  (3.8s × 5)
Overhead:         5s  (state I/O, memory, etc.)
─────────────────────
TOTAL:           72s  (1 minute 12 seconds)
```

### Realistic Scenario:
```
Vision:          50s  (10s × 5, parallel)
Writer:          18s  (parallel with vision)
Zoom:            18s  (3.6s × 5)
TTS:             30s  (6s × 5)
Overhead:         8s  (state I/O, memory, etc.)
─────────────────────
TOTAL:          124s  (2 minutes 4 seconds)
```

### Worst Case Scenario:
```
Vision:          81s  (16.3s × 5, parallel)
Writer:          25s  (parallel with vision)
Zoom:            27s  (5.4s × 5)
TTS:             48s  (9.6s × 5)
Overhead:        12s  (state I/O, memory, etc.)
─────────────────────
TOTAL:          193s  (3 minutes 13 seconds)
```

---

## 🎯 ROOT CAUSES

### 1. **Model Inference Time** (70-80% of total time)

**Cannot optimize:**
- Vision model: 5-15s per frame
- Writer model: 8-20s per batch
- Zoom model: 2-5s per frame
- TTS: 3-8s per frame

**This is the MAIN bottleneck!**

### 2. **Sequential Processing** (Zoom + TTS)

**Current:**
- Zoom: Sequential (could parallelize)
- TTS: Sequential (could parallelize)

**Potential savings:**
- Zoom: 50% faster if parallel
- TTS: 50% faster if parallel

### 3. **Memory Retrieval**

**Current:**
- 1-5s per retrieval
- Retrieved multiple times

**Potential savings:**
- Cache: 80% faster

---

## 💡 OPTIMIZATION RECOMMENDATIONS

### Priority 1: Use Faster Models ⭐⭐⭐

**Impact:** 50-70% faster

**Actions:**
1. Vision: Use `claude-haiku` instead of `claude-sonnet`
2. Writer: Use smaller context window
3. Zoom: Use simpler heuristics or cache
4. TTS: Use faster TTS provider

**Expected improvement:**
```
Before: 124s
After:  50-70s (60% faster)
```

---

### Priority 2: Parallelize Zoom + TTS ⭐⭐

**Impact:** 30-40% faster

**Actions:**
1. Process zoom frames concurrently (like vision)
2. Process TTS frames concurrently
3. Use semaphore to limit concurrent requests

**Expected improvement:**
```
Before: 124s
After:  85-95s (25% faster)
```

---

### Priority 3: Cache Memory Retrieval ⭐

**Impact:** 5-10% faster

**Actions:**
1. Cache memory queries (5 minute TTL)
2. Reuse context across batches
3. Lazy load memory only when needed

**Expected improvement:**
```
Before: 124s
After:  115-120s (5% faster)
```

---

### Priority 4: Skip Optional Phases ⭐

**Impact:** 20-40% faster

**Actions:**
1. Make zoom optional (use default center)
2. Make TTS optional (generate on-demand)
3. User can choose which phases to run

**Expected improvement:**
```
Before: 124s (all phases)
After:  70-80s (vision + writer only)
```

---

## 🚀 QUICK WINS

### 1. **Parallelize Zoom** (30 minutes implementation)

```python
# Current: Sequential
for frame in frames:
    zoom_result = await process_zoom(frame)

# New: Parallel with semaphore
MAX_CONCURRENT_ZOOM = 5
semaphore = asyncio.Semaphore(MAX_CONCURRENT_ZOOM)

async def process_with_semaphore(frame):
    async with semaphore:
        return await process_zoom(frame)

tasks = [process_with_semaphore(f) for f in frames]
results = await asyncio.gather(*tasks)
```

**Expected:** Zoom từ 18s → 9s (50% faster)

---

### 2. **Parallelize TTS** (30 minutes implementation)

```python
# Same pattern as zoom
MAX_CONCURRENT_TTS = 3
```

**Expected:** TTS từ 30s → 15s (50% faster)

---

### 3. **Cache Memory** (15 minutes implementation)

```python
from functools import lru_cache

@lru_cache(maxsize=10)
def get_memory_cached(story_id: str, query: str):
    return _retrieve_memory(story_id, query)
```

**Expected:** Memory từ 3s → 0.5s (83% faster)

---

## 📊 EXPECTED RESULTS AFTER QUICK WINS

### Before Quick Wins:
```
Vision:          50s
Writer:          18s (parallel)
Zoom:            18s
TTS:             30s
Overhead:         8s
─────────────────────
TOTAL:          124s
```

### After Quick Wins:
```
Vision:          50s
Writer:          18s (parallel)
Zoom:             9s  ← 50% faster
TTS:             15s  ← 50% faster
Overhead:         5s  ← memory cache
─────────────────────
TOTAL:           97s  (22% faster)
```

---

## 🎉 CONCLUSION

**Main bottleneck:** Model inference time (không thể optimize)

**Quick wins available:**
1. ✅ Parallelize Zoom → 50% faster
2. ✅ Parallelize TTS → 50% faster
3. ✅ Cache memory → 83% faster

**Expected improvement:** 22-30% faster overall

**Realistic target for 5 frames:** 90-100 seconds (1.5-1.7 phút)

---

**Next steps:**
1. Implement parallel zoom
2. Implement parallel TTS
3. Add memory caching
4. Test và measure improvements

Ready to implement! 🚀
