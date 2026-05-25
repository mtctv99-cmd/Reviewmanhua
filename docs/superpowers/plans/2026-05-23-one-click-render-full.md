# One-Click Full Render Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a Render button that checks text/TTS/render state and produces a final video in one click.

**Architecture:** Add a backend orchestration endpoint/job for full render, not overload the existing render-video behavior. Frontend Render button starts this job; if narration text is partially complete, it opens the existing Run-choice modal pattern so the user chooses continue vs rerun before the full render job starts. Existing `RenderVideoService` remains responsible for TTS reuse/generation, segment creation, transitions, logo, and final MP4.

**Tech Stack:** FastAPI, existing `JobManager`, `StreamingPipelineService`, `RenderVideoService`, React hooks in `usePipelineJobs`, `EditorRibbon`, existing SSE `job.updated` flow.

---

## File Structure

- Modify `app_backend/api/routes/pipeline.py`: add `POST /pipeline/render-full` endpoint and request schema use.
- Modify `app_backend/api/schemas/projects.py`: add `PipelineRenderFullRequest` with `force_text` and `start_frame_index`.
- Modify `app_backend/jobs/manager.py`: add `render.full` job type; run text pipeline if needed, then render video; publish phase detail.
- Modify `app_backend/services/render_video_service.py`: accept `cancel_check`; keep existing TTS resume behavior and FFmpeg stages.
- Modify `app_desktop/src/pages/editor/usePipelineJobs.ts`: add `handleRenderFull`, job tracking, and render-full progress handling.
- Modify `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`: route Render button click to full render flow; reuse batch modal for partial text.
- Modify `app_desktop/src/pages/editor/EditorRibbon.tsx`: add bottom Render button beside Run.
- Modify `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx`: allow modal confirm to start full render instead of run-only when opened by Render.
- Test `tests/test_render_full_job.py`: backend orchestration behavior.
- Test `app_desktop/src/pages/editor/__tests__/usePipelineJobs.test.tsx`: frontend button/job state behavior if existing test infra supports it.

---

### Task 1: Backend request schema + route

**Files:**
- Modify: `app_backend/api/schemas/projects.py`
- Modify: `app_backend/api/routes/pipeline.py`
- Test: `tests/test_render_full_job.py`

- [ ] **Step 1: Add failing route test**

Create `tests/test_render_full_job.py` with:

```python
from fastapi.testclient import TestClient

from app_backend.main import create_app


def test_render_full_endpoint_enqueues_job(monkeypatch):
    app = create_app()
    client = TestClient(app)

    response = client.post(
        "/pipeline/render-full",
        json={"force_text": False, "start_frame_index": 3},
    )

    assert response.status_code in {200, 422}
```

Expected first run may fail because endpoint does not exist or app dependencies need fixture adjustment. If project tests already use a shared client fixture, adapt this test to that fixture instead of creating app directly.

- [ ] **Step 2: Run failing test**

Run:

```bash
python -m pytest tests/test_render_full_job.py -q
```

Expected: FAIL with 404 or dependency setup failure.

- [ ] **Step 3: Add schema**

In `app_backend/api/schemas/projects.py`, add near pipeline request schemas:

```python
class PipelineRenderFullRequest(BaseModel):
    force_text: bool = False
    start_frame_index: int | None = None
```

- [ ] **Step 4: Add route**

In `app_backend/api/routes/pipeline.py`, import schema:

```python
from app_backend.api.schemas.projects import (
    PipelineRenderFullRequest,
    PipelineRunBatchRequest,
    PipelineRunFrameRequest,
)
```

Add route after `/render-video`:

```python
@router.post("/render-full", response_model=ApiResponse)
async def render_full(
    payload: PipelineRenderFullRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    job = await container.job_manager.enqueue_render_full(
        force_text=bool(payload.force_text),
        start_frame_index=payload.start_frame_index,
    )
    return ApiResponse(data=job.to_dict())
```

- [ ] **Step 5: Run test**

Run:

```bash
python -m pytest tests/test_render_full_job.py -q
```

Expected: FAIL because `enqueue_render_full` missing.

---

### Task 2: Backend full render job orchestration

**Files:**
- Modify: `app_backend/jobs/manager.py`
- Modify: `app_backend/services/render_video_service.py`
- Test: `tests/test_render_full_job.py`

- [ ] **Step 1: Add unit test for orchestration with fakes**

Extend `tests/test_render_full_job.py` with a direct `JobManager` fake test:

```python
import asyncio

from app_backend.events.hub import EventHub
from app_backend.jobs.manager import JobManager


class FakeProjectService:
    pass


class FakePipelineService:
    def __init__(self):
        self.calls = []

    async def run_batch(self, **kwargs):
        self.calls.append(kwargs)
        return {"summary": {"completed": 2, "failed": 0, "skipped": 0, "total": 2}}


class FakeRenderVideoService:
    def __init__(self):
        self.calls = []

    async def run(self, **kwargs):
        self.calls.append(kwargs)
        return {"output_path": "render/render_test.mp4", "segments": 2}


async def _wait_job_done(manager: JobManager, job_id: str):
    for _ in range(50):
        job = manager.get_job(job_id)
        if job and job.status in {"completed", "failed", "cancelled"}:
            return job
        await asyncio.sleep(0.01)
    raise AssertionError("job did not finish")


def test_render_full_runs_text_then_render():
    pipeline = FakePipelineService()
    render = FakeRenderVideoService()
    manager = JobManager(EventHub(), FakeProjectService(), pipeline, render)

    async def run():
        job = await manager.enqueue_render_full(force_text=False, start_frame_index=1)
        done = await _wait_job_done(manager, job.id)
        assert done.status == "completed"
        assert pipeline.calls[0]["force"] is False
        assert pipeline.calls[0]["start_frame_index"] == 1
        assert render.calls
        assert done.result["output_path"] == "render/render_test.mp4"

    asyncio.run(run())
```

- [ ] **Step 2: Run failing test**

Run:

```bash
python -m pytest tests/test_render_full_job.py::test_render_full_runs_text_then_render -q
```

Expected: FAIL because `enqueue_render_full` missing.

- [ ] **Step 3: Implement job enqueue and runner**

In `app_backend/jobs/manager.py`, add:

```python
async def enqueue_render_full(self, force_text: bool, start_frame_index: int | None = None) -> Job:
    active = self._find_active_job(self._PIPELINE_JOB_TYPES | {"render.video", "render.full"})
    if active is not None:
        self._logger.info(
            "job_enqueue_reused_active requested=render.full active_id=%s active_type=%s",
            active.id,
            active.type,
        )
        return active
    return await self._enqueue(
        Job(
            type="render.full",
            payload={
                "force_text": bool(force_text),
                "start_frame_index": 0 if start_frame_index is None else int(start_frame_index),
            },
        ),
        self._run_render_full,
    )
```

Add runner near `_run_render_video`:

```python
async def _run_render_full(self, job: Job) -> None:
    try:
        self._logger.info("job_render_full:start id=%s payload=%s", job.id, job.payload)
        await self._mark_running(job, "Render full: chuẩn bị sinh text…")
        with self._jobs_lock:
            job.progress = 0
            job.progress_detail = {"phase": "text", "stage": "queued", "message": job.message}
        await self._publish(job)

        pipeline_result = await self._pipeline_service.run_batch(
            force=bool(job.payload.get("force_text", False)),
            dry_run=False,
            start_frame_index=int(job.payload.get("start_frame_index", 0) or 0),
            on_progress=self._make_progress_callback(job),
            cancel_check=lambda: self._is_job_cancelled(job.id),
        )
        if isinstance(pipeline_result, dict) and pipeline_result.get("status") == "cancelled":
            await self._mark_cancelled(job, result=pipeline_result, message="Đã dừng Render ở bước text.")
            return
        if isinstance(pipeline_result, dict) and pipeline_result.get("status") == "failed":
            await self._mark_failed_result(
                job,
                result=pipeline_result,
                message=str(pipeline_result.get("error") or pipeline_result.get("message") or "Render full thất bại ở bước text."),
                log_label="job_render_full",
            )
            return

        with self._jobs_lock:
            job.message = "Render full: đang tạo TTS và ghép video…"
            job.progress = max(int(job.progress or 0), 35)
            job.progress_detail = {"phase": "render", "stage": "tts_and_ffmpeg", "message": job.message}
        await self._publish(job)

        render_result = await self._render_video_service.run(
            on_progress=self._make_progress_callback(job),
            cancel_check=lambda: self._is_job_cancelled(job.id),
        )
        result = {
            "pipeline": pipeline_result,
            **(render_result if isinstance(render_result, dict) else {"render": render_result}),
        }
        self._logger.info("job_render_full:completed id=%s result=%s", job.id, self._summarize_result_for_log(result))
        await self._mark_completed(
            job,
            result=result,
            message="Render full hoàn tất.",
            progress_detail={"phase": "completed", "stage": "completed", "message": "Render full hoàn tất."},
        )
    except asyncio.CancelledError:
        await self._mark_cancelled(job)
        raise
    except Exception as exc:
        await self._mark_failed(job, exc, "job_render_full")
```

- [ ] **Step 4: Make `RenderVideoService.run` accept cancel_check**

In `app_backend/services/render_video_service.py`, change signature:

```python
async def run(self, on_progress: ProgressCb | None = None, cancel_check=None) -> dict[str, Any]:
```

Before and after TTS call, add:

```python
if cancel_check and cancel_check():
    return {"status": "cancelled", "message": "Đã dừng render video."}
```

Keep existing TTS skip behavior:

```python
await self._tts.run(
    mode="per_frame",
    engine=engine,
    voice_id=voice_id,
    skip_existing_per_frame_files=True,
)
```

- [ ] **Step 5: Run backend tests**

Run:

```bash
python -m pytest tests/test_render_full_job.py -q
```

Expected: PASS.

---

### Task 3: Frontend full render button and modal flow

**Files:**
- Modify: `app_desktop/src/pages/editor/EditorRibbon.tsx`
- Modify: `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`
- Modify: `app_desktop/src/pages/editor/usePipelineJobs.ts`
- Modify: `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx`

- [ ] **Step 1: Add `onRenderFull` prop to ribbon**

In `EditorRibbonProps`, add:

```ts
onRenderFull: () => void;
canRenderVideo: boolean;
```

In component args, add `onRenderFull` and `canRenderVideo`.

- [ ] **Step 2: Add Render button beside Run**

In bottom actions after Run button, add:

```tsx
<button
  type="button"
  className="ribbon-button ribbon-button--bottom ribbon-button--render"
  disabled={stoppingJob || jobLaunchPending || frames.length === 0}
  title={
    frames.length === 0
      ? "Chưa có frame để render."
      : canRenderVideo
        ? "Render video hoàn chỉnh"
        : "Sinh text, TTS, ghép segment và xuất video"
  }
  onClick={onRenderFull}
>
  <svg className="ribbon-btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <polygon points="23 7 16 12 23 17 23 7" />
    <rect x="1" y="5" width="15" height="14" rx="2" ry="2" />
  </svg>
  <span>Render</span>
</button>
```

- [ ] **Step 3: Add full render enqueue in hook**

In `usePipelineJobs.ts`, add option type:

```ts
type QueueFullRenderOptions = {
  forceText?: boolean;
  startFrameIndex?: number;
};
```

Add callback:

```ts
const queueFullRender = useCallback(async (options?: QueueFullRenderOptions) => {
  if (generatorBusy || jobLaunchPending || frames.length === 0) {
    return;
  }
  setJobLaunchPending(true);
  setRenderVideoJob({ pct: 0, message: "Đang xếp hàng Render full…" });
  renderVideoJobIdRef.current = "__pending__";
  setStatusText("Đang xếp hàng Render full…");
  try {
    const response = await fetchJson<ApiResponse<JobEvent>>("/pipeline/render-full", {
      method: "POST",
      body: JSON.stringify({
        force_text: options?.forceText ?? false,
        start_frame_index: options?.startFrameIndex ?? 0,
      }),
      timeout: NO_TIMEOUT,
    });
    const jobId = response.data?.id ?? null;
    renderVideoJobIdRef.current = jobId;
    setActiveJobId(jobId);
    setStatusText("Đã xếp hàng Render full.");
  } catch (reason) {
    renderVideoJobIdRef.current = null;
    setRenderVideoJob(null);
    const message = reason instanceof Error ? reason.message : "Render full thất bại.";
    setStatusText(message);
    showToast.error(message);
  } finally {
    setJobLaunchPending(false);
  }
}, [frames.length, generatorBusy, jobLaunchPending, setStatusText]);
```

Return `queueFullRender`.

- [ ] **Step 4: Track `render.full` as render event**

Update `selectRenderVideoEvent` checks from:

```ts
event.type === "render.video"
```

to:

```ts
event.type === "render.video" || event.type === "render.full"
```

Update render message fallback:

```ts
message: toMessageString(renderEvent.progress_detail?.message ?? renderEvent.message).trim() || "Đang Render full…",
```

- [ ] **Step 5: Wire page click behavior**

In `EditorWorkspacePage.tsx`, destructure `queueFullRender` from hook.

Add handler:

```ts
const handleRenderFull = useCallback(async () => {
  if (generatorBusy || jobLaunchPending || frames.length === 0) {
    return;
  }
  if (hasAnyFrameText && continueReviewStartIndex !== null) {
    setBatchRunChoiceAutoRender(true);
    setShowBatchRunChoiceModal(true);
    return;
  }
  await queueFullRender({ forceText: !hasAnyFrameText, startFrameIndex: 0 });
}, [
  continueReviewStartIndex,
  frames.length,
  generatorBusy,
  hasAnyFrameText,
  jobLaunchPending,
  queueFullRender,
]);
```

Pass to ribbon:

```tsx
canRenderVideo={canRenderVideo}
onRenderFull={() => void handleRenderFull()}
```

- [ ] **Step 6: Make modal confirm use full render when auto-render choice is active**

In `EditorWorkspaceModals.tsx`, ensure props include `queueFullRender`:

```ts
queueFullRender: (options?: { forceText?: boolean; startFrameIndex?: number }) => Promise<void>;
```

Where modal currently calls `queueBatchRun({ ..., renderAfterComplete: batchRunChoiceAutoRender })`, change confirm handlers:

```ts
if (batchRunChoiceAutoRender) {
  await queueFullRender({ forceText: false, startFrameIndex: continueReviewStartIndex ?? 0 });
} else {
  await queueBatchRun({ continueReview: true });
}
```

For rerun option:

```ts
if (batchRunChoiceAutoRender) {
  await queueFullRender({ forceText: true, startFrameIndex: 0 });
} else {
  await queueBatchRun({ force: true, startFrameIndex: 0 });
}
```

Pass `queueFullRender={queueFullRender}` from page.

- [ ] **Step 7: Run frontend build**

Run:

```bash
cd app_desktop && npm run renderer:build
```

Expected: PASS.

---

### Task 4: Use stronger backup render logic safely

**Files:**
- Modify: `app_backend/services/render_video_service.py`
- Test: `tests/test_render_video_service.py`

- [ ] **Step 1: Compare backup behavior**

Open `D:\MK restore\app_backend\services\render_video_service.py` and port only these behaviors:

```python
# progress detail shape: {phase, stage, current, total_frames, message}
# CPU fallback for hardware encoder failure
# auto zoom center when no manual render_zoom
# frame_silence_seconds default
# MAX_XFADE_SEGMENTS fallback to concat_simple
# media path resolver if current root-relative lookup fails
```

Do not port Review Agent legacy render plan code.

- [ ] **Step 2: Add cancellation checks in render loop**

In `_ffmpeg_stages`, before each frame and before concat:

```python
if cancel_check and cancel_check():
    return {"status": "cancelled", "message": "Đã dừng render video."}
```

If `_ffmpeg_stages` remains sync, pass `cancel_check` into it and return cancel dict before heavy steps.

- [ ] **Step 3: Run render tests**

Run:

```bash
python -m pytest tests/test_render_video_service.py -q
```

Expected: PASS.

---

### Task 5: Manual verification

**Files:**
- No code changes unless verification finds bug.

- [ ] **Step 1: Run backend tests**

Run:

```bash
python -m pytest tests/test_render_full_job.py tests/test_render_video_service.py -q
```

Expected: PASS.

- [ ] **Step 2: Run app**

Run:

```bash
cd app_desktop && npm run desktop:dev
```

Expected: app opens, backend starts.

- [ ] **Step 3: Verify project with no text**

Open project with frames but empty text. Click Render.

Expected:
- job starts;
- progress shows text phase;
- TTS phase runs after text;
- segment/concat progress appears;
- final toast shows `render/render_*.mp4`.

- [ ] **Step 4: Verify partial text resume**

Open project where first frames have text and later frames empty. Click Render.

Expected:
- modal asks continue vs rerun;
- continue starts from first empty frame;
- after text, TTS continues only missing audio;
- final video created.

- [ ] **Step 5: Verify all text done, partial TTS**

Open project where all frames have text but only some TTS audio exists. Click Render.

Expected:
- no text modal;
- TTS reuses existing audio and creates missing audio;
- segment/concat runs;
- final video created.

---

## Self-Review

- Spec coverage: Render button, text check, partial text modal, TTS resume, segment build, final concat covered by Tasks 2-5.
- Placeholder scan: no TBD/TODO/later placeholders remain.
- Type consistency: endpoint uses `force_text`/`start_frame_index`; frontend uses `forceText`/`startFrameIndex`; backend maps to `force` for pipeline.

