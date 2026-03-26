# MK Studio

PyQt5 desktop app for media editing and AI-assisted comic/manhwa workflow automation.

## What It Does

- Manage projects and media assets in a desktop UI.
- Run image-to-text and caption composition flows with OpenAI-compatible providers.
- Configure AI models, prompts, and provider credentials from the app.
- Support local/external TTS workflow setup from the TTS tool dialog.

## Requirements

- Python 3.11+
- Windows recommended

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

### 3. Install dependencies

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

```bash
python launcher.py
```

Or on Windows:

```bash
run.bat
```

## Project Layout

```text
src/
|-- common/             # Shared utilities
|-- core/               # Domain models and services
|-- infrastructure/     # AI adapters, config, persistence, media helpers
`-- ui/                 # Main window, dialogs, viewmodels, design system

app_backend/            # FastAPI backend for Electron rewrite
app_desktop/            # Electron + React desktop shell rewrite

tests/                  # Main automated test suite
scripts/                # Local benchmark and smoke-test helpers
docs/                   # Plans and technical notes
launcher.py             # Desktop app entrypoint
run.bat                 # Windows launcher helper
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
