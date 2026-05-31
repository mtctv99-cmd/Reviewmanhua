# MK Studio desktop app

Electron + React frontend cho MK Studio. Backend FastAPI được spawn bởi Electron main process khi chạy app desktop.

## Features

- **Start Screen**: Project management, recent projects, workflow initiation
- **Editor Workspace**: Frame-by-frame editing with AI processing status
- **Download & Crop Workflow**: AI-assisted image cropping with whitespace detection
- **Settings Management**: AI provider configuration and model presets
- **Real-time Updates**: SSE event streaming for job status updates
- **Portable Release**: Windows zip release with bundled backend, ffmpeg, and OmniVoice voice-ref assets
- **Error Handling**: Comprehensive error display and recovery

## Requirements

- Python 3.11+
- Node.js 20+
- npm
- Windows (recommended for full functionality)

## Development Setup

### Install Dependencies

From `app_desktop/`:
```powershell
npm install
```

### Development Mode

```powershell
npm run desktop:dev
```

This provides:
- Hot reload for React components
- Live reloading for Electron main process
- Automatic Python backend spawning
- Vite development server on http://127.0.0.1:5173

### Build renderer + Electron

```powershell
npm run desktop:build
npm run electron:run
```

### Windows release

Preferred release command is from repo root:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-portable-win.ps1
```

The supported release artifact is `app_desktop/release/MK Studio-<version>-win.zip`. Extract the zip and run `MK Studio.exe`. Do not distribute `Setup.exe`; NSIS installer target is disabled because it installed only the uninstaller with the current large backend/model bundle.

## Architecture

### Frontend Structure
- **Pages**: StartScreenPage, EditorWorkspacePage
- **Features**: download-crop, editor, start-screen, settings
- **Components**: Reusable UI components (Button, Card, Input, etc.)
- **API Client**: Type-safe backend API integration
- **State Management**: React hooks with localStorage persistence

### Backend Integration
- **API Client**: REST client for all backend endpoints
- **Event Streaming**: Real-time job and project updates via SSE
- **Error Boundary**: Global error handling for React components
- **Modal System**: Portal-based modal dialogs for workflows

## Key Workflows

### Download & Crop
1. User initiates download/crop from Start Screen or Editor
2. Session created via `/workflows/download-crop/session`
3. Images loaded from directory or downloaded
4. AI-assisted crop suggestions generated
5. Results appended to current project (if in Editor)

### Story Agent Processing
1. User selects frames for processing
2. Background jobs created via `/pipeline/frame/{index}` or `/pipeline/batch`
3. Real-time status updates via `/events/stream`
4. Results displayed in Editor workspace
5. Errors shown directly in text columns

## Testing

- **End-to-end testing** with Playwright/Vercel Agent Browser
- **Component testing** with React Testing Library
- **Integration testing** with backend API
- **Manual testing** of all user workflows

## Build Scripts

- `run.bat dev` - Development mode with hot reload
- `run.bat` - Production build and run
- `run.bat fast` - Run existing build (faster)
- `npm run renderer:build` - Build React frontend only
- `npm run electron:build` - Build Electron main process only
- `npm run pack:win` - Build Windows zip artifact after bundles are ready

## Current guidance

See `docs/current-logic-build.md` for the current batch/story-agent/TTS/render and packaging logic.
