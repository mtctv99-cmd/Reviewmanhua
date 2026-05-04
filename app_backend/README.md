# app_backend

FastAPI backend for MK Studio.

## Architecture

- **FastAPI** application with CORS and comprehensive error handling
- **Service Container** pattern with dependency injection
- **Background Job Manager** for async task processing
- **Event Hub** for real-time status updates via SSE
- **Domain-driven design** with clear separation of concerns

## API Endpoints

### Core Endpoints
- `/health` - Health check with detailed system info
- `/bootstrap` - Initial app data (tools, project info)

### Project Management
- `/projects` - Create, open, save, close projects
- `/projects/recent` - Get recent projects list
- `/projects/current` - Get current project state

### Frame Writing Workflow
- `/pipeline/run-batch` - Run the frame writing workflow on selected/all frames
- `/pipeline/frame/{index}` - Process one frame with the current runtime settings
- `/jobs` - List, get, cancel, retry background jobs

### AI & Settings
- `/settings/ai` - Get and update AI settings
- `/tools` - Get available tools catalog

### Download & Crop Workflow
- `/workflows/download-crop/session` - Create download-crop session
- `/workflows/download-crop/{session_id}` - Get session details
- `/workflows/download-crop/{session_id}/load-from-dir` - Load images from directory

### Assets & Media
- `/assets/{file_path:path}` - Serve media files

## Services

### Core Services
- **ProjectService** - Project lifecycle management
- **PipelineService** - Frame processing pipeline orchestration
- **DownloadCropService** - Download and crop workflow management
- **TtsService** - Per-frame TTS generation with existing-audio resume
- **RenderVideoService** - Video rendering with bundled ffmpeg support

### AI Services
- **StoryAgentRuntime** - Runtime for current frame writing workflow, project memory/RAG, identity sheet, continuity context, and per-frame output generation
- **OpenAICompatibleAdapter** - Unified interface for OpenAI-compatible providers

### Infrastructure
- **EventHub** - Real-time event streaming (SSE)
- **JobManager** - Background job queuing and execution
- **StoryContextSQLiteAdapter** - Persistent story context storage

## Testing

Run focused tests while changing backend logic:

```powershell
python -m pytest tests -q
```

Common focused groups:

```powershell
python -m pytest tests\test_render_video_service.py tests\test_tts_soft_truncate.py -q
python -m pytest tests\test_story_agent_narration.py tests\test_story_agent_runtime_retry.py -q
```

## Performance

- **Optimized Crop AI** with NumPy vectorization (12.5x faster)
- **Efficient memory usage** with proper caching
- **Async job processing** to prevent UI blocking

## Current guidance

See `docs/current-logic-build.md` for current batch/story-agent/TTS/render behavior and release packaging.
