# Audit: legacy code, dead code, contract drift

Chỉ đọc, không sửa. Rà root working tree sau sửa lỗi. Các mục sửa rồi đánh dấu [FIXED].

## Dead code

| Category | File:line | Evidence | Impact | Recommendation |
|---|---|---|---|---|
| Dead SSE consumer [FIXED] | `app_desktop/src/hooks/useEventStream.ts:123-140` | no backend `EventHub.publish` caller | UI nghe sự kiện không tồn tại | removed in Task 10 |
| Comment dead code | `app_desktop/src/pages/editor/usePipelineJobs.ts:705` | `Removed streaming_pipeline.frame.completed listener` | comment sạch | keep, accurate |
| Comment removed code | `app_desktop/src/pages/editor/usePipelineJobs.ts:732` | `Removed schedulePipelineFrameRefresh` | comment sạch | keep, accurate |
| Comment removed code | `app_desktop/src/pages/editor/usePipelineJobs.ts:775` | `Removed schedulePipelineFrameRefresh` | comment sạch | keep, accurate |
| Comment removed code | `app_desktop/src/pages/editor/useFrameAutosave.ts:186` | `Removed touchDraftTexts()` | comment sạch | keep |
| Dead field (GPU vision) | `app_desktop/src/features/cropEditor/CropModal.tsx:1588` | `/* AI Vision removed */` | placeholder cảnh báo | keep, guard code |
| Unused param `OVERLAP_FILES` | `app_backend/services/image_workflow/suggest_service.py:21` | `OVERLAP_FILES = 0  # unused, kept for log compat` | code chết | remove |
| Unused import/image resolution | `app_backend/services/image_workflow/image_pipeline.py:31` | `# ...it is unused for` | code chết | remove when refactoring |

## Contract drift (UI - backend không khớp)

| Category | File:line | Evidence | Impact | Recommendation |
|---|---|---|---|---|
| `force_tts` dropped render-full [FIXED] | `app_backend/api/schemas/projects.py:85` | schema thiếu `force_tts` | nút "Làm mới từ TTS" không tác dụng | fixed in Task 1 |
| `master_volume` không đọc [FIXED] | `app_backend/services/render_video_service.py:210-217` | schema có, render không đọc | slider không ảnh hưởng output | fixed in Task 4 |
| BGM input index sai [FIXED] | `app_backend/services/ffmpeg_builder.py:778-781` | `len//2-1` phá `-stream_loop` | FFmpeg filter sai stream | fixed in Task 4 |
| SRT overlap sai [FIXED] | `app_backend/services/render_video_service.py:644-663` | trừ crossfade khi concat thường | subtitle lệch dần | fixed in Task 4 |
| Hậu kỳ nuốt lỗi [FIXED] | `app_backend/services/render_video_service.py:567-612` | fallback copy video thô | mất BGM/subtitle/logo/speed output | fixed in Task 4 |
| Vision fail báo completed [FIXED] | `app_backend/narration/pipeline.py:169-183` | fallback không persist/error/progress | frame trắng job 100% | fixed in Task 2 |
| SSE per-frame không producer [FIXED] | `app_backend/jobs/manager.py:423-435` | `frame_result` guard không đạt | UI không nhận per-frame event | fixed in Task 3 |
| Crop window reload [FIXED] | `app_desktop/electron/main.ts:661-664` | mở lại navigation mất state | crop draft mất | fixed in Task 5 |
| Download không báo session [FIXED] | `app_desktop/src/app/DownloadToolWindowRoot.tsx:31` | `onDownloadComplete={() => {}}` | main không resume session | fixed in Task 5 |
| Đóng main bỏ tool windows [FIXED] | `app_desktop/electron/main.ts:967-972` | chỉ đóng `cropToolWindow` | app không quit | fixed in Task 5 |

## Luồng bị lệch (button → IPC/API → Job/SSE → UI state)

| File:line | Mô tả | Mức |
|---|---|---|
| `app_desktop/src/pages/editor/usePipelineJobs.ts:758-760` | `mkstudio.streaming_pipeline.frame.completed` handler removed; `pipeline.frame.updated` là duy nhất giờ [FIXED] | Medium |
| `app_backend/jobs/manager.py:601-615` | `_run_render_full` dùng `clear_generated_tts_and_video` (đúng) nhưng schedule/post-processing cần đồng bộ | Low → chỉ workflow hiểu |
| `app_backend/core/settings_render.py:104` | `_migrate_render_profile_from_legacy` migrate từ `tts_tool_defaults` và `render_tool_defaults` cũ | Low → migration 1 lần |

## Legacy code chưa xóa

| File:line | Mô tả | Mức | Lý do giữ |
|---|---|---|---|
| `app_backend/narration/character_bible.py:193` | `character_id=f"legacy_{k}"` prefix | Low | dữ liệu project cũ vẫn tồn tại |
| `app_backend/narration/pipeline_v3.py:130` | Fallback load legacy story_bible | Low | dữ liệu project cũ tồn tại |
| `app_backend/services/tts_service.py:129-136` | `legacy` path tts 2-layer cũ | Low | project cũ có thể cần |
| `app_backend/core/settings_render.py:104-124` | `_migrate_render_profile_from_legacy` | Low | chạy 1 lần mỗi lần render |
| `app_backend/narration/ai/settings_resolver.py:139` | `map legacy stage_pools` | Low | settings.json cũ có thể tồn tại |

## Đề xuất

- Xóa `OVERLAP_FILES`, `image_pipeline` unused path trong refactor tới.
- Xóa legacy migration code sau khi release backup động.
- Giữ `ponytail:` và `Removed:` comments — documentation intent tốt.
