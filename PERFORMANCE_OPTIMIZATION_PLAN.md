# Performance Optimization Plan

**Date**: 2026-05-04  
**Goal**: Giảm lag và cải thiện code quality của MK Studio

---

## Tổng quan vấn đề

### User feedback
- "cảm giác nó cứ lag lag chậm chậm"
- "có cần refactor để cho code gõ gàng hơn không tránh lộn xộn"

### Root causes phát hiện
1. **Frontend**: Excessive re-renders, aggressive polling, typing lag
2. **Backend**: Blocking I/O, missing indexes, N+1 queries
3. **Architecture**: SSE double-update pattern, cache issues

---

## Priority 1: Critical Lag Fixes (Implement ngay)

### 1.1 Frontend Typing Lag
**Impact**: ⭐⭐⭐⭐⭐ (Ảnh hưởng trực tiếp UX khi gõ)  
**Effort**: 🔧 Low

**Problem**:
- `EditorRibbon` re-render toàn bộ mỗi lần gõ 1 ký tự
- `touchDraftTexts()` được gọi trong `handleFrameTextChange` → trigger autosave logic

**Files**:
- `app_desktop/src/features/editor/EditorWorkspacePage.tsx:450-470`
- `app_desktop/src/features/editor/EditorRibbon.tsx`

**Solution**:
```tsx
// 1. Wrap EditorRibbon với React.memo
export const EditorRibbon = React.memo(({ ... }) => {
  // ... existing code
});

// 2. Bỏ touchDraftTexts() trong handleFrameTextChange
const handleFrameTextChange = useCallback((index: number, newText: string) => {
  setFrames(prev => {
    const updated = [...prev];
    updated[index] = { ...updated[index], text: newText };
    return updated;
  });
  // ❌ Remove: touchDraftTexts();
}, []);

// 3. Chỉ gọi touchDraftTexts() khi blur hoặc save
const handleFrameBlur = useCallback((index: number) => {
  touchDraftTexts();
}, [touchDraftTexts]);
```

**Expected Result**: Typing mượt mà, không lag

---

### 1.2 Reduce Polling Interval
**Impact**: ⭐⭐⭐⭐ (Giảm CPU usage và network traffic)  
**Effort**: 🔧 Low

**Problem**:
- `usePipelineJobs` poll mỗi 1.5s ngay cả khi đã có SSE realtime updates
- Gây ra cascade re-renders không cần thiết

**File**: `app_desktop/src/features/editor/EditorWorkspacePage.tsx:200-220`

**Solution**:
```tsx
// Before
const POLL_INTERVAL = 1500; // 1.5s

// After
const POLL_INTERVAL = 5000; // 5s (hoặc tắt hẳn nếu SSE đủ tin cậy)
```

**Expected Result**: Giảm 70% số lần poll, giảm re-renders

---

### 1.3 Fix SSE Double-Update Pattern
**Impact**: ⭐⭐⭐⭐ (Giảm cascade re-renders)  
**Effort**: 🔧 Medium

**Problem**:
```tsx
// Current pattern gây double update
window.dispatchEvent(new CustomEvent('job-updated', { detail: job }));
setJobs(prev => ...); // ← Trigger re-render lần 1

// Listener ở component khác
useEffect(() => {
  const handler = (e) => {
    setLocalJobs(...); // ← Trigger re-render lần 2
  };
  window.addEventListener('job-updated', handler);
}, []);
```

**File**: `app_desktop/src/features/editor/EditorWorkspacePage.tsx:150-180`

**Solution**:
```tsx
// Chỉ dùng 1 trong 2:
// Option A: Chỉ dùng SSE + setState (bỏ CustomEvent)
// Option B: Chỉ dùng CustomEvent (bỏ setState trong SSE handler)

// Recommend Option A vì SSE là source of truth
useEffect(() => {
  const eventSource = new EventSource('/events/stream');
  
  eventSource.addEventListener('job.updated', (e) => {
    const job = JSON.parse(e.data);
    setJobs(prev => updateJobInList(prev, job));
    // ❌ Remove: window.dispatchEvent(...)
  });
}, []);
```

**Expected Result**: Giảm 50% số lần re-render khi job update

---

## Priority 2: Database Performance (Implement tuần này)

### 2.1 Add Missing Indexes
**Impact**: ⭐⭐⭐⭐ (Tăng tốc queries 10-100x)  
**Effort**: 🔧 Low

**Problem**: Các bảng thiếu indexes cho lookup columns

**File**: `app_backend/core/adapters/story_db.py`

**Solution**:
```sql
-- memory_docs table
CREATE INDEX IF NOT EXISTS idx_memory_docs_story_id ON memory_docs(story_id);
CREATE INDEX IF NOT EXISTS idx_memory_docs_doc_type ON memory_docs(doc_type);
CREATE INDEX IF NOT EXISTS idx_memory_docs_created_at ON memory_docs(created_at);

-- vector_chunks table
CREATE INDEX IF NOT EXISTS idx_vector_chunks_doc_id ON vector_chunks(doc_id);

-- frames table (nếu có)
CREATE INDEX IF NOT EXISTS idx_frames_project_id ON frames(project_id);
CREATE INDEX IF NOT EXISTS idx_frames_status ON frames(status);

-- characters table (nếu có)
CREATE INDEX IF NOT EXISTS idx_characters_story_id ON characters(story_id);
```

**Expected Result**: RAG retrieval nhanh hơn 10-50x

---

### 2.2 Async Autosave
**Impact**: ⭐⭐⭐⭐ (Không block UI thread)  
**Effort**: 🔧 Medium

**Problem**: Autosave blocking I/O trong main thread

**Files**:
- `app_backend/services/project_service.py:150-180`
- `app_backend/core/project_manager.py:200-250`

**Solution**:
```python
# Before
def autosave_project(self):
    self._write_to_disk()  # ❌ Blocking I/O

# After
async def autosave_project(self):
    await asyncio.to_thread(self._write_to_disk)  # ✅ Non-blocking

# Caller
asyncio.create_task(project_service.autosave_project())
```

**Expected Result**: UI không bị freeze khi autosave

---

## Priority 3: Code Quality Improvements (Implement tuần sau)

### 3.1 Split EditorWorkspacePage
**Impact**: ⭐⭐⭐ (Dễ maintain, giảm re-renders)  
**Effort**: 🔧🔧 High

**Problem**: 23 state variables trong 1 component (1200+ lines)

**File**: `app_desktop/src/features/editor/EditorWorkspacePage.tsx`

**Solution**:
```
EditorWorkspacePage (container)
├── EditorToolbar (ribbon + controls)
├── EditorCanvas (frame display + selection)
├── EditorSidebar (properties + settings)
└── EditorStatusBar (job status + progress)
```

**Expected Result**: Mỗi component < 300 lines, dễ test

---

### 3.2 Optimize get_current_project_summary()
**Impact**: ⭐⭐⭐ (Giảm response time /bootstrap)  
**Effort**: 🔧 Medium

**Problem**: SELECT * và N+1 queries

**File**: `app_backend/services/project_service.py:80-120`

**Solution**:
```python
# Before
def get_current_project_summary(self):
    frames = self.list_frames()  # SELECT *
    for frame in frames:
        frame['state'] = self.get_frame_pipeline_state_by_row(frame)  # N+1

# After
def get_current_project_summary(self):
    # SELECT only needed columns
    frames = self.list_frames(columns=['id', 'index', 'image_path', 'text'])
    
    # Batch fetch states
    frame_ids = [f['id'] for f in frames]
    states = self.get_frame_pipeline_states_batch(frame_ids)
    
    for frame in frames:
        frame['state'] = states.get(frame['id'])
```

**Expected Result**: /bootstrap nhanh hơn 3-5x

---

### 3.3 Add Cache Expiration
**Impact**: ⭐⭐ (Tránh memory leak)  
**Effort**: 🔧 Low

**Problem**: `_allowed_roots_cache` không có TTL

**File**: `app_backend/services/project_service.py:30-50`

**Solution**:
```python
from functools import lru_cache
from datetime import datetime, timedelta

class ProjectService:
    def __init__(self):
        self._cache_timestamp = None
        self._cache_ttl = timedelta(minutes=5)
    
    def _get_allowed_roots(self):
        now = datetime.now()
        if (self._cache_timestamp is None or 
            now - self._cache_timestamp > self._cache_ttl):
            self._allowed_roots_cache = self._compute_allowed_roots()
            self._cache_timestamp = now
        return self._allowed_roots_cache
```

**Expected Result**: Cache tự động refresh, không leak memory

---

## Priority 4: Architecture Improvements (Backlog)

### 4.1 EventHub Queue Size
**Impact**: ⭐⭐ (Tránh drop subscribers)  
**Effort**: 🔧 Low

**Problem**: Queue size=32 quá nhỏ, drop subscribers khi full

**File**: `app_backend/events/hub.py:20-30`

**Solution**:
```python
# Before
self._queues[subscriber_id] = asyncio.Queue(maxsize=32)

# After
self._queues[subscriber_id] = asyncio.Queue(maxsize=128)
```

---

### 4.2 Keyboard Listener Optimization
**Impact**: ⭐⭐ (Giảm re-subscription overhead)  
**Effort**: 🔧 Medium

**Problem**: Keyboard listener re-subscribe mỗi render

**File**: `app_desktop/src/features/editor/EditorWorkspacePage.tsx:300-350`

**Solution**:
```tsx
// Before
useEffect(() => {
  const handler = (e) => {
    if (e.key === 'Delete') deleteSelectedFrames();
    if (e.key === 's' && e.ctrlKey) saveProject();
  };
  window.addEventListener('keydown', handler);
  return () => window.removeEventListener('keydown', handler);
}, [deleteSelectedFrames, saveProject]); // ❌ Re-subscribe mỗi render

// After
const handlersRef = useRef({ deleteSelectedFrames, saveProject });
useEffect(() => { handlersRef.current = { deleteSelectedFrames, saveProject }; });

useEffect(() => {
  const handler = (e) => {
    if (e.key === 'Delete') handlersRef.current.deleteSelectedFrames();
    if (e.key === 's' && e.ctrlKey) handlersRef.current.saveProject();
  };
  window.addEventListener('keydown', handler);
  return () => window.removeEventListener('keydown', handler);
}, []); // ✅ Chỉ subscribe 1 lần
```

---

## Implementation Roadmap

### Week 1 (Tuần này)
- [x] Document performance issues
- [ ] Fix typing lag (1.1)
- [ ] Reduce polling interval (1.2)
- [ ] Fix SSE double-update (1.3)
- [ ] Add database indexes (2.1)

### Week 2
- [ ] Async autosave (2.2)
- [ ] Optimize get_current_project_summary (3.2)
- [ ] Add cache expiration (3.3)

### Week 3
- [ ] Split EditorWorkspacePage (3.1)
- [ ] EventHub queue size (4.1)
- [ ] Keyboard listener optimization (4.2)

---

## Testing Plan

### Performance Metrics (Before/After)

| Metric | Before | Target | How to Measure |
|--------|--------|--------|----------------|
| Typing lag | ~100-200ms | <50ms | Chrome DevTools Performance |
| /bootstrap response | ~500ms | <200ms | Network tab |
| RAG query time | ~200ms | <50ms | Backend logs |
| Re-renders per keystroke | 5-10 | 1-2 | React DevTools Profiler |
| Polling requests/min | 40 | 12 | Network tab |
| Autosave blocking time | ~50ms | 0ms (async) | Backend logs |

### Test Cases

1. **Typing test**: Gõ 100 ký tự liên tục, đo lag
2. **Batch processing test**: Chạy 25 frames, verify không crash
3. **SSE test**: Disconnect/reconnect, verify không duplicate updates
4. **Database test**: Query 1000 docs, verify <100ms
5. **Memory test**: Chạy app 1 giờ, verify không leak

---

## Risks & Mitigation

### Risk 1: SSE reliability
**Mitigation**: Giữ polling làm fallback, chỉ tăng interval

### Risk 2: Database migration
**Mitigation**: Indexes là additive, không break existing queries

### Risk 3: Async autosave race condition
**Mitigation**: Dùng lock/semaphore để serialize writes

---

## Success Criteria

- ✅ Typing không lag (<50ms latency)
- ✅ App cảm giác "snappy" khi thao tác
- ✅ Batch processing 25 frames không crash
- ✅ Code dễ đọc, dễ maintain (components <300 lines)
- ✅ Không có memory leak sau 1 giờ sử dụng

---

**End of Plan**
