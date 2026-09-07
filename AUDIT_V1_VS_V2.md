# Audit So Sánh: MK Studio v1 (Electron) vs v2 (Tauri/Rust)

Ngày audit: 2026-08-19
- v1 (gốc): `G:\My Drive\MK Studio v1 - Copy` — Electron + React + FastAPI (Python)
- v2 (rewrite): `G:\My Drive\New` — Tauri 2 + React + Rust

---

## 1. Kiến trúc và runtime

| Tiêu chí | v1 | v2 |
|---|---|---|
| Shell | Electron 33 | Tauri 2 |
| Backend | Python FastAPI (UVicorn, port 8765) | Rust (Tauri commands, không port mạng) |
| Backend engine | OpenCV + PIL/numpy | FFmpeg subprocess (render_engine.rs) |
| Render Ken Burns | `cv2.warpAffine` subpixel + fallback FFmpeg zoompan | Chỉ FFmpeg `zoompan` |
| TTS | Edge TTS, Vbee, Google, OmniVoice (PyTorch/vendor) | Edge, Vbee, mock |
| Scraping truyện | Playwright + DrissionPage | **Chưa có** (download chỉ qua HTTP thuần) |
| Embbedding local | fastembed (ONNX) | **Chưa có** |
| AI pipeline | 5 trạm: Vision→Logic→Writer→QC→Repair (`narration/`, 3.7k dòng) | **Giảm còn** generate_script 1 gọi đơn giản (ai_client.rs) |

**Quy mô code (dòng):**
- v1: Python backend ~31.5k, frontend ~16.3k, Electron main 1.2k
- v2: Rust ~3.9k, frontend ~17.9k

---

## 2. API endpoint đối chiếu

### Khớp (v2 tái tạo qua `tauriAdapter.ts` route map)

| Nhóm | Endpoint v1 | v2 |
|---|---|---|
| Health/Bootstrap | `/health`, `/bootstrap` | **Không có** (bootstrap qua bridge) |
| Projects | `/projects/recent`, `/current`, `/create`, `/open`, `/save`, `/close`, `/current/undo`, `/current/redo` | ✅ khớp |
| Frames | `/current/frames`, `/paginated`, `POST /frames`, `/import-images`, `/import-text`, `/reorder`, `/clear-all` | ✅ khớp (trừ `/import-videos` — v2 là stub rỗng) |
| Render profile | `/render/profile` GET/POST | ✅ khớp |
| Settings AI/Vbee | `/settings/ai`, `/settings/vbee-tts` | ✅ khớp |
| Story | `/story/stories` CRUD, characters, lore-docs, profile | ✅ khớp |
| Memory | `/memory/list, add, update, delete, clear` | ✅ khớp |
| System | `/system/capabilities` | ✅ khớp |
| Pipeline | `/pipeline/run-batch`, `/render-full`, `/retry-failed` | ✅ có nhưng **mock** (`retried: 0`, job status hardcode `completed`) |

### Thiếu hoặc mô phỏng (v2 chưa có thật)

| Endpoint/chức năng v1 | Trạng thái v2 |
|---|---|
| `/projects/current/frames/{index}` PATCH (sửa frame) | ❌ không có |
| `/projects/current/frames/{index}/delete` | ❌ không có |
| `/projects/current/state`, `/progress`, `/frames/status`, `/render/state`, `/render/latest` | ❌ không có |
| `/projects/current/context-settings` GET/PATCH | ✅ route có nhưng trả **`{}` rỗng** (data fake) |
| `/projects/current/story-context` PATCH | ❌ không có |
| `/settings/copilot-accounts`, `/settings/tts-tool-defaults`, `/settings/render-tool-defaults` (+ POST/PATCH) | ❌ render-tool-defaults chỉ đọc profile, còn lại không |
| `/settings/ai/load-models` (liệt kê model local) | ✅ stub `{models: [], count: 0}` |
| `/settings/ai/test` | ❌ không có |
| `/tools` catalog + `/tools/{id}/run` + `/tools/path-memory` | ✅ `/tools` có, **`/tools/*/run` và path-memory không có** |
| `/jobs`, `/jobs/{id}`, `/jobs/{id}/retry`, `/jobs/{id}/cancel` | ✅ `/jobs/{id}` mock trả `completed`; retry/cancel thiếu |
| `/pipeline/states`, `/pipeline/error-frames` | ✅ error-frames stub `[]`; states thiếu |
| `/pipeline/cancel-job/{job_id}` | ❌ không có |
| `/workflows/download-crop/*` (session, series, download, suggest, crop/save, crop/draft, feedback…) | ✅ route registry giả có nhưng **toàn bộ là mock cứng** (suggest trả cuts cố định [0,800,1600], download trả thành công giả) |
| `/tts/options` (engines + voices_by_engine) | ✅ có qua `GET /settings/render-tool-defaults` (đọc profile) nhưng không có `/tts/options` riêng |
| `/projects/current/tts/run` | ❌ không có |
| `/assets/preview/{path}`, `/assets/{path}` | ❌ không có (cần cho preview ảnh/stream) |

**Kết luận API:** Frontend v1 (~90+ endpoint) gần như giữ nguyên mọi `fetchJson()` call; v2 dùng `tauriAdapter` để **mô phỏng** chúng bằng invoke. Khoảng **15-20% endpoint thật (jobs, pipeline states, download-crop, assets, TTS run, merge) bị mock cứng** — UI chạy được nhưng không có backend logic thật phía sau.

---

## 3. So sánh module theo chức năng

### AI Narration Pipeline — KHÁC BIỆT LỚN NHẤT
- **v1**: `narration/` 3.7k dòng. Pipeline 5 trạm tuần tự (VisionAnalyzer → LogicAgent → WriterAgent → QC → Repair), chapter_context (3-tier memory), character_bible, visual_history, reviewer. Có 7 call profiles trong `narration_engine_v3.call_profiles`.
- **v2**: `narration.rs` 80 dòng, chỉ gồm `clean_ocr_text`, `soft_truncate`, `generate_srt`. `ai_client.rs` 207 dòng chỉ làm 1 gọi chat completions (openai/gemini) trả về JSON array. **Không có vision, logic, QC, repair, memory RAG, character bible.**
- Ảnh hưởng: tính năng "Narration Pipeline" (nút run-batch/run-frame trong UI v1) v2 đang **fake kết quả**.

### Image Workflow (download/crop)
- **v1**: `image_workflow/` + `image_optimizer.py` + `gpu_engine/` (GL renderer) ~8k dòng, có browser engines (playwright/drission), site adapters (happymh), cookie/stealth, session store thật.
- **v2**: `image_workflow.rs` 141 dòng: `ensure_jpeg`, `crop_image`, `download_image` (HTTP), `get_image_dimensions`. **Không có scraping browser, không session state thật.**

### TTS
- **v1**: `tts_service.py` + `vbee_tts_client.py` + `omnivoice_tts.py`. Engines: edge, vbee, google (gTTS), omnivoice local. Có manifest cache, prosody, silence padding, voice ref catalog.
- **v2**: `tts.rs` 242 dòng: vbee + edge + mock, có hash cache + silence padding (giữ được phần core). **Thiếu omnivoice, google, voice_ref_catalog.**

### Render
- **v1**: `render_video_service.py` + `ffmpeg_builder.py` ~2k dòng. Pre-render tĩnh 720p với background blur (PIL), OpenCV subpixel zoom (mượt, chống giật), xfade transition, concat, encoder args. CPU fallback.
- **v2**: `render_engine.rs` 500 dòng. **Chỉ zoompan FFmpeg thuần** (giật integer pixel — vấn đề v1 từng giải quyết bằng OpenCV), có post_processing (logo, subtitle), bgm, parallel render. **Thiếu:** pre-render blur background, subpixel engine, transitions (xfade), intro/outro.

### Story/Memory
- **v1**: `story_brain/` (WikiBuilder, StoryBrainStore) + `core/story_context_service.py` + SQLite adapter. RAG embedding với fastembed local.
- **v2**: `story_brain.rs` 57 dòng (in-memory mutex context, không AI), `story_db.rs` 287 dòng (SQLite CRUD). **Thiếu RAG/embedding.**

### FFmpeg
- **v1**: `ffmpeg_locate.py` (tìm ffmpeg trong bundle, PATH).
- **v2**: `ffmpeg_locator.rs` 129 dòng — tương đương (detect_best_encoder, probe).

---

## 4. Frontend: file-level đối chiếu

**file nguồn:** 121 file v1 → 135 file v2 (gần như giữ nguyên cấu trúc thư mục `features/`, `components/`, `pages/`).

- **Giữ nguyên 1:1** (cùng path/name): toàn bộ `src/features/render/` (RenderSettingsModal, RenderProfileTypes, useRenderProfileStore + 15 tabs), `src/features/storyMemory/`, `src/features/cropEditor/`, `src/features/downloadCrop/`, `src/features/editor/` (EditorFrameList, FrameZoomableMedia, imageFitRect), `src/features/tts/`, `src/api/client.ts`, `src/lib/logger.ts`, `src/hooks/useDialogA11y.ts`, `src/components/ui/`, `src/components/layout/`, `src/pages/start/StartScreenPage.tsx`.
- **Mới ở v2 (không có trong v1):**
  - `src/api/tauriAdapter.ts` (route map → invoke — tầng bridge thay cho Electron preload)
  - `src/api/tauriClient.ts` (typed invoke client)
  - `src/components/` — **6 file legacy/chưa phân loại**: `AISettingsModal`, `EditorRibbon`, `FrameList`, `FrameStatusIndicator`, `FrameZoomableMedia`, `RenderSettingsModal`, `SettingsModal`, `StoryMemoryModal` (bản sao cũ, không được import, trùng với version trong `features/`)
- **Mất ở v2 (file riêng v1):**
  - `src/app/CropToolWindowRoot.tsx`, `DownloadToolWindowRoot.tsx`, `MergeToolWindowRoot.tsx` — 3 cửa sổ tool Electron riêng. v2 thay bằng modal lồng + **stub bridge rỗng** (`openCropToolWindow: async () => {}` trong tauriAdapter).
  - `src/hooks/useEventStream.ts` — v1 có SSE listener; v2 thay bằng `installEventAdapter` mock (`mkStudioEvents`) chỉ nhận `render-progress` event.
- **v2 có thêm:** `src/pages/editor/` — MergeVideosModal, EditorWorkspaceModals, useEditorProjectActions, useFrameAutosave, usePipelineJobs.

---

## 5. Test & tooling

| | v1 | v2 |
|---|---|---|
| Backend tests | 59 file pytest (integration, jobs, render, crop, narration, story...) | 1 file Rust `test_e2e_render.rs` — benchmark, **hardcode đường dẫn tuyệt đối máy cụ thể** `G:/My Drive/MK Studio v1 - Copy/...` + ffmpeg ngoài |
| Frontend tests | vitest + testing-library (editor, render, storyMemory, useEventStream) | 3 file vitest (RenderProfileTypes, useRenderProfileStore, StoryMemoryModal) — **vitest không có trong package.json v2** |
| Lint/format | isort, black, flake8, mypy | Không cấu hình |
| CI | `.github/` (có workflow) | Không có |

---

## 6. Đánh giá tổng hợp

### Điểm mạnh v2 (so với v1)
1. **Không cần Python runtime** — cài đặt đơn giản hơn nhiều (v1 phải đóng gói PyInstaller backend + venv + playwright Chromium).
2. **Startup nhanh hơn** — không spawn Python process, không chờ `/health` retry.
3. **Frontend giữ nguyên gần 100%** — file structure + fetchJson API pattern được giữ, giảm rủi ro UI regression.
4. **Bảo mật tốt hơn electron** (Tauri Rust memory-safe, csp khả dụng).
5. Có `render_project_parallel` (Rayon) — song song hóa render.

### Điểm yếu / rủi ro v2 (cần ưu tiên xử lý)
1. **AI pipeline chưa tái tạo** — 5-trạm narration (vision/logic/writer/QC/repair) là giá trị cốt lõi của sản phẩm nhưng v2 mới có 1 hàm chat đơn giản. Đây là feature lớn nhất còn thiếu.
2. **Nhiều endpoint API mock cứng** — download/crop workflow, jobs, pipeline states trả dữ liệu giả. UI có thể chạy nhưng kết quả không thật.
3. **Render engine lùi chất lượng** — bỏ OpenCV subpixel (v1 từng fix giật nấc pixel), bỏ pre-render blur background, bỏ transition. Nếu mục tiêu "tối ưu hiệu năng" thì nên kiểm chứng benchmark; nếu hiệu năng v1 đã đạt thì v2 đang lùi về chất lượng ảnh.
4. **Tool windows bị bỏ** — crop/download/merge từng là cửa sổ Electron riêng; v2 để modal + stub bridge. Trải nghiệm đa cửa sổ chưa tái tạo.
5. **TTS thiếu engines** — omnivoice (chất lượng cao) và google chưa có; voice ref catalog thiếu.
6. **Scraping browser thiếu** — download truyện từ web (happymh) không hoạt động thật.
7. **Test mỏng + hardcode tuyệt đối** — `test_e2e_render.rs` không chạy được trên máy khác; vitest chưa khai báo dependency.
8. **Code thừa** — 6-8 file `src/components/` legacy trùng lặp gây nhầm lẫn khi sửa.

### Khuyến nghị theo mức ưu tiên (đúng tinh thần rewrite 1:1 + tối ưu)
- P0: Khôi phục AI narration pipeline thật (ít nhất vision + writer + cache/idempotency `pipeline_version`).
- P0: Loại bỏ mock cứng trong download/crop + pipeline routes — chuyển sang implement Rust thật hoặc ẩn UI.
- P0: Giữ cấu trúc predict cho render pipeline: quyết định dùng OpenCV-subpixel hay chấp nhận zoompan; benchmark so sánh.
- P1: Tái tạo tool windows (Tauri WebviewWindow) thay vì stub.
- P1: Thêm TTS omnivoice + voice ref.
- P2: Dọn `src/components/` legacy, thêm vitest vào deps, sửa test path hardcode.