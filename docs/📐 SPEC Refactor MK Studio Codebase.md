# 📐 SPEC: Refactor MK Studio Codebase

> Mục tiêu: Giảm nợ kỹ thuật, cải thiện maintainability. Zero behavior change.
> Mỗi spec là đơn vị độc lập. Làm theo thứ tự ưu tiên.

---

## 1. Backend Specs

### BE-01: Tách `openai_compatible_adapter.py`

**Hiện tại**: 2155 dòng, 1 file = HTTP client + 3 provider converters + 3 adapters + parser utils.

**Target**:
```
app_backend/adapters/ai/
├── __init__.py                     # re-export public API
├── client.py                       # OpenAICompatibleClient + transport profiles
├── format_converters.py            # Gemini/Anthropic/Ollama message converters
├── vision_adapter.py               # OpenAICompatibleVisionAdapter
├── summary_adapter.py              # OpenAICompatibleSummaryAdapter
├── embedding_adapter.py            # OpenAICompatibleEmbeddingAdapter
└── _parsers.py                     # text parsing, evidence building (private)
```

**Ràng buộc**:
- Mỗi file ≤400 dòng
- `__init__.py` re-export đúng tên cũ → zero import change ở caller
- Giữ nguyên class/tên method

**Acceptance**:
- `test_ai_adapter.py` pass 100%
- Import cũ vẫn hoạt động: `from app_backend.adapters.ai import OpenAICompatibleVisionAdapter`
- `python -m pytest tests/test_ai_adapter.py -v` — same count

---

### BE-02: Tách Route `settings.py`

**Hiện tại**: 700 dòng, 7 domain khác nhau.

**Target**:
```
app_backend/api/routes/
├── ai_settings.py      ← /api/settings/ai (AI provider config + test)
├── tts_settings.py     ← /api/settings/tts (TTS tool defaults + Vbee)
├── render_profile.py   ← /api/settings/render-profile (RenderProfile CRUD)
├── narration_style.py  ← /api/settings/narration-style
└── system.py           ← /api/system (giữ nguyên)
```

**Ràng buộc**:
- Mỗi router dùng `APIRouter(prefix="/api/settings/...", tags=["..."])`
- URL path không đổi
- Đăng ký trong `main.py` → xóa file cũ

**Acceptance**:
- `test_settings.py` + `test_settings_module.py` pass 100%
- Gọi API endpoint cũ vẫn 200

---

### BE-03: Strategy Pattern Cho `JobManager`

**Hiện tại**: 1 class 720 dòng, hardcode runner cho từng job_type.

**Target**:
```python
# app_backend/jobs/runners/__init__.py
class JobRunner(ABC):
    async def execute(self, job, *, cancel_check, on_progress, ...) -> Any

# app_backend/jobs/runners/pipeline_runner.py
class PipelineFrameRunner(JobRunner): ...
class PipelineBatchRunner(JobRunner): ...

# app_backend/jobs/runners/render_runner.py
class VideoRenderRunner(JobRunner): ...

# app_backend/jobs/runners/merge_runner.py
class MergeVideosRunner(JobRunner): ...
```

**JobManager** chỉ schedule:
```python
self._runners: dict[str, JobRunner] = {
    "pipeline.run-frame": PipelineFrameRunner(),
    "pipeline.run-batch": PipelineBatchRunner(),
    "render.video": VideoRenderRunner(),
    "render.full": VideoRenderRunner(),
    "merge.videos": MergeVideosRunner(),
}
async def run_job(self, job):
    return await self._runners[job.job_type].execute(job, ...)
```

**Ràng buộc**:
- Progress callback, cancel check, SSE publish vẫn do JobManager giữ (cross-cutting)
- Mỗi runner file ≤200 dòng
- Job type string là enum, ko hardcode

**Acceptance**:
- `test_job_manager.py` + `test_jobs.py` pass
- Job lifecycle (queued→running→completed) không đổi

---

### BE-04: Service Unit Tests

| Module | Spec File | Coverage Goal |
|--------|-----------|---------------|
| `services/project_service.py` | `tests/test_project_service.py` | Create, get, update, delete project. Edge: empty name, duplicate |
| `services/ffmpeg_builder.py` | `tests/test_ffmpeg_builder.py` | Concat, overlay, segment commands. Edge: missing input, special chars |
| `services/image_optimizer.py` | `tests/test_image_optimizer.py` | Format detection, quality param, resize. Edge: corrupt file |
| `services/omnivoice_tts.py` | `tests/test_omnivoice_tts.py` | API call construction, response parse. Edge: timeout, 4xx |
| `services/vbee_tts_client.py` | `tests/test_vbee_tts_client.py` | Auth token, TTS request. Edge: token expiry, bad voice ID |

**Ràng buộc**:
- Dùng pytest fixtures (theo pattern `conftest.py` hiện tại)
- Mock external HTTP calls
- Không cần integration — mock at service boundary

---

### BE-05: Module Tổ Chức Lại

**ffmpeg_builder.py**:
```
services/ffmpeg/
├── __init__.py              # re-export public API
├── concat.py                # _concat_simple, _concat_xfade_acrossfade
├── segment.py               # segment_* functions
├── overlay.py               # logo overlay
├── probe.py                 # ffprobe wrappers
└── _runner.py               # _run_ffmpeg, _run_ffmpeg_with_cpu_fallback
```

**tts_service.py**:
```
services/tts/
├── __init__.py
├── preprocessor.py          # _preprocess_tts_text, _clean_ocr_for_tts, soft_truncate
├── engine_resolver.py       # resolve engine, edge-tts voice listing
└── audio_utils.py           # audio file ops
```

**Ràng buộc**: Giống BE-01 — `__init__.py` re-export giữ API cũ.

---

## 2. Frontend Specs

### FE-01: Tách `CropModal.tsx`

**Hiện tại**: 1351 dòng, 1 component chứa canvas + zoom + toolbar + API.

**Target**:
```
features/downloadCrop/
├── CropModal.tsx              ← orchestrator ~300 dòng
├── useCropCanvas.ts           ← canvas render, mouse/touch events
├── useCropZoom.ts             ← zoom/pan state
├── CropToolbar.tsx            ← toolbar buttons
└── CropPreview.tsx            ← preview panel
```

**Ràng buộc**:
- `useCropCanvas` nhận canvas ref, trả về draw functions
- `useCropZoom` nhận min/max constraint constants — pure state hook
- `CropModal` chỉ import + compose
- Ko thay đổi CSS selector class name

**Acceptance**: Giao diện giống hệt, crop/drag/zoom hoạt động như cũ

---

### FE-02: Tách `usePipelineJobs.ts`

**Hiện tại**: 952 dòng, 1 hook quản lý submit + poll + progress.

**Target**:
```
pages/editor/
├── usePipelineJobs.ts         ← orchestrator ~200 dòng
├── usePipelineSubmit.ts       ← build payload + POST /pipeline/*
├── useJobPolling.ts           ← GET /jobs/{id} + SSE /events/stream
└── useRenderProgress.ts       ← deserialize + format progress
```

**Ràng buộc**:
- `useJobPolling` dùng `useEventStream` (đã có) nếu SSE, fallback polling
- `usePipelineSubmit` return promise, ko side effect
- Ko leak interval/subscription khi unmount

**Acceptance**: `usePipelineJobs.test.tsx` pass. Pipeline chạy đúng tiến trình.

---

### FE-03: Tách UI Monoliths

- `StoryMemoryModal.tsx` (1091 dòng) → orchestrator + `MemoryCharacterCard`, `MemoryTimeline`, `MemorySearchBar`, `MemoryDetailPanel`
- `StartScreenPage.tsx` (728 dòng) → `RecentProjectsList`, `QuickActions`
- `EditorAISettingsModal.tsx` (706 dòng) → `AIProviderForm`, `ModelRolesForm`, `NarrationSettingsForm`
- `EditorWorkspacePage.tsx` (945 dòng) → `EditorLayout` + page orchestrator

**Ràng buộc**: Mỗi file mới ≤300 dòng. Ko thay đổi behavior/UI.

---

### FE-04: TypeScript Type Generation

**Hiện tại**: 2 bộ types manually duplicate backend Pydantic schemas.

**Target**:
```bash
# Backend generate OpenAPI schema
python -c "from app_backend.main import create_app; import json; print(json.dumps(create_app().openapi()))" > schema.json

# Generate TS types
npx openapi-typescript schema.json -o app_desktop/src/api/generated.ts
```

**Ràng buộc**:
- Xóa `RenderProfileTypes.ts` thay bằng import từ `generated.ts`
- `editorTypes.ts` giữ lại types ko có trong OpenAPI (internal state types)
- `downloadCropShared.ts` giữ nguyên
- CI check: `npm run typegen` — fail nếu schema thay đổi

---

## 3. Test Specs

### TEST-01: Integration Tests Cho Pipeline
- Mock AI providers → test flow ko cần real API key
- Test: success path, provider timeout, provider blocked, bad response format

### TEST-02: Integration Tests Cho Story Brain
- CRUD via API → verify SQLite file
- Migration từ v1 → v2 schema
- Search after insert

### TEST-03: Integration Tests Cho Settings
- Save AI settings → load → verify field match
- Save malformed JSON → 422, ko crash
- Render profile roundtrip

### TEST-04: Integration Tests Cho TTS Engine Fallback
- edge-tts fail → gTTS fallback
- Cả 2 fail → error response

---

## 4. Task Execution Order

```
Phase 1 (Critical — 6-8 ngày):
  T-001 → T-004: BE-01 Tách adapter (cao nhất, dễ gây bug)
  T-005 → T-007: BE-02 Tách settings route
  T-008 → T-009: FE-01 Tách CropModal
  T-010 → T-011: FE-02 Tách usePipelineJobs

Phase 2 (Service Quality — 5-7 ngày):
  T-020 → T-023: BE-04 Service unit tests
  T-024 → T-027: BE-03 Strategy pattern JobManager

Phase 3 (UI — 5-6 ngày):
  T-030 → T-033: FE-03 Tách UI monoliths

Phase 4 (Module — 2-3 ngày):
  T-040 → T-041: BE-05 Module reorganization
  T-042: FE-04 TS type generation

Phase 5 (Integration Tests — 4-5 ngày):
  T-050 → T-053: TEST-01→04
```

---

## 5. Definition of Done

```
□ Code review
□ isort + black + flake8 pass (backend)
□ mypy pass (backend)
□ pytest pass (toàn bộ)
□ TypeScript compile pass (frontend)
□ File cũ xóa (ko giữ commented code)
□ Behavior unchanged — UI screenshot so sánh (nếu UI change)
□ Changelog updated (`docs/changes.md`)
```

---

## 6. Không Làm Trong Đợt Này

```
□ Thêm tính năng mới
□ Rewrite / đổi framework
□ Performance optimization
□ Database migration (SQLite schema)
□ Thêm dependency mới
```
