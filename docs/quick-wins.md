# Quick Wins - Immediate Actions (1-2 ngày)

**Mục tiêu:** Fix các vấn đề critical ngay lập tức để cải thiện stability và security

---

## 🔴 Priority 1: Critical Bug Fixes (2-3 giờ)

### Fix 1: Remove Duplicate Exception Handling

**File:** `app_backend/jobs/manager.py`

**Vị trí:** Lines 174-183

**Action:**
```bash
# Mở file và xóa lines 174-183
# Giữ lại chỉ exception handler đầu tiên (lines 163-173)
```

**Verification:**
```bash
# Test job failure handling
python -m pytest tests/test_job_manager.py::test_job_failure -v
```

**Estimated Time:** 15 phút

---

### Fix 2: Secure CORS Configuration

**File:** `app_backend/main.py`

**Current (Line 26-30):**
```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # ⚠️ INSECURE
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```

**Replace with:**
```python
import os

# Safe defaults for Electron app
ALLOWED_ORIGINS = os.getenv(
    "ALLOWED_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,file://"
).split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
)
```

**Update `.env.example`:**
```bash
# CORS Configuration
ALLOWED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,file://
```

**Verification:**
```bash
# Start backend
python app_backend/server_entry.py

# Test from browser console (should work)
fetch('http://127.0.0.1:8765/health')

# Test from unauthorized origin (should fail)
# Open https://example.com and try fetch
```

**Estimated Time:** 30 phút

---

### Fix 3: Add API Client Timeout

**File:** `app_desktop/src/api/client.ts`

**Add timeout constant:**
```typescript
const DEFAULT_TIMEOUT_MS = 30000; // 30 seconds
```

**Update fetchJson function:**
```typescript
export async function fetchJson<T>(
  url: string,
  options?: RequestInit & { timeout?: number }
): Promise<T> {
  const timeout = options?.timeout ?? DEFAULT_TIMEOUT_MS;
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
      const errorMessage =
        errorData.error ||
        errorData.detail ||
        `HTTP ${res.status}: ${res.statusText}`;
      throw new Error(errorMessage);
    }

    return await res.json();
  } catch (error: any) {
    clearTimeout(timeoutId);
    if (error.name === 'AbortError') {
      throw new Error(`Request timeout after ${timeout}ms`);
    }
    throw error;
  }
}
```

**Verification:**
```bash
# Rebuild frontend
cd app_desktop
npm run desktop:build

# Test with slow endpoint
# Should timeout after 30s
```

**Estimated Time:** 30 phút

---

## 🟡 Priority 2: Quick Improvements (3-4 giờ)

### Improvement 1: Add Structured Logging

**File:** `app_backend/core/logger.py` (new)

```python
import logging
import sys
from typing import Optional

def setup_logger(
    name: str,
    level: str = "INFO",
    format_string: Optional[str] = None
) -> logging.Logger:
    """Setup structured logger"""
    if format_string is None:
        format_string = (
            "%(asctime)s | %(levelname)-8s | "
            "%(name)s:%(funcName)s:%(lineno)d | "
            "%(message)s"
        )

    logger = logging.getLogger(name)
    logger.setLevel(getattr(logging, level.upper()))

    # Console handler
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(getattr(logging, level.upper()))
    formatter = logging.Formatter(format_string)
    handler.setFormatter(formatter)

    logger.addHandler(handler)
    return logger
```

**Update `server_entry.py`:**
```python
from app_backend.core.logger import setup_logger

def _configure_logging() -> None:
    # Setup root logger
    setup_logger("app_backend", level="INFO")
    setup_logger("uvicorn", level="INFO")
```

**Replace console.log in frontend:**

**File:** `app_desktop/src/lib/logger.ts` (new)

```typescript
type LogLevel = 'debug' | 'info' | 'warn' | 'error';

class Logger {
  private context: string;

  constructor(context: string) {
    this.context = context;
  }

  private log(level: LogLevel, message: string, ...args: any[]) {
    const timestamp = new Date().toISOString();
    const prefix = `[${timestamp}] [${level.toUpperCase()}] [${this.context}]`;

    switch (level) {
      case 'debug':
        console.debug(prefix, message, ...args);
        break;
      case 'info':
        console.info(prefix, message, ...args);
        break;
      case 'warn':
        console.warn(prefix, message, ...args);
        break;
      case 'error':
        console.error(prefix, message, ...args);
        break;
    }
  }

  debug(message: string, ...args: any[]) {
    this.log('debug', message, ...args);
  }

  info(message: string, ...args: any[]) {
    this.log('info', message, ...args);
  }

  warn(message: string, ...args: any[]) {
    this.log('warn', message, ...args);
  }

  error(message: string, ...args: any[]) {
    this.log('error', message, ...args);
  }
}

export function createLogger(context: string): Logger {
  return new Logger(context);
}
```

**Usage:**
```typescript
// Replace console.log with structured logging
import { createLogger } from '@/lib/logger';

const logger = createLogger('EditorWorkspace');

// Instead of: console.log('Loading project...')
logger.info('Loading project...');

// Instead of: console.error('Failed to load', error)
logger.error('Failed to load project', { error });
```

**Estimated Time:** 1 giờ

---

### Improvement 2: Add Request ID Tracing

**Backend - File:** `app_backend/middleware/request_id.py` (new)

```python
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
import uuid

class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        # Generate or use existing request ID
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id

        # Add to response headers
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response
```

**Add to `main.py`:**
```python
from app_backend.middleware.request_id import RequestIDMiddleware

app.add_middleware(RequestIDMiddleware)
```

**Frontend - Update `client.ts`:**
```typescript
export async function fetchJson<T>(
  url: string,
  options?: RequestInit & { timeout?: number }
): Promise<T> {
  // Generate request ID
  const requestId = `req_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;

  const headers = new Headers(options?.headers);
  headers.set('X-Request-ID', requestId);

  const timeout = options?.timeout ?? DEFAULT_TIMEOUT_MS;
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), timeout);

  try {
    const res = await fetch(url, {
      ...options,
      headers,
      signal: controller.signal,
    });
    clearTimeout(timeoutId);

    // Log request ID for debugging
    const responseRequestId = res.headers.get('X-Request-ID');
    console.debug(`Request ${requestId} -> Response ${responseRequestId}`);

    // ... rest of the code
  } catch (error: any) {
    console.error(`Request ${requestId} failed:`, error);
    throw error;
  }
}
```

**Estimated Time:** 45 phút

---

### Improvement 3: Add Health Check Endpoint

**File:** `app_backend/api/routes/health.py`

**Current:**
```python
@router.get("/health")
async def health_check():
    return {"status": "ok"}
```

**Enhanced:**
```python
from datetime import datetime
import psutil
import os

@router.get("/health")
async def health_check():
    """Enhanced health check with system info"""
    return {
        "status": "ok",
        "timestamp": datetime.now().isoformat(),
        "version": "0.2.0",
        "uptime_seconds": time.time() - START_TIME,
    }

@router.get("/health/detailed")
async def detailed_health_check():
    """Detailed health check with dependencies"""
    checks = {
        "api": "ok",
        "settings": "ok",
        "jobs": "ok",
    }

    # Check settings file
    try:
        from app_backend.core.settings import load_settings
        load_settings()
    except Exception as e:
        checks["settings"] = f"error: {str(e)}"

    # Check job manager
    try:
        from app_backend.api.deps import get_container
        container = get_container()
        job_manager = container.get_job_manager()
        active_jobs = len([j for j in job_manager.list_jobs() if j.status == "running"])
        checks["jobs"] = f"ok ({active_jobs} active)"
    except Exception as e:
        checks["jobs"] = f"error: {str(e)}"

    # System info
    system_info = {
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "memory_percent": psutil.virtual_memory().percent,
        "disk_percent": psutil.disk_usage('/').percent,
    }

    overall_status = "ok" if all(v == "ok" or v.startswith("ok (") for v in checks.values()) else "degraded"

    return {
        "status": overall_status,
        "timestamp": datetime.now().isoformat(),
        "checks": checks,
        "system": system_info,
    }
```

**Add to requirements.txt:**
```
psutil
```

**Estimated Time:** 30 phút

---

### Improvement 4: Add Error Recovery UI

**File:** `app_desktop/src/components/ErrorBanner.tsx` (new)

```typescript
import { useState } from 'react';

interface ErrorBannerProps {
  error: Error | string;
  onRetry?: () => void;
  onDismiss?: () => void;
}

export function ErrorBanner({ error, onRetry, onDismiss }: ErrorBannerProps) {
  const [dismissed, setDismissed] = useState(false);

  if (dismissed) return null;

  const errorMessage = typeof error === 'string' ? error : error.message;

  return (
    <div style={{
      padding: '12px 16px',
      backgroundColor: '#fee',
      border: '1px solid #fcc',
      borderRadius: '4px',
      marginBottom: '16px',
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'space-between',
    }}>
      <div style={{ flex: 1 }}>
        <strong>Lỗi:</strong> {errorMessage}
      </div>
      <div style={{ display: 'flex', gap: '8px' }}>
        {onRetry && (
          <button
            onClick={onRetry}
            style={{
              padding: '4px 12px',
              backgroundColor: '#fff',
              border: '1px solid #ccc',
              borderRadius: '4px',
              cursor: 'pointer',
            }}
          >
            Thử lại
          </button>
        )}
        {onDismiss && (
          <button
            onClick={() => {
              setDismissed(true);
              onDismiss();
            }}
            style={{
              padding: '4px 12px',
              backgroundColor: '#fff',
              border: '1px solid #ccc',
              borderRadius: '4px',
              cursor: 'pointer',
            }}
          >
            Đóng
          </button>
        )}
      </div>
    </div>
  );
}
```

**Usage in components:**
```typescript
function MyComponent() {
  const [error, setError] = useState<Error | null>(null);

  const loadData = async () => {
    try {
      setError(null);
      const data = await fetchJson('/api/data');
      setData(data);
    } catch (err) {
      setError(err as Error);
    }
  };

  return (
    <div>
      {error && (
        <ErrorBanner
          error={error}
          onRetry={loadData}
          onDismiss={() => setError(null)}
        />
      )}
      {/* rest of component */}
    </div>
  );
}
```

**Estimated Time:** 45 phút

---

## 🟢 Priority 3: Documentation & Setup (1-2 giờ)

### Doc 1: Update README with Quick Start

**File:** `README.md`

**Add section:**
```markdown
## Development Quick Start

### Prerequisites
- Python 3.11+
- Node.js 18+
- Git

### First Time Setup

1. Clone and enter directory:
```bash
git clone <repo-url>
cd mk-studio
```

2. Setup Python environment:
```bash
python -m venv venv
.\venv\Scripts\activate  # Windows
source venv/bin/activate  # Linux/Mac
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

3. Setup Node.js dependencies:
```bash
cd app_desktop
npm install
cd ..
```

4. Configure environment:
```bash
copy .env.example .env
# Edit .env and add your API keys
```

5. Run the app:
```bash
run.bat  # Windows
# or
python app_backend/server_entry.py &  # Start backend
cd app_desktop && npm run desktop:dev  # Start frontend
```

### Common Commands

```bash
# Backend
python app_backend/server_entry.py          # Start backend server
python -m pytest tests -v                   # Run tests
python -m black app_backend tests           # Format code
python -m mypy app_backend                  # Type check

# Frontend
cd app_desktop
npm run desktop:dev                         # Dev mode (hot reload)
npm run desktop:build                       # Build production
npm run electron:run                        # Run built app
npm test                                    # Run tests (when added)

# Unified (Windows)
run.bat                                     # Build and run
run.bat fast                                # Run without rebuild
run.bat dev                                 # Dev mode
```

### Troubleshooting

**Backend won't start:**
- Check Python version: `python --version` (should be 3.11+)
- Check dependencies: `pip list`
- Check port 8765 is free: `netstat -ano | findstr :8765`

**Frontend won't build:**
- Delete node_modules: `rm -rf app_desktop/node_modules`
- Reinstall: `cd app_desktop && npm install`
- Clear cache: `npm cache clean --force`

**App crashes on startup:**
- Check backend logs in terminal
- Check frontend console in DevTools (Ctrl+Shift+I)
- Check settings.json is valid JSON
```

**Estimated Time:** 30 phút

---

### Doc 2: Create CONTRIBUTING.md

**File:** `CONTRIBUTING.md` (new)

```markdown
# Contributing to MK Studio

## Code Style

### Python
- Follow PEP 8
- Use Black for formatting (line length 100)
- Use type hints
- Write docstrings for public functions

```bash
# Before committing
python -m isort app_backend tests
python -m black app_backend tests
python -m flake8 app_backend tests
python -m mypy app_backend
```

### TypeScript
- Use TypeScript strict mode
- Prefer functional components
- Use meaningful variable names
- Add JSDoc for complex functions

```bash
# Before committing
cd app_desktop
npm run lint  # (when added)
npm run type-check  # (when added)
```

## Testing

### Backend Tests
```bash
# Run all tests
python -m pytest tests -v

# Run specific test
python -m pytest tests/test_job_manager.py -v

# Run with coverage
python -m pytest tests --cov=app_backend --cov-report=html
```

### Frontend Tests
```bash
cd app_desktop
npm test  # (when added)
```

## Commit Messages

Use conventional commits format:

```
<type>(<scope>): <subject>

<body>

<footer>
```

Types:
- `feat`: New feature
- `fix`: Bug fix
- `docs`: Documentation
- `style`: Formatting
- `refactor`: Code restructuring
- `test`: Adding tests
- `chore`: Maintenance

Examples:
```
feat(editor): add frame context menu
fix(api): handle timeout in fetchJson
docs(readme): update quick start guide
refactor(backend): split ProjectService into smaller services
```

## Pull Request Process

1. Create feature branch: `git checkout -b feat/my-feature`
2. Make changes and commit
3. Run tests and linters
4. Push and create PR
5. Wait for review
6. Address feedback
7. Merge when approved

## Questions?

Open an issue or ask in discussions.
```

**Estimated Time:** 30 phút

---

## Checklist - Quick Wins

### Critical Fixes (Must Do Today)
- [ ] Remove duplicate exception handling
- [ ] Fix CORS configuration
- [ ] Add API client timeout
- [ ] Test all fixes

### Quick Improvements (Do This Week)
- [ ] Add structured logging
- [ ] Add request ID tracing
- [ ] Enhance health check endpoint
- [ ] Add error recovery UI

### Documentation (Nice to Have)
- [ ] Update README with quick start
- [ ] Create CONTRIBUTING.md
- [ ] Add inline code comments

---

## Verification Script

**File:** `scripts/verify_quick_wins.py` (new)

```python
#!/usr/bin/env python3
"""Verify quick wins are implemented correctly"""

import sys
from pathlib import Path

def check_duplicate_exception_removed():
    """Check duplicate exception handling is removed"""
    manager_file = Path("app_backend/jobs/manager.py")
    content = manager_file.read_text()

    # Count "except Exception as e:" occurrences in _run_pipeline_batch
    count = content.count("except Exception as e:")

    if count > 1:
        print("❌ Duplicate exception handling still exists")
        return False
    print("✅ Duplicate exception handling removed")
    return True

def check_cors_fixed():
    """Check CORS is properly configured"""
    main_file = Path("app_backend/main.py")
    content = main_file.read_text()

    if 'allow_origins=["*"]' in content:
        print("❌ CORS still allows all origins")
        return False
    if "ALLOWED_ORIGINS" in content:
        print("✅ CORS properly configured")
        return True
    print("⚠️  CORS configuration unclear")
    return False

def check_timeout_added():
    """Check API client has timeout"""
    client_file = Path("app_desktop/src/api/client.ts")
    content = client_file.read_text()

    if "timeout" in content.lower() and "abortsignal" in content.lower():
        print("✅ API client timeout implemented")
        return True
    print("❌ API client timeout not found")
    return False

def main():
    print("Verifying Quick Wins Implementation...\n")

    checks = [
        check_duplicate_exception_removed(),
        check_cors_fixed(),
        check_timeout_added(),
    ]

    print(f"\nResults: {sum(checks)}/{len(checks)} checks passed")

    if all(checks):
        print("\n🎉 All quick wins implemented!")
        return 0
    else:
        print("\n⚠️  Some quick wins still need work")
        return 1

if __name__ == "__main__":
    sys.exit(main())
```

**Run verification:**
```bash
python scripts/verify_quick_wins.py
```

---

## Time Estimate Summary

| Task | Time | Priority |
|------|------|----------|
| Remove duplicate exception | 15 min | 🔴 Critical |
| Fix CORS | 30 min | 🔴 Critical |
| Add API timeout | 30 min | 🔴 Critical |
| Add structured logging | 1 hour | 🟡 High |
| Add request ID tracing | 45 min | 🟡 High |
| Enhance health check | 30 min | 🟡 High |
| Add error recovery UI | 45 min | 🟡 High |
| Update README | 30 min | 🟢 Medium |
| Create CONTRIBUTING.md | 30 min | 🟢 Medium |

**Total Time:** ~5-6 giờ

**Recommended Schedule:**
- **Day 1 Morning (2-3h):** Critical fixes + testing
- **Day 1 Afternoon (2-3h):** Quick improvements
- **Day 2 Morning (1-2h):** Documentation + verification

---

## Success Criteria

After completing quick wins:
- ✅ Zero critical bugs
- ✅ CORS properly secured
- ✅ No hanging requests
- ✅ Structured logging in place
- ✅ Error recovery UI available
- ✅ Documentation updated
- ✅ All verification checks pass
