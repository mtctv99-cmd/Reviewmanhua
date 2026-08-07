# Workflow Contract Repair Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sửa toàn bộ contract gãy đã xác minh giữa UI, Electron, FastAPI, Job/SSE, narration và render video; lập audit legacy/dead code không xóa mã.

**Architecture:** Giữ contract hiện hữu và sửa tại ranh giới gây mất dữ liệu: Pydantic/route cho request, `FrameResult`/progress cho narration, `pipeline.frame.updated` cho SSE, input-index rõ ràng cho FFmpeg, IPC cho tool windows. Không thêm dependency hay tầng abstraction.

**Tech Stack:** Electron, React/TypeScript/Vitest, FastAPI/Pydantic, Python/pytest, FFmpeg.

## Global Constraints

- Không thay layout editor.
- Giữ nguyên local changes ở `app_backend/narration/ai/router.py` và `app_backend/narration/ai/settings_resolver.py`.
- Không xóa legacy/dead code trong plan này; audit chỉ báo cáo.
- Không thêm dependency.
- Mỗi logic branch mới có test nhỏ.

---

## File map

- `app_backend/api/schemas/projects.py`: request body `render-full`.
- `app_backend/api/routes/pipeline.py`: chuyển request sang job enqueue.
- `app_backend/jobs/manager.py`: payload `render.full`, publish per-frame SSE.
- `app_backend/narration/pipeline.py`: persist/error/progress của vision fallback.
- `app_backend/services/narration_pipeline_service.py`: status batch dựa trên `FrameResult.error`.
- `app_backend/services/ffmpeg_builder.py`: input index và audio graph hậu kỳ.
- `app_backend/services/render_video_service.py`: profile audio, SRT overlap và fail semantics.
- `app_desktop/electron/main.ts`: lifecycle crop/download/merge window.
- `app_desktop/src/app/DownloadToolWindowRoot.tsx`: báo session về main.
- `app_desktop/src/hooks/useEventStream.ts`: SSE consumer duy nhất.
- `app_desktop/src/pages/editor/usePipelineJobs.ts`: bỏ listener event chết.
- `tests/test_pipeline_render_routes_profile.py`, `tests/test_render_full_job.py`, `tests/test_render_video_service.py`: regression backend.
- `app_desktop/src/hooks/__tests__/useEventStream.test.ts`, `app_desktop/src/pages/editor/__tests__/usePipelineJobs.test.tsx`: regression renderer.
- `docs/audits/2026-07-14-legacy-dead-code-and-contract-drift.md`: audit chỉ đọc.

### Task 1: Pass `force_tts` end-to-end

**Files:**
- Modify: `app_backend/api/schemas/projects.py:85-88`
- Modify: `app_backend/api/routes/pipeline.py:124-135`
- Modify: `tests/test_pipeline_render_routes_profile.py:26-64,107-123`

**Interfaces:**
- Consumes: `PipelineRenderFullRequest` body `{ force_text, force_tts, start_frame_index, profile }`.
- Produces: `JobManager.enqueue_render_full(force_text: bool, force_tts: bool, start_frame_index: int | None, profile: dict | None)`.

- [ ] **Step 1: Write failing schema and route tests**

```python
def test_render_full_request_accepts_force_tts():
    req = PipelineRenderFullRequest.model_validate({"force_tts": True})
    assert req.force_tts is True


def test_render_full_route_passes_force_tts_to_job_manager():
    client, stub = _client_with_stub()
    try:
        response = client.post("/pipeline/render-full", json={"force_tts": True})
        assert response.status_code == 200
        assert stub.job_manager.last_render_full_force_tts is True
    finally:
        _clear_override()
```

Add `last_render_full_force_tts = None` to `_StubJobManager`; assign it in `enqueue_render_full`.

- [ ] **Step 2: Run test to verify failure**

Run: `python -m pytest tests/test_pipeline_render_routes_profile.py -k force_tts -v`

Expected: FAIL because `PipelineRenderFullRequest` has no `force_tts`, and stub receives default `False`.

- [ ] **Step 3: Implement smallest contract repair**

```python
class PipelineRenderFullRequest(BaseModel):
    force_text: bool = False
    force_tts: bool = False
    start_frame_index: int | None = None
    profile: RenderProfile | None = None
```

```python
job = await container.job_manager.enqueue_render_full(
    force_text=bool(payload.force_text),
    force_tts=bool(payload.force_tts),
    start_frame_index=payload.start_frame_index,
    profile=profile_dict,
)
```

- [ ] **Step 4: Run focused regression**

Run: `python -m pytest tests/test_pipeline_render_routes_profile.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app_backend/api/schemas/projects.py app_backend/api/routes/pipeline.py tests/test_pipeline_render_routes_profile.py
git commit -m "fix: pass force tts through full render"
```

### Task 2: Make vision fallback persisted, visible and failed

**Files:**
- Modify: `app_backend/narration/pipeline.py:124-150,169-183,239-257`
- Modify: `tests/test_narration_pipeline.py` or create `tests/test_narration_vision_failure.py`

**Interfaces:**
- Consumes: failed `Evidence(extraction_failed=True)` after retry.
- Produces: persisted `FrameResult(error="...")`; `on_progress(..., {"frame_result": dict})`; service status `completed_with_errors`.

- [ ] **Step 1: Write failing fallback test**

```python
@pytest.mark.asyncio
async def test_vision_failure_persists_error_and_frame_result_progress():
    persisted, progress = [], []
    pipeline = _pipeline_with_vision_failure()
    result = await pipeline.run(
        [_frame(0)],
        persist_callback=persisted.append,
        on_progress=lambda message, pct, detail: progress.append(detail),
    )
    assert result[0].error == "Vision analysis failed"
    assert persisted[0].error == "Vision analysis failed"
    assert progress[0]["frame_result"]["error"] == "Vision analysis failed"
```

Build `_pipeline_with_vision_failure()` using existing narration test fakes; fake `analyze_batch()` returns failed Evidence twice.

- [ ] **Step 2: Run test to verify failure**

Run: `python -m pytest tests/test_narration_vision_failure.py -v`

Expected: FAIL because callback and progress are absent and `error == ""`.

- [ ] **Step 3: Route fallback through shared persistence/progress**

Add one local helper in `NarrationPipeline.run`:

```python
def _publish_frame_result(result: FrameResult, message: str) -> None:
    if persist_callback:
        persist_callback(result)
    if on_progress:
        completed = len(results)
        on_progress(message, int(completed / total * 100), {
            "phase": "text", "frame_index": result.frame_index,
            "completed": completed, "total_frames": total,
            "frame_result": asdict(result),
        })
```

In vision fallback create `FrameResult(..., error="Vision analysis failed")`, append it, call helper, then `continue`. Add `frame_result: asdict(temp_res)` to normal per-frame `on_progress` detail. Import `asdict` from `dataclasses`.

- [ ] **Step 4: Run focused regression**

Run: `python -m pytest tests/test_narration_vision_failure.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app_backend/narration/pipeline.py tests/test_narration_vision_failure.py
git commit -m "fix: persist failed vision frames"
```

### Task 3: Restore one live per-frame SSE contract

**Files:**
- Modify: `app_desktop/src/hooks/useEventStream.ts:79-140`
- Modify: `app_desktop/src/pages/editor/usePipelineJobs.ts:685-761`
- Modify: `app_desktop/src/hooks/__tests__/useEventStream.test.ts`
- Modify: `app_desktop/src/pages/editor/__tests__/usePipelineJobs.test.tsx`

**Interfaces:**
- Consumes: SSE `pipeline.frame.updated` payload `{ job_id, job_type, frame_result, progress_detail }`.
- Produces: browser event `mkstudio.pipeline.frame.updated`; no `streaming_pipeline.frame.completed` consumer.

- [ ] **Step 1: Write failing renderer test for `pipeline.frame.updated`**

```tsx
it("patches narration text from pipeline.frame.updated", () => {
  window.dispatchEvent(new CustomEvent("mkstudio.pipeline.frame.updated", {
    detail: { job_id: "job-1", job_type: "pipeline.run-batch", frame_result: {
      frame_index: 0, narration_text: "Đã có lời dẫn", error: "",
    }, progress_detail: { completed: 1, total_frames: 2 } },
  }));
  expect(screen.getByDisplayValue("Đã có lời dẫn")).toBeInTheDocument();
});
```

Adapt exact render harness and selectors from existing `usePipelineJobs.test.tsx`.

- [ ] **Step 2: Run test to verify failure**

Run: `cd app_desktop && npm run test -- --run src/pages/editor/__tests__/usePipelineJobs.test.tsx`

Expected: FAIL because existing handler calls `applyJobResultLocally` but does not guarantee live text patch from valid payload, or test identifies the required adapter field.

- [ ] **Step 3: Use one event and remove dead listener**

Keep `useEventStream` listener for `pipeline.frame.updated`. Remove source listener for `streaming_pipeline.frame.completed`. Remove `usePipelineJobs` effect listening to `mkstudio.streaming_pipeline.frame.completed`. Extend `handleFrameUpdated` to patch frame text/state from `frame_result.narration_text`, update progress counters, then retain `applyJobResultLocally` for job state.

- [ ] **Step 4: Run focused frontend tests**

Run: `cd app_desktop && npm run test -- --run src/hooks/__tests__/useEventStream.test.ts src/pages/editor/__tests__/usePipelineJobs.test.tsx`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app_desktop/src/hooks/useEventStream.ts app_desktop/src/pages/editor/usePipelineJobs.ts app_desktop/src/hooks/__tests__/useEventStream.test.ts app_desktop/src/pages/editor/__tests__/usePipelineJobs.test.tsx
git commit -m "fix: use live pipeline frame event"
```

### Task 4: Fix FFmpeg post-processing contracts

**Files:**
- Modify: `app_backend/services/ffmpeg_builder.py:751-882`
- Modify: `app_backend/services/render_video_service.py:210-221,528-595`
- Modify: `tests/test_render_video_service.py`

**Interfaces:**
- Consumes: profile `audio.master_volume`, BGM/logo paths and transition type/duration.
- Produces: valid FFmpeg filter graph; global `volume`; accurate SRT overlap; no success output after required post-processing failure.

- [ ] **Step 1: Write failing pure helper tests**

Extract argv/filter construction into a pure module-level helper returning `tuple[list[str], str]`:

```python
def test_post_processing_uses_second_input_for_bgm(tmp_path):
    args, graph = _build_post_processing_command(..., bgm_path=bgm)
    assert "[1:a]volume=" in graph
    assert "[2:a]" not in graph


def test_post_processing_applies_master_volume(tmp_path):
    _, graph = _build_post_processing_command(..., master_volume=0.65)
    assert "volume=0.650000" in graph


def test_srt_has_no_overlap_for_simple_concat():
    srt = _generate_srt_content([...], "ffprobe", 0.0, frames, [0, 1])
    assert "00:00:03,000 -->" in srt
```

Mock duration helper or provide small monkeypatch values. Name helper `_build_post_processing_command` and have `_apply_post_processing` execute it.

- [ ] **Step 2: Run test to verify failure**

Run: `python -m pytest tests/test_render_video_service.py -k "post_processing or master_volume or simple_concat" -v`

Expected: FAIL: old helper does not exist; graph references `[2:a]`; no master volume; old SRT uses overlap.

- [ ] **Step 3: Implement safe FFmpeg graph and render semantics**

Use explicit input count:

```python
inputs = ["-i", str(video_in)]
next_input_index = 1
if bgm_path and bgm_path.is_file():
    bgm_idx = next_input_index
    inputs.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
    next_input_index += 1
if logo_path and logo_path.is_file():
    logo_idx = next_input_index
    inputs.extend(["-i", str(logo_path)])
```

Add `master_volume: float = 1.0` to helper and `_apply_post_processing`; after BGM mix/speed add `volume={clamped_master:.6f}` before `[aout]`. Read `master_volume` in `RenderVideoService.run` and pass it. Compute `srt_overlap = transition_dur if transition_type != "none" and transition_dur > 0.05 else 0.0` and pass it to `_generate_srt_content`. Remove broad post-processing fallback copy: let exception hit outer `except`, call `state_manager.fail_render`, and fail job.

- [ ] **Step 4: Run focused regression**

Run: `python -m pytest tests/test_render_video_service.py -v`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app_backend/services/ffmpeg_builder.py app_backend/services/render_video_service.py tests/test_render_video_service.py
git commit -m "fix: preserve render post processing contracts"
```

### Task 5: Preserve Electron tool-window state and lifecycle

**Files:**
- Modify: `app_desktop/electron/main.ts:658-745,967-977`
- Modify: `app_desktop/src/app/DownloadToolWindowRoot.tsx:24-41`
- Test: `app_desktop/electron/__tests__/main.tool-windows.test.ts` if Electron mocks exist; otherwise test pure extracted `closeToolWindows` helper.

**Interfaces:**
- Consumes: existing `BrowserWindow` references and download `sessionId`.
- Produces: no crop reload, `session-registered` IPC notification, all tool windows close with main.

- [ ] **Step 1: Write failing pure lifecycle tests**

Extract two pure helpers from `main.ts`:

```ts
export function shouldReloadCropToolWindow(existing: boolean): boolean {
  return !existing;
}

export function closeOpenToolWindows(windows: Array<BrowserWindow | null>): void {
  for (const win of windows) if (win && !win.isDestroyed()) win.close();
}
```

Test with mocked window objects:

```ts
it("does not reload existing crop window", () => {
  expect(shouldReloadCropToolWindow(true)).toBe(false);
});

it("closes every live tool window", () => {
  const windows = [fakeWindow(), fakeWindow(), fakeWindow()];
  closeOpenToolWindows(windows);
  expect(windows.map((win) => win.close)).toHaveBeenCalledTimes(1);
});
```

- [ ] **Step 2: Run test to verify failure**

Run: `cd app_desktop && npm run test -- --run electron/__tests__/main.tool-windows.test.ts`

Expected: FAIL because helpers do not exist.

- [ ] **Step 3: Implement IPC and lifecycle repair**

In `system:open-crop-tool-window`, existing live window only calls `focus()` then returns. Use `closeOpenToolWindows([cropToolWindow, downloadToolWindow, mergeToolWindow])` in main `close` event. In `DownloadToolWindowRoot`, replace no-op:

```tsx
onDownloadComplete={(sessionId) => {
  void desktop?.notifyMainWindow({ type: "session-registered", sessionId });
}}
```

Do not reload existing download tool window unless payload can change observable state; current payload only changes launch origin, so focus it too.

- [ ] **Step 4: Run focused frontend/Electron tests**

Run: `cd app_desktop && npm run test -- --run electron/__tests__/main.tool-windows.test.ts`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app_desktop/electron/main.ts app_desktop/src/app/DownloadToolWindowRoot.tsx app_desktop/electron/__tests__/main.tool-windows.test.ts
git commit -m "fix: preserve tool window workflow state"
```

### Task 6: Run integration regression and create audit report

**Files:**
- Create: `docs/audits/2026-07-14-legacy-dead-code-and-contract-drift.md`

**Interfaces:**
- Consumes: final code and test results.
- Produces: audit table with category, evidence, impact and recommendation; no source deletion.

- [ ] **Step 1: Run backend regression suite**

Run:

```bash
python -m pytest tests/test_pipeline_render_routes_profile.py tests/test_render_full_job.py tests/test_render_video_service.py tests/test_narration_vision_failure.py -v
```

Expected: PASS.

- [ ] **Step 2: Run frontend regression suite and builds**

Run:

```bash
cd app_desktop && npm run test -- --run src/hooks/__tests__/useEventStream.test.ts src/pages/editor/__tests__/usePipelineJobs.test.tsx electron/__tests__/main.tool-windows.test.ts
npm run renderer:build
npm run electron:build
```

Expected: PASS.

- [ ] **Step 3: Audit without deletion**

Use `Grep` and `LSP.findReferences` for UI field, endpoint, IPC and SSE contracts. Write report table:

```markdown
| Category | File:line | Evidence | Impact | Recommendation |
|---|---|---|---|---|
| Dead SSE consumer | `path:line` | no backend `EventHub.publish` caller | live UI cannot update | remove consumer in Task 3 |
```

List only verified items. Separate fixed items from remaining candidates. Preserve all code.

- [ ] **Step 4: Run audit consistency checks**

Run `Grep` for every reported symbol; each report row must cite a source path and result. Confirm no report says code was deleted.

- [ ] **Step 5: Commit audit report**

```bash
git add docs/audits/2026-07-14-legacy-dead-code-and-contract-drift.md
git commit -m "docs: audit workflow contract drift"
```

## Plan self-review

- Spec coverage: Tasks 1–5 implement every stated repair; Task 6 audits without deletion.
- No placeholder scan: no TBD/TODO/"similar to" steps; all commands and target paths are concrete.
- Type consistency: `force_tts`, `pipeline.frame.updated`, `frame_result`, `master_volume`, `srt_overlap`, `session-registered` use same names across tasks.
