# Requirements Document

## Introduction

`streaming-3-pool-engine` là bản viết lại hoàn toàn pipeline narration của MK Studio, thay thế mô hình xử lý tuần tự 2 AI call/frame hiện tại bằng kiến trúc 3 browser pool Copilot chạy song song theo batch 15 frame. Pipeline mới tách biệt rõ ràng 3 giai đoạn: Vision (trích xuất bằng chứng thị giác), Summary (cập nhật registry + phân loại OCR + lên kế hoạch nhịp), và Writer (viết narration TTS-ready cho từng frame). Mỗi giai đoạn chạy trên một phiên trình duyệt Copilot riêng biệt, cho phép pipelining giữa các batch liên tiếp.

Pipeline mới được triển khai dưới dạng service mới song song với `PipelineService` hiện tại. User chọn pipeline qua settings. Pipeline cũ (`StoryAgentRuntime`) vẫn hoạt động bình thường cho đến khi bị deprecated.

## Glossary

- **Pool_V**: Browser pool chạy giai đoạn Vision. 1 phiên Copilot, xử lý 1 ảnh/call, tuần tự trong batch, song song giữa các batch.
- **Pool_S**: Browser pool chạy giai đoạn Summary. 1 phiên Copilot, 1 call/batch. Cập nhật character registry, phân loại OCR, lên kế hoạch tempo/rhythm.
- **Pool_W**: Browser pool chạy giai đoạn Writer. 1 phiên Copilot, 1 call/frame, tuần tự. Viết narration TTS-ready.
- **Batch**: Nhóm 15 frame liên tiếp được xử lý cùng nhau qua 3 giai đoạn V → S → W.
- **Permanent_Context**: File `permanent.json` trong thư mục project, chỉ Pool_S ghi. Chứa character_registry, chapter_arc_summary, open_threads, current_scene.
- **Batch_Local_Context**: File `batch_local.json` trong thư mục project, chỉ Pool_V ghi, reset mỗi batch. Chứa evidence_buffer, unmatched_chars_buffer, last_visual_event, running_scene.
- **Narration_Context**: File `narration.json` trong thư mục project, chỉ Pool_W ghi. Chứa recent_narrations (8 gần nhất), recently_used_connectors, recently_used_openers.
- **Evidence**: Kết quả trích xuất từ Pool_V cho 1 frame: visual_event, ocr_blocks, characters_visible, scene.
- **Character_Registry**: Bảng đăng ký nhân vật với thông tin nhận dạng, usage_rule (can_name/neutral_ref/describe_only), và character_reference_lock.
- **Streaming_Pipeline_Service**: Service backend mới quản lý 3 pool engine, orchestrate batch flow, và expose API cho frontend.
- **SSE**: Server-Sent Events — cơ chế push real-time từ backend tới UI qua `/events/stream`.
- **Pipelining**: Kỹ thuật cho phép V batch N+1 bắt đầu ngay khi V batch N kết thúc, không chờ S hoặc W của batch N.
- **Registry_Lag**: Độ trễ 1 batch được chấp nhận: Pool_V batch N+1 dùng registry từ batch N-1 (chưa có update từ batch N).
- **Enriched_Evidence**: Evidence sau khi được Pool_S bổ sung thông tin registry, OCR classification, và tempo plan.

## Requirements

### Requirement 1: Context Layer — permanent.json

**User Story:** As a pipeline developer, I want a persistent context file that accumulates character and story knowledge across batches, so that the Writer has consistent character references and story continuity.

#### Acceptance Criteria

1. THE Streaming_Pipeline_Service SHALL maintain a `permanent.json` file in the project's narration context directory containing exactly four top-level keys: `character_registry`, `chapter_arc_summary`, `open_threads`, `current_scene`.
2. WHEN Pool_S completes a batch, THE Streaming_Pipeline_Service SHALL write the updated Permanent_Context to `permanent.json` atomically (write to temp file then rename) to prevent corruption on crash.
3. THE Streaming_Pipeline_Service SHALL enforce that only Pool_S writes to `permanent.json`; Pool_V and Pool_W SHALL read from `permanent.json` but SHALL NOT modify it.
4. WHEN `permanent.json` does not exist at pipeline start, THE Streaming_Pipeline_Service SHALL create it with empty defaults: `character_registry = {}`, `chapter_arc_summary = ""`, `open_threads = []`, `current_scene = ""`.
5. THE `character_registry` SHALL store for each character: a unique identifier, display_name, visual_descriptors, usage_rule (one of `can_name`, `neutral_ref`, `describe_only`), and character_reference_lock text.

### Requirement 2: Context Layer — batch_local.json

**User Story:** As a pipeline developer, I want a per-batch scratch context that accumulates vision evidence within a batch, so that Pool_S receives all 15 frames' evidence in one call.

#### Acceptance Criteria

1. THE Streaming_Pipeline_Service SHALL maintain a `batch_local.json` file containing exactly four top-level keys: `evidence_buffer` (array of up to 15 Evidence objects), `unmatched_chars_buffer` (array), `last_visual_event` (string), `running_scene` (string).
2. WHEN a new batch begins, THE Streaming_Pipeline_Service SHALL reset `batch_local.json` to empty defaults: `evidence_buffer = []`, `unmatched_chars_buffer = []`, `last_visual_event = ""`, `running_scene = ""`.
3. WHEN Pool_V completes processing a frame, THE Streaming_Pipeline_Service SHALL append the frame's Evidence to `evidence_buffer` and update `last_visual_event` and `running_scene` in `batch_local.json`.
4. THE Streaming_Pipeline_Service SHALL enforce that only Pool_V writes to `batch_local.json`; Pool_S reads it as input and Pool_W does not access it directly.
5. IF Pool_V encounters a character not in the current `character_registry`, THEN THE Pool_V SHALL add that character's visual descriptors to `unmatched_chars_buffer` without modifying `permanent.json`.

### Requirement 3: Context Layer — narration.json

**User Story:** As a pipeline developer, I want a narration history context that tracks recent outputs and style diversity, so that the Writer avoids repetitive openers and connectors.

#### Acceptance Criteria

1. THE Streaming_Pipeline_Service SHALL maintain a `narration.json` file containing exactly three top-level keys: `recent_narrations` (array of up to 8 most recent narration strings), `recently_used_connectors` (array of up to 10 strings), `recently_used_openers` (array of up to 10 strings).
2. WHEN Pool_W completes writing narration for a frame, THE Streaming_Pipeline_Service SHALL prepend the new narration to `recent_narrations` (keeping max 8), and update `recently_used_connectors` and `recently_used_openers` with the detected connector/opener of the new narration.
3. THE Streaming_Pipeline_Service SHALL enforce that only Pool_W writes to `narration.json`; Pool_V and Pool_S SHALL NOT modify it.
4. WHEN `narration.json` does not exist at pipeline start, THE Streaming_Pipeline_Service SHALL create it with empty defaults: `recent_narrations = []`, `recently_used_connectors = []`, `recently_used_openers = []`.
5. WHEN the pipeline resumes from a previous run, THE Streaming_Pipeline_Service SHALL read existing `narration.json` to preserve continuity of style diversity tracking.

### Requirement 4: Pool V — Vision Step

**User Story:** As a content creator, I want each frame's visual content extracted into structured evidence, so that downstream steps have reliable data about what happens in each frame.

#### Acceptance Criteria

1. WHEN a batch of 15 frames begins the V step, THE Pool_V SHALL process frames sequentially (frame 1 through frame 15) within the batch, sending 1 image per Copilot call.
2. WHEN Pool_V processes a frame, THE Pool_V SHALL send the frame image along with context consisting of: current `character_registry` from `permanent.json`, `last_visual_event` from `batch_local.json`, and `running_scene` from `batch_local.json`.
3. WHEN Pool_V receives a response, THE Pool_V SHALL extract and validate an Evidence object containing: `visual_event` (string), `ocr_blocks` (array of text blocks), `characters_visible` (array of character identifiers), and `scene` (string).
4. THE Pool_V SHALL only match characters against existing entries in `character_registry`; unrecognized characters SHALL be placed in `unmatched_chars_buffer` with visual descriptors for Pool_S to resolve.
5. IF Pool_V fails to extract valid Evidence from a frame after retry, THEN THE Pool_V SHALL record a placeholder Evidence with `visual_event = "extraction_failed"` and continue to the next frame without blocking the batch.
6. WHEN Pool_V completes all 15 frames of batch N, THE Streaming_Pipeline_Service SHALL immediately allow Pool_V to begin batch N+1 without waiting for Pool_S or Pool_W of batch N.

### Requirement 5: Pool S — Summary Step

**User Story:** As a content creator, I want an AI step that synthesizes all 15 frames' evidence into updated story context, so that the Writer has accurate character info, classified dialogue, and a rhythm plan.

#### Acceptance Criteria

1. WHEN Pool_V completes batch N, THE Pool_S SHALL receive all 15 Evidence objects from `batch_local.json`, the `unmatched_chars_buffer`, and the current `permanent.json` content as input for a single Copilot call.
2. WHEN Pool_S processes a batch, THE Pool_S SHALL update `character_registry` by: resolving unmatched characters (assign identifiers, set usage_rule), updating visual descriptors of existing characters if new information is available, and setting `character_reference_lock` text.
3. WHEN Pool_S processes a batch, THE Pool_S SHALL classify each OCR block from the evidence as one of: `dialogue` (attributed to a character), `narration_text`, `sound_effect`, or `irrelevant`.
4. WHEN Pool_S processes a batch, THE Pool_S SHALL produce a `tempo_plan` for the batch: an array of 15 entries indicating suggested narration intensity (e.g., `high`, `medium`, `low`, `pause`) for each frame.
5. WHEN Pool_S processes a batch, THE Pool_S SHALL update `chapter_arc_summary` and `open_threads` in Permanent_Context to reflect story progression observed in the batch.
6. IF Pool_S fails after retry, THEN THE Streaming_Pipeline_Service SHALL use the previous batch's Permanent_Context unchanged and pass evidence to Pool_W without enrichment, logging a warning.

### Requirement 6: Pool W — Writer Step

**User Story:** As a content creator, I want each frame to receive a short, TTS-ready narration sentence that fits the manhwa/tiên hiệp + YouTube drama style, so that the final audio sounds natural and engaging.

#### Acceptance Criteria

1. WHEN Pool_S completes batch N, THE Pool_W SHALL process frames sequentially (frame 1 through frame 15), sending 1 Copilot call per frame.
2. WHEN Pool_W processes a frame, THE Pool_W SHALL receive as input: the frame's Enriched_Evidence (evidence + OCR classification + tempo_plan entry), `character_registry`, `character_reference_lock`, `recent_narrations` (8 last), `recently_used_connectors`, `recently_used_openers`, and `chapter_arc_summary`.
3. THE Pool_W SHALL produce exactly 1 short narration sentence per frame that is TTS-ready (no markdown, no special formatting, natural spoken Vietnamese).
4. THE Pool_W SHALL respect `character_reference_lock`: characters with `usage_rule = can_name` may be named directly, `neutral_ref` uses neutral references, `describe_only` uses visual descriptions only.
5. THE Pool_W SHALL NOT use any of the following forbidden tokens in narration output: "nhân vật chính", "OCR", "Frame", "khung hình", "trong ảnh".
6. THE Pool_W SHALL enforce opener/connector diversity by checking the new narration's opener against `recently_used_openers` and connector against `recently_used_connectors`; IF a duplicate is detected within the last 5 entries, THE Pool_W SHALL request a rewrite with a different opener/connector.
7. WHEN Pool_W completes a frame's narration, THE Streaming_Pipeline_Service SHALL immediately push the result to the UI via SSE before processing the next frame.

### Requirement 7: Concurrency and Pipelining Rules

**User Story:** As a content creator processing long manhwa chapters, I want the pipeline to overlap batch processing across pools, so that total processing time is minimized.

#### Acceptance Criteria

1. WHEN Pool_V completes batch N, THE Streaming_Pipeline_Service SHALL start Pool_V on batch N+1 immediately, without waiting for Pool_S or Pool_W to finish batch N.
2. WHEN Pool_V completes batch N, THE Streaming_Pipeline_Service SHALL start Pool_S on batch N immediately (S depends on V output of same batch).
3. WHEN Pool_S completes batch N, THE Streaming_Pipeline_Service SHALL start Pool_W on batch N immediately (W depends on S output of same batch).
4. THE Streaming_Pipeline_Service SHALL accept a registry lag of 1 batch: Pool_V batch N+1 uses `character_registry` from the state before Pool_S batch N completes.
5. THE Streaming_Pipeline_Service SHALL ensure that at most 1 instance of each pool type (V, S, W) is active at any time; if Pool_S batch N-1 is still running when Pool_V batch N completes, Pool_S batch N SHALL queue until Pool_S batch N-1 finishes.
6. THE Streaming_Pipeline_Service SHALL track batch dependencies using a state machine with states: `pending_v`, `v_running`, `v_done_pending_s`, `s_running`, `s_done_pending_w`, `w_running`, `completed`, `failed`.

### Requirement 8: Validation and Retry Policy

**User Story:** As a pipeline developer, I want each AI call validated and retried once on failure, so that transient errors don't produce garbage output or block the pipeline.

#### Acceptance Criteria

1. WHEN Pool_V receives a response, THE Streaming_Pipeline_Service SHALL validate that the response contains all required Evidence fields (`visual_event`, `ocr_blocks`, `characters_visible`, `scene`) with correct types.
2. WHEN Pool_S receives a response, THE Streaming_Pipeline_Service SHALL validate that the response contains valid updates to `character_registry`, `ocr_classification` array, `tempo_plan` array of length equal to batch size, and updated `arc_summary`.
3. WHEN Pool_W receives a response, THE Streaming_Pipeline_Service SHALL validate that the response is a non-empty string, does not contain forbidden tokens, and does not exceed 200 characters.
4. IF validation fails for any pool call, THEN THE Streaming_Pipeline_Service SHALL retry the call exactly once with a lower temperature parameter in the prompt instruction.
5. IF the retry also fails validation, THEN THE Streaming_Pipeline_Service SHALL mark the frame (for V/W) or batch (for S) as failed, log the error with full context, and continue processing remaining frames/batches.
6. THE Streaming_Pipeline_Service SHALL NOT retry more than 1 time per call (max_retry_per_call = 1 as configured in settings).
7. IF a pool encounters a rate-limit response from Copilot, THEN THE Streaming_Pipeline_Service SHALL pause only that pool (not the other two) and retry after a backoff period.

### Requirement 9: Resume, Cancel, and Crash Recovery

**User Story:** As a content creator, I want to be able to cancel a running pipeline, resume from where it stopped, and recover from crashes without losing completed work.

#### Acceptance Criteria

1. WHEN user requests cancel, THE Streaming_Pipeline_Service SHALL stop after the current in-progress call completes (not mid-call), keep `permanent.json` and `narration.json` intact with all completed work, and set job status to `cancelled`.
2. WHEN user requests resume, THE Streaming_Pipeline_Service SHALL read `permanent.json` and `narration.json`, determine the first incomplete batch by comparing completed narrations against total frames, and restart processing from that batch.
3. WHEN the pipeline resumes, THE Streaming_Pipeline_Service SHALL re-run Pool_V for the incomplete batch (since `batch_local.json` is ephemeral and may be stale), then continue with Pool_S and Pool_W normally.
4. IF the backend crashes mid-batch, THEN on next startup THE Streaming_Pipeline_Service SHALL treat `batch_local.json` as potentially corrupt, discard it, and resume by re-running Pool_V for the incomplete batch.
5. THE Streaming_Pipeline_Service SHALL persist a `pipeline_progress.json` file tracking: `last_completed_batch_index`, `total_batches`, `total_frames`, `status` (running/paused/completed/failed), and `last_updated` timestamp.
6. WHEN resume is triggered, THE Streaming_Pipeline_Service SHALL emit an SSE event `pipeline.resumed` with the batch index being resumed from.

### Requirement 10: Settings Schema

**User Story:** As a content creator, I want to configure the new pipeline's batch size, pool browser profiles, and retry policy through settings, so that I can tune performance for my machine.

#### Acceptance Criteria

1. THE Settings SHALL support a `narration_engine` key in `settings.json` containing: `batch_size` (integer, default 15), `pools` object, `writer_mode` (string, default "per_frame"), and `max_retry_per_call` (integer, default 1).
2. THE `pools` object within `narration_engine` SHALL contain three entries keyed `vision`, `summary`, `writer`, each with `browser_profile` (string) and `model` (string, default "copilot").
3. THE Settings SHALL support a `pipeline_mode` key (string, values: `streaming_3_pool` or `legacy`) that determines which pipeline service handles narration jobs; default SHALL be `legacy` to preserve backward compatibility.
4. WHEN `pipeline_mode = "streaming_3_pool"`, THE Job_Manager SHALL route narration batch/frame jobs to `Streaming_Pipeline_Service` instead of `PipelineService`.
5. WHEN `pipeline_mode = "legacy"`, THE Job_Manager SHALL route narration jobs to the existing `PipelineService` with no behavioral change.
6. THE Settings_Validator SHALL reject `narration_engine.batch_size` values less than 1 or greater than 50, and SHALL reject `max_retry_per_call` values less than 0 or greater than 3.
7. IF `narration_engine` key is missing from `settings.json`, THEN THE Streaming_Pipeline_Service SHALL use all default values without error.

### Requirement 11: SSE Real-Time UI Updates

**User Story:** As a content creator watching the pipeline run, I want to see each frame's narration appear in the UI immediately after it's written, so that I can monitor quality in real-time.

#### Acceptance Criteria

1. WHEN Pool_W completes narration for a frame, THE Streaming_Pipeline_Service SHALL publish an SSE event `streaming_pipeline.frame.completed` containing: `frame_index`, `narration_text`, `batch_index`, `batch_progress` (frames completed in current batch / batch_size).
2. WHEN a batch transitions between stages (V→S, S→W), THE Streaming_Pipeline_Service SHALL publish an SSE event `streaming_pipeline.batch.stage_changed` containing: `batch_index`, `stage` (vision/summary/writer), `status` (started/completed).
3. WHEN the entire pipeline completes, THE Streaming_Pipeline_Service SHALL publish an SSE event `streaming_pipeline.completed` containing: `total_frames_processed`, `total_batches`, `total_duration_seconds`, `failed_frames` (array of frame indices that failed).
4. WHEN a pool encounters a rate-limit and pauses, THE Streaming_Pipeline_Service SHALL publish an SSE event `streaming_pipeline.pool.paused` containing: `pool_name` (vision/summary/writer), `reason`, `estimated_resume_seconds`.
5. WHEN the pipeline is cancelled, THE Streaming_Pipeline_Service SHALL publish an SSE event `streaming_pipeline.cancelled` containing: `last_completed_frame_index`, `last_completed_batch_index`.
6. THE Streaming_Pipeline_Service SHALL publish SSE events through the existing `EventHub` at `app_backend/events/hub.py` using the same SSE stream endpoint `/events/stream`.

### Requirement 12: Backward Compatibility

**User Story:** As an existing MK Studio user, I want the old pipeline to keep working exactly as before when I upgrade, so that I don't lose my current workflow.

#### Acceptance Criteria

1. THE Streaming_Pipeline_Service SHALL be implemented as a new service class registered in `ServiceContainer` alongside the existing `PipelineService`, without modifying `PipelineService` code.
2. WHEN `pipeline_mode = "legacy"` (the default), THE existing `PipelineService` and `StoryAgentRuntime` SHALL handle all narration jobs with zero behavioral change from the current codebase.
3. THE Streaming_Pipeline_Service SHALL NOT modify any files in `app_backend/services/story_agent/` or `app_backend/services/story_agent_runtime.py`.
4. THE Streaming_Pipeline_Service SHALL reuse the existing `BuiltinCopilotClient` infrastructure from `app_backend/copilot_engine/` for browser automation, creating new browser profile instances as configured.
5. WHEN user switches `pipeline_mode` from `legacy` to `streaming_3_pool` in settings, THE switch SHALL take effect on the next pipeline job without requiring backend restart.
6. THE Streaming_Pipeline_Service SHALL use the same job model (`Job` from `app_backend/jobs/models.py`) and integrate with `JobManager` for job lifecycle (enqueue, progress, cancel, complete, fail).
7. THE existing API endpoints `/pipeline/run-batch`, `/pipeline/run-frame`, `/pipeline/cancel-job/{job_id}` SHALL work with both pipeline modes transparently; the routing decision SHALL be internal to the job execution layer.

