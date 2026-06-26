# AGENTS.md

- To quickly understand how code flows across Frontend, Backend, and Electron, read [ARCHITECTURE.md](file:///d:/MK%20Studio%20v1%20-%20Copy/ARCHITECTURE.md) first.

## Use These Sources First

- Trust executable config over prose. `app_desktop/package.json`, `pyproject.toml`, `requirements*.txt`, `run.bat`, and key entrypoints are more current than the broad README files.
- `CLAUDE.md` contains useful architecture notes that match the current codebase; use it as a secondary orientation source.

## Runtime Shape

- This repo is a desktop app split across `app_backend/` and `app_desktop/`.
- Backend entrypoint: `python app_backend/server_entry.py` or `python -m app_backend.server_entry`.
- Backend app factory: `app_backend/main.py:create_app()`.
- Desktop main process: `app_desktop/electron/main.ts`.
- Renderer entry: `app_desktop/src/main.tsx`.
- Electron spawns the backend from `app_desktop/electron/backend-process.ts`; in dev it sets `PYTHONPATH` to the repo root and waits for `/health` before treating the backend as ready.

## Commands That Matter

- Preferred Windows launcher: `run.bat`.
- `run.bat setup` creates or repairs `venv`, installs `requirements.txt`, runs `playwright install chromium`, and runs `npm install` in `app_desktop`.
- `run.bat dev` is the fastest way to run the full app in development.
- `run.bat` rebuilds the desktop app, then runs Electron.
- `run.bat fast` runs the existing desktop build without rebuilding.

- Backend only:
```bash
python app_backend/server_entry.py
```

- Python checks:
```bash
python -m isort app_backend tests
python -m black app_backend tests
python -m flake8 app_backend tests
python -m mypy app_backend
python -m pytest tests -q
```

- Run one Python test file or a focused subset:
```bash
python -m pytest tests/test_jobs.py -v
python -m pytest tests -k cancel -v
```

- Frontend/Electron commands must run in `app_desktop/`, not repo root:
```bash
npm install
npm run desktop:dev
npm run desktop:build
npm run electron:run
npm run renderer:build
npm run electron:build
```

## Repo-Specific Gotchas

- `app_desktop/package.json` is inside `app_desktop/`; do not run `npm install` from repo root.
- `run.bat` prefers `venv\Scripts\python.exe`, then `.venv\Scripts\python.exe`, then system `python`. It also deletes broken envs that have `python.exe` but no `pip.exe`.
- `requirements.txt` includes `playwright`; launcher setup also installs Chromium. If a workflow depends on browser automation, check that step before assuming a code bug.
- The backend default is `127.0.0.1:8765`, controlled by `MK_STUDIO_BACKEND_HOST` and `MK_STUDIO_BACKEND_PORT`.
- Renderer code should use `window.mkStudioDesktop` / `getBackendUrl()` from `app_desktop/src/api/client.ts` for backend URL and desktop actions. Do not hardcode a new backend URL source.
- Native file-system and window actions belong in the preload bridge in `app_desktop/electron/preload.ts`; renderer code should not reach for Electron APIs directly.
- Real-time updates are SSE-based at `/events/stream`; job/progress UI is not purely polling-driven.
- `settings.json` lives at the workspace root in dev and is also where Electron persists window state.

## High-Value Code Paths

- Backend service wiring is centralized in `app_backend/services/service_container.py`.
- Boot and route registration live in `app_backend/main.py`.
- Initial UI bootstrap starts at `/bootstrap` in `app_backend/api/routes/bootstrap.py`.
- Long-running work and progress flow through `app_backend/jobs/manager.py` and `app_backend/events/hub.py`.
- The renderer can mount either the main app or the crop tool window based on query params in `app_desktop/src/main.tsx`; do not assume there is only one renderer root.

## Verification Expectations

- For backend changes, prefer the full Python sequence: `isort`, `black`, `flake8`, `mypy`, then `pytest`.
- The repo has many Python tests under `tests/`, including async tests via `pytest-asyncio`; focused runs with `-k` are normal for iteration.
- `vitest` is configured in `app_desktop/vite.config.ts`, but there is no obvious established frontend test workflow in the repo. Do not claim frontend tests passed unless you actually found and ran them.

## Change Log

- When logic or features change, append a short dated note to `docs/changes.md`.
