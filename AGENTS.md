# AGENTS.md — MK Studio v2

Desktop app for making comic-story videos: import/storyboard frames, AI narration + TTS, Ken Burns zoom, ffmpeg render to MP4. UI language is **Vietnamese** (keep new UI strings in Vietnamese). Product purpose is documented in `UI_AND_FEATURE_AUDIT.md` (v1-vs-v2 feature parity roadmap).

## Stack & commands

- Frontend: React 18 + TypeScript (strict) + Vite 6, no CSS framework (hand-rolled CSS files in `src/styles/`).
- Backend: Rust, Tauri 2, wgpu render engine, ffmpeg via `ffmpeg_locator`, SQLite (`rusqlite`) for story DB.
- Dev: `npm run tauri dev` (full app). `npm run dev` runs Vite alone on port 1420 (`strictPort`).
- Typecheck: `npx tsc --noEmit`. Build: `npm run build` (Vite frontend only) and `cargo build` inside `src-tauri/`.
- Tests: `cargo test` in `src-tauri/`. Frontend tests use `vitest` from `devDependencies`; run with `npm test` (`vitest run`).
- Persisted data lives in the OS config dir under `mk-studio-v2/` (settings + `story_context.db`), not in the repo.

## Architecture & layer rules

- `src-tauri/src/lib.rs` = all Tauri commands; add new commands to both the `#[tauri::command]` fn and `generate_handler!` list. Command naming: snake_case (`save_render_profile`).
- Frontend calls backend through `src/api/`: `fetchJson()` in `client.ts` is the v1-compatible HTTP API. `src/api/tauriAdapter.ts` maps those routes (`register("METHOD /path", handler)`) to `invoke()` — **new endpoints must be registered in that routes map**, plus types in `client.ts`/`types.ts`. `src/api/tauriClient.ts` (`tauriApi`) is the direct typed invoke client used by newer code.
- UI composition: `src/pages/editor/EditorWorkspacePage.tsx` is the main workspace; feature code lives in `src/features/*` (render, storyMemory, cropEditor, downloadCrop, editor) and `src/pages/editor/*`; shared UI kit in `src/components/ui/*`.
- Rust modules: `models.rs` (serde structs shared with TS types in `src/api/types.ts`), `render_engine.rs` (wgpu), `jobs.rs` (pipeline), `settings.rs`, `story_db.rs`, `tts.rs`, `ai_client.rs`.
- **Narration V2 One-Call + QC** (`src-tauri/src/narration_v2/`): engine narration DUY NHẤT (legacy 5 trạm đã bị xóa khỏi `ai_client.rs`/`jobs.rs`). Vision đọc ảnh + OCR + viết `tts_script` trong **một call/batch** (Analyst), rồi deterministic gate → QC mỗi 10 frame. QC fail gọi lại **đúng 1 frame** bằng Vision; fallback Writer text-only chỉ dùng tier của trạm Analyst, không có trạm/cấu hình Narrator riêng. **Chính sách dừng ngay** (`NarrationRunStopped`): frame trống sau gate+fallback hoặc vision fail → DỪNG run kèm partial results, không sweep lại. **Đa provider + tier fallback**: registry `settings.ai.providers` (`{id,name,base_url,api_key,enabled}`) + `narration_engine_v2.analyst/qc.tiers` (`[{provider_id, model}]`, tier 0 = primary); router resolve tier→creds, tier hỏng sau retry 3s → tầng kế; UI xếp tầng trong `EditorUnifiedSettingsModal`. `seed_recent_narrations` nối mạch khi resume/fill-holes. Field mới trong AiSettings phải có `#[serde(default)]`.

## Conventions & gotchas

- **Legacy duplicates (deleted)**: the old top-level `src/components/RenderSettingsModal.tsx`, `StoryMemoryModal.tsx`, `EditorRibbon.tsx`, `FrameList.tsx`, `FrameZoomableMedia.tsx`, `FrameStatusIndicator.tsx` copies were removed. Active versions: `src/features/render/RenderSettingsModal.tsx`, `src/features/storyMemory/StoryMemoryModal.tsx`, `src/features/editor/*`.
- **Build prerequisite (clone sạch)**: `src-tauri/tauri.conf.json` bundle `bin/*` và `bin/mk-ocr-worker/**`, nhưng `src-tauri/bin/` bị gitignore. Trước `cargo build`/`npm run tauri build` phải có `ffmpeg.exe`/`ffprobe.exe` trong `src-tauri/bin/` và chạy `tools/build_ocr_worker.ps1`; nếu thiếu, build script Tauri (tauri-build) sẽ exit 1 vì resource glob không khớp. Xem README.
- **Local HTTP server auth**: `src-tauri/src/http_server.rs` (127.0.0.1:8765) requires a per-launch token (`X-MK-Token` header or `?token=`) plus an Origin allowlist; bootstrap via `GET /auth/token` (origin-gated). Frontend helpers live in `src/api/localApiAuth.ts` — any new direct `fetch`/`EventSource`/asset URL to the backend must include the token.
- Styling: pixel game theme. `src/styles/tokens.css` owns semantic values; `pixel-theme.css` is the final skin layer and **must stay imported last in `main.tsx`**; it uses `!important` deliberately — never wrap in `@layer` (reverses `!important` precedence) and don't blur/round corners.
- Fonts: Handjet (display) + IBM Plex Sans (body; required for Vietnamese diacritics). Don't disable text smoothing globally.
- API calls: `fetchJson` has 30s default timeout; pass `NO_TIMEOUT` for long jobs (e.g. chapter downloads).
- `tauri.conf.json` `devUrl` points to `localhost:1420`, matching Vite's port and `strictPort` configuration.
- Render settings data model is the `RenderProfile` shape in `src/features/render/RenderProfileTypes.ts`; keep `createDefaultRenderProfile()` and `src/features/render/__tests__/RenderProfileTypes.test.ts` in sync.
- Cross-window comms: tool windows (crop/download/merge) notify the main window via `notifyMainWindow()` → Tauri command `notify_main_window` (`emit_to("main", "mk-studio://main-notify", …)`); `useDownloadCropWorkflow` re-dispatches those as window CustomEvents.
