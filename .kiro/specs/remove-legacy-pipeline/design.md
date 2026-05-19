# Design Document: Remove Legacy Pipeline

## Overview

This is a code removal/cleanup task. The streaming 3-pool pipeline (`StreamingPipelineService`) is now the sole narration engine. This design describes which files and directories to delete, which files to modify, and what changes are needed in each modified file.

## Architecture

After this cleanup, the narration pipeline path simplifies from:

```
JobManager → _get_pipeline_service() → [PipelineService | StreamingPipelineService]
```

to:

```
JobManager → StreamingPipelineService (direct reference)
```

The `pipeline_mode` settings field and all routing logic are eliminated. The `ServiceContainer` wires `StreamingPipelineService` directly into `JobManager` as the sole pipeline service.

## Files and Directories to Delete

### Legacy Service Files

| Path | Reason |
|------|--------|
| `app_backend/services/pipeline_service.py` | Legacy PipelineService wrapper |
| `app_backend/services/story_agent_runtime.py` | Legacy StoryAgentRuntime orchestrator |
| `app_backend/services/story_agent/` (entire directory) | Legacy story agent internal components |
| `app_backend/services/hybrid_pipeline/` (entire directory) | Intermediate hybrid pipeline implementation |
| `app_backend/services/writer_sequential.py` | Standalone legacy writer |
| `app_backend/services/vision_worker_pool.py` | Standalone legacy vision worker pool |

### Legacy Test Files

| Path | Reason |
|------|--------|
| `tests/test_comic_narrate_runtime.py` | Imports StoryAgentRuntime, FrameProcessor |
| `tests/test_context_engine.py` | Imports story_agent._context_engine |
| `tests/test_final_check.py` | Imports story_agent._context_engine |
| `tests/test_story_agent_narration.py` | Imports story_agent._narration |
| `tests/test_story_agent_narration_postprocess.py` | Imports story_agent._narration_postprocess |
| `tests/test_story_agent_state_helpers.py` | Imports story_agent._state |
| `tests/test_story_agent_summary.py` | Imports story_agent._summary |
| `tests/test_windowed_vision_writer_pipeline.py` | Imports story_agent._batch_context, _frame, _vision, _narration |
| `tests/test_vision_worker_pool.py` | Imports vision_worker_pool |
| `tests/test_hybrid_pipeline.py` | Imports hybrid_pipeline modules |
| `tests/test_hybrid_pipeline_stages.py` | Imports hybrid_pipeline modules |
| `tests/test_hybrid_pipeline_integration.py` | Imports hybrid_pipeline.engine |

## Files to Modify

### 1. `app_backend/services/service_container.py`

**Changes:**
- Remove the import of `PipelineService` from `app_backend.services.pipeline_service`
- Remove the `self.pipeline_service = PipelineService(...)` instantiation
- Remove the `pipeline_service=self.pipeline_service` argument from the `JobManager(...)` constructor call

**After modification:**

```python
from __future__ import annotations

from app_backend.events.hub import EventHub
from app_backend.jobs.manager import JobManager
from app_backend.services.download_crop_service import DownloadCropService
from app_backend.services.download_series_service import DownloadSeriesService
from app_backend.services.project_service import ProjectService
from app_backend.services.render_video_service import RenderVideoService
from app_backend.services.system_capabilities import SystemCapabilitiesService
from app_backend.services.tts_service import TtsService
from app_backend.streaming_pipeline.service import StreamingPipelineService


class ServiceContainer:
    _instance: ServiceContainer | None = None

    def __init__(self) -> None:
        self.event_hub = EventHub()
        self.project_service = ProjectService()
        self.system_capabilities = SystemCapabilitiesService()
        self.tts_service = TtsService(self.project_service)
        self.render_video_service = RenderVideoService(self.project_service, self.tts_service)
        self.streaming_pipeline_service = StreamingPipelineService(
            project_service=self.project_service,
            event_hub=self.event_hub,
        )
        self.download_series_service = DownloadSeriesService()
        self.download_crop_service = DownloadCropService(
            project_service=self.project_service,
            download_series_service=self.download_series_service,
        )
        self.job_manager = JobManager(
            event_hub=self.event_hub,
            project_service=self.project_service,
            streaming_pipeline_service=self.streaming_pipeline_service,
            render_video_service=self.render_video_service,
        )

    @classmethod
    def get_instance(cls) -> ServiceContainer:
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance
```

### 2. `app_backend/jobs/manager.py`

**Changes:**
- Remove the `pipeline_service: Any` constructor parameter
- Remove `self._pipeline_service = pipeline_service` assignment
- Make `streaming_pipeline_service` a required (non-optional) parameter
- Remove the entire `_get_pipeline_service()` method (which reads `pipeline_mode` from settings)
- In `_run_pipeline_frame`: replace `service = self._get_pipeline_service()` with `service = self._streaming_pipeline_service`
- In `_run_pipeline_batch`: replace `service = self._get_pipeline_service()` with `service = self._streaming_pipeline_service`

**Constructor after modification:**

```python
def __init__(
    self,
    event_hub: EventHub,
    project_service: ProjectService,
    streaming_pipeline_service: Any,
    render_video_service: Any,
) -> None:
    self._logger = logging.getLogger("MKStudio.JobManager")
    self._jobs: dict[str, Job] = {}
    self._tasks: dict[str, asyncio.Task] = {}
    self._event_hub = event_hub
    self._project_service = project_service
    self._streaming_pipeline_service = streaming_pipeline_service
    self._render_video_service = render_video_service
    self._last_progress_publish_at: dict[str, float] = {}
```

**Pipeline runner methods after modification:**

```python
async def _run_pipeline_frame(self, job: Job) -> None:
    await self._run_pipeline_job(
        job,
        log_label="job_run_frame",
        running_message="Initializing AI Pipeline...",
        runner=self._streaming_pipeline_service.run_frame,
        runner_kwargs={
            "frame_index": int(job.payload.get("frame_index", 0)),
            "force": bool(job.payload.get("force", False)),
            "dry_run": bool(job.payload.get("dry_run", False)),
        },
        cancelled_message_factory=lambda _result: "Đã dừng xử lý khung.",
        success_message_factory=lambda _result: ("Pipeline frame completed successfully", None),
    )

async def _run_pipeline_batch(self, job: Job) -> None:
    # ... (build_cancelled_message and build_success_message unchanged) ...
    await self._run_pipeline_job(
        job,
        log_label="job_run_batch",
        running_message="Starting Batch processing...",
        runner=self._streaming_pipeline_service.run_batch,
        runner_kwargs={
            "force": bool(job.payload.get("force", False)),
            "dry_run": bool(job.payload.get("dry_run", False)),
            "start_frame_index": int(job.payload.get("start_frame_index", 0)),
        },
        cancelled_message_factory=build_cancelled_message,
        success_message_factory=build_success_message,
    )
```

### 3. `app_backend/streaming_pipeline/settings.py`

**Changes:**
- Remove the block that reads `pipeline_mode` from top-level settings (lines reading `all_settings.get("pipeline_mode")` and setting `settings.pipeline_mode`)

**After modification** (relevant section of `load_streaming_pipeline_settings`):

```python
def load_streaming_pipeline_settings(
    project_dir: str | Path | None = None,
) -> StreamingPipelineSettings:
    # ... (project_dir resolution unchanged) ...

    all_settings = _read_settings_json(project_dir)
    narration_engine = all_settings.get("narration_engine")

    if not isinstance(narration_engine, dict):
        settings = StreamingPipelineSettings()
    else:
        settings = StreamingPipelineSettings.from_dict(narration_engine)

    # pipeline_mode reading REMOVED — streaming is now the only mode

    settings.validate()
    return settings
```

### 4. `app_backend/streaming_pipeline/models.py`

**Changes:**
- Remove the `pipeline_mode: str = "legacy"` field from `StreamingPipelineSettings`
- Remove `pipeline_mode` from `to_dict()` output
- Remove `pipeline_mode` from `from_dict()` parsing

### 5. `app_backend/streaming_pipeline/validation/settings_schema.py`

**Changes:**
- Remove the `VALID_PIPELINE_MODES` and `DEFAULT_PIPELINE_MODE` constants
- Remove the entire `pipeline_mode` validation block from `validate_pipeline_settings()`
- The function should only validate `narration_engine` fields (batch_size, max_retry_per_call)

### 6. `tests/streaming_pipeline/test_settings.py`

**Changes:**
- Remove test methods that assert `pipeline_mode` behavior:
  - `test_reads_pipeline_mode_from_top_level`
  - `test_pipeline_mode_defaults_to_legacy`
  - `test_invalid_pipeline_mode_ignored`
- Remove `pipeline_mode` assertions from remaining tests (e.g., `assert settings.pipeline_mode == "legacy"`)

### 7. `tests/streaming_pipeline/test_settings_schema.py`

**Changes:**
- Remove the entire `TestPipelineModeValidation` class
- Remove `pipeline_mode` from combined test cases (e.g., `test_pipeline_mode_and_narration_engine_invalid`)
- Update `test_all_valid_combined` to not include `pipeline_mode`

### 8. `tests/test_copilot_engine.py`

**Changes:**
- Remove test functions that import from `pipeline_service`:
  - `test_pipeline_service_reads_enabled_copilot_account`
  - `test_stage_router_sends_copilot_model_to_builtin_client`
  - `test_stage_router_normalizes_copilot_stage_model_to_builtin_model`

### 9. `tests/test_ai_adapter.py`

**Changes:**
- Remove test functions that import from `story_agent._ai_client`:
  - `test_writer_json_salvage_handles_unescaped_ocr_quote`
  - `test_repair_chat_json_salvages_unescaped_ocr_quote`
  - `test_unified_vision_stage_pool_metadata_routes_to_copilot`
  - `test_repair_stage_inherits_copilot_provider_from_writer_model`

### 10. `tests/test_job_manager.py`

**Changes:**
- Update any test that passes `pipeline_service` to `JobManager(...)` constructor — remove that argument
- Ensure `streaming_pipeline_service` is passed as a required argument

## Components and Interfaces

No new components or interfaces are introduced. This is purely a removal task.

**Modified interfaces:**

- `JobManager.__init__`: Removes `pipeline_service` parameter, makes `streaming_pipeline_service` required
- `StreamingPipelineSettings`: Removes `pipeline_mode` field
- `validate_pipeline_settings()`: Removes `pipeline_mode` validation logic

**Preserved interfaces (unchanged):**

- `StreamingPipelineService.run_frame(frame_index, force, dry_run, on_progress, cancel_check)`
- `StreamingPipelineService.run_batch(force, dry_run, start_frame_index, on_progress, cancel_check)`
- `ServiceContainer.get_instance()` — singleton access pattern unchanged

## Data Models

No new data models are introduced.

**Modified models:**

- `StreamingPipelineSettings` dataclass: Remove `pipeline_mode: str = "legacy"` field. All other fields (`batch_size`, `pools`, `writer_mode`, `max_retry_per_call`) remain unchanged.

**Deleted models:**

All models within the removed modules are deleted (story_agent, hybrid_pipeline). These are no longer referenced anywhere in the codebase.

## Error Handling

No new error handling is introduced. The removal simplifies error paths by eliminating the `_get_pipeline_service()` routing method that could return `None` for `streaming_pipeline_service`.

After removal, if `streaming_pipeline_service` is not provided to `JobManager`, it will fail at construction time (TypeError for missing required argument) rather than silently falling back to a legacy service.

## Testing Strategy

**Unit tests (example-based):**
- Verify `ServiceContainer` constructs without importing removed modules
- Verify `JobManager` constructor rejects calls with `pipeline_service` parameter
- Verify `StreamingPipelineSettings` has no `pipeline_mode` attribute

**Smoke tests:**
- Verify deleted files/directories do not exist on disk
- Verify no `.py` file in `app_backend/` imports from removed modules
- Verify the backend starts and `/health` responds

**Property tests:**
- Settings loader ignores arbitrary `pipeline_mode` values without error
- Frame job routing preserves parameters through to `StreamingPipelineService.run_frame`
- Batch job routing preserves parameters through to `StreamingPipelineService.run_batch`

**Integration tests:**
- Full test suite passes without import errors
- Streaming pipeline tests remain intact and passing

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Settings loader ignores pipeline_mode without error

*For any* `settings.json` content that contains a `pipeline_mode` key with any value (valid string, invalid string, integer, boolean, null, nested object), loading streaming pipeline settings SHALL succeed without raising an error and the returned `StreamingPipelineSettings` SHALL NOT contain a `pipeline_mode` attribute.

**Validates: Requirements 5.2, 5.3**

### Property 2: Frame job routes to StreamingPipelineService with correct parameters

*For any* valid `frame_index` (non-negative integer), `force` (boolean), and `dry_run` (boolean) combination, when a `pipeline.run-frame` job is executed by `JobManager`, the job SHALL call `StreamingPipelineService.run_frame` with those exact parameter values.

**Validates: Requirements 6.1, 9.1**

### Property 3: Batch job routes to StreamingPipelineService with correct parameters

*For any* valid `force` (boolean), `dry_run` (boolean), and `start_frame_index` (non-negative integer) combination, when a `pipeline.run-batch` job is executed by `JobManager`, the job SHALL call `StreamingPipelineService.run_batch` with those exact parameter values.

**Validates: Requirements 6.1, 9.2**
