# Requirements Document

## Introduction

Remove all legacy narration pipeline code from the MK Studio backend. The streaming 3-pool pipeline (`StreamingPipelineService`) is now the sole narration engine. This cleanup removes dead code paths, simplifies routing logic, and eliminates the `pipeline_mode` settings field that previously toggled between legacy and streaming modes.

## Glossary

- **Backend**: The Python server application located in `app_backend/`
- **StreamingPipelineService**: The current narration pipeline service using a 3-pool (Vision → Summary → Writer) architecture, located in `app_backend/streaming_pipeline/`
- **PipelineService**: The legacy narration service in `app_backend/services/pipeline_service.py` that wraps `StoryAgentRuntime`
- **StoryAgentRuntime**: The legacy runtime class in `app_backend/services/story_agent_runtime.py` that orchestrates the old narration pipeline
- **StoryAgent_Module**: The legacy `app_backend/services/story_agent/` package containing internal components of the old pipeline
- **HybridPipeline_Module**: The legacy `app_backend/services/hybrid_pipeline/` package containing an intermediate pipeline implementation
- **JobManager**: The class in `app_backend/jobs/manager.py` responsible for enqueuing and executing pipeline jobs
- **ServiceContainer**: The singleton in `app_backend/services/service_container.py` that wires all backend services together
- **Settings**: The application settings class in `app_backend/core/settings.py` that reads `settings.json`

## Requirements

### Requirement 1: Remove Legacy PipelineService

**User Story:** As a developer, I want the legacy `PipelineService` removed, so that the codebase contains only the active narration pipeline and is easier to maintain.

#### Acceptance Criteria

1. WHEN the Backend starts, THE ServiceContainer SHALL NOT instantiate or register PipelineService.
2. THE Backend SHALL NOT contain the file `app_backend/services/pipeline_service.py`.
3. THE Backend SHALL NOT contain any import statement referencing `PipelineService` or `app_backend.services.pipeline_service`.

### Requirement 2: Remove StoryAgentRuntime and StoryAgent Module

**User Story:** As a developer, I want the `StoryAgentRuntime` class and the entire `story_agent/` module removed, so that obsolete narration logic no longer exists in the codebase.

#### Acceptance Criteria

1. THE Backend SHALL NOT contain the file `app_backend/services/story_agent_runtime.py`.
2. THE Backend SHALL NOT contain the directory `app_backend/services/story_agent/`.
3. THE Backend SHALL NOT contain any import statement referencing `StoryAgentRuntime` or `app_backend.services.story_agent`.

### Requirement 3: Remove HybridPipeline Module

**User Story:** As a developer, I want the `hybrid_pipeline/` module removed, so that the intermediate pipeline implementation no longer clutters the codebase.

#### Acceptance Criteria

1. THE Backend SHALL NOT contain the directory `app_backend/services/hybrid_pipeline/`.
2. THE Backend SHALL NOT contain any import statement referencing `app_backend.services.hybrid_pipeline`.

### Requirement 4: Remove Standalone Legacy Narration Files

**User Story:** As a developer, I want the standalone legacy narration files removed, so that all dead narration code paths are eliminated.

#### Acceptance Criteria

1. THE Backend SHALL NOT contain the file `app_backend/services/writer_sequential.py`.
2. THE Backend SHALL NOT contain the file `app_backend/services/vision_worker_pool.py`.
3. THE Backend SHALL NOT contain any import statement referencing `writer_sequential` or `vision_worker_pool`.

### Requirement 5: Remove pipeline_mode Setting

**User Story:** As a developer, I want the `pipeline_mode` field removed from settings, so that there is no configuration toggle for a pipeline that no longer exists.

#### Acceptance Criteria

1. THE Settings SHALL NOT define or read a `pipeline_mode` field.
2. THE StreamingPipelineService settings loader SHALL NOT read or apply a `pipeline_mode` value from `settings.json`.
3. WHEN `settings.json` contains a `pipeline_mode` key, THE Backend SHALL ignore the key without raising an error.

### Requirement 6: Simplify JobManager Pipeline Routing

**User Story:** As a developer, I want the `JobManager` to always use `StreamingPipelineService` directly, so that the routing logic is simple and the legacy service parameter is removed.

#### Acceptance Criteria

1. WHEN a pipeline job is executed, THE JobManager SHALL route the job to StreamingPipelineService unconditionally.
2. THE JobManager SHALL NOT accept a `pipeline_service` constructor parameter.
3. THE JobManager SHALL NOT contain logic that reads `pipeline_mode` to select a pipeline service.
4. THE JobManager constructor SHALL accept a `streaming_pipeline_service` parameter (or equivalent) as the sole pipeline service reference.

### Requirement 7: Update ServiceContainer Wiring

**User Story:** As a developer, I want the `ServiceContainer` updated to reflect the removal of legacy services, so that the dependency graph is clean and correct.

#### Acceptance Criteria

1. THE ServiceContainer SHALL NOT instantiate PipelineService.
2. THE ServiceContainer SHALL pass StreamingPipelineService to JobManager as the pipeline service.
3. WHEN the Backend starts, THE ServiceContainer SHALL successfully construct all services without referencing removed modules.

### Requirement 8: Remove Legacy Test Files

**User Story:** As a developer, I want test files that exclusively test removed legacy modules deleted, so that the test suite remains clean and passes without dead imports.

#### Acceptance Criteria

1. THE test suite SHALL NOT contain test files that import from removed modules (PipelineService, StoryAgentRuntime, StoryAgent_Module, HybridPipeline_Module, writer_sequential, vision_worker_pool).
2. WHEN the test suite is executed, THE test suite SHALL pass without import errors related to removed modules.
3. THE test suite SHALL retain all tests for StreamingPipelineService and its components.

### Requirement 9: Maintain Existing Streaming Pipeline Functionality

**User Story:** As a developer, I want the streaming pipeline to continue working exactly as before after the legacy code is removed, so that narration functionality is preserved.

#### Acceptance Criteria

1. WHEN a `pipeline.run-frame` job is enqueued, THE JobManager SHALL execute the job using StreamingPipelineService.run_frame with the same parameters as before.
2. WHEN a `pipeline.run-batch` job is enqueued, THE JobManager SHALL execute the job using StreamingPipelineService.run_batch with the same parameters as before.
3. THE StreamingPipelineService SHALL continue to support `force`, `dry_run`, `on_progress`, `cancel_check`, and `start_frame_index` parameters unchanged.
4. THE Backend SHALL start successfully and respond to the `/health` endpoint after the removal is complete.
