# AGENTS.md - Agentic Coding Guidelines

This document provides guidelines for agents operating in the MK Studio repository.

## Project Overview

MK Studio is a desktop application for media editing and AI-assisted comic/manhwa workflow automation. The project consists of two main components:

- **app_backend/**: FastAPI Python backend (Python 3.11+)
- **app_desktop/**: Electron + React + TypeScript desktop shell

## Build/Lint/Test Commands

### Python Backend (app_backend)

```bash
# Install dev dependencies
pip install black flake8 mypy isort pytest build

# Format code
python -m isort app_backend
python -m black app_backend

# Lint code
python -m flake8 app_backend

# Type check
python -m mypy app_backend

# Run tests (when tests exist)
python -m pytest tests -q

# Package (builds to dist/)
python -m build
```

### Electron Desktop App (app_desktop)

```bash
# Install dependencies
cd app_desktop && npm install

# Development
npm run dev                    # Run renderer only (Vite)
npm run desktop:dev            # Full Electron + backend dev

# Build
npm run build                  # Build desktop app
npm run renderer:build         # Build React renderer only
npm run electron:build         # Build Electron main/preload

# Run built app
npm run desktop:run
npm run electron:run
```

### Running a Single Test

For Python pytest, use the `-k` flag to filter by test name:

```bash
python -m pytest tests -k "test_name_pattern" -v
```

Or run a specific test file:

```bash
python -m pytest tests/test_specific_file.py -v
```

## Code Style Guidelines

### Python Backend

**Formatting:**
- Line length: 100 characters (configured in pyproject.toml)
- Use Black for formatting: `python -m black app_backend`
- Use isort for import sorting: `python -m isort app_backend`
- Profile: black-compatible

**Imports:**
- Standard library first, then third-party, then local
- Use isort to automatically organize imports
- Example:
  ```python
  import json
  import os
  from typing import Optional

  from fastapi import FastAPI
  from pydantic import BaseModel

  from app_backend.core.settings import Settings
  ```

**Naming Conventions:**
- Classes: `PascalCase` (e.g., `Settings`, `ProjectManager`)
- Functions/variables: `snake_case` (e.g., `get_recent`, `load_ai_settings`)
- Constants: `UPPER_SNAKE_CASE` (e.g., `APP_ORG`, `APP_NAME`)
- Private methods: prefix with `_` (e.g., `_load_json_settings`)

**Type Annotations:**
- Use type hints for all function signatures
- Use `Optional[T]` instead of `T | None` for compatibility
- Enable strict mypy checking

**Error Handling:**
- Use custom exception handlers in FastAPI (see `app_backend/main.py`)
- Return JSON responses with error details
- Use specific exception types

**Project Structure:**
```
app_backend/
├── api/
│   ├── routes/        # API endpoints
│   ├── schemas/       # Pydantic models
│   └── deps.py        # Dependencies
├── core/
│   ├── domain/        # Domain models
│   ├── ports/         # Port interfaces
│   └── settings.py    # App settings
├── services/          # Business logic
├── adapters/         # External integrations
├── jobs/             # Background jobs
├── events/           # Event handling
└── utils/            # Utilities
```

### TypeScript/React Frontend (app_desktop)

**TypeScript Configuration:**
- Strict mode enabled in tsconfig.json
- Target: ES2022
- Module: ESNext
- JSX: react-jsx

**Naming Conventions:**
- Components: `PascalCase` (e.g., `AppShell.tsx`)
- Files/hooks/utils: `camelCase` (e.g., `useAuth.ts`)
- Constants: `UPPER_SNAKE_CASE`

**Type Annotations:**
- Enable strict TypeScript checking
- Avoid `any` - use `unknown` or proper generics
- Use interface for object shapes

**Component Structure:**
- Functional components with hooks
- Co-locate styles with components when possible
- Use explicit prop typing

**Project Structure:**
```
app_desktop/src/
├── api/              # API clients
├── app/              # App entry
├── components/       # Reusable UI components
├── features/         # Feature modules
├── hooks/            # Custom hooks
├── lib/              # Utilities
├── pages/            # Page components
└── styles/           # Global styles
```

## Environment Configuration

- Copy `.env.example` to `.env` and fill in required API keys
- Supported providers: OpenAI, GitHub Copilot, Perplexity, Kilo
- Runtime settings stored in `settings.json`

## Git Guidelines

- Do NOT commit `.env` or API keys
- Do NOT commit `venv/`, logs, caches, or local DB files
- Run lint checks before pushing:
  ```bash
  python -m isort app_backend
  python -m black app_backend
  python -m flake8 app_backend
  python -m mypy app_backend
  ```

## Important Notes

- The canonical runtime is `app_backend.main`
- Backend entry point: `app_backend/server_entry.py`
- Tests are located in `tests/` directory (not yet fully populated)
- The desktop app spawns the Python backend locally in dev mode
- Whenever logic or features change, append a short note to `docs/changes.md`
