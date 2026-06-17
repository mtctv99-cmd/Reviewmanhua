# MK Studio current logic and build guide

> Current guidance. Neu tai lieu cu mau thuan voi file nay, uu tien code hien tai, `AGENTS.md`, `CLAUDE.md`, va file nay.

## Muc tieu app

MK Studio la desktop app cho workflow comic/manhwa:

- tai/cat anh chapter;
- viet text doc TTS theo tung frame;
- giu mach truyen giua cac frame;
- tao audio TTS va render video.

App khong phai web app doc lap. Runtime chinh la Electron + React renderer + FastAPI backend. Electron main process khoi dong backend va truyen backend URL cho renderer qua preload bridge.

## Runtime components

- `app_desktop/electron/main.ts`: tao cua so, ghi log, set `MK_STUDIO_RESOURCES_PATH` khi packaged.
- `app_desktop/electron/backend-process.ts`: spawn backend bang Python trong dev hoac `resources/backend/mk-studio-backend.exe` trong ban dong goi.
- `app_desktop/src/api/client.ts`: source of truth cho backend URL trong renderer.
- `app_backend/main.py`: FastAPI app factory va route registration.
- `app_backend/services/service_container.py`: tao singleton services.
- `app_backend/jobs/manager.py`: chay job dai, publish progress qua SSE.
- `app_backend/events/hub.py`: event hub cho `/events/stream`.

## Batch/story-agent logic

Khi nguoi dung bam chay hang loat, backend di theo pipeline 3 trạm streaming:

1. `NarrationPipelineService` tao job va goi `NarrationPipeline.run`.
2. Pipeline khoi tao `ChapterContext` (3-tier memory): long-term summary, short-term FrameStore, preview cho Writer.
3. Pipeline khoi tao `CharacterBible` tu story context service.
4. Moi tram chay song song voi queue noi tiep:
   - **Tram 1 — VisionAnalyzer** (`vision_stream.py`): phan tich 2 frame (N-1, N) voi Character Bible context. Output JSON co reasoning. Hán Viet rule: ten Trung/Han/Nhat phai doc theo Hán Việt.
   - **Tram 2 — ContextBuilder** (`context_builder.py`): gom frame thanh scene (~10 frame hoac histogram boundary), update Character Bible, unlock ten tu OCR, summary scene 2-3 cau (optional LLM).
   - **Tram 3 — Scriptwriter** (`scriptwriter.py`): viet 1 cau narration drama TTS-friendly voi scene context + energy hint + self-review tich hop.
5. Pipeline publish SSE events: `pipeline.frame.progress`, `pipeline.frame.completed`, `pipeline.batch.completed`.

Nguyen tac quan trong: text final phai dung frame hien tai truoc, roi moi noi mach voi frame gan ke. Khong duoc lay su kien frame sau gan vao frame hien tai.

## Context va RAG truyen vao AI

Context duoc ghep tu 3 lop (ChapterContext):

- **Long-term**: chapter_summary, character_states, key_events, emotional_arc — duoc cap nhat sau moi scene.
- **Short-term**: FrameStore voi FrameSummary (who, what, dialogue, emotion) cua tung frame.
- **Preview**: FramePreview cho Writer (hint frame tiep theo, khong spoiler).

Bo nho CharacterBible:
- Global ID → scene-local state → lock/unlock tu OCR.
- Hán Viet enforcement: ten Trung/Han/Nhat phai doc theo Hán Việt (vd: 姜泰恒 → Giang Thai Hang).

Context flow:
- Vision nhan long-term + 2 frame gan nhat, KHONG nhan preview.
- Writer nhan day du 3 lop context bao gom preview frame tiep theo.

Nei output mat ngu canh, kiem tra theo thu tu:

1. ChapterContext co du chapter_summary/character_states khong;
2. CharacterBible co unlock ten dung khong;
3. FrameStore co luu FrameSummary moi nhat khong;
4. Vision co trich xuat dung characters/ocr/visual_event khong;
5. SSE/UI co apply dung `pipeline_state.narration_text` khong.

## Realtime UI va SSE

Realtime update di qua `/events/stream`, khong chi dua vao polling.

- Backend publish `job.updated` va frame update events.
- Frontend hook `useEventStream` nhan event.
- Editor job state nam trong `usePipelineJobs`.
- Neu frame da xu ly nhung UI chua cap nhat, kiem tra event stream, frame result payload, va fallback refresh `/projects/current/frames`.

## TTS va resume audio

Render video goi `TtsService.run` truoc khi ghep video.

Logic hien tai:

- Moi frame co output `tts/frame_000xx.mp3`.
- Neu file audio da ton tai va size hop le, TTS reuse file do va ghi lai metadata.
- Moi audio co sidecar `frame_000xx.mp3.json` de resume nhanh hon.
- File moi duoc ghi qua `.tmp.mp3` roi replace sang `.mp3`, tranh resume nham file dang ghi do.
- Progress detail bao ro `reused_existing`, `generated`, `skipped`, `current`, `total_frames`.
- OmniVoice co timeout/retry theo frame. Neu engine da chon khong san sang, app bao loi, khong tu doi sang engine khac.

De tiep tuc TTS tu giua chung, chi can trong thu muc project co `tts/` voi mot so `frame_000xx.mp3` da tao truoc. App se tiep tuc cac frame sau thay vi lam lai tu dau.

## Render video

Render video dung:

- audio tu `tts/`;
- ffmpeg/ffprobe tu settings hoac bundle `resources/ffmpeg`;
- fallback encoder ve CPU neu hardware encoder khong dung duoc;
- progress detail tu TTS den render segment/concat/completed.

## Build Windows dung cach

Ban phat hanh chuan hien tai la portable zip. Khong dung `Setup.exe`.

Tu repo root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-portable-win.ps1
```

Script se:

1. build `dist\mk-studio-backend.exe` bang PyInstaller;
2. copy backend vao `app_desktop\backend-bundle`;
3. copy ffmpeg/ffprobe vao `app_desktop\ffmpeg-bundle`;
4. copy voice refs (Ngoc Huyen) vao `app_desktop\voice-refs-bundle`;
5. chay `npm run pack:win`;
6. moi lan build tu tang patch version.

Output chuan:

```text
app_desktop/release/MK Studio-<version>-win.zip
```

Nguoi dung may Windows khac chi can giai nen zip va chay `MK Studio.exe`.

## Nhung build target da bo

- `portable` one-file exe cua electron-builder: da bo vi app lon hon 1GB voi backend/model, smoke test co the thoat im lang.
- `nsis`/`Setup.exe`: da bo vi tai hien loi cai xong chi con uninstaller, shortcut tro toi `MK Studio.exe` bi thieu.

Neu can installer that su sau nay, nen tao target moi va test tren may sach/VM rieng truoc khi phat hanh. Trong thoi diem hien tai, zip portable la ban duy nhat duoc xem la release hop le.

## Verification checklist

Sau khi build:

```powershell
Get-ChildItem app_desktop\release
```

Chi nen thay zip version moi. Smoke test:

```powershell
$dest = "D:\mkstudio_smoke"
Remove-Item $dest -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $dest | Out-Null
tar -xf "app_desktop\release\MK Studio-<version>-win.zip" -C $dest
Start-Process "$dest\MK Studio.exe"
Start-Sleep -Seconds 75
Invoke-RestMethod http://127.0.0.1:8765/health
Invoke-RestMethod http://127.0.0.1:8765/tts/options
```

Can thay `/health` OK va `omnivoice.available = true`.
