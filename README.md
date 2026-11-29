# MK Studio v2

Ứng dụng desktop (Tauri 2 + React 18 + Rust) để dựng **video truyện tranh**: nhập/ Storyboard frame, narration AI + TTS, hiệu ứng Ken Burns, cắt ảnh, xoá watermark quảng cáo bằng OCR/inpainting và render MP4 bằng ffmpeg/wgpu.

Giao diện tiếng Việt. Mục tiêu tính năng v1 → v2 nằm trong [UI_AND_FEATURE_AUDIT.md](./UI_AND_FEATURE_AUDIT.md); quy ước kiến trúc cho agent/lập trình viên nằm trong [AGENTS.md](./AGENTS.md).

## Stack

| Lớp | Công nghệ |
| --- | --- |
| Frontend | React 18, TypeScript (strict), Vite 6, CSS thuần trong `src/styles/` |
| Backend | Rust, Tauri 2, wgpu, axum (HTTP nội bộ 127.0.0.1:8765), rusqlite |
| Media | ffmpeg/ffprobe, ONNX Runtime (OCR + LaMa inpainting) qua sidecar Python |
| AI | Provider registry + tier fallback trong `src-tauri/src/narration_v2/` |

## Yêu cầu môi trường

- Windows 10/11 + WebView2 Runtime.
- Node.js 20+ và npm (repo dùng `package-lock.json`).
- Rust stable (cargo) + toolchain MSVC.
- ffmpeg/ffprobe: đặt `ffmpeg.exe` và `ffprobe.exe` vào `src-tauri/bin/` (thư mục này bị gitignore, không có trong clone sạch) hoặc trỏ đường dẫn trong Settings.
- Python 3.10+ **chỉ khi build OCR worker** (tính năng xoá watermark).

> ⚠️ `src-tauri/tauri.conf.json` khai báo resource `bin/*`, `bin/mk-ocr-worker/*`, `bin/mk-ocr-worker/_internal/**/*`. Nếu clone sạch chưa có các thư mục này, build script của Tauri sẽ báo lỗi glob. Hãy chạy bước chuẩn bị bên dưới trước khi `cargo build` / `npm run tauri build`.

## Cài đặt & chạy dev

```powershell
npm ci

# Bắt buộc để build app: ffmpeg + OCR sidecar
New-Item -ItemType Directory -Force src-tauri\bin | Out-Null
Copy-Item <đường-dẫn-ffmpeg.exe>  src-tauri\bin\ffmpeg.exe
Copy-Item <đường-dẫn-ffprobe.exe> src-tauri\bin\ffprobe.exe

# OCR worker (PyInstaller + ONNX models, ~480 MB) — cần Python
powershell -ExecutionPolicy Bypass -File tools\build_ocr_worker.ps1

# OpenCode CLI để chạy Narra trong bản dev
powershell -NoProfile -ExecutionPolicy Bypass -File tools\prepare_opencode.ps1

# Chạy app đầy đủ (Vite + Rust)
npm run tauri dev
```

`npm run dev` chỉ chạy Vite tại http://localhost:1420 và **không** có backend Tauri.

## Build & đóng gói

```powershell
npx tsc --noEmit          # typecheck
npm run build             # build frontend (dist/)
npm run tauri build       # build + bundle bộ cài (cần bin/ đã chuẩn bị)
```

Bước đóng gói tải, xác minh và kèm OpenCode CLI Windows x64. Bản cài chạy Narra với OpenCode đi kèm và chỉ cần Node.js trên máy phát triển.

Trước khi release: cập nhật đồng bộ version ở `package.json`, `src-tauri/Cargo.toml`, `src-tauri/tauri.conf.json` và `Cargo.lock`; xác nhận `package-lock.json` khớp version; kiểm tra sidecar/model + third-party notices trong bản cài.

## Test

```powershell
npm test                                   # vitest (frontend)
npx tsc --noEmit                           # TypeScript strict
cargo test --manifest-path src-tauri/Cargo.toml --lib   # unit test Rust
```

Một số test tích hợp trong `src-tauri/tests/` cần ffmpeg và fixture cục bộ (đường dẫn tuyệt đối), không chạy được trên CI hiện tại — xem ghi chú trong `docs/CODE_REVIEW_2026-10-21.md`.

## Dữ liệu người dùng

Settings và `story_context.db` nằm trong thư mục config của OS dưới `mk-studio-v2/` (không commit vào repo).

## Tài liệu

- [AGENTS.md](./AGENTS.md) — kiến trúc, quy ước, gotcha.
- [UI_AND_FEATURE_AUDIT.md](./UI_AND_FEATURE_AUDIT.md) — đối chiếu tính năng v1/v2.
- [docs/](./docs) — audit hiệu năng render, pipeline narration, story-art.
- [docs/CODE_REVIEW_2026-10-21.md](./docs/CODE_REVIEW_2026-10-21.md) — review tổng thể và các việc cần làm trước release.
