# Implementation Plan: Remove Legacy Pipeline

## Overview

Remove all legacy narration pipeline code from the MK Studio backend. The streaming 3-pool pipeline is now the sole narration engine. Tasks are ordered to avoid broken imports: first modify files that reference legacy modules, then delete legacy files/directories, then delete legacy tests, and finally run verification.

## Tasks

- [x] 1. Modify files that reference legacy modules
  - [x] 1.1 Update `app_backend/jobs/manager.py` to remove legacy pipeline routing
    - Remove the `pipeline_service` constructor parameter and `self._pipeline_service` assignment
    - Make `streaming_pipeline_service` a required (non-optional) parameter
    - Remove the entire `_get_pipeline_service()` method
    - In `_run_pipeline_frame`: replace `service = self._get_pipeline_service()` with `service = self._streaming_pipeline_service`
    - In `_run_pipeline_batch`: replace `service = self._get_pipeline_service()` with `service = self._streaming_pipeline_service`
    - Remove the `from app_backend.core.settings import Settings` import inside `_get_pipeline_service`
    - _Requirements: 6.1, 6.2, 6.3, 6.4_

  - [x] 1.2 Update `app_backend/services/service_container.py` to remove PipelineService wiring
    - Remove the `from app_backend.services.pipeline_service import PipelineService` import
    - Remove the `self.pipeline_service = PipelineService(...)` instantiation
    - Remove the `pipeline_service=self.pipeline_service` argument from the `JobManager(...)` constructor call
    - _Requirements: 7.1, 7.2, 7.3, 1.1, 1.3_

  - [x] 1.3 Remove `pipeline_mode` from `app_backend/streaming_pipeline/models.py`
    - Remove the `pipeline_mode: str = "legacy"` field from `StreamingPipelineSettings`
    - Remove `pipeline_mode` from the `to_dict()` method output
    - Remove `pipeline_mode` from the `from_dict()` class method parsing
    - _Requirements: 5.1_

  - [x] 1.4 Remove `pipeline_mode` reading from `app_backend/streaming_pipeline/settings.py`
    - Remove the block that reads `pipeline_mode` from top-level settings and assigns it to `settings.pipeline_mode`
    - _Requirements: 5.2, 5.3_

  - [x] 1.5 Remove `pipeline_mode` validation from `app_backend/streaming_pipeline/validation/settings_schema.py`
    - Remove the `VALID_PIPELINE_MODES` and `DEFAULT_PIPELINE_MODE` constants
    - Remove the entire `pipeline_mode` validation block from `validate_pipeline_settings()`
    - The function should only validate `narration_engine` fields (batch_size, max_retry_per_call)
    - _Requirements: 5.1, 5.2_

  - [x] 1.6 Update `tests/streaming_pipeline/test_settings.py` to remove pipeline_mode tests
    - Remove test methods that assert `pipeline_mode` behavior (e.g., `test_reads_pipeline_mode_from_top_level`, `test_pipeline_mode_defaults_to_legacy`, `test_invalid_pipeline_mode_ignored`)
    - Remove `pipeline_mode` assertions from remaining tests
    - _Requirements: 5.1, 5.2_

  - [x] 1.7 Update `tests/streaming_pipeline/test_settings_schema.py` to remove pipeline_mode tests
    - Remove the `TestPipelineModeValidation` class
    - Remove `pipeline_mode` from combined test cases
    - Update `test_all_valid_combined` to not include `pipeline_mode`
    - _Requirements: 5.1, 5.2_

  - [x] 1.8 Update `tests/test_copilot_engine.py` to remove legacy pipeline tests
    - Remove test functions that import from `pipeline_service`: `test_pipeline_service_reads_enabled_copilot_account`, `test_stage_router_sends_copilot_model_to_builtin_client`, `test_stage_router_normalizes_copilot_stage_model_to_builtin_model`
    - _Requirements: 8.1_

  - [x] 1.9 Update `tests/test_ai_adapter.py` to remove legacy story_agent tests
    - Remove test functions that import from `story_agent._ai_client`: `test_writer_json_salvage_handles_unescaped_ocr_quote`, `test_repair_chat_json_salvages_unescaped_ocr_quote`, `test_unified_vision_stage_pool_metadata_routes_to_copilot`, `test_repair_stage_inherits_copilot_provider_from_writer_model`
    - _Requirements: 8.1_

  - [x] 1.10 Update `tests/test_job_manager.py` to remove any legacy pipeline_service references
    - Verify/update any test that passes `pipeline_service` to `JobManager(...)` constructor — remove that argument
    - Ensure `streaming_pipeline_service` is passed as a required argument where needed
    - _Requirements: 6.2, 6.4, 8.2_

- [x] 2. Checkpoint - Verify modified files
  - Ensure all tests pass, ask the user if questions arise.

- [x] 3. Delete legacy service files and directories
  - [x] 3.1 Delete `app_backend/services/pipeline_service.py`
    - _Requirements: 1.2_

  - [x] 3.2 Delete `app_backend/services/story_agent_runtime.py`
    - _Requirements: 2.1_

  - [x] 3.3 Delete `app_backend/services/story_agent/` directory (entire directory)
    - _Requirements: 2.2_

  - [x] 3.4 Delete `app_backend/services/hybrid_pipeline/` directory (entire directory)
    - _Requirements: 3.1_

  - [x] 3.5 Delete `app_backend/services/writer_sequential.py`
    - _Requirements: 4.1_

  - [x] 3.6 Delete `app_backend/services/vision_worker_pool.py`
    - _Requirements: 4.2_

- [x] 4. Delete legacy test files
  - [x] 4.1 Delete `tests/test_comic_narrate_runtime.py`
    - _Requirements: 8.1_

  - [x] 4.2 Delete `tests/test_context_engine.py`
    - _Requirements: 8.1_

  - [x] 4.3 Delete `tests/test_final_check.py`
    - _Requirements: 8.1_

  - [x] 4.4 Delete `tests/test_story_agent_narration.py`
    - _Requirements: 8.1_

  - [x] 4.5 Delete `tests/test_story_agent_narration_postprocess.py`
    - _Requirements: 8.1_

  - [x] 4.6 Delete `tests/test_story_agent_state_helpers.py`
    - _Requirements: 8.1_

  - [x] 4.7 Delete `tests/test_story_agent_summary.py`
    - _Requirements: 8.1_

  - [x] 4.8 Delete `tests/test_windowed_vision_writer_pipeline.py`
    - _Requirements: 8.1_

  - [x] 4.9 Delete `tests/test_vision_worker_pool.py`
    - _Requirements: 8.1_

  - [x] 4.10 Delete `tests/test_hybrid_pipeline.py`
    - _Requirements: 8.1_

  - [x] 4.11 Delete `tests/test_hybrid_pipeline_stages.py`
    - _Requirements: 8.1_

  - [x] 4.12 Delete `tests/test_hybrid_pipeline_integration.py`
    - _Requirements: 8.1_

- [x] 5. Verification and smoke tests
  - [x] 5.1 Run full test suite and verify no import errors
    - Run `python -m pytest tests -q` and confirm all tests pass
    - Verify no ImportError or ModuleNotFoundError related to removed modules
    - _Requirements: 8.2, 9.4_

  - [x] 5.2 Verify no remaining imports of removed modules
    - Grep `app_backend/` for any import of `pipeline_service`, `story_agent_runtime`, `story_agent`, `hybrid_pipeline`, `writer_sequential`, `vision_worker_pool`
    - Confirm zero matches
    - _Requirements: 1.3, 2.3, 3.2, 4.3_

  - [-]* 5.3 Write property test: Settings loader ignores pipeline_mode without error
    - **Property 1: Settings loader ignores pipeline_mode without error**
    - For any `settings.json` content containing a `pipeline_mode` key with any value, loading streaming pipeline settings SHALL succeed without error and the returned settings SHALL NOT contain a `pipeline_mode` attribute
    - **Validates: Requirements 5.2, 5.3**

  - [-]* 5.4 Write property test: Frame job routes to StreamingPipelineService with correct parameters
    - **Property 2: Frame job routes to StreamingPipelineService with correct parameters**
    - For any valid `frame_index`, `force`, and `dry_run` combination, the job SHALL call `StreamingPipelineService.run_frame` with those exact parameter values
    - **Validates: Requirements 6.1, 9.1**

  - [-]* 5.5 Write property test: Batch job routes to StreamingPipelineService with correct parameters
    - **Property 3: Batch job routes to StreamingPipelineService with correct parameters**
    - For any valid `force`, `dry_run`, and `start_frame_index` combination, the job SHALL call `StreamingPipelineService.run_batch` with those exact parameter values
    - **Validates: Requirements 6.1, 9.2**

- [x] 6. Final checkpoint
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for faster MVP
- Each task references specific requirements for traceability
- Checkpoints ensure incremental validation
- Property tests validate universal correctness properties from the design document
- The ordering (modify → delete services → delete tests → verify) prevents broken imports during the process
- The `test_job_manager.py` fixture already uses a simplified constructor pattern; task 1.10 is a verification step

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1", "1.3", "1.4", "1.5"] },
    { "id": 1, "tasks": ["1.2", "1.6", "1.7", "1.8", "1.9", "1.10"] },
    { "id": 2, "tasks": ["3.1", "3.2", "3.3", "3.4", "3.5", "3.6"] },
    { "id": 3, "tasks": ["4.1", "4.2", "4.3", "4.4", "4.5", "4.6", "4.7", "4.8", "4.9", "4.10", "4.11", "4.12"] },
    { "id": 4, "tasks": ["5.1", "5.2"] },
    { "id": 5, "tasks": ["5.3", "5.4", "5.5"] }
  ]
}
```
