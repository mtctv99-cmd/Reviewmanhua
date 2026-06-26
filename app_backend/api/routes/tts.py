from __future__ import annotations

import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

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


@router.post("/projects/current/tts/run")
async def tts_run(
    payload: RunTtsRequest,
    container: ServiceContainer = Depends(get_container),
):
    if not container.project_service.manager.file_path:
        raise ValueError("Chưa mở project.")

    async def event_generator():
        try:
            async for item in container.tts_service.run(
                mode=payload.mode,
                engine=payload.engine,
                voice_id=payload.voice_id.strip(),
                ref_audio_path=payload.ref_audio_path.strip(),
                ref_text=payload.ref_text.strip(),
                omnivoice_num_step=payload.omnivoice_num_step,
                omnivoice_guidance_scale=payload.omnivoice_guidance_scale,
            ):
                yield f"data: {json.dumps(item)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")
