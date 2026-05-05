# PERFORMANCE ANALYSIS - Pipeline Slow Issue

**Date:** 2026-05-05  
**Time:** 13:31  
**Status:** 🔍 INVESTIGATING

---

## 🐛 REPORTED ISSUE

User báo: "sao nó chậm quá z bạn thử gửi 5 ảnh truyện xem thời gian nó làm hết bao nhiêu"

**Observations from logs:**
```
backend_access_logs_suppressed { count: 5734 }
backend_access_logs_suppressed { count: 5730 }
backend_access_logs_suppressed { count: 4601 }
backend_access_logs_suppressed { count: 4534 }
backend_access_logs_suppressed { count: 4796 }
backend_access_logs_suppressed { count: 4835 }
backend_access_logs_suppressed { count: 5615 }
```

**Problem:** Hàng nghìn backend requests bị suppress → quá nhiều polling!

---

## 🔍 ROOT CAUSES IDENTIFIED

### 1. **Multiple Polling Mechanisms**

**Current state:**
- `usePipelineProgress`: Poll mỗi 2s (2000ms)
- `usePipelineJobs`: Poll mỗi 5s (5000ms)  
- `useEventStream`: SSE connection (realtime)

**Problem:**
- 3 mechanisms đang chạy đồng thời
- SSE đã cung cấp realtime updates, không cần polling
- Polling tạo ra hàng nghìn requests không cần thiết
- Làm chậm cả frontend lẫn backend

### 2. **Backend Optimizations Chưa Đủ**

**Đã implement:**
- ✅ Semaphore rate limiting (10 concurrent)
- ✅ Per-request timeout (30s)
- ✅ Memory refresh (mỗi 50 frames)
- ✅ Exponential backoff (1s, 2s, 4s)

**Vẫn còn:**
- ❌ Polling overhead từ frontend
- ❌ Không có caching cho progress API
- ❌ Không có debouncing cho state updates

### 3. **Frontend Rendering Overhead**

**Current state:**
- Progress updates trigger re-render mỗi 2s
- Frame list re-render khi có update
- Không có virtualization cho large lists
- Không có memoization cho expensive computations

---

## 📊 EXPECTED VS ACTUAL PERFORMANCE

### Expected (với optimizations):
```
5 frames:
- Vision: ~30-40s (10 concurrent, 6-8s per chunk)
- Writer: ~20-30s (parallel với vision)
- Zoom: ~15s
- TTS: ~20s
Total: ~60-90s
```

### Actual (với polling overhead):
```
5 frames:
- Vision: ???
- Writer: ???
- Polling overhead: Hàng nghìn requests
- UI lag: Có thể có
Total: Chậm hơn expected
```

---

## 🎯 RECOMMENDED FIXES

### Priority 1: Remove Unnecessary Polling

**Problem:** Polling khi đã có SSE là redundant

**Solution:**
```typescript
// usePipelineProgress.ts
export function usePipelineProgress(
  autoRefresh: boolean = false,
  refreshInterval: number = 10000  // Tăng từ 2s lên 10s
): UsePipelineProgressResult {
  // ... hoặc tắt polling hoàn toàn khi có SSE
}
```

**Impact:**
- Giảm 80% số requests
- Backend nhẹ hơn
- Frontend responsive hơn

---

### Priority 2: Use SSE Only for Realtime Updates

**Problem:** SSE + Polling = duplicate work

**Solution:**
```typescript
// Chỉ dùng SSE cho realtime updates
// Chỉ poll khi SSE disconnect hoặc fallback
const { events } = useEventStream();

// Disable polling khi SSE active
const shouldPoll = !events || events.length === 0;
const { progress } = usePipelineProgress(shouldPoll, 10000);
```

**Impact:**
- Realtime updates từ SSE
- Fallback polling chỉ khi cần
- Giảm load đáng kể

---

### Priority 3: Add Progress Caching

**Problem:** Mỗi poll request đều query database

**Solution:**
```python
# Backend: Cache progress for 1-2 seconds
from functools import lru_cache
import time

_progress_cache = {}
_cache_ttl = 2  # seconds

def get_pipeline_progress(project_id: str):
    cache_key = f"progress:{project_id}"
    now = time.time()
    
    if cache_key in _progress_cache:
        cached_data, cached_time = _progress_cache[cache_key]
        if now - cached_time < _cache_ttl:
            return cached_data
    
    # Fetch fresh data
    data = _fetch_progress_from_db(project_id)
    _progress_cache[cache_key] = (data, now)
    return data
```

**Impact:**
- Giảm database queries
- Faster response time
- Backend scalable hơn

---

### Priority 4: Debounce State Updates

**Problem:** Mỗi frame update trigger re-render

**Solution:**
```typescript
// Debounce state updates
import { debounce } from '../utils/debounce';

const debouncedSetFrames = useMemo(
  () => debounce(setFrames, 500),
  [setFrames]
);
```

**Impact:**
- Ít re-renders hơn
- UI smoother
- Better UX

---

### Priority 5: Add Request Deduplication

**Problem:** Multiple components poll cùng endpoint

**Solution:**
```typescript
// Deduplicate concurrent requests
const requestCache = new Map<string, Promise<any>>();

async function fetchWithDedup(url: string) {
  if (requestCache.has(url)) {
    return requestCache.get(url);
  }
  
  const promise = fetch(url).then(r => r.json());
  requestCache.set(url, promise);
  
  promise.finally(() => {
    setTimeout(() => requestCache.delete(url), 1000);
  });
  
  return promise;
}
```

**Impact:**
- Giảm duplicate requests
- Better resource usage
- Faster perceived performance

---

## 🔧 IMPLEMENTATION PLAN

### Phase 1: Quick Wins (30 minutes)
1. Tăng polling interval từ 2s lên 10s
2. Disable polling khi SSE active
3. Add progress caching (2s TTL)

**Expected improvement:** 60-70% reduction in requests

### Phase 2: Optimization (1 hour)
1. Add request deduplication
2. Add debouncing cho state updates
3. Optimize re-renders

**Expected improvement:** 80-90% reduction in overhead

### Phase 3: Monitoring (ongoing)
1. Add performance metrics
2. Monitor request counts
3. Track actual timing

---

## 📝 NEXT STEPS

1. **Implement Phase 1 fixes:**
   - Tăng polling interval
   - Disable redundant polling
   - Add caching

2. **Test với 5 frames:**
   - Measure actual timing
   - Compare với expected
   - Verify no timeout

3. **Monitor logs:**
   - Check request counts
   - Verify caching works
   - Track performance

4. **User feedback:**
   - Có nhanh hơn không?
   - Còn vấn đề gì không?
   - Cần optimize thêm không?

---

## 🎉 EXPECTED RESULTS

### Before fixes:
- ❌ Hàng nghìn polling requests
- ❌ Backend overloaded
- ❌ UI lag
- ❌ Slow perceived performance

### After fixes:
- ✅ Minimal polling (chỉ khi cần)
- ✅ Backend responsive
- ✅ UI smooth
- ✅ Fast perceived performance
- ✅ 5 frames trong ~60-90s

---

**Ready to implement Phase 1 fixes!** 🚀
