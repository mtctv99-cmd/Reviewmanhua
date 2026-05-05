# Project State Tracking Schema

## Overview

JSON-based state tracking cho toàn bộ pipeline từ vision → writer → zoom → tts → render video.

## File Structure

```
project_folder/
├── project.mkstudio          # Project data chính
├── .project_state.json       # Per-frame, per-phase status
├── .pipeline_progress.json   # Current pipeline run progress
└── .render_state.json        # Video render state (NEW)
```

## 1. `.project_state.json`

Track trạng thái từng frame, từng phase.

```json
{
  "version": "1.0",
  "project_id": "abc123...",
  "created_at": "2026-05-05T02:00:00Z",
  "updated_at": "2026-05-05T02:30:00Z",
  "total_frames": 500,
  "frames": {
    "0": {
      "frame_index": 0,
      "image_path": "path/to/image.jpg",
      "phases": {
        "vision": {
          "status": "completed",
          "completed_at": "2026-05-05T02:05:00Z",
          "result_saved": true,
          "retry_count": 0,
          "model": "kr/claude-sonnet-4.5",
          "processing_time_ms": 1234
        },
        "writer": {
          "status": "completed",
          "completed_at": "2026-05-05T02:10:00Z",
          "narration_length": 156,
          "has_chapter_line": true,
          "has_episodic_fact": true,
          "retry_count": 0,
          "model": "kr/claude-sonnet-4.5",
          "processing_time_ms": 2345
        },
        "zoom": {
          "status": "completed",
          "completed_at": "2026-05-05T02:15:00Z",
          "center_x": 0.5,
          "center_y": 0.3,
          "zoom_level": 1.2,
          "auto_detected": true,
          "manual_override": false,
          "retry_count": 0,
          "model": "kr/claude-sonnet-4.5",
          "processing_time_ms": 890
        },
        "tts": {
          "status": "completed",
          "completed_at": "2026-05-05T02:20:00Z",
          "audio_path": "path/to/audio.wav",
          "audio_duration_ms": 5600,
          "text_length": 156,
          "voice_profile": "default",
          "retry_count": 0,
          "processing_time_ms": 4500
        }
      },
      "metadata": {
        "last_modified": "2026-05-05T02:20:00Z",
        "processing_time_seconds": 8.969,
        "total_cost_usd": 0.0234,
        "notes": ""
      }
    }
  },
  "summary": {
    "vision": {
      "completed": 450,
      "failed": 5,
      "pending": 45,
      "total": 500
    },
    "writer": {
      "completed": 400,
      "failed": 3,
      "pending": 97,
      "total": 500
    },
    "zoom": {
      "completed": 350,
      "failed": 2,
      "pending": 148,
      "total": 500
    },
    "tts": {
      "completed": 300,
      "failed": 1,
      "pending": 199,
      "total": 500
    }
  }
}
```

### Phase Status Values

- `"pending"`: Chưa bắt đầu
- `"processing"`: Đang xử lý
- `"completed"`: Hoàn thành thành công
- `"failed"`: Thất bại sau retry
- `"skipped"`: Bỏ qua (ví dụ: frame không có image)

## 2. `.pipeline_progress.json`

Track tiến độ của pipeline run hiện tại.

```json
{
  "version": "1.0",
  "pipeline_id": "run_20260505_020000",
  "started_at": "2026-05-05T02:00:00Z",
  "updated_at": "2026-05-05T02:30:00Z",
  "status": "running",
  "current_phase": "writer",
  "phases": {
    "vision": {
      "status": "completed",
      "started_at": "2026-05-05T02:00:00Z",
      "completed_at": "2026-05-05T02:15:00Z",
      "frames_processed": 500,
      "frames_total": 500,
      "progress_percent": 100,
      "elapsed_seconds": 900,
      "estimated_remaining_seconds": 0
    },
    "writer": {
      "status": "running",
      "started_at": "2026-05-05T02:15:00Z",
      "completed_at": null,
      "frames_processed": 350,
      "frames_total": 500,
      "progress_percent": 70,
      "elapsed_seconds": 900,
      "estimated_remaining_seconds": 385
    },
    "zoom": {
      "status": "pending",
      "started_at": null,
      "completed_at": null,
      "frames_processed": 0,
      "frames_total": 500,
      "progress_percent": 0,
      "elapsed_seconds": 0,
      "estimated_remaining_seconds": null
    },
    "tts": {
      "status": "pending",
      "started_at": null,
      "completed_at": null,
      "frames_processed": 0,
      "frames_total": 500,
      "progress_percent": 0,
      "elapsed_seconds": 0,
      "estimated_remaining_seconds": null
    }
  },
  "error": null,
  "can_resume": true,
  "resume_from_frame": 350,
  "total_cost_usd": 12.34,
  "total_processing_time_seconds": 1800
}
```

### Pipeline Status Values

- `"running"`: Đang chạy
- `"completed"`: Hoàn thành toàn bộ
- `"failed"`: Thất bại (có error message)
- `"paused"`: Tạm dừng bởi user
- `"cancelled"`: Hủy bởi user

## 3. `.render_state.json` (NEW)

Track trạng thái render video - riêng biệt vì có thể render nhiều lần với settings khác nhau.

```json
{
  "version": "1.0",
  "renders": [
    {
      "render_id": "render_20260505_023000",
      "created_at": "2026-05-05T02:30:00Z",
      "updated_at": "2026-05-05T02:45:00Z",
      "status": "completed",
      "output_path": "path/to/output.mp4",
      "settings": {
        "resolution": "1920x1080",
        "fps": 30,
        "codec": "h264",
        "bitrate": "5000k",
        "audio_codec": "aac",
        "audio_bitrate": "192k"
      },
      "frames": {
        "total": 500,
        "processed": 500,
        "failed": 0,
        "skipped": 0
      },
      "progress_percent": 100,
      "elapsed_seconds": 900,
      "output_size_bytes": 123456789,
      "output_duration_seconds": 300.5,
      "error": null,
      "dependencies_ready": {
        "vision": true,
        "writer": true,
        "zoom": true,
        "tts": true
      }
    }
  ],
  "latest_render_id": "render_20260505_023000"
}
```

## API Endpoints

### Get Project State

```http
GET /projects/current/state
```

Response:
```json
{
  "ok": true,
  "data": { /* .project_state.json content */ }
}
```

### Get Pipeline Progress

```http
GET /projects/current/progress
```

Response:
```json
{
  "ok": true,
  "data": { /* .pipeline_progress.json content */ }
}
```

### Get Frames by Status

```http
GET /projects/current/frames/status?phase=writer&status=failed
```

Response:
```json
{
  "ok": true,
  "data": {
    "frame_indices": [12, 45, 78],
    "count": 3
  }
}
```

### Get Render State (NEW)

```http
GET /projects/current/render/state
```

Response:
```json
{
  "ok": true,
  "data": { /* .render_state.json content */ }
}
```

### Start Render (NEW)

```http
POST /projects/current/render/start
Content-Type: application/json

{
  "resolution": "1920x1080",
  "fps": 30,
  "force": false
}
```

Response:
```json
{
  "ok": true,
  "data": {
    "render_id": "render_20260505_023000",
    "status": "running",
    "job_id": "job_123"
  }
}
```

## Smart Resume Logic

### Vision Phase
```python
if not force and state_manager.get_frame_phase_status(frame_index, "vision") == "completed":
    skip_frame()
```

### Writer Phase
```python
if not force and state_manager.get_frame_phase_status(frame_index, "writer") == "completed":
    skip_frame()
```

### Zoom Phase
```python
if not force and state_manager.get_frame_phase_status(frame_index, "zoom") == "completed":
    skip_frame()
```

### TTS Phase
```python
if not force and state_manager.get_frame_phase_status(frame_index, "tts") == "completed":
    skip_frame()
```

### Render Phase
```python
# Check dependencies first
deps_ready = all([
    state_manager.get_frame_phase_status(frame_index, "vision") == "completed",
    state_manager.get_frame_phase_status(frame_index, "writer") == "completed",
    state_manager.get_frame_phase_status(frame_index, "zoom") == "completed",
    state_manager.get_frame_phase_status(frame_index, "tts") == "completed",
])

if not deps_ready:
    raise ValueError(f"Frame {frame_index} dependencies not ready for render")
```

## UI Integration

### Progress Display

```typescript
interface PipelineProgress {
  vision: PhaseProgress;
  writer: PhaseProgress;
  zoom: PhaseProgress;
  tts: PhaseProgress;
}

interface PhaseProgress {
  status: 'pending' | 'running' | 'completed' | 'failed';
  progress_percent: number;
  frames_processed: number;
  frames_total: number;
  elapsed_seconds: number;
  estimated_remaining_seconds: number | null;
}
```

### Resume Button Logic

```typescript
async function resumePipeline() {
  const progress = await fetchJson('/projects/current/progress');
  
  if (!progress.data) {
    // No previous run, start from beginning
    await startPipeline({ force: false });
    return;
  }
  
  const { current_phase, resume_from_frame } = progress.data;
  
  // Resume from last checkpoint
  await startPipeline({
    force: false,
    start_frame: resume_from_frame,
    start_phase: current_phase
  });
}
```

## Benefits

1. **Idempotent**: Chạy lại pipeline không làm mất công việc đã hoàn thành
2. **Granular**: Track từng frame, từng phase riêng biệt
3. **Resumable**: Mở lại project bất cứ lúc nào và tiếp tục từ chỗ dừng
4. **Cost tracking**: Biết được chi phí từng phase, từng frame
5. **Error recovery**: Biết chính xác frame nào failed để retry
6. **Multi-render**: Có thể render nhiều lần với settings khác nhau mà không mất state pipeline
