# MK Studio

Electron + React + FastAPI desktop app cho media editing và workflow AI-assisted comic/manhwa.

## What It Does

- Quản lý project và media assets trong desktop app
- Chạy workflow viết frame theo hướng 1-call với OpenAI-compatible providers, RAG context, và project memory
- Cấu hình `main_model`, `embedding`, `crop_model`, cùng provider credentials ngay trong app
- Hỗ trợ download & crop workflow với AI-assisted suggestions
- Chạy background jobs, cập nhật trạng thái realtime qua SSE, resume TTS/render từ audio đã có

## Current docs

- [`docs/current-logic-build.md`](docs/current-logic-build.md): logic batch/story-agent/TTS/render và cách build Windows portable zip hiện tại.
- [`docs/changes.md`](docs/changes.md): changelog lịch sử.

## Requirements

- Python 3.11+
- Node.js 20+
- Windows là môi trường được hỗ trợ đầy đủ nhất

## Quick Start

### 1. Clone repository

```bash
git clone https://github.com/YOUR_ORG/mk-studio.git
cd mk-studio
```

### 2. Tạo virtual environment

```bash
python -m venv venv
./venv/Scripts/activate
```

### 3. Cài Python dependencies

```bash
pip install -r requirements.txt
pip install black flake8 mypy isort pytest build
```

### 4. Tạo file môi trường

```bash
copy .env.example .env
```

Điền các giá trị AI mà bạn thực sự dùng, ví dụ:

- `OPENAI_BASE_URL`
- `OPENAI_API_KEY`
- `MAIN_MODEL`
- `CROP_MODEL`

### 5. Chạy app

**Dev mode:**
```bash
run.bat dev
```

**Run build hiện có:**
```bash
run.bat fast
```

**Normal run:**
```bash
run.bat
```

**Backend only:**
```bash
python app_backend/server_entry.py
```

## Project Layout

```text
app_backend/            # FastAPI backend
|-- api/              # Routes: bootstrap, projects, pipeline, jobs, settings, assets, download/crop, events
|-- core/             # Domain models, settings, project manager, story context
|-- services/         # Business logic services and service container
|-- adapters/ai/      # OpenAI-compatible adapter, embedding factory
|-- narration/        # 3-station streaming pipeline (Vision → Summary → Writer)
|-- jobs/             # Background job manager
|-- events/           # Event hub / SSE support
|-- main.py           # FastAPI app factory
|-- server_entry.py   # Backend entry point

app_desktop/          # Electron + React desktop app
|-- electron/         # Main process, backend spawn, preload bridge
|-- src/app/          # App shell and workflow orchestration
|-- src/features/     # Feature modules
|-- src/components/   # Reusable UI components
|-- src/api/          # Backend API client
|-- src/main.tsx      # Renderer entry point
|-- dist/             # Built renderer output
|-- dist-electron/    # Built Electron main output

tests/                # Python test suite
scripts/              # Utility scripts
docs/                 # Historical docs, plans, and change log
run.bat               # Windows launcher
```

## Configuration Notes

- Runtime app settings được lưu trong `settings.json` khi cần.
- `.env.example` phản ánh naming AI settings hiện tại: `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `MAIN_MODEL`, `CROP_MODEL`.
- Repo không bundle external F5 TTS repository nữa; nếu cần local TTS thì cấu hình riêng từ dialog tương ứng.

## Desktop Build

### Build portable Windows release

Từ repo root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-portable-win.ps1
```

Output hợp lệ hiện tại là:

```text
app_desktop\release\MK Studio-<version>-win.zip
```

Giải nén zip rồi chạy `MK Studio.exe`. Không dùng `Setup.exe`; target NSIS đã tắt vì installer cài thiếu app executable với bundle lớn hiện tại.

### Build/dev trong `app_desktop/`

**Build renderer + Electron main:**
```bash
cd app_desktop
npm run desktop:build
```

**Dev mode:**
```bash
cd app_desktop
npm run desktop:dev
```

**Renderer only:**
```bash
cd app_desktop
npm run renderer:build
```

**Electron main only:**
```bash
cd app_desktop
npm run electron:build
```

**Windows packaging:**
```bash
cd app_desktop
npm run pack:win
```

Output chính:

- Renderer: `app_desktop/dist/`
- Electron main: `app_desktop/dist-electron/`
- Release zip: `app_desktop/release/MK Studio-<version>-win.zip`

`run.bat` vẫn là entry point tiện nhất trên Windows nếu muốn app tự bootstrap backend.

## Testing

Chạy test suite chính:

```bash
python -m pytest tests -q
```

Các check hữu ích trước khi push:

```bash
python -m isort app_backend tests
python -m black app_backend tests
python -m flake8 app_backend tests
python -m mypy app_backend
python -m pytest tests -q
```

## Python Packaging

Nếu bạn cần Python source distributions hoặc wheels riêng cho phần backend:

```bash
python -m build
```

## GitHub Upload Checklist

- Không commit `.env` hoặc API keys local
- Không commit `venv/`, logs, caches, benchmark outputs, hoặc DB files local
- Kiểm tra `git status` trước khi push lần đầu

## License

MIT License.
