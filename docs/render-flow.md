# Render System Flow

## Tổng quan

Hệ thống render tạo video từ các frame ảnh/văn bản trong project. Gồm 3 pipeline: **Narration (Text)**, **TTS**, **Video segment + Concat**.

```
UI → API → JobManager → RenderVideoService → FFmpeg
```

---

## Luồng Render Full (chính)

User bấm "Dựng video ngay" → flow:

```
RenderSettingsModal
  → onRenderStarted(profile)
    → EditorWorkspaceModals: resume_or_fresh modal
      → queueFullRender({forceText, forceTts, startFrameIndex, profile})
        → POST /pipeline/render-full {force_text, force_tts, start_frame_index, profile}
          → JobManager.enqueue_render_full()
            → Job(type="render.full")
              → _run_render_full(job)
```

### _run_render_full (manager.py:605)

```
1. Check force_tts → clear TTS cache nếu cần
2. Check force_text → tìm frame trống đầu tiên (start_frame_index)
3. Nếu có frame trống:
     → narration_pipeline_service.run_batch()  [%~35% progress]
     - Chạy AI pipeline: Vision → Context → Writer
     - SSE: pipeline.frame.updated / job.updated
4. → render_video_service.run()  [35%~99%]
5. Mark job completed
```

### render_video_service.run() (render_video_service.py:222)

```
1. Lấy danh sách frames, filter theo start_frame_index
2. Resolve profile → TTS engine/voice, params (zoom, fps, resolution, aspect ratio)
3. TTS phase:
   - tts_service.run_stream(per_frame) → generate audio cho từng frame
   - Bỏ qua nếu TTS đã tồn tại (skip_existing)
4. Segment phase:
   - Mỗi frame → _build_segment_blur_contain() → file seg_NNNNN.mp4
   - Song song: semaphore max_workers=min(4, cpu_cores/4)
     - Hoặc chunk mode: gom 50 frame → _build_chunk_single_pass()
5. Concat phase:
   - _concat_xfade_acrossfade() nếu có transition > 0.05s
   - Fallback _concat_simple()
6. SRT generation (nếu subtitle enabled)
7. _apply_post_processing():
   - BGM ducking, playback speed, subtitle overlay, logo
8. Dọn temp: batch_dir, raw_concat_file
9. state_manager.complete_render()
```

### Single-pass chunk mode

Khi transition disabled hoặc type=cut:

```
TTS producer (async generator)
  → gom task_data thành chunks 50 frame
    → Queue (maxsize=2)
      → render_chunk_consumer:
          _build_chunk_single_pass() → chunk_NNNNN.mp4
```

TTS và render chạy đồng thời (producer-consumer), không cần đợi TTS xong mới render.

### Per-frame fallback mode

Khi transition enabled (không dùng chunk mode):

```
async generator tts_service.run_stream()
  → mỗi frame xong → asyncio.create_task(render_worker())
    → await asyncio.gather(*render_tasks)
```

---

## Luồng Render Video-only (phụ)

```
POST /pipeline/render-video {profile, force_tts}
  → JobManager.enqueue_render_video() → Job(type="render.video")
    → _run_render_video(job) → render_video_service.run()
```

Không chạy text pipeline, chỉ TTS + segment + concat. UI không có nút riêng cho flow này.

---

## Progress mapping

| Phase (detail.phase) | textPct | ttsPct | videoPct | concatPct |
|---|---|---|---|---|
| text | job.pct | 0 | 0 | 0 |
| render_segments | 100 | 100 | current/total | 0 |
| render_concat | 100 | 100 | 100 | 30 |
| subtitle_gen | 100 | 100 | 100 | 60 |
| post_processing | 100 | 100 | 100 | 90 |
| completed | 100 | 100 | 100 | 100 |
| unknown | job.pct | 0 | 0 | 0 |

---

## Key files

| File | Role |
|---|---|
| `services/render_video_service.py` | Core render engine: TTS → segment → concat → post-process |
| `services/tts_service.py` | TTS adapter, voice selector, per-frame TTS generation |
| `services/ffmpeg_builder.py` | FFmpeg command building (segment, concat, post-processing) |
| `services/frame_sync.py` | Cache validation (hash-based render settings) |
| `jobs/manager.py` | Job queue, progress publish, _run_render_full orchestrator |
| `api/routes/pipeline.py` | REST endpoints (/render-video, /render-full) |
| `api/routes/render.py` | RenderProfile CRUD (GET/POST /render/profile) |
| `RenderSettingsModal.tsx` | UI: 13-tab render settings |
| `EditorWorkspaceModals.tsx` | UI: progress bars, resume/fresh choice modals |

## Ghi chú

- `render.full` và `render.video` dùng chung active-job gate — nếu 1 cái đang chạy, cái kia không enqueue được.
- `finalize_render()` và `_frame_extra_roots()` đã xóa (dead code).
- Logo được gắn vào segment ngay từ đầu (trong `_build_segment_blur_contain`), không qua post-processing.
- Progress bars UI đọc `detail.phase` string để quyết định trạng thái từng bước.
