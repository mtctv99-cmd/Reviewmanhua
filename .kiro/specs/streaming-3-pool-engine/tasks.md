# Implementation Plan: streaming-3-pool-engine

## Overview

This plan implements the 3-pool streaming narration pipeline as a new `StreamingPipelineService` alongside the existing `PipelineService`. The implementation proceeds bottom-up: data models and context layer first, then validation, pool workers, orchestrator, service integration, and finally SSE events and settings routing. Each task builds incrementally so there is no orphaned code.

## Tasks

- [x] 1. Set up module structure and data models
  - [x] 1.1 Create the `app_backend/streaming_pipeline/` package with `__init__.py` and sub-packages (`context/`, `pools/`, `validation/`)
    - Create directory structure as defined in design: `streaming_pipeline/__init__.py`, `context/__init__.py`, `pools/__init__.py`, `validation/__init__.py`
    - _Requirements: 12.1_

  - [x] 1.2 Implement data model dataclasses in `app_backend/streaming_pipeline/models.py`
    - Define `Evidence`, `CharacterEntry`, `PermanentContext`, `BatchLocalContext`, `NarrationContext`, `PipelineProgress`, `EnrichedEvidence`, `EnrichedBatch`, `PoolConfig`, `StreamingPipelineSettings`
    - Each dataclass must include `to_dict()` and `from_dict()` class methods
    - `PermanentContext.empty()`, `BatchLocalContext.empty()`, `NarrationContext.empty()` factory methods
    - `BatchLocalContext.append_evidence()` method that appends evidence and updates `last_visual_event` and `running_scene`
    - `NarrationContext.add_narration()` method that prepends narration (max 8), updates connectors (max 10) and openers (max 10)
    - _Requirements: 1.1, 1.5, 2.1, 3.1, 3.2_

  - [ ]* 1.3 Write property test for context file schema invariant
    - **Property 1: Context file schema invariant**
    - **Validates: Requirements 1.1, 1.5, 2.1, 3.1**
    - Test round-trip serialization for PermanentContext, BatchLocalContext, NarrationContext
    - File: `tests/streaming_pipeline/test_context_properties.py`

  - [ ]* 1.4 Write property test for evidence buffer append invariant
    - **Property 3: Evidence buffer append invariant**
    - **Validates: Requirements 2.3, 2.5**
    - Test that appending N evidence objects results in buffer length N, correct last_visual_event and running_scene
    - File: `tests/streaming_pipeline/test_context_properties.py`

  - [ ]* 1.5 Write property test for narration history bounded buffer
    - **Property 4: Narration history bounded buffer**
    - **Validates: Requirements 3.2**
    - Test that recent_narrations never exceeds 8, connectors/openers never exceed 10, most recent is at index 0
    - File: `tests/streaming_pipeline/test_context_properties.py`

- [x] 2. Implement context layer (file I/O with write isolation)
  - [x] 2.1 Implement `app_backend/streaming_pipeline/context/permanent.py` — PermanentContext read/write with atomic writes
    - `read_permanent(project_dir)` reads `permanent.json`, returns `PermanentContext` (or empty defaults if file missing)
    - `write_permanent(project_dir, ctx, writer)` writes atomically (temp file + `os.replace`), enforces `writer == "pool_s"`
    - _Requirements: 1.2, 1.3, 1.4_

  - [x] 2.2 Implement `app_backend/streaming_pipeline/context/batch_local.py` — BatchLocalContext read/write/reset
    - `read_batch_local(project_dir)` reads `batch_local.json`
    - `write_batch_local(project_dir, ctx, writer)` enforces `writer == "pool_v"`
    - `reset_batch_local(project_dir)` writes empty defaults
    - _Requirements: 2.2, 2.3, 2.4_

  - [x] 2.3 Implement `app_backend/streaming_pipeline/context/narration.py` — NarrationContext read/write
    - `read_narration(project_dir)` reads `narration.json` (or empty defaults if missing)
    - `write_narration(project_dir, ctx, writer)` enforces `writer == "pool_w"`
    - _Requirements: 3.3, 3.4, 3.5_

  - [x] 2.4 Implement `app_backend/streaming_pipeline/context/progress.py` — PipelineProgress read/write
    - `read_progress(project_dir)` reads `pipeline_progress.json`
    - `write_progress(project_dir, progress)` writes progress state
    - _Requirements: 9.5_

  - [x] 2.5 Implement `app_backend/streaming_pipeline/context/__init__.py` — ContextManager class
    - Coordinates all context file access
    - `_atomic_write(path, data)` using temp file + `os.replace()`
    - `_enforce_writer(expected, actual, file_name)` raises on mismatch
    - Exposes `read_permanent`, `write_permanent`, `read_batch_local`, `write_batch_local`, `reset_batch_local`, `read_narration`, `write_narration`, `read_progress`, `write_progress`
    - _Requirements: 1.2, 1.3, 2.4, 3.3_

  - [ ]* 2.6 Write property test for context file write isolation
    - **Property 2: Context file write isolation**
    - **Validates: Requirements 1.3, 2.4, 3.3**
    - Test that ContextManager rejects writes from non-designated pools
    - File: `tests/streaming_pipeline/test_context_properties.py`

- [x] 3. Checkpoint — Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 4. Implement validation layer
  - [x] 4.1 Implement `app_backend/streaming_pipeline/validation/evidence.py` — Evidence validation
    - `validate_evidence(response: dict) -> Evidence | None` checks required fields and types
    - _Requirements: 8.1_

  - [x] 4.2 Implement `app_backend/streaming_pipeline/validation/summary_response.py` — Summary response validation
    - `validate_summary_response(response: dict, batch_size: int) -> bool` checks character_registry, ocr_classification, tempo_plan length, arc_summary
    - _Requirements: 8.2_

  - [x] 4.3 Implement `app_backend/streaming_pipeline/validation/narration.py` — Narration validation
    - `validate_narration(text: str) -> bool` checks non-empty, no forbidden tokens, max 200 chars
    - `FORBIDDEN_TOKENS = ["nhân vật chính", "OCR", "Frame", "khung hình", "trong ảnh"]`
    - _Requirements: 6.5, 8.3_

  - [ ]* 4.4 Write property test for response validation correctness
    - **Property 5: Response validation correctness**
    - **Validates: Requirements 6.5, 8.1, 8.3**
    - Test validate_narration and validate_evidence with generated valid/invalid inputs
    - File: `tests/streaming_pipeline/test_validation_properties.py`

  - [ ]* 4.5 Write property test for tempo plan length invariant
    - **Property 12: Tempo plan length invariant**
    - **Validates: Requirements 5.4**
    - Test that valid summary responses have tempo_plan length == batch_size with valid values
    - File: `tests/streaming_pipeline/test_validation_properties.py`

- [x] 5. Implement batch state machine
  - [x] 5.1 Implement `app_backend/streaming_pipeline/state_machine.py` — BatchStateMachine
    - `BatchState` enum with states: `PENDING_V`, `V_RUNNING`, `V_DONE_PENDING_S`, `S_RUNNING`, `S_DONE_PENDING_W`, `W_RUNNING`, `COMPLETED`, `FAILED`
    - `VALID_TRANSITIONS` dict defining allowed state transitions
    - `transition(batch_index, new_state)` raises on invalid transition
    - `get_state(batch_index)` returns current state
    - `can_transition(batch_index, new_state)` returns bool
    - _Requirements: 7.6_

  - [ ]* 5.2 Write property test for batch state machine validity
    - **Property 6: Batch state machine validity**
    - **Validates: Requirements 7.6**
    - Test that only valid transitions succeed, invalid transitions raise errors and leave state unchanged
    - File: `tests/streaming_pipeline/test_state_machine_properties.py`

- [x] 6. Implement settings and configuration
  - [x] 6.1 Implement `app_backend/streaming_pipeline/settings.py` — StreamingPipelineSettings
    - `StreamingPipelineSettings.from_settings()` reads from `settings.json` `narration_engine` key
    - `validate()` rejects batch_size outside [1, 50] and max_retry_per_call outside [0, 3]
    - Default values when `narration_engine` key is missing
    - _Requirements: 10.1, 10.2, 10.6, 10.7_

  - [ ]* 6.2 Write property test for settings normalization and validation
    - **Property 8: Settings normalization and validation**
    - **Validates: Requirements 10.1, 10.2, 10.3, 10.6**
    - Test that from_settings produces valid settings with correct ranges and defaults
    - File: `tests/streaming_pipeline/test_settings_properties.py`

- [x] 7. Checkpoint — Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 8. Implement pool workers
  - [x] 8.1 Implement `app_backend/streaming_pipeline/pools/base.py` — BasePoolWorker
    - `_call_with_retry(messages, validate_fn, max_retries=1)` returns `(validated_result, was_retried)`
    - On first failure: retry with lower temperature instruction
    - On second failure: raise exception
    - `_handle_rate_limit(pool_name)` pauses only this pool, publishes SSE event, sleeps backoff
    - _Requirements: 8.4, 8.5, 8.6, 8.7_

  - [ ]* 8.2 Write property test for retry count invariant
    - **Property 10: Retry count invariant**
    - **Validates: Requirements 8.4, 8.6**
    - Test that total attempts never exceed 2 per call regardless of failure type
    - File: `tests/streaming_pipeline/test_retry_properties.py`

  - [x] 8.3 Implement `app_backend/streaming_pipeline/pools/vision.py` — VisionPoolWorker
    - Extends `BasePoolWorker`
    - `process_batch(frames, permanent_ctx, batch_local_ctx, cancel_check)` processes frames sequentially
    - `_process_frame(frame, permanent_ctx, batch_local_ctx)` sends 1 image + context per call
    - On failure after retry: records placeholder Evidence with `visual_event = "extraction_failed"`
    - Appends evidence to batch_local_ctx after each frame
    - Adds unrecognized characters to `unmatched_chars_buffer`
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5_

  - [x] 8.4 Implement `app_backend/streaming_pipeline/pools/summary.py` — SummaryPoolWorker
    - Extends `BasePoolWorker`
    - `process_batch(evidence_list, unmatched_chars, permanent_ctx)` makes 1 call per batch
    - Updates character_registry (resolve unmatched, update descriptors, set reference_lock)
    - Classifies OCR blocks (dialogue/narration_text/sound_effect/irrelevant)
    - Produces tempo_plan (array of 15 entries: high/medium/low/pause)
    - Updates chapter_arc_summary and open_threads
    - On failure after retry: uses previous permanent context unchanged, passes unenriched evidence
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6_

  - [x] 8.5 Implement `app_backend/streaming_pipeline/pools/writer.py` — WriterPoolWorker
    - Extends `BasePoolWorker`
    - `process_batch(enriched, permanent_ctx, narration_ctx, event_hub, batch_index, cancel_check)` processes frames sequentially
    - `_process_frame(frame_enriched, permanent_ctx, narration_ctx)` sends enriched evidence + context per call
    - Respects character_reference_lock and usage_rule
    - Enforces opener/connector diversity (checks last 5, requests rewrite on duplicate)
    - Publishes SSE `streaming_pipeline.frame.completed` after each frame
    - Updates narration_ctx after each frame
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7_

  - [ ]* 8.6 Write property test for opener/connector diversity enforcement
    - **Property 11: Opener/connector diversity enforcement**
    - **Validates: Requirements 6.6**
    - Test that accepted narration opener does not duplicate any of last 5 recently_used_openers
    - File: `tests/streaming_pipeline/test_writer_properties.py`

- [x] 9. Implement batch orchestrator
  - [x] 9.1 Implement `app_backend/streaming_pipeline/orchestrator.py` — BatchOrchestrator
    - `run_all_batches(frames, on_progress, cancel_check, resume_from_batch=0)` coordinates V→S→W
    - Uses `asyncio.Semaphore(1)` for each pool type to enforce exclusivity
    - Uses `asyncio.Queue` for S and W to receive work from upstream
    - V pipeline: processes batches sequentially, puts evidence on s_queue immediately
    - S pipeline: consumes from s_queue, puts enriched on w_queue
    - W pipeline: consumes from w_queue, writes narrations
    - Runs all 3 pipelines concurrently via `asyncio.gather`
    - Emits `streaming_pipeline.batch.stage_changed` on transitions
    - Updates progress after each batch completes W
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5_

  - [ ]* 9.2 Write property test for pool exclusivity invariant
    - **Property 7: Pool exclusivity invariant**
    - **Validates: Requirements 7.5**
    - Test that at most 1 instance of each pool type is active at any time during execution
    - File: `tests/streaming_pipeline/test_orchestrator_properties.py`

- [x] 10. Checkpoint — Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

- [x] 11. Implement StreamingPipelineService and resume/cancel logic
  - [x] 11.1 Implement `app_backend/streaming_pipeline/service.py` — StreamingPipelineService
    - `__init__(project_service, event_hub)` initializes orchestrator, context manager, settings
    - `run_batch(force, dry_run, on_progress, cancel_check, start_frame_index)` — main entry point
    - `run_frame(frame_index, force, dry_run, on_progress, cancel_check)` — single frame mode
    - `validate_ai_runtime_ready()` checks browser profiles are available
    - Splits frames into batches of configured batch_size
    - Determines resume point from `pipeline_progress.json` and completed narrations
    - On cancel: stops after current call, preserves permanent.json and narration.json, sets status to cancelled
    - On crash recovery: discards batch_local.json, re-runs V for incomplete batch
    - Publishes `streaming_pipeline.completed` and `streaming_pipeline.cancelled` events
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5, 9.6, 11.3, 11.5_

  - [ ]* 11.2 Write property test for resume point calculation
    - **Property 9: Resume point calculation**
    - **Validates: Requirements 9.2**
    - Test that resume returns correct batch index = `completed_narrations // batch_size`
    - File: `tests/streaming_pipeline/test_resume_properties.py`

  - [ ]* 11.3 Write unit tests for cancel and crash recovery flows
    - Test cancel preserves permanent.json and narration.json
    - Test crash recovery discards batch_local.json and re-runs V
    - Test resume emits `streaming_pipeline.resumed` SSE event
    - _Requirements: 9.1, 9.3, 9.4, 9.6_
    - File: `tests/streaming_pipeline/test_service_unit.py`

- [x] 12. Integrate with ServiceContainer and JobManager routing
  - [x] 12.1 Register `StreamingPipelineService` in `app_backend/services/service_container.py`
    - Add `self.streaming_pipeline_service` initialization alongside existing services
    - Pass `streaming_pipeline_service` to `JobManager` constructor
    - Do NOT modify `PipelineService` or `StoryAgentRuntime` code
    - _Requirements: 12.1, 12.3, 12.4_

  - [x] 12.2 Modify `app_backend/jobs/manager.py` — Add pipeline_mode routing
    - In `_run_pipeline_batch` and `_run_pipeline_frame`: read `pipeline_mode` from settings
    - If `streaming_3_pool`: route to `streaming_pipeline_service`
    - If `legacy` (default): route to existing `pipeline_service`
    - Accept `streaming_pipeline_service` in `JobManager.__init__`
    - _Requirements: 10.4, 10.5, 12.2, 12.5, 12.6, 12.7_

  - [x] 12.3 Add settings schema validation for `narration_engine` and `pipeline_mode`
    - Validate `pipeline_mode` is one of `streaming_3_pool` or `legacy`
    - Validate `narration_engine.batch_size` in [1, 50], `max_retry_per_call` in [0, 3]
    - Default `pipeline_mode` to `legacy` when missing
    - _Requirements: 10.3, 10.6, 10.7_

  - [ ]* 12.4 Write unit tests for JobManager routing logic
    - Test that `pipeline_mode = "streaming_3_pool"` routes to StreamingPipelineService
    - Test that `pipeline_mode = "legacy"` routes to PipelineService
    - Test that missing `pipeline_mode` defaults to legacy
    - _Requirements: 10.4, 10.5, 12.2_
    - File: `tests/streaming_pipeline/test_routing_unit.py`

- [x] 13. Implement SSE event publishing
  - [x] 13.1 Add all SSE event publishing through existing EventHub
    - `streaming_pipeline.frame.completed`: frame_index, narration_text, batch_index, batch_progress
    - `streaming_pipeline.batch.stage_changed`: batch_index, stage, status
    - `streaming_pipeline.completed`: total_frames_processed, total_batches, total_duration_seconds, failed_frames
    - `streaming_pipeline.pool.paused`: pool_name, reason, estimated_resume_seconds
    - `streaming_pipeline.cancelled`: last_completed_frame_index, last_completed_batch_index
    - `streaming_pipeline.resumed`: batch_index (resume point)
    - Use existing `EventHub` at `app_backend/events/hub.py` and `/events/stream` endpoint
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6_

  - [ ]* 13.2 Write unit tests for SSE event payloads
    - Test each event type has correct payload structure
    - Test events are published through EventHub.publish()
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6_
    - File: `tests/streaming_pipeline/test_sse_unit.py`

- [x] 14. Integration wiring and end-to-end validation
  - [x] 14.1 Wire all components together in `app_backend/streaming_pipeline/__init__.py`
    - Export `StreamingPipelineService` as the public API
    - Ensure all imports resolve correctly
    - Verify the service can be instantiated from ServiceContainer
    - _Requirements: 12.1, 12.4_

  - [ ]* 14.2 Write integration tests for full V→S→W pipeline with mocked Copilot
    - Test complete batch flow with mocked BuiltinCopilotClient responses
    - Test pipelining: V(N+1) starts before S(N) completes
    - Test rate-limit isolation: one pool paused, others continue
    - Test API endpoint compatibility with both pipeline modes
    - _Requirements: 7.1, 7.2, 7.3, 7.5, 8.7, 12.7_
    - File: `tests/streaming_pipeline/test_integration.py`

- [x] 15. Final checkpoint — Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document
- Unit tests validate specific examples and edge cases
- The implementation uses Python with `asyncio` for concurrency, matching the existing backend
- All pool workers reuse the existing `BuiltinCopilotClient` infrastructure
- No modifications to `PipelineService` or `StoryAgentRuntime` — the new service is additive only

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3", "1.4", "1.5", "5.1", "6.1"] },
    { "id": 3, "tasks": ["2.1", "2.2", "2.3", "2.4", "4.1", "4.2", "4.3", "5.2", "6.2"] },
    { "id": 4, "tasks": ["2.5", "4.4", "4.5"] },
    { "id": 5, "tasks": ["2.6", "8.1"] },
    { "id": 6, "tasks": ["8.2", "8.3", "8.4", "8.5"] },
    { "id": 7, "tasks": ["8.6", "9.1"] },
    { "id": 8, "tasks": ["9.2", "11.1"] },
    { "id": 9, "tasks": ["11.2", "11.3", "12.1"] },
    { "id": 10, "tasks": ["12.2", "12.3", "13.1"] },
    { "id": 11, "tasks": ["12.4", "13.2", "14.1"] },
    { "id": 12, "tasks": ["14.2"] }
  ]
}
```
