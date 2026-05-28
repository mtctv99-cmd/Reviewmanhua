# Tóm Tắt Luồng "Run" Trong Editor

**Ngày phân tích**: 2026-05-15  
**Mục đích**: Hiểu rõ luồng hoạt động khi nhấn nút "Run" trong editor

---

## 🎯 Tổng Quan

Khi bạn nhấn nút **"Run"** (Review Agent) trong editor, luồng hoạt động như sau:

```
UI Button Click
    ↓
Frontend Handler (EditorWorkspacePage.tsx)
    ↓
API Call: POST /review-agent/run
    ↓
Backend Route (review_agent.py)
    ↓
Job Manager: enqueue_review_agent_run()
    ↓
Background Job: _run_review_agent()
    ↓
Review Agent Engine: run_full_workflow()
    ├─ Vision Analysis (per frame)
    ├─ Context Engine (NCE)
    ├─ Writer Call
    ├─ Final Check
    └─ Repair (if needed)
    ↓
Apply to Frames
    ↓
Job Completed
    ↓
Frontend Poll Loop: GET /jobs/{job_id}
    ↓
UI Update (progress, status, result)
```

---

## 📝 Chi Tiết Từng Bước

### 1. UI Button Click

**File:** `app_desktop/src/pages/editor/EditorRibbon.tsx`

```tsx
// Line 326
<button
  onClick={onRunReviewAgent}
  disabled={hasActiveProcessingJob}
>
  {hasActiveProcessingJob ? "Dừng" : "Run"}
</button>
```

**Trigger:** User click nút "Run" trong ribbon

---

### 2. Frontend Handler

**File:** `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`

```tsx
// Line 471-642
const handleRunReviewAgent = useCallback(async () => {
  // 1. Check if already running → cancel
  if (activeJobId) {
    await fetchJson(`/jobs/${encodeURIComponent(activeJobId)}/cancel`, { method: "POST" });
    return;
  }
  
  // 2. Validate frames
  if (frames.length === 0) {
    showToast.error("Chưa có frame để xử lý.");
    return;
  }
  
  // 3. Ensure autosave settled
  await ensureAutosavesSettled();
  
  // 4. Call API
  const response = await fetchJson<ApiResponse<{ id: string }>>("/review-agent/run", {
    method: "POST",
    body: JSON.stringify({
      mode: "engaging",
      story_id: storyId,
      frame_start: frameStart,
      frame_end: frames.length,
      write_policy: "apply_to_frames",
    }),
  });
  
  // 5. Get job ID
  const jobId = response.data?.id;
  setActiveJobId(jobId);
  
  // 6. Start polling loop
  while (true) {
    await new Promise((resolve) => window.setTimeout(resolve, 1000));
    const poll = await fetchJson(`/jobs/${encodeURIComponent(jobId)}`);
    
    // Update progress
    setReviewAgentProgress({
      jobId,
      phase,
      label,
      message,
      progress,
      frameCompleted,
      frameTotal,
    });
    
    // Check status
    if (status === "completed") {
      await refreshWorkspaceState(true);
      showToast.success(`Review Agent hoàn tất — đã ghi text vào ${appliedFrameLabel} frame.`);
      return;
    }
    
    if (status === "failed" || status === "cancelled") {
      showToast.error(errMsg);
      return;
    }
  }
}, [activeJobId, frames, project, selectedFrameIndex]);
```

**Key Points:**
- ✅ Autosave check trước khi run
- ✅ Manual polling loop (1 giây/lần)
- ✅ Progress update realtime
- ⚠️ **Race condition risk**: Manual poll + SSE events có thể conflict

---

### 3. Backend API Route

**File:** `app_backend/api/routes/review_agent.py`

```python
# Line 51-57
@router.post("/run", response_model=ApiResponse)
async def run_review_agent(
    payload: ReviewAgentRunRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    job = await container.job_manager.enqueue_review_agent_run(payload.model_dump())
    return ApiResponse(data=job.to_dict())
```

**Key Points:**
- ✅ Simple passthrough to JobManager
- ✅ Return job ID immediately (non-blocking)

---

### 4. Job Manager Enqueue

**File:** `app_backend/jobs/manager.py`

```python
# Line 137-147
async def enqueue_review_agent_run(self, payload: dict[str, Any]) -> Job:
    # Check if already running
    active = self._find_active_job({"review-agent.run"})
    if active is not None:
        self._logger.info("job_enqueue_reused_active requested=review-agent.run active_id=%s", active.id)
        return active
    
    # Create new job
    return await self._enqueue(
        Job(type="review-agent.run", payload=payload), 
        self._run_review_agent
    )

async def _enqueue(self, job: Job, runner: Callable) -> Job:
    self._jobs[job.id] = job
    await self._publish(job)  # Publish to EventHub
    self._tasks[job.id] = asyncio.create_task(runner(job))  # Start background task
    return job
```

**Key Points:**
- ✅ Reuse active job nếu đang chạy
- ✅ Create asyncio task để chạy background
- ✅ Publish job.updated event qua EventHub

---

### 5. Background Job Execution

**File:** `app_backend/jobs/manager.py`

```python
# Line 400-516
async def _run_review_agent(self, job: Job) -> None:
    # 1. Mark running
    await self._mark_running(job, "Đang chuẩn bị Review Agent...")
    job.progress = 8
    await self._publish(job)
    
    # 2. Build inputs
    (config, story_id, project_uid, scan_inputs, debug_export_dir, project_context) = \
        await asyncio.to_thread(self._build_review_agent_inputs, job.payload)
    
    # 3. Update progress
    job.progress = 35
    job.progress_detail = {
        "phase": "running_review_agent",
        "frame_total": len(scan_inputs),
        "message": "Đang chạy Review Agent...",
    }
    await self._publish(job)
    
    # 4. Run Review Agent Engine
    result = await asyncio.to_thread(
        self._review_agent_engine.run_full_workflow,
        config=config,
        story_id=story_id,
        project_uid=project_uid,
        frames=scan_inputs,
        project_context=project_context,
        on_progress=on_progress,
        cancel_check=lambda: self._is_job_cancelled(job.id),
    )
    
    # 5. Apply to frames
    if config.write_policy == "apply_to_frames":
        apply_result = await asyncio.to_thread(
            apply_review_segments_to_project,
            self._project_service,
            result.script_segments,
            overwrite_user_edited=True,
        )
    
    # 6. Mark completed
    await self._mark_completed(
        job,
        result={
            "run_id": result.run_id,
            "frame_total": result.frame_total,
            "scene_count": len(result.scenes),
            "applied_frame_count": len(apply_result["applied_frames"]),
            "critic_report": result.critic_report,
        },
        message="Review Agent đã tạo final script.",
    )
```

**Key Points:**
- ✅ Run trong asyncio.to_thread (không block event loop)
- ✅ Progress callback để update job state
- ✅ Cancel check để support cancellation
- ✅ Apply to frames sau khi generate xong

---

### 6. Review Agent Engine

**File:** `app_backend/services/review_agent/engine.py`

```python
# Line 394-642
def run_full_workflow(
    self,
    *,
    config: ReviewAgentRunConfig,
    story_id: str,
    project_uid: str,
    frames: list[ReviewScanFrameInput],
    project_context: dict[str, Any] | None = None,
    on_progress: ReviewAgentProgressCallback | None = None,
    cancel_check: ReviewAgentCancelCheck | None = None,
) -> ReviewAgentRunResult:
    # 1. Build context
    context = self._build_context(story_id, project_uid=project_uid, project_context=project_context)
    
    # 2. Initialize memory
    memory = ReviewNarrativeMemory()
    vision_cache: dict[str, EvidencePacket] = {}
    
    # 3. Process each frame
    for idx, frame in enumerate(sorted_frames):
        # Check cancellation
        if cancel_check and cancel_check():
            raise InterruptedError("Review Agent da duoc yeu cau dung.")
        
        # Vision analysis
        if adapter is not None:
            vision_input = VisionInput(image_b64=image_b64, mime_type=mime_type, hint_text=vision_hint)
            evidence, _meta = adapter.extract_evidence(vision_input)
            vision_cache[cache_key] = evidence
        
        # Context engine
        context_packet = self._context_engine.build_packet(
            evidence=evidence,
            frame_index=frame.frame_index,
            total_frames=total_frames,
            story_context=context,
            memory=memory,
        )
        
        # Writer call
        writer_prompt = build_frame_writer_prompt(context, context_packet, evidence_packet)
        text = adapter.generate_script([writer_input], writer_prompt)
        
        # Final check
        final_check = self._final_checker.check(
            text_tts=text,
            context_packet=context_packet_dict,
            recent_narrations=memory.recent_narrations,
            opener_history=memory.opener_history,
        )
        
        # Repair if needed
        if not final_check.valid and final_check.repairable:
            repair_prompt = build_frame_repair_prompt(context, context_packet, evidence_packet, draft_text, final_check)
            repaired = adapter.generate_script([repair_input], repair_prompt)
            if repaired and repaired_check.valid:
                text = repaired
        
        # Update memory
        memory.add_narration(text)
        memory.add_opener(detect_opening_phrase(text))
        
        # Progress callback
        if on_progress:
            on_progress("generate", frame_pct, {"frame_index": frame.frame_index, "frame_total": total_frames})
    
    return ReviewAgentRunResult(...)
```

**Key Points:**
- ✅ Sequential processing (frame by frame)
- ✅ Vision cache để tránh duplicate calls
- ✅ Memory update sau mỗi frame
- ✅ Cancel check trong loop
- ✅ Progress callback để update UI

---

### 7. Apply to Frames

**File:** `app_backend/services/review_agent/apply.py`

```python
def apply_review_segments_to_project(
    project_service: ProjectService,
    segments: list[ScriptSegment],
    overwrite_user_edited: bool = False,
) -> dict[str, Any]:
    applied_segments = []
    applied_frames = []
    
    for segment in segments:
        for frame_index in segment.frames:
            # Update frame text
            project_service.manager.update_frame_text(
                frame_index,
                segment.text_tts,
                record_history=False,
                emit_change=False,
            )
            applied_frames.append(frame_index)
    
    # Autosave
    project_service._autosave_current_project()
    
    return {
        "applied_segments": applied_segments,
        "applied_frames": applied_frames,
    }
```

**Key Points:**
- ✅ Update frame text trực tiếp vào project
- ✅ Autosave sau khi apply xong
- ⚠️ **Race condition risk**: Autosave có thể conflict với manual save

---

### 8. Frontend Poll Loop

**File:** `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`

```tsx
// Line 556-641
while (true) {
  await new Promise((resolve) => window.setTimeout(resolve, 1000));
  
  // Poll job status
  let poll: ApiResponse<Record<string, unknown>>;
  try {
    poll = await fetchJson(`/jobs/${encodeURIComponent(jobId)}`);
    transientPollFailures = 0;
  } catch {
    transientPollFailures += 1;
    if (transientPollFailures > MAX_POLL_FAILURES) {
      showToast.error("Mất kết nối tới backend khi đang chạy Review Agent.");
      return;
    }
    continue;
  }
  
  // Update progress
  const status = poll.data?.status as string | undefined;
  const detail = poll.data?.progress_detail as JobEvent["progress_detail"] | undefined;
  setReviewAgentProgress({
    jobId,
    phase,
    label,
    message,
    progress,
    frameCompleted,
    frameTotal,
  });
  
  // Check completion
  if (status === "completed") {
    await refreshWorkspaceState(true);
    showToast.success(`Review Agent hoàn tất — đã ghi text vào ${appliedFrameLabel} frame.`);
    setActiveJobId(null);
    return;
  }
  
  if (status === "failed" || status === "cancelled") {
    showToast.error(errMsg);
    setActiveJobId(null);
    return;
  }
}
```

**Key Points:**
- ✅ Poll mỗi 1 giây
- ✅ Retry logic cho transient failures (max 60 lần)
- ✅ Refresh workspace state khi completed
- ⚠️ **Race condition risk**: Manual poll + SSE events

---

## 🚨 Vấn Đề Phát Hiện

### 1. **Race Condition: Dual Job State Management**

**Vấn đề:**
- Frontend có **manual polling loop** (1s interval)
- Backend có **SSE event stream** (`/events/stream`)
- Cả 2 cùng update job state → có thể conflict

**Code evidence:**
```tsx
// Manual poll
while (true) {
  await new Promise((resolve) => window.setTimeout(resolve, 1000));
  const poll = await fetchJson(`/jobs/${encodeURIComponent(jobId)}`);
  setReviewAgentProgress(...);  // Update state
}

// SSE stream (trong useEventStream hook)
eventSource.addEventListener("job.updated", (event) => {
  const job = JSON.parse(event.data);
  // Cũng update state
});
```

**Impact:**
- UI có thể nhận updates không theo thứ tự
- Progress bar có thể nhảy lùi
- Status có thể bị overwrite

**Fix:**
- Chọn 1 trong 2: hoặc poll hoặc SSE, không dùng cả 2
- Hoặc dùng version/timestamp để detect stale updates

---

### 2. **Race Condition: Autosave vs Review Agent Run**

**Vấn đề:**
- Review Agent run có `ensureAutosavesSettled()` check
- Nhưng sau khi run xong, `apply_to_frames` lại trigger autosave
- Nếu user click "Run" lại ngay → có thể conflict

**Code evidence:**
```tsx
// Frontend
await ensureAutosavesSettled();  // Wait for autosave
const response = await fetchJson("/review-agent/run", ...);

// Backend (sau khi apply)
project_service._autosave_current_project()  // Trigger new autosave
```

**Impact:**
- Autosave có thể overwrite changes từ Review Agent
- Hoặc Review Agent run trên stale data

**Fix:**
- Lock project khi Review Agent đang chạy
- Hoặc disable autosave trong lúc run

---

### 3. **Memory Leak: EventHub Queue**

**Vấn đề:**
- JobManager publish events qua EventHub
- Nếu frontend disconnect mà không cleanup → events tích tụ

**Code evidence:**
```python
# jobs/manager.py
async def _publish(self, job: Job) -> None:
    await self._event_hub.publish("job.updated", job.to_dict())
```

**Impact:**
- Memory leak nếu nhiều jobs chạy
- EventHub queue tăng không giới hạn

**Fix:**
- EventHub cần có max queue size
- Auto-cleanup stale subscribers

---

## 📊 Performance Metrics

### Latency Breakdown (ước tính)

| Stage | Time | Notes |
|-------|------|-------|
| UI → API | 10-50ms | Network latency |
| API → Job Enqueue | 5-10ms | Fast |
| Job Start → Vision | 100-500ms | Per frame |
| Vision → Context | 10-50ms | Fast |
| Context → Writer | 2-5s | AI call |
| Writer → Final Check | 10-50ms | Fast |
| Final Check → Repair | 2-5s | AI call (if needed) |
| Apply to Frames | 50-200ms | Disk I/O |
| **Total per frame** | **4-11s** | Depends on repair rate |

### For 100 frames:
- **Best case** (no repairs): 400s = 6.7 phút
- **Worst case** (50% repairs): 800s = 13.3 phút

---

## 🎯 Recommendations

### 1. **Fix Race Conditions**

**Priority:** P0 (Critical)

**Action:**
- Remove manual polling loop
- Dùng SSE events exclusively
- Add version/timestamp to detect stale updates

---

### 2. **Add Job Locking**

**Priority:** P1 (High)

**Action:**
- Lock project khi Review Agent đang chạy
- Disable autosave trong lúc run
- Show warning nếu user cố edit

---

### 3. **EventHub Cleanup**

**Priority:** P1 (High)

**Action:**
- Add max queue size (e.g., 1000 events)
- Auto-cleanup subscribers sau 5 phút inactive
- Add telemetry để monitor queue size

---

### 4. **Progress Reporting**

**Priority:** P2 (Medium)

**Action:**
- Add frame-level progress (not just job-level)
- Show ETA based on average frame time
- Show which frame is currently processing

---

### 5. **Error Recovery**

**Priority:** P2 (Medium)

**Action:**
- Add retry logic cho failed frames
- Save partial results nếu job cancelled
- Allow resume từ last successful frame

---

## 📚 Related Documents

- `docs/final-recommendation-multi-agent-analysis.md` - Approach 3 recommendation
- `docs/deep-flow-analysis-mk-vs-reference.md` - Flow comparison
- `docs/tts-text-requirements-analysis.md` - TTS requirements

---

## ✅ Summary

**Luồng "Run" hiện tại:**
1. ✅ UI button click → API call
2. ✅ Job enqueue → background task
3. ✅ Review Agent Engine → sequential processing
4. ✅ Apply to frames → autosave
5. ✅ Poll loop → UI update

**Vấn đề chính:**
1. ⚠️ Race condition: Dual job state management (poll + SSE)
2. ⚠️ Race condition: Autosave vs Review Agent run
3. ⚠️ Memory leak: EventHub queue không cleanup

**Next steps:**
1. Fix race conditions (P0)
2. Add job locking (P1)
3. EventHub cleanup (P1)

---

**Date:** 2026-05-15  
**Analysis Duration:** 1 hour  
**Confidence Level:** High (traced full flow)
