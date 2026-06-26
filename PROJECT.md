# Project: MK Studio Crop Optimization

## Architecture
- Hybrid desktop application with Electron (TS) + React (TSX) frontend, and FastAPI (Python) backend.
- Crop Tool splits stitched images (webtoon/comic) into panels (segments) using horizontal whitespace gaps.
- Key modules:
  - Backend: `app_backend/services/crop_ai_suggest.py` (whitespace cut detection, gap heuristics, speech bubble merging, AI suggestions).
  - Frontend: `app_desktop/src/features/downloadCrop/CropModal.tsx` (crop preview canvas, manual cut adjustments, sidebar displaying segments, and session finalization).

## Code Layout
- Backend logic: `app_backend/services/crop_ai_suggest.py`
- Backend suggest service wrapper: `app_backend/services/download_crop/suggest_service.py`
- Frontend Crop UI: `app_desktop/src/features/downloadCrop/CropModal.tsx`
- Frontend Sidebar: `app_desktop/src/features/downloadCrop/CropSectionSidebar.tsx`
- Tests: `tests/test_crop_ai_suggest.py` and `tests/test_crop_ai_functions.py`

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| 1 | Baseline Verification | Chạy test suite hiện tại để xác định baseline | None | DONE |
| 2 | R1: Gap Heuristic Optimization | Nâng cấp bridge gap (250px), hỗ trợ logo ở rìa, nâng min_gap_rows lên 80px cho nền sáng | M1 | DONE |
| 3 | R2: Speech Bubble Merging | Cải tiến logic enforce_section_constraints (hạ min brightness xuống 160), gộp bong bóng thoại mồ côi | M2 | DONE |
| 4 | R3: UI/UX Sync & AI Reasons | Khắc phục vấn đề đồng bộ AI reasons khi thay đổi cắt, tránh lệch tọa độ Y | M3 | DONE |
| 5 | E2E Testing & Verification | Chạy toàn bộ test suite và verify các tính năng mới | M4 | DONE |

## Interface Contracts
- API `/workflows/download-crop/{session_id}/suggest` returns:
  - `cuts`: list[int]
  - `excluded_sections`: list[int]
  - `reasons`: list[str]
- SSE event `mkstudio.crop.section_suggested` (dispatched from backend to frontend) containing:
  - `session_id`: str
  - `index`: int
  - `y0`: int
  - `y1`: int
  - `is_excluded`: bool
  - `reason`: str
