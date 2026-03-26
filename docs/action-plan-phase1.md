# Phase 1: Stabilization - Action Plan Chi Tiết

**Timeline:** 2-3 tuần
**Mục tiêu:** Fix critical issues, establish testing foundation

---

## Week 1: Critical Fixes

### Day 1-2: Backend Critical Fixes

#### Task 1.1: Fix Duplicate Exception Handling ⚠️ CRITICAL
**File:** `app_backend/jobs/manager.py`
**Lines:** 163-183

**Current Code:**
```python
# Lines 163-173: First exception handler
except Exception as e:
    logger.error(f"Pipeline batch failed: {e}")
    await self._update_job(
        job_id,
        status="failed",
        error=str(e),
        progress=0.0,
    )
    return

# Lines 174-183: DUPLICATE (dead code)
except Exception as e:
    logger.error(f"Pipeline batch failed: {e}")
    await self._update_job(
        job_id,
        status="failed",
        error=str(e),
        progress=0.0,
    )
    return
```

**Fix:**
```python
# Remove lines 174-183 completely
# Keep only lines 163-173
```

**Testing:**
- [ ] Verify exception handling still works
- [ ] Test with intentional pipeline failure
- [ ] Check job status updates correctly

---

#### Task 1.2: Fix CORS Security ⚠️ CRITICAL
**File:** `app_backend/main.py`
**Lines:** 26-30

**Current Code:**
```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # ⚠️ SECURITY RISK
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

**Fix:**
```python
import os

# Get allowed origins from environment or use safe defaults
ALLOWED_ORIGINS = os.getenv(
    "ALLOWED_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,file://"
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)
```

**Testing:**
- [ ] Test Electron app can still connect
- [ ] Test dev server (localhost:5173) works
- [ ] Verify unauthorized origins are blocked

---

#### Task 1.3: Add Request Validation Middleware
**File:** `app_backend/middleware/validation.py` (new)

**Implementation:**
```python
from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
import time

class RequestValidationMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Add request ID for tracing
        request.state.request_id = f"{time.time()}-{id(request)}"

        # Validate content-type for POST/PATCH
        if request.method in ["POST", "PATCH"]:
            content_type = request.headers.get("content-type", "")
            if not content_type.startswith("application/json"):
                return JSONResponse(
                    status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                    content={
                        "ok": False,
                        "data": None,
                        "error": "Content-Type must be application/json"
                    }
                )

        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response
```

**Integration in `main.py`:**
```python
from app_backend.middleware.validation import RequestValidationMiddleware

app.add_middleware(RequestValidationMiddleware)
```

---

#### Task 1.4: Implement Settings Caching
**File:** `app_backend/core/settings.py`

**Current Issue:** Reads/writes JSON on every access

**Refactor:**
```python
from typing import Optional
from datetime import datetime, timedelta
import threading

class SettingsManager:
    def __init__(self, settings_path: str):
        self._path = settings_path
        self._cache: Optional[dict] = None
        self._cache_time: Optional[datetime] = None
        self._cache_ttl = timedelta(seconds=30)
        self._lock = threading.Lock()

    def load(self) -> dict:
        with self._lock:
            now = datetime.now()
            if (self._cache is None or
                self._cache_time is None or
                now - self._cache_time > self._cache_ttl):
                # Cache miss or expired
                self._cache = self._load_from_disk()
                self._cache_time = now
            return self._cache.copy()

    def save(self, settings: dict) -> None:
        with self._lock:
            self._save_to_disk(settings)
            self._cache = settings.copy()
            self._cache_time = datetime.now()

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cache = None
            self._cache_time = None
```

**Testing:**
- [ ] Verify cache hit/miss behavior
- [ ] Test concurrent access
- [ ] Measure performance improvement

---

### Day 3-4: Frontend Critical Fixes

#### Task 1.5: Add API Client Timeout
**File:** `app_desktop/src/api/client.ts`

**Current Code:**
```typescript
export async function fetchJson<T>(
  url: string,
  options?: RequestInit
): Promise<T> {
  const res = await fetch(url, options);
  // No timeout handling
}
```

**Fix:**
```typescript
const DEFAULT_TIMEOUT = 30000; // 30 seconds

export async function fetchJson<T>(
  url: string,
  options?: RequestInit & { timeout?: number }
): Promise<T> {
  const timeout = options?.timeout ?? DEFAULT_TIMEOUT;
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeout);

  try {
    const res = await fetch(url, {
      ...options,
      signal: controller.signal,
    });
    clearTimeout(timeoutId);

    if (!res.ok) {
      const errorData = await res.json().catch(() => ({}));
      throw new Error(
        errorData.error ||
        errorData.detail ||
        `HTTP ${res.status}: ${res.statusText}`
      );
    }

    return await res.json();
  } catch (error) {
    clearTimeout(timeoutId);
    if (error.name === 'AbortError') {
      throw new Error(`Request timeout after ${timeout}ms`);
    }
    throw error;
  }
}
```

---

#### Task 1.6: Implement Request Cancellation
**File:** `app_desktop/src/hooks/useAbortableRequest.ts` (new)

**Implementation:**
```typescript
import { useEffect, useRef } from 'react';

export function useAbortableRequest() {
  const abortControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      // Cleanup on unmount
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
    };
  }, []);

  const makeRequest = async <T>(
    requestFn: (signal: AbortSignal) => Promise<T>
  ): Promise<T> => {
    // Cancel previous request
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }

    // Create new controller
    abortControllerRef.current = new AbortController();

    try {
      return await requestFn(abortControllerRef.current.signal);
    } catch (error) {
      if (error.name === 'AbortError') {
        console.log('Request cancelled');
      }
      throw error;
    }
  };

  return { makeRequest };
}
```

**Usage Example:**
```typescript
function MyComponent() {
  const { makeRequest } = useAbortableRequest();

  const loadData = async () => {
    try {
      const data = await makeRequest((signal) =>
        fetchJson('/api/data', { signal })
      );
      setData(data);
    } catch (error) {
      // Handle error
    }
  };
}
```

---

#### Task 1.7: Add Error Boundaries for localStorage
**File:** `app_desktop/src/components/ErrorBoundary.tsx` (new)

**Implementation:**
```typescript
import React, { Component, ReactNode } from 'react';

interface Props {
  children: ReactNode;
  fallback?: ReactNode;
}

interface State {
  hasError: boolean;
  error?: Error;
}

export class ErrorBoundary extends Component<Props, State> {
  constructor(props: Props) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: React.ErrorInfo) {
    console.error('ErrorBoundary caught:', error, errorInfo);
  }

  render() {
    if (this.state.hasError) {
      return this.props.fallback || (
        <div style={{ padding: '20px', color: 'red' }}>
          <h2>Đã xảy ra lỗi</h2>
          <p>{this.state.error?.message}</p>
          <button onClick={() => this.setState({ hasError: false })}>
            Thử lại
          </button>
        </div>
      );
    }

    return this.props.children;
  }
}
```

**Safe localStorage wrapper:**
```typescript
// src/lib/storage.ts
export const safeLocalStorage = {
  getItem(key: string): string | null {
    try {
      return localStorage.getItem(key);
    } catch (error) {
      console.error('localStorage.getItem failed:', error);
      return null;
    }
  },

  setItem(key: string, value: string): boolean {
    try {
      localStorage.setItem(key, value);
      return true;
    } catch (error) {
      console.error('localStorage.setItem failed:', error);
      return false;
    }
  },

  removeItem(key: string): boolean {
    try {
      localStorage.removeItem(key);
      return true;
    } catch (error) {
      console.error('localStorage.removeItem failed:', error);
      return false;
    }
  }
};
```

---

### Day 5: Testing Infrastructure Setup

#### Task 1.8: Setup Backend Testing
**Files to create:**
- `tests/conftest.py`
- `tests/test_job_manager.py`
- `tests/test_api_client.py`

**conftest.py:**
```python
import pytest
from fastapi.testclient import TestClient
from app_backend.main import create_app

@pytest.fixture
def client():
    app = create_app()
    return TestClient(app)

@pytest.fixture
def mock_settings(tmp_path):
    settings_file = tmp_path / "settings.json"
    settings_file.write_text('{}')
    return str(settings_file)
```

**test_job_manager.py:**
```python
import pytest
from app_backend.jobs.manager import JobManager

@pytest.mark.asyncio
async def test_job_execution():
    manager = JobManager()

    async def dummy_task():
        return "success"

    job_id = await manager.submit_job("test", dummy_task)
    assert job_id is not None

    job = manager.get_job(job_id)
    assert job is not None
    assert job.status in ["queued", "running", "completed"]

@pytest.mark.asyncio
async def test_job_cancellation():
    manager = JobManager()

    async def long_task():
        import asyncio
        await asyncio.sleep(10)

    job_id = await manager.submit_job("test", long_task)
    await manager.cancel_job(job_id)

    job = manager.get_job(job_id)
    assert job.status == "cancelled"
```

---

#### Task 1.9: Setup Frontend Testing
**Files to create:**
- `app_desktop/vitest.config.ts`
- `app_desktop/src/api/__tests__/client.test.ts`

**vitest.config.ts:**
```typescript
import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: './src/test/setup.ts',
  },
});
```

**client.test.ts:**
```typescript
import { describe, it, expect, vi } from 'vitest';
import { fetchJson } from '../client';

describe('fetchJson', () => {
  it('should handle successful response', async () => {
    global.fetch = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ data: 'test' }),
    });

    const result = await fetchJson('/test');
    expect(result).toEqual({ data: 'test' });
  });

  it('should handle timeout', async () => {
    global.fetch = vi.fn().mockImplementation(
      () => new Promise((resolve) => setTimeout(resolve, 100000))
    );

    await expect(
      fetchJson('/test', { timeout: 100 })
    ).rejects.toThrow('timeout');
  });
});
```

**Install dependencies:**
```bash
cd app_desktop
npm install -D vitest @vitest/ui jsdom @testing-library/react @testing-library/jest-dom
```

---

## Week 2-3: Architecture Improvements

### Backend Refactoring

#### Task 2.1: Split ProjectService
**Goal:** Break 282-line service into 3 smaller services

**New Structure:**
```
app_backend/services/
├── project_file_service.py      # File I/O operations
├── frame_service.py              # Frame CRUD
├── media_import_service.py       # Import logic
└── project_service.py            # Orchestration (thin layer)
```

**project_file_service.py:**
```python
from pathlib import Path
import json
from typing import Optional

class ProjectFileService:
    """Handles project file I/O operations"""

    def load_project(self, path: str) -> dict:
        """Load project from .mk or .json file"""
        project_path = Path(path)
        if not project_path.exists():
            raise FileNotFoundError(f"Project not found: {path}")

        with open(project_path, 'r', encoding='utf-8') as f:
            return json.load(f)

    def save_project(self, path: str, data: dict) -> None:
        """Save project to .mk file"""
        project_path = Path(path)
        project_path.parent.mkdir(parents=True, exist_ok=True)

        with open(project_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def create_project_folder(self, parent: str, name: str) -> str:
        """Create project folder and return path"""
        folder = Path(parent) / name
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder)
```

**frame_service.py:**
```python
from typing import List, Optional

class FrameService:
    """Handles frame CRUD operations"""

    def get_frame(self, frames: List[dict], index: int) -> Optional[dict]:
        """Get frame by index"""
        if 0 <= index < len(frames):
            return frames[index]
        return None

    def add_frame(self, frames: List[dict], frame: dict) -> List[dict]:
        """Add new frame"""
        frames.append(frame)
        return frames

    def update_frame(self, frames: List[dict], index: int, updates: dict) -> List[dict]:
        """Update frame at index"""
        if 0 <= index < len(frames):
            frames[index].update(updates)
        return frames

    def delete_frame(self, frames: List[dict], index: int) -> List[dict]:
        """Delete frame at index"""
        if 0 <= index < len(frames):
            frames.pop(index)
        return frames
```

**media_import_service.py:**
```python
from pathlib import Path
from typing import List
import shutil

class MediaImportService:
    """Handles media file import operations"""

    def import_images(
        self,
        source_paths: List[str],
        project_folder: str
    ) -> List[dict]:
        """Import images into project"""
        frames = []
        media_folder = Path(project_folder) / "media"
        media_folder.mkdir(exist_ok=True)

        for src in source_paths:
            src_path = Path(src)
            if not src_path.exists():
                continue

            # Copy to project media folder
            dest = media_folder / src_path.name
            shutil.copy2(src, dest)

            frames.append({
                "image": str(dest.relative_to(project_folder)),
                "text": "",
                "status": "pending"
            })

        return frames
```

**Refactored project_service.py:**
```python
class ProjectService:
    """Orchestrates project operations"""

    def __init__(
        self,
        file_service: ProjectFileService,
        frame_service: FrameService,
        media_service: MediaImportService
    ):
        self._file = file_service
        self._frame = frame_service
        self._media = media_service
        self._current_project: Optional[dict] = None
        self._current_path: Optional[str] = None

    def create_project(self, parent: str, name: str) -> dict:
        """Create new project"""
        folder = self._file.create_project_folder(parent, name)
        project_path = Path(folder) / f"{name}.mk"

        project_data = {
            "name": name,
            "frames": [],
            "metadata": {}
        }

        self._file.save_project(str(project_path), project_data)
        self._current_project = project_data
        self._current_path = str(project_path)

        return project_data

    # ... other orchestration methods
```

---

#### Task 2.2: Add Job Persistence
**File:** `app_backend/jobs/persistence.py` (new)

**Implementation:**
```python
import sqlite3
from typing import Optional, List
from datetime import datetime
import json

class JobPersistence:
    """Persist jobs to SQLite"""

    def __init__(self, db_path: str):
        self._db_path = db_path
        self._init_db()

    def _init_db(self):
        with sqlite3.connect(self._db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    progress REAL DEFAULT 0.0,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    metadata TEXT
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_jobs_status
                ON jobs(status)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_jobs_created
                ON jobs(created_at DESC)
            """)

    def save_job(self, job: dict) -> None:
        """Save or update job"""
        with sqlite3.connect(self._db_path) as conn:
            conn.execute("""
                INSERT OR REPLACE INTO jobs
                (id, type, status, progress, error, created_at, updated_at, metadata)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                job['id'],
                job['type'],
                job['status'],
                job.get('progress', 0.0),
                job.get('error'),
                job.get('created_at', datetime.now().isoformat()),
                datetime.now().isoformat(),
                json.dumps(job.get('metadata', {}))
            ))

    def load_job(self, job_id: str) -> Optional[dict]:
        """Load job by ID"""
        with sqlite3.connect(self._db_path) as conn:
            conn.row_factory = sqlite3.Row
            cursor = conn.execute(
                "SELECT * FROM jobs WHERE id = ?",
                (job_id,)
            )
            row = cursor.fetchone()
            if row:
                return dict(row)
        return None

    def list_jobs(
        self,
        status: Optional[str] = None,
        limit: int = 100
    ) -> List[dict]:
        """List jobs with optional status filter"""
        with sqlite3.connect(self._db_path) as conn:
            conn.row_factory = sqlite3.Row
            if status:
                cursor = conn.execute(
                    "SELECT * FROM jobs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit)
                )
            else:
                cursor = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                    (limit,)
                )
            return [dict(row) for row in cursor.fetchall()]
```

**Integration in JobManager:**
```python
class JobManager:
    def __init__(self, persistence: Optional[JobPersistence] = None):
        self._jobs: Dict[str, Job] = {}
        self._persistence = persistence

        # Restore jobs from persistence
        if self._persistence:
            self._restore_jobs()

    def _restore_jobs(self):
        """Restore jobs from persistence on startup"""
        jobs = self._persistence.list_jobs(status="running")
        for job_data in jobs:
            # Mark as failed (app was restarted)
            job_data['status'] = 'failed'
            job_data['error'] = 'App restarted'
            self._persistence.save_job(job_data)
```

---

### Frontend Refactoring

#### Task 2.3: Break Down EditorWorkspacePage
**Current:** 1,541 lines in one file
**Target:** 4-5 files, each <400 lines

**New Structure:**
```
src/pages/editor/
├── EditorWorkspacePage.tsx       # Main container (~200 lines)
├── components/
│   ├── EditorHeader.tsx          # Toolbar, actions (~150 lines)
│   ├── EditorFrameList.tsx       # Left panel (~300 lines)
│   ├── EditorFrameDetail.tsx     # Right panel (~250 lines)
│   ├── EditorStatusBar.tsx       # Bottom bar (~100 lines)
│   └── EditorContextMenu.tsx     # Right-click menu (~100 lines)
└── hooks/
    ├── useEditorState.ts         # State management
    ├── useFrameSelection.ts      # Frame selection logic
    └── useJobProgress.ts         # Job progress tracking
```

**EditorWorkspacePage.tsx (refactored):**
```typescript
import { EditorHeader } from './components/EditorHeader';
import { EditorFrameList } from './components/EditorFrameList';
import { EditorFrameDetail } from './components/EditorFrameDetail';
import { EditorStatusBar } from './components/EditorStatusBar';
import { useEditorState } from './hooks/useEditorState';

export function EditorWorkspacePage() {
  const {
    project,
    frames,
    selectedIndex,
    jobStatus,
    actions
  } = useEditorState();

  return (
    <div className="editor-workspace">
      <EditorHeader
        project={project}
        onAction={actions.handleAction}
      />

      <div className="editor-content">
        <EditorFrameList
          frames={frames}
          selectedIndex={selectedIndex}
          onSelect={actions.selectFrame}
        />

        <EditorFrameDetail
          frame={frames[selectedIndex]}
          onUpdate={actions.updateFrame}
        />
      </div>

      <EditorStatusBar
        jobStatus={jobStatus}
        frameCount={frames.length}
      />
    </div>
  );
}
```

---

## Testing Checklist

### Backend Tests
- [ ] Job execution and cancellation
- [ ] Job persistence and recovery
- [ ] Settings caching
- [ ] CORS restrictions
- [ ] Request validation
- [ ] Service layer refactoring

### Frontend Tests
- [ ] API client timeout
- [ ] Request cancellation
- [ ] Error boundaries
- [ ] Component rendering
- [ ] State management
- [ ] Event handling

### Integration Tests
- [ ] End-to-end project creation
- [ ] Frame processing workflow
- [ ] Download & crop workflow
- [ ] Settings persistence

### Manual Testing
- [ ] App startup and shutdown
- [ ] Window management
- [ ] Backend health check
- [ ] Error recovery

---

## Deliverables

### Week 1
- ✅ All critical bugs fixed
- ✅ Request validation middleware
- ✅ Settings caching implemented
- ✅ API client timeout and cancellation
- ✅ Testing infrastructure setup
- ✅ Test coverage >10%

### Week 2-3
- ✅ ProjectService split into 3 services
- ✅ Job persistence implemented
- ✅ EditorWorkspacePage refactored
- ✅ CropModal refactored
- ✅ Test coverage >30%
- ✅ All components <500 lines
- ✅ All services <200 lines

---

## Success Metrics

- **Code Quality:** No files >500 lines
- **Test Coverage:** >30% for critical paths
- **Performance:** Settings access <10ms (cached)
- **Stability:** Zero critical bugs in testing
- **Security:** CORS properly configured
- **Maintainability:** Clear separation of concerns
