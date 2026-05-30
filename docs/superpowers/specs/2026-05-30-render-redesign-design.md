# Thiết kế lại tính năng Render — Modal CapCut-style + Profile + Resume

**Ngày:** 2026-05-30
**Trạng thái:** Đã duyệt thiết kế, chờ review spec trước khi lập kế hoạch triển khai.

## Bối cảnh & vấn đề

Tính năng render hiện tại còn nhiều legacy không khớp logic mới:

- Có **2 nút Render**: một trong tab Công cụ (`onOpenRenderSettings` → mở `RenderSettingsModal`), một ở đáy ribbon (`onRenderFull`). Hành vi chồng chéo, modal cũ chỉ có vài section dọc (TTS giọng, logo, nhịp frame).
- Có **nút TTS riêng** mở `TtsModal` — tách rời khỏi render, người dùng phải nhớ cấu hình ở 2 chỗ.
- Modal render hiện tại không có preview, settings rời rạc, không phản ánh sức mạnh thật của pipeline ffmpeg (`render_video_service.py` đã hỗ trợ Ken Burns, blur background, xfade, logo overlay).
- Có **dead code**: `app_desktop/src/features/editor/ModalContainers.tsx` định nghĩa một `RenderSettingsModal` khác (xuất ảnh khung) nhưng không được import ở đâu.
- Có **bug format string**: `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx:130` dùng `\${detail.total_frames}` (escape sai trong template literal) → in literal thay vì giá trị.

Mục tiêu sản phẩm (theo memory `project_product_goal_story_video`): ưu tiên video kể chuyện manhwa hấp dẫn, mạch lạc. Modal render cần đủ thiết lập như một editor video nhỏ (CapCut/playout) với preview trực tiếp.

## Quyết định cốt lõi (từ brainstorming)

| # | Quyết định |
|---|---|
| Preview | **Tĩnh 1 frame**, zoom hiện khung đích (không animate), nhưng **mọi thay đổi setting phản ánh tức thì (live)** |
| Tabs | Đủ **12 tab**: TTS, Audio, Animation, Background, Transition, Logo, Output, Subtitle, Aspect, Intro/Outro, BGM, Mid-roll |
| Layout | **Preview trên** (~50–55% chiều cao) + frame strip; **horizontal tabs hybrid** (tab hay dùng có label, tab ít dùng icon-only) + settings panel dưới; footer 3 nút |
| Settings UI | Tối giản: dropdown, checkbox, browse button, slider — gọn, không dàn ngang lãng phí |
| Modal "trong" | Nút **Lưu mặc định** (lưu global) + nút **Render ngay** (render theo profile đang mở, kể cả chưa lưu) |
| Nút "ngoài" | Chạy ngay full pipeline với **global default** đã lưu; **không hiện dialog**, chỉ toast resume; thứ tự **run text → TTS → render segment → ghép**, bước nào xong thì bỏ qua (dựa vào autosave + skip_existing) |
| TTS | **Bỏ hẳn nút TTS riêng** ở ribbon, gộp vào tab TTS trong modal render; xóa `TtsModal.tsx` |
| Lưu trữ profile | **Chỉ global** (không per-project). Render ngay với profile chưa lưu = gửi ephemeral trong request body, không ghi đĩa. Khi user đóng modal (kể cả sau khi đã "Render ngay" với profile chưa lưu), state ephemeral bị bỏ; lần mở modal sau lại load global default. |
| Phân kỳ | **Khung UI 12 tab đầy đủ làm một lần**; backend ffmpeg filter mới bật dần theo phase; tab chưa có backend hiện badge 🔒 "Sắp có" |

## Kiến trúc tổng & dòng dữ liệu

### Render Profile

Object cấu hình lồng nhau mô tả toàn bộ cách dựng video. **Chỉ lưu global** trong `settings.json → render_profile`.

```
RenderProfile
├── tts          { engine, voice_id, mode, f5_model_dir, f5_ref_audio_path, f5_ref_text,
│                  omnivoice_num_step, omnivoice_guidance_scale }
├── audio        { frame_silence_seconds, master_volume }
├── animation    { auto_zoom_enabled, zoom_delta_max, zoom_speed }
├── background   { mode: blur|solid|image, blur_luma, blur_chroma, color, image_path }
├── transition   { type: none|fade|wipe|slide|dissolve, duration }
├── logo         { enabled, file_path, position, margin_px, max_width_pct }
├── output       { resolution: 720p|1080p, fps, quality_preset }
├── subtitle     { enabled, font, size, color, stroke, position }
├── aspect       { ratio: 16:9|9:16|1:1 }
├── intro_outro  { intro_path, outro_path }              ← phase 3
├── bgm          { file_path, volume, ducking }          ← phase 3
└── midroll      [ { after_frame, type, file_path, duration } ]  ← phase 3
```

### Dòng dữ liệu

```
Modal "trong" mở
  → GET /render/profile (global, migrate từ key cũ) + danh sách option (voices, fonts…)
  → render store (frontend) giữ state profile
  → user đổi setting → store update → Preview re-render tĩnh (live, < 16ms)
  → nút "Lưu mặc định":  POST /render/profile  (lưu global)
  → nút "Render ngay":   POST /pipeline/render-video { profile: <profile đang mở> }
                          (render ephemeral, KHÔNG ghi đĩa)

Nút "ngoài"
  → đọc trạng thái frames (đã autosave)
  → POST /pipeline/render-full   (KHÔNG gửi profile → backend dùng global default)
  → backend: batch text (skip done) → TTS (skip existing) → ffmpeg segment → ghép
  → toast "Đang tiếp tục từ bước …" + progress modal (không dialog xác nhận)
```

### Backend resolve profile

`RenderVideoService.run()` nhận `profile` optional:
- Có `profile` trong body → dùng ephemeral.
- Không có → `Settings.load_render_profile()` (global, đã migrate).
- Profile resolve **một lần** đầu `run()`, truyền xuống `_ffmpeg_stages` thay vì gọi rời rạc `load_render_tool_defaults()` + `load_tts_tool_defaults()`.

## UI Modal "trong"

### Layout (preview trên, settings dưới)

```
┌───────────────────────────────────────────────────────────────┐
│ Thiết lập render video                                     [×]│
├───────────────────────────────────────────────────────────────┤
│           ┌─────────────────────────────────┐                │
│           │      PREVIEW (live, aspect)     │   ~50–55% h    │
│           │   [ảnh + overlay zoom/bg/logo]  │                │
│           └─────────────────────────────────┘                │
│   Frame: ◀ [thumb thumb thumb thumb thumb thumb] ▶            │
├───────────────────────────────────────────────────────────────┤
│ [TTS][Audio][Anim][Bg][Tran][Logo][Out][Sub][Asp][🔒][🔒][🔒] │ ← horizontal tabs hybrid
│                                                               │
│  Settings nội dung tab đang chọn (gọn, dropdown/checkbox/...)  │
├───────────────────────────────────────────────────────────────┤
│ [Đóng]                          [Lưu mặc định] [Render ngay]  │
└───────────────────────────────────────────────────────────────┘
```

- **Preview panel** trên, full width modal, giữ đúng aspect đang chọn (16:9 / 9:16 / 1:1), letterbox khi cần.
- **Frame strip** dưới preview: thumbnails clickable chọn frame đang xem; mặc định frame đầu tiên có ảnh + text.
- **Tabs hybrid**: tab hay dùng (TTS/Animation/Logo) có icon + label; tab ít dùng (Intro/Outro, BGM, Mid-roll) icon-only + tooltip. Tab phase 2/3 có badge 🔒 "Sắp có", control disable.
- **Settings panel** dưới, cao ~200–280px, tối giản; tab phức tạp (Mid-roll) scroll dọc nội bộ.
- **Footer 3 nút**: Đóng (không lưu) / Lưu mặc định (lưu global, có thể kèm thông báo) / Render ngay (render profile đang mở kể cả chưa lưu).

### Danh sách 12 tab

| Tab | Phase | Settings |
|---|---|---|
| **TTS** | 1 | Engine ▾ · Voice ▾ · điều kiện F5/Vbee/OmniVoice (như TtsModal cũ). Bỏ field "Mode" — render luôn dùng `per_frame`, và không còn công cụ TTS riêng nên không cần chọn mode |
| **Audio** | 1 | Khoảng lặng sau frame (0–3s) · Master volume (0–150%) |
| **Animation** | 1 | ☐ Tự động zoom · Biên độ zoom max (1.00–1.30) · Tốc độ zoom |
| **Background** | 1 (blur) / 2 (solid+image) | Mode: ◉ Blur ◯ Màu ◯ Ảnh · (blur) luma+chroma · (solid) color · (image) browse |
| **Transition** | 1 (fade) / 2 (khác) | Type ▾ (none/fade/wipe/slide/dissolve) · Duration (0–1s) |
| **Logo** | 1 | ☐ Bật · Browse file · Vị trí ▾ · Lề px · Rộng max % |
| **Output** | 1 (720p) / 2 (1080p+) | Resolution ▾ · FPS ▾ (30/60) · Quality preset ▾ (fast/balanced/high) |
| **Subtitle** | 2 | ☐ Bật · Font ▾ · Size · Color · Stroke ☐ · Vị trí ▾ |
| **Aspect** | 2 | Ratio: 16:9 / 9:16 / 1:1 (radio) |
| **Intro/Outro** 🔒 | 3 | Browse intro · Browse outro |
| **BGM** 🔒 | 3 | Browse file · Volume · ☐ Ducking khi có TTS |
| **Mid-roll** 🔒 | 3 | List break point: + Add (after_frame, type ▾ [logo bumper / audio quảng cáo / cả hai], file, duration) |

## Preview engine tĩnh (live)

Mô phỏng output ffmpeg bằng CSS/DOM, layered khớp pipeline:

```
Khung preview = aspect box (16:9 / 9:16 / 1:1)
 └ Layer 0 (background):
     - blur:  ảnh frame phóng to + CSS filter blur(), object-fit cover
     - solid: màu nền
     - image: ảnh nền custom cover
 └ Layer 1 (foreground): ảnh frame object-fit contain, căn giữa
     - có zoom center: transform scale + transform-origin tại tâm (hiện KHUNG ĐÍCH, không animate)
 └ Layer 2 (subtitle): text narration, font/size/color/stroke/position theo setting
 └ Layer 3 (logo): img overlay, position/margin/width theo setting
 └ Overlay: chấm đỏ tâm zoom (tái dùng RenderZoomIndicator)
```

- **Live update**: render store (useReducer + context hoặc Zustand). Field đổi → store update → preview re-render. Toàn CSS/DOM nên tức thì.
- **Reuse**: `getImageObjectFitContainRect` + `RenderZoomIndicator` đã có sẵn → tái dùng cho foreground + chấm đỏ.

### Độ chính xác preview (giới hạn rõ ràng)

- ✅ Khớp tốt: layout logo, vị trí/cỡ subtitle, màu nền, aspect ratio, contain vs cover, tâm zoom.
- ⚠️ Xấp xỉ: cường độ blur (CSS `blur()` ≠ ffmpeg `boxblur` chính xác) — calibrate hệ số một lần, đủ để chỉnh vị trí.
- ❌ Không thể hiện trong preview tĩnh: animation Ken Burns thực tế (chỉ khung đích), transition giữa frame, TTS audio. → Ghi chú rõ trên UI ("Preview tĩnh — hiệu ứng động xem khi render").

## Backend: schema, API, service refactor

### Schema & lưu trữ

- Thêm `RenderProfile` pydantic schema (nested, `extra="allow"` cho forward-compat) trong `api/schemas/settings.py`.
- `Settings.load_render_profile()` / `save_render_profile()`: đọc/ghi global `settings.json → render_profile`. **Migration mềm**: chưa có `render_profile` nhưng có `render_tool_defaults` + `tts_tool_defaults` cũ → map sang profile mới.

### API

- `GET /render/profile` → trả profile global đã resolve (migrate từ key cũ) + danh sách option (voices, fonts khả dụng…).
- `POST /render/profile` → lưu global (nút "Lưu mặc định").
- `POST /pipeline/render-video` → nhận **optional `profile` trong body**: có → render ephemeral; không → global default.
- `POST /pipeline/render-full` → tương tự (nút ngoài không gửi → dùng global).
- Giữ `/settings/render-tool-defaults` + `/settings/tts-tool-defaults` cũ làm **alias đọc-ghi tương thích** phòng chỗ khác còn gọi; modal mới dùng `/render/profile`.

### RenderVideoService refactor

- `run(profile=None, ...)` resolve profile 1 lần, truyền xuống `_ffmpeg_stages`.
- Tách builder filter thành hàm thuần (dễ thêm phase):
  - `_resolve_canvas_size(profile.aspect, profile.output)` — phase 1: 1280×720; phase 2: 1080p, 9:16 (1080×1920), 1:1
  - `_build_background_layer(profile.background)` — phase 1: blur (hiện có); phase 2: solid/image
  - `_build_zoom_layer(profile.animation, zoom_center)` — phase 1, mở rộng từ `_build_segment_blur_contain`
  - `_build_transition(profile.transition)` — phase 1: fade (hiện có); phase 2: wipe/slide/dissolve
  - `_build_subtitle_filter(profile.subtitle, text)` — phase 2: `drawtext`/`subtitles`
  - `_apply_logo_overlay` — giữ nguyên (phase 1)
  - phase 3: `_build_intro_outro`, `_mix_bgm`, `_insert_midroll`
- `jobs/manager.py` truyền profile (nếu có trong job payload) xuống service.

### Phân kỳ phase

| Phase | Backend làm | Tab "sáng đèn" |
|---|---|---|
| **1** | Wire profile vào service, giữ logic hiện có | TTS, Audio, Animation, Background(blur), Transition(fade), Logo, Output(720p) |
| **2** | Filter mới: aspect/resolution, subtitle drawtext, transition wipe/slide, bg solid/image | Aspect, Subtitle, Output(1080p), Background(full), Transition(full) |
| **3** | Mix audio phức tạp | Intro/Outro, BGM, Mid-roll |

Tab phase 2/3: badge 🔒 "Sắp có", control disable, nhưng schema + preview (nếu tĩnh được) dựng sẵn.

### Nút "ngoài" (render-full) đổi hành vi

- Mở rộng `_run_render_full` hiện có: thứ tự **text → tts → ffmpeg**, mỗi bước tự bỏ phần đã xong (autosave + `skip_existing_per_frame_files=True`).
- Frontend bỏ dialog continue/restart cho nút ngoài (theo ý "chạy ngay + toast resume"); chạy thẳng `/pipeline/render-full` + toast "Đang tiếp tục từ bước …". Dialog `batch-run-choice` cũ chỉ còn dùng cho nút Run thường (nếu giữ).

## Error handling

- Validate profile ở backend (pydantic); giá trị ngoài range bị clamp (theo pattern `max(lo, min(hi, x))` đã có).
- File không tồn tại (logo/bg image/bgm/intro/outro) → skip phần đó + log warning, **không fail cả render** (giống logo hiện tại).
- ffmpeg filter mới lỗi → fallback về logic phase 1 (vd. transition wipe fail → fade → simple concat). Giữ chuỗi fallback hiện có (`_run_ffmpeg_with_cpu_fallback`, xfade → simple).
- Nút "ngoài" khi project chưa có frame đủ điều kiện → toast lỗi rõ (logic `canRenderVideo`).

## Testing

- **Backend** (`tests/`):
  - `load/save_render_profile` + migration từ key cũ.
  - Resolve profile (body override vs global default).
  - Mỗi builder filter sinh đúng filter string (assert args, không chạy ffmpeg thật).
  - render-video / render-full nhận `profile` body.
  - Smoke test ffmpeg thật trên 1 frame (optional, chỉ khi môi trường có ffmpeg).
- **Frontend** (repo ít test FE, thêm có chọn lọc):
  - `useRenderProfileStore` (live update reducer).
  - `selectRenderVideoEvent` (đã có test) — giữ.
  - Preview canvas: snapshot DOM nếu khả thi.

## Danh sách file thay đổi (dự kiến)

### Backend
- `app_backend/api/schemas/settings.py` — thêm `RenderProfile` + sub-schemas
- `app_backend/core/settings.py` — `load/save_render_profile`, migration
- `app_backend/api/routes/render.py` (mới) hoặc thêm vào `settings.py` — `/render/profile`
- `app_backend/api/routes/pipeline.py` — render-video/render-full nhận `profile` body
- `app_backend/api/schemas/projects.py` — request render-video/render-full thêm `profile`
- `app_backend/services/render_video_service.py` — refactor nhận profile, tách builders
- `app_backend/jobs/manager.py` — truyền profile xuống service
- `tests/` — test mới

### Frontend
- `app_desktop/src/features/render/RenderProfileTypes.ts` (mới) — type RenderProfile
- `app_desktop/src/features/render/useRenderProfileStore.ts` (mới) — state + live update
- `app_desktop/src/features/render/RenderPreviewCanvas.tsx` (mới) — preview layered
- `app_desktop/src/features/render/RenderSettingsModal.tsx` — viết lại: layout preview-trên/tabs-hybrid/settings-dưới, 12 tab
- `app_desktop/src/features/render/tabs/*.tsx` (mới) — mỗi tab 1 component nhỏ
- `app_desktop/src/pages/editor/EditorRibbon.tsx` — **bỏ nút TTS**, giữ nút Render (mở modal) + nút Render ngoài
- `app_desktop/src/pages/editor/usePipelineJobs.ts` — render-video/full gửi profile; nút ngoài chạy thẳng + toast resume
- `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx` — bỏ wiring TtsModal, sửa lỗi `\${...}` format string
- CSS: section render mới trong `07-editor.css` / `05-download-crop.css` (theo pixel theme)

### Dọn dẹp (trong scope vì đang đụng)
- Xóa `app_desktop/src/features/tts/TtsModal.tsx` (gộp vào tab TTS)
- Xóa `app_desktop/src/features/editor/ModalContainers.tsx` (dead code)
- Sửa bug format string `\${detail.total_frames}` tại `EditorWorkspaceModals.tsx:130`

## Phạm vi không làm (YAGNI / để sau)

- Job-recovery phức tạp (segment cache, resume job fail giữa chừng) — dựa autosave + skip_existing là đủ.
- Per-project profile storage — chỉ global.
- Preview động (play video segment / nghe TTS) — chỉ preview tĩnh live.
- Timeline playout đầy đủ (seek toàn bộ video).
- Color grade, watermark text động, end card — ngoài 12 tab đã chốt.
