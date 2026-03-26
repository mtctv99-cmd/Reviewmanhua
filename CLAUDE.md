# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

MK Studio là ứng dụng desktop để tạo và chỉnh sửa media, tập trung vào quy trình tự động hóa comic/manhwa với AI. Dự án đang trong giai đoạn chuyển đổi từ PyQt5 sang Electron + React.

## Architecture

### Dual-Stack Structure

Dự án có hai phần chính:

1. **app_backend/** - FastAPI backend (Python 3.11+)
   - `main.py`: FastAPI app factory với CORS và error handling
   - `server_entry.py`: Entry point chạy uvicorn server (mặc định port 8765)
   - `api/routes/`: REST endpoints (health, projects, pipeline, jobs, settings, assets, tools, download_crop)
   - `core/`: Domain models, ports, project manager, story context service
   - `services/`: Business logic (pipeline, story agent runtime, project service, download_crop)
   - `adapters/`: AI adapters (OpenAI-compatible), story database (SQLite)
   - `jobs/`: Background job manager
   - `events/`: Event hub cho real-time updates

2. **app_desktop/** - Electron + React + Vite frontend
   - `src/main.tsx`: React entry point
   - `src/pages/`: Start screen và Editor
   - `src/features/`: Feature modules (editor, start-screen, settings, download-crop)
   - `src/components/`: Reusable UI components
   - `src/api/`: Backend API client
   - `electron/main.ts`: Electron main process
   - `dist-electron/`: Compiled Electron code
   - `dist/`: Built renderer assets

### Key Workflows

**Story Agent Runtime** (`services/story_agent_runtime.py`):
- Sequential frame processing: vision facts → text filter/translate → memory retrieval → narrator writer
- Episodic memory với embedding-based retrieval
- Per-frame caching dựa trên image signature
- Three presets: Fast (skip embeddings, merge vision+text), Balanced, Best Quality
- Chapter writer chỉ chạy một lần ở cuối batch

**Download & Crop Workflow**:
- Session-based workflow: download → crop → finalize
- AI-assisted crop suggestions với whitespace detection và optional vision pass
- Auto-append vào project hiện tại khi chạy từ editor

**AI Settings**:
- Global settings trong `settings.json`
- Fixed roles: chat/main, vision, summary, embedding
- Hybrid presets + advanced per-tool mapping (Vision Facts, Text Filter & Translate, Narrator, Chapter Writer, Embedding)
- Fallback model support

## Development Commands

### Backend

```bash
# Chạy backend server
python app_backend/server_entry.py

# Hoặc với custom host/port
MK_STUDIO_BACKEND_HOST=0.0.0.0 MK_STUDIO_BACKEND_PORT=8000 python app_backend/server_entry.py

# Run tests
python -m pytest tests -q

# Code quality checks
python -m isort app_backend tests
python -m black app_backend tests
python -m flake8 app_backend tests
python -m mypy app_backend
```

### Frontend (Electron)

```bash
cd app_desktop

# Install dependencies (chỉ lần đầu)
npm install

# Development mode (Vite + Electron hot reload)
npm run desktop:dev

# Build và chạy production
npm run desktop:build
npm run electron:run

# Chỉ build renderer (Vite)
npm run renderer:build

# Chỉ build Electron main process
npm run electron:build
```

### Unified Launcher (Windows)

```bash
# Build và chạy (rebuild mỗi lần để lấy thay đổi mới nhất)
run.bat

# Chạy build hiện có (nhanh hơn, có thể cũ)
run.bat fast

# Development mode
run.bat dev

# Help
run.bat help
```

Script `run.bat` tự động:
- Tìm Python trong venv/virtualenv hoặc system PATH
- Kiểm tra npm và node_modules
- Set `MK_STUDIO_PYTHON` env var cho Electron process

## Configuration

### Environment Variables

Copy `.env.example` thành `.env` và điền:

```bash
# AI Provider (gpt, github_copilot, perplexity, kilo)
AI_PROVIDER=gpt

# OpenAI-compatible base config
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_API_KEY=your_key_here
VISION_MODEL=gpt-4o-mini
SUMMARY_MODEL=gpt-4o-mini
EMBEDDING_MODEL=text-embedding-3-small

# Provider-specific overrides
GPT_BASE_URL=...
GPT_API_KEY=...
GITHUB_COPILOT_BASE_URL=...
GITHUB_COPILOT_API_KEY=...
```

### Runtime Settings

`settings.json` (auto-generated):
- AI settings: presets, model mappings, fallback
- Project settings: pipeline state, story context, frame data
- Download & Crop sessions

## Important Patterns

### API Response Format

Tất cả API responses theo format:
```json
{
  "ok": true,
  "data": {...},
  "error": null
}
```

### Job System

Background jobs (`jobs/manager.py`):
- Job types: batch, frame, download, crop
- Progress callbacks: `(message: str, percent: float)`
- Event-driven updates qua `/events/stream` (SSE)

### Frame Processing State

Mỗi frame có state:
- `pending`: chưa xử lý
- `running`: đang xử lý
- `completed`: hoàn thành
- `error`: lỗi (kèm error message)

### Memory & Caching

- Vision facts và text filter/translate được cache theo image signature
- Episodic memory lưu compact story facts (không phải raw captions)
- Fast preset bỏ qua embedding retrieval và vector upserts

## Testing

```bash
# Run all tests
python -m pytest tests -q

# Run specific test file
python -m pytest tests/test_crop_ai_suggest.py -v

# Run with coverage
python -m pytest tests --cov=app_backend --cov-report=html
```

Test structure:
- `tests/`: Main test suite
- Crop AI suggest tests không cần API (heuristic only)

## Code Style

- Python: Black (line length 100), isort (black profile), flake8, mypy
- TypeScript: Theo config mặc định của Vite + React
- Commit messages: Tiếng Việt hoặc English đều được

## Common Issues

### Generator không chạy
- Kiểm tra backend logs trong terminal chạy `server_entry.py`
- Xem job events trong browser console
- Verify AI settings đã được config đúng

### Build errors
- Xóa `dist-electron/` và rebuild: `npm run electron:clean && npm run desktop:build`
- Xóa `node_modules/` và reinstall nếu cần

### Frame errors hiển thị trong UI
- Frame errors được show trực tiếp trong text column
- Check backend logs để xem chi tiết lỗi từ AI adapter

## Project File Format

- New format: `.mk` files (JSON)
- Legacy format: `.json` files (vẫn được support)
- Project structure: frames array, metadata, pipeline settings, story context reference
