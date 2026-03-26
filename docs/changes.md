# Logic and Feature Changes

Keep entries short. Append one dated section whenever logic or features change.

## 2026-03-25

### Crop Generator (AI-assisted suggest)

- Added `POST /workflows/download-crop/{session_id}/suggest`: heuristic cuts from thick horizontal whitespace, optional vision pass to suggest `excluded_sections` using configured API + **Crop agent** model.
- Settings: new model slot `crop_agent` (defaults to vision model); test connection includes vision check for this role.
- Crop modal: **Generator** button applies suggested `cuts` and `excluded_sections` (user can still edit before save).
- **Refine:** After whitespace detection, **merge** segments shorter than an adaptive min height and **split** oversized segments at internal whitespace (or midpoint). Vision runs in **batches of up to 8 section crops** (JPEG) instead of one shrunk full strip; response includes `meta` (`min_section_px`, `max_section_px`, `section_count`). Second **merge** pass after split avoids accidental tiny slices.
- **Tests:** `tests/test_crop_ai_suggest.py` (heuristic only, no API).

## 2026-03-24

### Download & Crop Workflow

- Replaced the old `Image Crop` tool entry in `MK Studio v1` with the new unified `Download & Crop` workflow.
- Added the first-pass workflow design for `download -> crop -> finish`, including automatic append to the current project when the editor already has an open project.
- Added backend workflow routes and session storage for `Download & Crop`, covering download, crop save, and finalize actions.
- Added the first `v1` frontend modal for `Download & Crop` on both Start Screen and Editor, with auto-append when running inside the editor.
- Refined the `Download & Crop` modal to better mirror old-app capabilities with clearer download parity, crop stats, zoom control, section overlays, and a more direct finish step.

## 2026-03-22

### Start Screen Project Validation

- Added friendly validation for `New Project` names on both frontend and backend.
- `Open Project` file picker now accepts both `.mk` and legacy `.json` files.
- API client now surfaces backend error messages instead of only showing HTTP status codes.
- `Open Project` now returns a user-friendly message when the selected file cannot be loaded.

### New Project Context UI

- Added a UI-only `Mạch truyện` dropdown under `Project Path` in the `New Project` modal.
- Added a `New` button next to the dropdown and an inline create field for naming a new story context.
- This pass only prepares the interface; repo persistence and project binding logic will be wired later.

### Launcher Behavior

- Updated `run.bat` to rebuild the desktop app by default before opening it, so UI changes are not hidden behind stale bundles.
- Added `run.bat fast` for opening the existing build without rebuilding.

### Window Control Stability

- Updated the titlebar middle button logic to use `restore()` instead of only `unmaximize()` for frameless Electron windows.
- Applied the same safer restore logic to the `reset-start` window action.

### Window Control Diagnostics

- Added renderer logs when the custom titlebar buttons are clicked.
- Added Electron IPC logs before and after processing window actions.
- Added BrowserWindow lifecycle logs for `maximize`, `unmaximize`, `restore`, and `minimize`.

### AI Settings Modal

- Added a new `Settings -> AI Settings` modal in `MK Studio v1`.
- Added global backend APIs to load, save, and fetch model lists for AI settings.
- AI settings now persist in `settings.json` with fixed roles: `chat/main`, `vision`, `summary`, and `embedding`.
- Added runtime normalization so legacy AI settings can still be read without breaking the pipeline.
- Switched loaded model fields from `input + datalist` to real `select` controls when model lists are available, while keeping a manual-entry fallback.
- Added a single `Test` action for AI Settings that checks connection plus `chat/main`, `vision`, `summary`, and `embedding` models before saving.

### Story Agent Runtime

- Added a first-pass `Story Agent Runtime` that processes frames sequentially from top to bottom instead of relying on the old fixed pipeline shape.
- Each processed frame now writes text back into its own row, updates a rolling summary, and feeds that updated context into the next frame.
- Added project-manager helpers for `story context`, `pipeline settings`, and per-frame pipeline state so the new runtime has a stable place to persist state.
- Updated `PipelineService` to instantiate the new story agent runtime and fixed job progress publishing to reuse the active event loop safely.

### Single Frame Context Menu

- Added a custom right-click context menu on editor frame rows with the action `Xử lý ảnh này`.
- The menu closes on outside click, scroll, resize, or `Esc`.
- Right-click inside the text area keeps the normal text-editing behavior instead of opening the frame action menu.

### Story Agent Runtime V2

- Added a lightweight `continuity_check` stage to the sequential story agent so each frame can be scored for flow, repeated openings, abrupt jumps, and TTS fitness before finalizing text.
- Added `rewrite_for_tts` as a post-process skill that tightens pacing and inserts short transition bridges without changing the overall sequential generator flow.
- Upgraded rolling summary storage from plain appended lines to a richer state shape with plot, characters, relationships, goals/conflicts, emotion, recent events, and open loops.
- Added incremental `chapter_script` accumulation from processed frame lines and persisted both runtime state and chapter output in project pipeline settings.

### Project Create Path Handling

- Updated project creation so `Project Path` now supports both choosing a parent folder and choosing the final project folder directly.
- Added backend logs around create-project path resolution, folder creation, and file saving to make future 400 errors easier to trace.
- Clarified the duplicate-project error so the app now tells the user the chosen folder already contains `project.mk` and should be opened instead of created again.
- `New Project` now saves directly as `<project-name>.mk` in the selected folder and auto-adds the `.mk` suffix when the user does not type it.

### Remove Editor Demo Data

- Removed hard-coded demo frames from the editor so a brand new project opens empty instead of showing sample images and text.
- Added guard logic so frame selection stays safe even when the project has zero frames.

### Generator Debug Visibility

- Wired the editor to actually consume `job.updated` events so batch/frame jobs now update `statusText`, refresh frames when jobs finish, and can highlight the frame currently being processed.
- Added a visual processing state on frame rows plus an inline `Đang xử lý...` badge while a frame is active.
- Added frontend event-stream logs and backend job/runtime logs to make it easier to trace whether generator issues happen at queue, event, or frame-processing level.

### Story Context Record Fix

- Fixed the SQLite story-context adapter so `StoryRecord` now always includes `created_at` and `updated_at` as required by the current domain model.
- Added a lightweight schema migration to auto-add the missing `updated_at` column for existing `stories` tables before the agent creates or lists story contexts.

### Story Context SQLite Migration Compatibility

- Fixed the `stories.updated_at` migration for older SQLite builds by adding the column without a non-constant default and backfilling the timestamp in a second step.
- This avoids the `Cannot add a column with non-constant default` crash when `Generator` initializes the story-context database on an existing workspace.

### Frame Update 404 Noise Fix

- Fixed `PATCH /projects/current/frames/{index}` so it now returns the existing frame when the text is unchanged instead of incorrectly falling through to `404`.
- This removes misleading update-frame errors that could appear after generator jobs update the textarea content and the blur handler resubmits the same value.

### Agent Two-Part Output Rules

- Tightened the vision and summary prompts so comic-page text now explicitly supports both Chinese and English to Vietnamese conversion, with Chinese biased toward a Han-Viet tone when appropriate.
- Added a final caption formatter in the story agent runtime so output is always normalized into the expected shape: `mô tả/review tối đa 2 câu` plus the extracted/translated story text only when that text actually exists.
- If a page has no speech/narration text, the final output now collapses cleanly to just the short narration/review part instead of forcing a fake second segment.

### Live Frame Text Refresh During Generator

- Updated the editor job-event handling so frame data now refreshes while a batch job is still running instead of only after the whole generator finishes.
- This lets completed frames show text progressively in the right column as the agent moves to the next image.

### Frame Error Visibility

- Added inline frame status notes so failed AI rows now show the backend error directly in the text column instead of looking like the generator silently did nothing.
- Added a warning note for cases where a frame completes but still returns an empty text result.

### Summary Payload JSON Serialization Fix

- Fixed the summary-model request payload so `EvidencePacket` and `ContextPacket` dataclasses are converted to plain JSON-safe dictionaries before `json.dumps(...)`.
- This removes the `Object of type EvidencePacket is not JSON serializable` crash that caused every frame to fail before the summary model was even called.

### Clear Stale Frame Errors On Rerun

- The story agent now marks each frame as `running` and clears old `error/caption` state at the start of processing.
- This prevents outdated failure badges from previous generator runs from lingering in the text column while a new batch is already using newer code or settings.

### Backend Logging Visibility

- Added global backend logging setup in `server_entry.py` so app/service logger output is consistently visible in the terminal.
- Added AI adapter logs for provider requests, vision extraction, summary generation, and embeddings without exposing API keys.

### Start Screen Recent Retry

- Updated the start screen bootstrap requests to retry for a short window while the local backend is still starting up.
- This prevents `Recent` and `Tool` sections from appearing empty just because the first fetch happened before the FastAPI server had finished listening on port `8765`.

### Story Agent Rebuild

- Replaced the old generator brain with a new agent flow built around `vision facts -> text filter/translate -> memory retrieval -> narrator writer`.
- The new runtime no longer depends on the old summary/rewrite/continuity chain to produce final frame text.
- Episodic memory now stores compact story facts instead of using raw final captions as the primary memory source.

### AI Settings Hybrid Presets

- Reworked global AI settings to support `Fast`, `Balanced`, and `Best Quality` presets plus advanced per-tool model mapping.
- Added mapping for `Vision Facts`, `Text Filter & Translate`, `Narrator`, `Chapter Writer`, and `Embedding`.
- Added automatic fallback support with a dedicated fallback model field.

### Generator Stop Toggle

- The main `Generator` action now turns into `Stop` while a batch or frame job is active and calls the existing cancel-job API instead of queueing another run.
- Added clear stop-state styling so active cancellation is visible both in the ribbon and on the main action button.

### Remove Legacy Pipeline File

- Deleted the old `app_backend/core/pipeline_engine.py` file because the primary generator path now runs entirely through the rebuilt story agent runtime.
- This reduces confusion in the codebase and makes the current generator brain easier to trace.

### Generator Always Regenerates

- Updated the main `Generator` action to always send `force: true` for batch runs.
- This means pressing `Generator` again will reprocess frames even if the text column already contains older output.

### Story Agent Speed Optimization

- Moved `chapter_writer` so batch generation only builds the final chapter script once at the end instead of re-running that step after every frame.
- Added per-frame cached image analysis keyed by image signature so repeated generator runs can reuse `vision_facts` and `text_filter_translate` when the image has not changed.
- Updated preset behavior so `Fast` skips embedding-based retrieval and vector upserts, and also avoids the extra AI chapter-join pass by using the collected chapter lines directly.
- In `Fast`, frame analysis now merges `vision_facts` and `text_filter_translate` into a single image call instead of sending the same frame to two separate model requests.

### Batch Progress Callback Fix

- Fixed a callback contract mismatch between `StoryAgentRuntime` and `JobManager` where batch/frame progress was being emitted as a single object instead of `(message, percent)`.
- This could cause generator jobs to stop partway through when the first progress update was published.

### Robust Confidence Parsing

- Normalized `vision_facts.confidence` parsing so values like `85%`, `0.85`, or mixed strings no longer crash the frame pipeline.
- Confidence is now coerced safely into the `0..1` range instead of failing the whole frame on a formatting mismatch from the model.

### Cleaner Character Naming And Output Composition

- Added runtime-level character aliases so repeated visual descriptors are mapped to more natural, stable Vietnamese names like `chàng trai tóc vàng` or `quỷ tóc đỏ`.
- Tightened narrator instructions to stop emitting machine-like prefixes such as `Text truyện (dịch):`, `Nội dung truyện:`, or `Chữ trong truyện:`.
- Final frame text is now composed locally from cleaned `narration + story_text_vi` so the UI no longer depends on the model to format the final sentence cleanly.
