# MK Studio — bản đồ luồng nút UI và backend

> Tạo từ review read-only. Không sửa source code.

## 1. Luồng tổng quát

```mermaid
flowchart LR
  Electron[Electron main] -->|spawn| Backend[FastAPI backend]
  Electron -->|preload bridge| Renderer[React renderer]
  Renderer -->|fetchJson getBackendUrl| Routes[FastAPI routes]
  Routes --> Container[ServiceContainer]
  Container --> ProjectService[ProjectService]
  Container --> JobManager[JobManager]
  Container --> Pipeline[NarrationPipelineService]
  Container --> Render[RenderVideoService]
  Container --> ImageWorkflow[ImageWorkflowService]
  Container --> Story[StoryContextService]
  JobManager --> EventHub[EventHub]
  ImageWorkflow --> EventHub
  EventHub --> SSE[/events/stream]
  SSE --> Renderer
```

## 2. Xương sống

| Phần | File |
|---|---|
| App factory + routers | `app_backend/main.py:118`, `app_backend/main.py:174` |
| DI singleton | `app_backend/api/deps.py:4` |
| Service graph | `app_backend/services/service_container.py:21` |
| Job orchestration | `app_backend/jobs/manager.py:318` |
| SSE hub | `app_backend/events/hub.py:16` |
| SSE route | `app_backend/api/routes/events.py:9` |
| API wrapper | `app_desktop/src/api/client.ts:65` |
| Backend URL | `app_desktop/src/api/client.ts:24` |
| Preload bridge | `app_desktop/electron/preload.ts:10` |
| EventSource hook | `app_desktop/src/hooks/useEventStream.ts:54` |

## 3. Start screen

| Nút / hành động | Frontend | Call | Backend |
|---|---|---|---|
| Load app | `StartScreenPage.tsx` | `/bootstrap`, `/projects/recent`, `/tools` | `bootstrap.py:10`, `projects.py:25`, `tools.py:11` |
| `Dự án mới` | `StartScreenPage.tsx:432` | mở modal | local state |
| `Duyệt` | `StartScreenPage.tsx:641` | `desktop.browseDirectory()` | `electron/main.ts:299` |
| `Tạo` | `StartScreenPage.tsx:714` | `POST /projects/create` | `projects.py:79` |
| `Mở dự án` | `StartScreenPage.tsx:447` | `browseFile()` + `POST /projects/open` | `electron/main.ts:313`, `projects.py:70` |
| Recent project | `StartScreenPage.tsx:483` | `POST /projects/open` | `projects.py:70` |
| Story arc list | `StartScreenPage.tsx:294` | `GET /story/stories` | `story.py:16` |
| `Thêm` story arc | `StartScreenPage.tsx:696` | `POST /story/stories` | `story.py:38` |
| `Tải ảnh chương` | `StartScreenPage.tsx:546` | mở DownloadModal | `/workflows/download-crop/*` |
| `Cắt ảnh ghép` | `StartScreenPage.tsx:547` | mở crop modal/window | `/workflows/download-crop/*`, `electron/main.ts:622` |
| `Sổ tay cốt truyện` | `StartScreenPage.tsx:548` | mở StoryMemoryModal | `/memory/*`, `/story/*` |
| `Ghép video` | `StartScreenPage.tsx:549` | mở MergeVideosModal | `/tools/merge-videos/run` |
| `Thoát` | `StartScreenPage.tsx:595` | `window.close()` | Electron close |

## 4. Editor ribbon

| Nút / hành động | Frontend | Call | Backend |
|---|---|---|---|
| `Hoàn tác` | `EditorRibbon.tsx:167` | `POST /projects/current/undo` | `projects.py:240` |
| `Làm lại` | `EditorRibbon.tsx:177` | `POST /projects/current/redo` | `projects.py:247` |
| `Retry` | `EditorRibbon.tsx:206`, `EditorWorkspacePage.tsx:246` | `POST /pipeline/retry-failed` | `pipeline.py:161` |
| `Run` | `EditorRibbon.tsx:256`, `EditorWorkspacePage.tsx:224` | `POST /pipeline/run-batch` | `pipeline.py:80` |
| `Dừng` | same button | `POST /pipeline/cancel-job/{job_id}` | `pipeline.py:138` |
| `TTS gộp` | `EditorRibbon.tsx:283` | play audio URL | `/assets/*` |
| `Mở` | `EditorRibbon.tsx:301` | `browseFile()` + `POST /projects/open` | `electron/main.ts:313`, `projects.py:70` |
| `Lưu` | `EditorRibbon.tsx:318`, `useEditorProjectActions.ts:149` | `POST /projects/save` | `projects.py:92` |
| `Nhập ảnh` | `EditorRibbon.tsx:331`, `EditorWorkspacePage.tsx:371` | `browseFiles()` + `POST /projects/current/frames/import-images` | `electron/main.ts:327`, `projects.py:173` |
| `Nhập text` | `EditorRibbon.tsx:348`, `EditorWorkspacePage.tsx:371` | `browseFiles()` + `POST /projects/current/frames/import-text` | `projects.py:199` |
| Tool contextual | `EditorRibbon.tsx:366`, `EditorWorkspacePage.tsx:417` | `POST /tools/{tool_id}/run` | `tools.py:18` |
| `AI` | `EditorRibbon.tsx:394` | `GET/POST /settings/ai` | `ai_settings.py:258`, `ai_settings.py:263` |
| `Studio` | `EditorRibbon.tsx:405` | `/render/profile`, `/pipeline/render-*` | `render.py:38`, `pipeline.py:111`, `pipeline.py:124` |
| `Xóa` | `EditorRibbon.tsx:417` | `POST /projects/current/frames/clear-all` | `projects.py:233` |
| `Đóng` | `EditorRibbon.tsx:433`, `useEditorProjectActions.ts:63` | `POST /projects/close`, cleanup cache | `projects.py:100`, `projects.py:110` |

## 5. Frame list / context menu

| Hành động | Frontend | Call | Backend |
|---|---|---|---|
| Load editor state | `useEditorWorkspaceData.ts:28` | `/projects/current`, `/projects/current/frames`, `/tools` | `projects.py:32`, `projects.py:123`, `tools.py:11` |
| Set render zoom | `EditorWorkspacePage.tsx:337` | `PATCH /projects/current/frames/{index}` | `projects.py:159` |
| Clear render zoom | `EditorWorkspacePage.tsx:354` | `PATCH /projects/current/frames/{index}` | `projects.py:159` |
| `Chạy khung này` | `EditorWorkspacePage.tsx:835` | `POST /pipeline/run-frame` | `pipeline.py:65` |
| `Chèn phía trên` | `EditorWorkspacePage.tsx:844` | `POST /projects/current/frames` | `projects.py:151` |
| `Chèn phía dưới` | `EditorWorkspacePage.tsx:855` | `POST /projects/current/frames` | `projects.py:151` |
| `Xóa dòng` | `EditorWorkspacePage.tsx:866` | `POST /projects/current/frames/{index}/delete` | `projects.py:225` |
| Ctrl/Cmd+S | `EditorWorkspacePage.tsx:623` | save handler | `projects.py:92` |
| Ctrl+Enter | `EditorWorkspacePage.tsx:634` | run selected frame | `pipeline.py:65` |
| Shift+Ctrl+Enter | `EditorWorkspacePage.tsx:629` | run batch | `pipeline.py:80` |
| Delete | `EditorWorkspacePage.tsx:648` | delete selected frame | `projects.py:225` |

## 6. Pipeline/job/SSE

```mermaid
flowchart TD
  UI[Run / Chạy khung] --> Route[/pipeline/run-batch hoặc /pipeline/run-frame]
  Route --> Validate[validate_ai_runtime_ready]
  Validate --> Enqueue[JobManager.enqueue_*]
  Enqueue --> Runner[JobManager._run_pipeline_*]
  Runner --> Service[NarrationPipelineService]
  Service --> V4[MultiAgentPipelineV4]
  V4 --> Persist[ProjectService save narration/OCR/metadata]
  Persist --> JobEvent[job.updated]
  Persist --> FrameEvent[pipeline.frame.updated]
  JobEvent --> EventHub
  FrameEvent --> EventHub
  EventHub --> SSE[/events/stream]
  SSE --> UI
```

Key files:

- `app_backend/api/routes/pipeline.py:65`, `:80`, `:138`, `:153`, `:161`
- `app_backend/jobs/manager.py:162`, `:180`, `:327`, `:414`, `:502`, `:517`
- `app_backend/services/narration_pipeline_service.py:84`, `:187`, `:213`
- `app_backend/narration/v4/pipeline_v4.py:74`
- `app_desktop/src/pages/editor/usePipelineJobs.ts:608`, `:758`

## 7. Render

```mermaid
flowchart TD
  Studio[Studio modal] --> Choice{Render type}
  Choice --> Video[/pipeline/render-video]
  Choice --> Full[/pipeline/render-full]
  Video --> RVJob[JobManager._run_render_video]
  Full --> Text[NarrationPipelineService.run_batch]
  Text --> RVJob
  RVJob --> RenderService[RenderVideoService.run]
  RenderService --> TTS[TtsService.run_stream]
  RenderService --> FFMPEG[ffmpeg segment/concat/postprocess]
  FFMPEG --> State[ProjectStateManager.complete_render]
  State --> Event[job.updated SSE]
```

Files:

- `app_backend/api/routes/pipeline.py:111`, `:124`
- `app_backend/jobs/manager.py:557`, `:590`, `:597`, `:642`
- `app_backend/services/render_video_service.py:148`, `:345`, `:582`
- `app_backend/api/routes/render.py:38`, `:47`

## 8. Download/crop

```mermaid
flowchart TD
  Tool[Tải ảnh / Cắt ảnh] --> Session[create/restore session]
  Session --> Download[start download]
  Download --> Poll[session progress poll]
  Poll --> Crop[open crop modal/tool window]
  Crop --> Draft[autosave crop draft]
  Crop --> Suggest[suggest heuristic]
  Suggest --> CropSSE[crop SSE events]
  Crop --> Save[save crops]
  Save --> Finalize[finalize folder/new project/existing/current]
```

Routes:

- `app_backend/api/routes/image_import.py:22`, `:32`, `:50`, `:55`, `:78`, `:86`, `:91`, `:102`
- `app_backend/api/routes/crop_editor.py:22`, `:27`, `:47`, `:60`, `:71`, `:82`, `:99`

Service:

- `app_backend/services/image_workflow/service.py:74`, `:412`, `:434`, `:654`, `:810`, `:947`, `:996`, `:1031`

Note: download/crop không qua `JobManager`; download progress nằm trong session. Crop suggest có SSE riêng, đang push trực tiếp subscriber queue tại `service.py:474`.

## 9. Story memory

```mermaid
flowchart TD
  Modal[StoryMemoryModal] --> Stories[/story/stories]
  Modal --> Bind[/projects/current/story-context]
  Modal --> Memory[/memory/*]
  Modal --> Profile[/story/stories/{id}/profile]
  Modal --> Characters[/story/stories/{id}/characters]
  Modal --> Lore[/story/stories/{id}/lore-docs]
  Pipeline[Pipeline run] --> StoryService[StoryContextService / StoryBrain]
```

Routes:

- `app_backend/api/routes/story.py:16`, `:38`, `:54`, `:69`, `:94`, `:109`, `:139`, `:197`, `:215`, `:241`, `:260`
- `app_backend/api/routes/memory.py:95`, `:112`, `:139`, `:166`, `:187`
- `app_backend/api/routes/projects.py:58`

Service:

- `app_backend/core/story_context_service.py:31`, `:55`, `:209`, `:249`, `:297`, `:375`

## 10. Điểm đáng chú ý

- Long jobs thật: pipeline, render, tools.
- Download/crop chủ yếu sync + session progress, không qua `JobManager`.
- Realtime chính: `/events/stream` với `job.updated`, `pipeline.frame.updated`, crop suggest events.
- `Render full` là 1 job ghép: narration batch trước, render video sau.
- Story memory không tự publish event; pipeline đọc khi chạy.
- `EditorRibbon.tsx` có prop `onRenderFull`, nhưng không thấy button trực tiếp dùng; render đi qua `Studio` modal.
- `features/editor/AISettingsPanel.tsx` gần như rỗng; active UI là `EditorAISettingsModal`.
- `features/cropEditor/CropToolbar.tsx` có vẻ duplicate; `CropModal.tsx` dùng toolbar inline.

## 11. Trạng thái full knowledge graph

- `.understand-anything/knowledge-graph.json`: chưa tạo được.
- Lý do: subagent full graph fail do API error: `API returned an empty or malformed response (HTTP 200)`.
- Fallback đã lưu tại file này.
