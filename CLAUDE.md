# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.
For an interactive visual walkthrough of codebase architecture and workflows, read [ARCHITECTURE.md](file:///d:/MK%20Studio%20v1%20-%20Copy/ARCHITECTURE.md) first.

## Codex Integration

**Codex là subagent chính cho code review và task delegation phức tạp.**

### Khi nào dùng Codex

**BẮT BUỘC dùng Codex khi:**
- Thực hiện refactoring lớn (>5 files hoặc >500 lines)
- Sửa bug phức tạp liên quan đến nhiều module
- Implement feature mới có nhiều edge cases
- Optimize performance critical code
- Review security-sensitive code (auth, permissions, data handling)

**NÊN dùng Codex khi:**
- Cần second opinion về architecture decision
- Stuck và cần fresh perspective
- Code review trước khi commit quan trọng
- Viết test coverage cho logic phức tạp

### Cách dùng Codex

```bash
# Review toàn bộ thay đổi hiện tại
/codex:review

# Rescue khi gặp khó khăn
/codex:rescue

# Xem trạng thái Codex runtime
/codex:status

# Xem kết quả review gần nhất
/codex:result
```

### Auto-review on Stop

Codex được cấu hình tự động review mọi thay đổi khi stop session. Review sẽ chạy background và không block việc stop.

### Delegation Pattern

Khi gặp task phức tạp:
1. Phân tích và break down task
2. Delegate phần implementation/review cho Codex bằng `/codex:rescue`
3. Integrate kết quả từ Codex
4. Verify và test

**Lưu ý:** Codex có advanced runtime và GPT-5.4 prompting, phù hợp cho deep analysis và complex reasoning tasks.

## Project Overview

MK Studio là ứng dụng desktop để tạo và chỉnh sửa media, tập trung vào quy trình tự động hóa comic/manhwa với AI. Kiến trúc hiện tại là Electron + React renderer ở frontend, FastAPI backend ở Python, và Electron main process chịu trách nhiệm khởi động backend nội bộ rồi bridge các khả năng native sang renderer.

## Architecture

### Runtime shape

Ứng dụng chạy theo mô hình 3 phần:

1. **Electron main process** (`app_desktop/electron/`)
   - Tạo và quản lý cửa sổ desktop.
   - Spawn backend Python bằng `backend-process.ts`.
   - Expose IPC/preload bridge cho renderer qua `preload.ts`.
   - Quản lý các cửa sổ tool riêng như crop tool; renderer không gọi Electron API trực tiếp.

2. **React renderer** (`app_desktop/src/`)
   - `src/main.tsx` chọn root app chính hoặc tool window root dựa trên query params.
   - `src/app/App.tsx` là app shell cấp cao, điều phối start screen, editor workspace, và các workflow modal/tool window.
   - `src/api/client.ts` là lớp HTTP client tập trung; URL backend lấy từ `window.mkStudioDesktop.backendUrl` thay vì hardcode rải rác.

3. **FastAPI backend** (`app_backend/`)
   - `main.py` là app factory, đăng ký middleware, exception handler, routers, và lifespan warmup.
   - `server_entry.py` là entry point để chạy uvicorn.
   - Backend giữ phần lớn business logic: project state, AI pipeline, jobs, events, settings, download/crop sessions, memory/story services.

### Backend structure

Các khối quan trọng ở backend:

- `api/routes/`: REST API cho bootstrap, projects, pipeline, jobs, settings, download/crop, story, memory, assets, events, tts, tools, system, health.
- `services/`: business logic cấp ứng dụng. Điểm trung tâm là `ServiceContainer` (`app_backend/services/service_container.py`) tạo singleton cho `ProjectService`, `NarrationPipelineService`, `DownloadCropService`, `DownloadSeriesService`, `JobManager`, `EventHub`, `TtsService`, `RenderVideoService`, `SystemCapabilitiesService`. `StoryContextService` được expose qua `@property` (lazy/per-call construction).
- `core/`: domain models, settings, project manager (`project_manager.py`, `project_state_manager.py`), story context (`story_context_service.py`), logger, ports.
- `adapters/ai/`: OpenAI-compatible adapter và embedding factory. `StoryContextSQLiteAdapter` nằm trong `core/adapters/story_db.py`.
- `story_brain/`: CharacterCard model, được import bởi `narration_pipeline_service.py`.
- `narration/`: pipeline 5 trạm: Vision → Logic → Writer → QC → Repair. `pipeline.py` là orchestrator, `vision_stream.py` (Trạm 1 — VisionAnalyzer), `logic_agent.py` (Trạm 2 — LogicAgent), `writer_agent.py` (Trạm 3 — WriterAgent), `qc_repair_agent.py` (Trạm 4 QC + Trạm 5 Repair). Bên cạnh đó: `character_bible.py` (bộ nhớ nhân vật), `chapter_context.py` (3-tier memory xuyên chapter), Tầng LLM: `ai/{chat_port,router,call_profile,settings_resolver,chat_adapters}.py`. `engine_builder.py` ráp pipeline từ settings.

### Frontend/backend interaction

Luồng boot chính:

1. Electron main khởi động backend Python.
2. Renderer gọi `/bootstrap` để lấy backend/app/project summary và tool catalog.
3. Renderer gọi API qua `fetchJson()` trong `app_desktop/src/api/client.ts`.
4. Job progress và cập nhật trạng thái realtime đi qua SSE `/events/stream`.

Các điểm cần nhớ:

- `app_backend/api/routes/bootstrap.py` là entry API quan trọng khi app vừa mở.
- `app_backend/api/routes/events.py` stream sự kiện realtime bằng `text/event-stream`.
- `app_backend/jobs/manager.py` publish `job.updated` qua `EventHub` trong suốt vòng đời job.
- Start screen có logic retry/chờ backend sẵn sàng; lỗi lúc mới boot không phải lúc nào cũng là bug ở UI.

## Important Workflows

### Project editing

- `ProjectService` là mặt tiền chính cho thao tác project/frame.
- Editor load project hiện tại qua backend, và nhiều thao tác frame được autosave.
- Nếu dữ liệu tự cập nhật/lưu sau thao tác trong editor, đó thường là hành vi thiết kế sẵn chứ không phải side effect ngẫu nhiên.

### AI pipeline

- `NarrationPipelineService` (`app_backend/services/narration_pipeline_service.py`) là cổng duy nhất cho run frame/batch. Nó gọi `NarrationPipeline` (kiến trúc Hợp nhất & Review theo cụm).
- Kiến trúc Hợp nhất & Review:
  - **Unified AI** (`vision_stream.py`): Phân tích hình ảnh, OCR, và biên kịch kịch bản thô của từng frame trong 1 lần gọi duy nhất.
  - **Self-Review** (`reviewer.py`): Hàm `self_review_text()` — tự review standalone, không batch review.
- Provider OpenAI-compatible là backend chính. Vision mặc định dùng Copilot, fallback sang provider. Cấu hình ở `ai/settings_json.narration_engine_v3.call_profiles` (7 sites: scene_plan, vision, summary, logic, writer, critic, repair).
- SSE events: `pipeline.frame.updated`, `job.updated`.

### Jobs + realtime events

- Các tác vụ dài như pipeline batch, render video, download/crop chạy qua `JobManager`.
- UI không poll liên tục; tiến độ chủ yếu dựa vào SSE `/events/stream`.
- Nếu người dùng báo job đang chạy nhưng UI không đổi, cần kiểm tra cả `JobManager`, event publishing, lẫn phía subscribe stream ở frontend.

### Download & crop workflow

- Đây là workflow session-based riêng, không chỉ là vài modal UI.
- Session download/crop có thể được mở từ start screen hoặc editor, và trong Electron thường chạy ở cửa sổ tool riêng.
- `App.tsx` quản lý việc tiếp tục session gần nhất, import folder, link session vào project hiện tại, và fallback giữa tool window với modal nếu bridge không có sẵn.

### Desktop bridge

- Mọi thao tác native của renderer phải đi qua preload bridge `window.mkStudioDesktop`.
- Các thao tác như browse file/folder, window control, open tool window, notify main window đều được expose ở `app_desktop/electron/preload.ts`.
- Nếu đang sửa React code mà cần file system/window APIs, kiểm tra bridge trước khi thêm logic mới.

### Render Video & Zoom Engine

- **OpenCV Subpixel Engine (`_build_segment_opencv_subpixel`)**: Dùng `cv2.warpAffine` (Float32 subpixel + `INTER_CUBIC`) làm engine mặc định dựng Ken Burns Zoom. Triệt tiêu 100% hiện tượng giật nấc integer pixel (`zoompan` FFmpeg cũ). Fallback sang FFmpeg zoompan bicubic nếu thiếu `cv2`.
- **PyInstaller Spec (`mk-studio-backend.spec`)**: Bắt buộc giữ `'cv2'` trong `hiddenimports` để bản EXE đóng gói không bị thiếu thư viện OpenCV.

## Development Commands

### Backend

```bash
# Chạy backend local
python app_backend/server_entry.py

# Chạy backend với host/port khác
MK_STUDIO_BACKEND_HOST=0.0.0.0 MK_STUDIO_BACKEND_PORT=8000 python app_backend/server_entry.py

# Chạy toàn bộ test backend
python -m pytest tests -q

# Chạy một file test
python -m pytest tests/test_crop_ai_suggest.py -v

# Chạy một test case cụ thể
python -m pytest tests/test_jobs.py -k cancel -v

# Coverage
python -m pytest tests --cov=app_backend --cov-report=html

# Format / lint / type-check
python -m isort app_backend tests
python -m black app_backend tests
python -m flake8 app_backend tests
python -m mypy app_backend
```

### Frontend / Electron

```bash
cd app_desktop

# Cài dependencies
npm install

# Dev mode đầy đủ: build Electron main rồi chạy Vite + Electron
npm run desktop:dev

# Build renderer + Electron main
npm run desktop:build

# Chạy app desktop từ build hiện tại
npm run electron:run

# Chỉ build renderer
npm run renderer:build

# Chỉ build Electron main
npm run electron:build

# Xóa dist-electron trước khi rebuild
npm run electron:clean

# Đóng gói Windows portable zip
npm run pack:win
```

`pack:win` hiện chỉ tạo zip artifact (`release/MK Studio-<version>-win.zip`). Không dùng NSIS `Setup.exe`; installer target đã tắt vì bundle backend/model lớn từng cài thiếu app executable.

### Windows launcher

```bash
# Build và chạy app
run.bat

# Chạy build hiện có
run.bat fast

# Dev mode
run.bat dev

# Help
run.bat help
```

`run.bat` là điểm vào tiện nhất trên Windows: tự tìm Python, kiểm tra npm/node_modules, và set `MK_STUDIO_PYTHON` cho Electron process.

Để build bản phát hành cho máy Windows sạch, ưu tiên chạy từ repo root:

```bash
powershell -ExecutionPolicy Bypass -File scripts\build-portable-win.ps1
```

Script này build PyInstaller backend, copy ffmpeg/F5 assets, rồi tạo zip portable.

## Configuration

### Environment variables

Copy `.env.example` thành `.env` rồi cấu hình endpoint/model OpenAI-compatible đang dùng. Các biến quan trọng gồm:

- `OPENAI_BASE_URL`
- `OPENAI_API_KEY`
- `MAIN_MODEL`
- `CROP_MODEL`

### Runtime settings

`settings.json` được dùng cho runtime app settings như:

- AI settings, presets, model mappings, fallback
- project/workflow state
- window state của desktop app
- download/crop sessions

## Important Patterns

### API response shape

Phần lớn API dùng format:

```json
{
  "ok": true,
  "data": {...},
  "error": null
}
```

### SSE over polling

- Realtime updates đi qua `/events/stream`.
- Job status và progress được publish từ backend thay vì để frontend tự poll liên tục.

### Backend URL source of truth

- Renderer nên lấy backend URL từ `window.mkStudioDesktop.backendUrl` hoặc helper `getBackendUrl()` trong `app_desktop/src/api/client.ts`.
- Không hardcode `http://127.0.0.1:8765` ở nhiều nơi mới.

### Config-driven pipeline

- AI runtime được resolve từ settings tại thời điểm chạy, không phải constant cố định trong code.
- Nếu chỉnh model mapping/provider behavior, cần xem cả settings layer lẫn pipeline layer.
- `pipeline_version` vẫn là một phần của idempotency/cache key ở backend; đổi tên mặc định cho project mới là được, nhưng không nên tự ý rewrite giá trị cũ của project đang tồn tại nếu chưa có alias/migration rõ ràng.

## Testing Notes

- Test suite hiện tập trung ở `tests/` phía Python.
- Có smoke, integration, pipeline, job, asset, event, download/crop, story/memory tests.
- `app_desktop/package.json` có `vitest` trong devDependencies, nhưng hiện không thấy test frontend đang được dùng thường xuyên trong repo; đừng giả định có sẵn frontend test coverage nếu chưa kiểm tra.

## Sources of truth

Khi cần hiểu hành vi thực tế, ưu tiên đọc các file này trước:

- `app_backend/main.py`
- `app_backend/server_entry.py`
- `app_backend/services/service_container.py`
- `app_backend/services/narration_pipeline_service.py`
- `app_backend/narration/pipeline.py`
- `app_backend/narration/engine_builder.py`
- `app_backend/narration/vision_stream.py`
- `app_backend/narration/context_builder.py`
- `app_backend/narration/scriptwriter.py`
- `app_backend/jobs/manager.py`
- `app_backend/api/routes/bootstrap.py`
- `app_backend/api/routes/events.py`
- `app_desktop/electron/main.ts`
- `app_desktop/electron/preload.ts`
- `app_desktop/src/main.tsx`
- `app_desktop/src/app/App.tsx`
- `app_desktop/src/api/client.ts`
