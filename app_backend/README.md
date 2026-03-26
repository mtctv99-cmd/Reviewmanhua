# app_backend

FastAPI backend for the Electron rewrite of MK Studio.

## Responsibilities

- Health and bootstrap endpoints
- Project open/save session endpoints
- Pipeline job lifecycle endpoints
- Tool inventory and future tool execution routes
- Event stream foundation for job/status updates

## Current Status

- App factory is implemented
- Persistence pass-through adapter is implemented
- Project session state is implemented
- Background job manager stub is implemented
- Ready for progressive porting of existing Python services
