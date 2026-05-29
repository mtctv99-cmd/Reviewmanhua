from __future__ import annotations

from fastapi import APIRouter, Depends

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.tts import RunTtsRequest
from app_backend.services.service_container import ServiceContainer

router = APIRouter(tags=["tts"])


@router.get("/tts/options", response_model=ApiResponse)
async def tts_options(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = await container.tts_service.get_options()
    return ApiResponse(data=data)


@router.post("/projects/current/tts/run", response_model=ApiResponse)
async def tts_run(
    payload: RunTtsRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    if not container.project_service.manager.file_path:
        raise ValueError("Chưa mở project.")
    data = await container.tts_service.run(
        mode=payload.mode,
        engine=payload.engine,
        voice_id=payload.voice_id.strip(),
        f5_model_dir=payload.f5_model_dir.strip(),
        f5_ref_audio_path=payload.f5_ref_audio_path.strip(),
        f5_ref_text=payload.f5_ref_text.strip(),
        omnivoice_num_step=payload.omnivoice_num_step,
        omnivoice_guidance_scale=payload.omnivoice_guidance_scale,
    )
    return ApiResponse(data=data)
