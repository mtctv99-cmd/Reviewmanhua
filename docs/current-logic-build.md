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

Khi nguoi dung bam chay hang loat, backend di theo mot pipeline frame-grounded:

1. `PipelineService` tao job va goi `StoryAgentRuntime.run_batch`.
2. Runtime nap project context:
   - story profile;
   - character records;
   - lore docs;
   - manual notes;
   - runtime state;
   - memory/RAG settings.
3. Runtime tao identity sheet tu registry + project context. Sheet nay giu cach goi on dinh, tranh goi chung la `nhan vat`; uu tien `main`, `main nha ta`, `thanh nien`, `han ta`, `co ta`, `ong ta`, `ong lao`, `doi phuong` theo ngu canh.
   - Ten rieng tieng Anh/Latin giu nguyen dang goc.
   - Ten Trung/Han/Nhat/CJK chuyen sang Han Viet sat nhat, uu tien ten da khai bao trong project context/registry.
   - Khong phien am ten rieng kieu Viet hoa am doc.
4. Runtime tao batch story brief:
   - tom tat truyen/project;
   - tone/style/world rules;
   - main reference;
   - previous frame lines;
   - upcoming known text neu da co;
   - continuity rule cho ca batch.
5. Moi frame chay rieng nhung co context lien ke:
   - gatekeeper bo qua frame khong anh hoac da co text neu khong force;
   - vision analyzer doc anh/OCR/classify text;
   - build frame card voi evidence hien tai;
   - build frame continuity context tu cac frame truoc/sau gan ke;
   - route loai text de quyet dinh cach viet;
   - narration writer viet draft text bam anh frame hien tai;
   - validate/cleanup text, luu pipeline state, publish SSE.
6. Neu batch hoan tat khong loi, runtime chay pass 2 `chapter_polish_editor` theo cum mac dinh toi da 30 frame:
   - gui JSON gom project context, identity sheet, scene/chunk context, previous tail, next preview, frame hard facts, draft text va text route;
   - AI chi duoc tra JSON `frames[{ frame_index, final_text }]`;
   - app validate lai tung frame, neu output lech/vi pham thi giu draft;
   - neu hop le thi cap nhat row text thanh final text de TTS/render dung.

Nguyen tac quan trong: text final phai dung frame hien tai truoc, roi moi noi mach voi frame gan ke. Khong duoc lay su kien frame sau gan vao frame hien tai.

## Context va RAG truyen vao AI

Context duoc ghep tu nhieu lop:

- Project context: story profile, character records, lore docs, manual notes.
- Identity sheet: cach goi main/doi thu/nguoi lon tuoi/nu gioi... on dinh.
- Proper-name policy: English/Latin names stay original; non-English CJK/Korean/Japanese names use Han Viet where possible.
- Batch story brief: tom tat batch va cac cau da co gan do.
- Frame card: anh, OCR/classified text, visual evidence, text route.
- Memory RAG: retrieved docs theo story id, stage, frame index, active characters.
- Recent narrations/evidence: cua so frame gan nhat.
- Final polish chunk context: previous tail, next preview, scene signals, naming policy va muc tieu TTS.

Pass 1 tao `draft_narration_text` dung anh. Pass 2 tao `final_narration_text` de TTS doc muot hon. Neu pass 2 that bai, app giu draft da co thay vi chay lai vision.

Neu output mat ngu canh, can kiem tra theo thu tu:

1. project context co du story profile/manual notes khong;
2. character registry co nhan dung main/doi thu on dinh khong;
3. RAG co retrieve dung story id/stage khong;
4. frame card co OCR/text route dung khong;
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
- F5 ViVoice co timeout/retry theo frame. Neu engine da chon khong san sang, app bao loi, khong tu doi sang engine khac.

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
4. copy F5 ViVoice model, voice refs, Vocos vao `app_desktop\f5-vivoice-bundle`;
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

Can thay `/health` OK va `f5_vivoice.available = true`.
