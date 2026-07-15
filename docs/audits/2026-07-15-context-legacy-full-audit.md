# Audit: context injection + legacy/dead code (15-07-2026)

## Context fix (commit a5b9c24b)

| Lỗ hổng | Sửa | File |
|---|---|---|
| `update_from_evidence` sau Writer → frame đầu running blind | Chạy TRƯỚC Writer | `pipeline.py:232-245` |
| Writer dùng `render_for_unified` (thiếu preview, narration focus) | Đổi sang `render_for_writer` | `writer_agent.py:130` |
| Writer không có rolling context | Thêm `recent_events[-5:]` | `writer_agent.py:121-124` |
| Story profile + lore không vào Writer | Thêm `bible.render_for_writer()` | `writer_agent.py:127-129` |
| Preview frame vô dụng | Fix tự động khi dùng `render_for_writer` | — |
| Character relationship không inject | `render_for_writer()` có relationship | — |

## Legacy code — còn tồn tại

| File:line | Mô tả | Giữ vì |
|---|---|---|
| `core/settings.py:367` | `_migrate_render_profile_from_legacy` | settings.json cũ có thể tồn tại |
| `core/settings_render.py:104-124` | legacy TTS/render defaults | migration 1 lần mỗi lần load |
| `character_bible.py:193` | `legacy_{k}` character ID | dữ liệu project cũ |
| `pipeline_v3.py:130` | Fallback load legacy story_bible | project cũ có data cũ |
| `tts_service.py:129-136` | legacy TTS 2-layer path | project cũ có narrations cũ |
| `settings_resolver.py:139` | legacy stage_pools mapping | settings.json cũ |
| `ffmpeg/segment.py:149` | legacy zoom_center tuple | project data cũ |

### Dead code an toàn xóa

| File:line | Mô tả | 
|---|---|
| `services/image_workflow/suggest_service.py:21` | `OVERLAP_FILES = 0 # unused` |
| `services/image_workflow/image_pipeline.py:31` | unused absolute path resolution |

### Dead code đã xóa trong sửa lỗi

| File | Vật phẩm | Commit |
|---|---|---|
| `useEventStream.ts:117-141` | `streaming_pipeline.frame.completed` listener | `ff7976a9` |
| `usePipelineJobs.ts:685-761` | `streaming_pipeline.frame.completed` handler | `ff7976a9` |

### Comment dead code (gọn, giữ)

| File:line | Mô tả |
|---|---|
| `usePipelineJobs.ts:705` | `// ❌ Removed streaming_pipeline.frame.completed` |
| `usePipelineJobs.ts:732,775` | `// Removed schedulePipelineFrameRefresh` |
| `useFrameAutosave.ts:186` | `// ❌ Removed touchDraftTexts()` |
| `CropModal.tsx:1588` | `/* AI Vision removed */` |

## Contract drift đã sửa

| Contract | Trước | Sau | Commit |
|---|---|---|---|
| `PipelineRenderFullRequest` | thiếu `force_tts` | có `force_tts` | `bad8a0be` |
| Vision fallback | không persist, không error | persist + error + progress | `0c12e909` |
| SSE per-frame | 2 event, 1 chết | 1 event, có producer+consumer | `ff7976a9` |
| BGM input index | `len//2-1` sai | explicit counter | `c6a09bb6` |
| `master_volume` | không đọc | đọc + filter volume | `c6a09bb6` |
| SRT overlap | luôn dùng transition_dur | 0 khi simple concat | `c6a09bb6` |
| Hậu kỳ fail | copy raw_concat, job success | raise, fail render | `c6a09bb6` |
| Crop window mở lại | reload navigation mất state | focus + return | `bd63a012` |
| Download báo session | no-op | `notifyMainWindow(session-registered)` | `bd63a012` |
| Dead SSE listener `review.frame.updated` — không consumer | Xóa 2 dispatch + 1 SSE listener | `useEventStream.ts` | `18de7259` |
| Dead SSE listener `crop:section_suggested` — không producer | Xóa SSE listener | `useEventStream.ts` | `18de7259` |
