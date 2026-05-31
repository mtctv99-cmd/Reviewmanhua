"""Endpoint cho RenderProfile thong nhat.

GET tra profile global (da migrate neu thieu) + danh sach option de UI dung dropdown.
POST luu profile global moi (validate + clamp qua schema).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.render_profile import RenderProfile
from app_backend.core.settings import Settings
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/render", tags=["render"])


async def _load_render_options(container: ServiceContainer) -> dict:
    """Tap hop option de UI dung dropdown.

    Phase 1 lay danh sach giong TTS tu cung nguon voi ``/tts/options`` de
    frontend khong phai goi 2 lan.
    """
    try:
        tts_options = await container.tts_service.get_options()
    except Exception:  # noqa: BLE001
        tts_options = {}
    if not isinstance(tts_options, dict):
        tts_options = {}
    return {
        "engines": tts_options.get("engines", []),
        "voices_by_engine": tts_options.get("voices_by_engine", {}),
    }


@router.get("/profile", response_model=ApiResponse)
async def get_render_profile(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    profile = Settings.load_render_profile()
    options = await _load_render_options(container)
    return ApiResponse(data={"profile": profile, "options": options})


@router.post("/profile", response_model=ApiResponse)
async def save_render_profile(payload: RenderProfile) -> ApiResponse:
    saved = Settings.save_render_profile(payload.model_dump())
    return ApiResponse(data=saved)
