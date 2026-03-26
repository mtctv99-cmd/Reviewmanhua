# MK Studio

Electron + React + FastAPI desktop app for media editing and AI-assisted comic/manhwa workflow automation.

## What It Does

- Manage projects and media assets in a modern desktop UI
- Run image-to-text and caption composition flows with OpenAI-compatible providers
- Configure AI models, prompts, and provider credentials from the app
- Support download & crop workflow with AI-assisted suggestions
- Background job processing with real-time status updates
- Service container architecture with dependency injection

## Requirements

- Python 3.11+
- Node.js 20+ (for Electron frontend)
- Windows recommended (full support)

## Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/YOUR_ORG/mk-studio.git
cd mk-studio
```

### 2. Create a virtual environment

```bash
python -m venv venv
.\venv\Scripts\activate
```

### 3. Install Python dependencies

```bash
pip install -r requirements.txt
pip install black flake8 mypy isort pytest build
```

### 4. Configure environment variables

```bash
copy .env.example .env
```

Fill in the provider values you actually use, for example:

- `OPENAI_API_KEY`
- `GPT_API_KEY`
- `GITHUB_COPILOT_API_KEY`
- `PERPLEXITY_API_KEY`
- `KILO_API_KEY`

### 5. Run the app

**Development mode:**
```bash
run.bat dev
```

**Production mode:**
```bash
run.bat
```

**Backend only:**
```bash
python app_backend/server_entry.py
```

## Project Layout

```text
app_backend/            # FastAPI backend (Python 3.11+)
|-- api/              # REST endpoints (health, projects, pipeline, jobs, settings, assets, tools, download_crop)
|-- core/             # Domain models, ports, project manager, story context service
|-- services/         # Business logic (pipeline, story agent runtime, project service, download_crop)
|-- adapters/         # AI adapters (OpenAI-compatible), story database (SQLite)
|-- jobs/             # Background job manager
|-- events/           # Event hub for real-time updates
|-- main.py           # FastAPI app factory
|-- server_entry.py   # Entry point running uvicorn server

app_desktop/          # Electron + React frontend
|-- src/main.tsx      # React entry point
|-- src/pages/        # Start screen and Editor
|-- src/features/     # Feature modules (editor, start-screen, settings, download-crop)
|-- src/components/   # Reusable UI components
|-- src/api/          # Backend API client
|-- electron/main.ts  # Electron main process
|-- dist-electron/    # Compiled Electron code
|-- dist/             # Built renderer assets

tests/                # Main automated test suite (99 tests, 47% coverage)
scripts/              # Performance profiling and utility scripts
docs/                 # Comprehensive documentation and reports
run.bat               # Windows unified launcher
```

## Configuration Notes

- Runtime app settings are stored locally in `settings.json` when needed.
- Local cache, logs, benchmark output, DB files, and virtualenv folders are ignored by `.gitignore`.
- The repository does not bundle the external F5 TTS repository anymore; set it up separately from the TTS dialog if you need local TTS.

## Testing

Run the main test suite only:

```bash
python -m pytest tests -q
```

Useful checks before pushing:

```bash
python -m isort src tests launcher.py
python -m black src tests launcher.py
python -m flake8 src tests launcher.py
python -m mypy src
python -m pytest tests -q
```

## Packaging

```bash
python -m build
```

Build artifacts are written to `dist/`.

## GitHub Upload Checklist

- Do not commit `.env` or local API keys.
- Do not commit `venv/`, logs, caches, benchmark outputs, or local DB files.
- Review `git status` before the first push.

## License

MIT License.
