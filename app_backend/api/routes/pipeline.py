import asyncio

from fastapi import APIRouter, Depends

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.projects import (
    PipelineRunBatchRequest,
    PipelineRunFrameRequest,
)
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/pipeline", tags=["pipeline"])


@router.post("/run-frame", response_model=ApiResponse)
async def run_frame(
    payload: PipelineRunFrameRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    if not payload.dry_run:
        await asyncio.to_thread(container.pipeline_service.validate_ai_runtime_ready)
    job = await container.job_manager.enqueue_pipeline_frame(
        frame_index=payload.frame_index,
        force=payload.force,
        dry_run=payload.dry_run,
    )
    return ApiResponse(data=job.to_dict())


@router.post("/run-batch", response_model=ApiResponse)
async def run_batch(
    payload: PipelineRunBatchRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    start_frame: int
    effective_force = bool(payload.force)
    if payload.continue_review:
        computed = container.pipeline_service.find_continue_review_start_index()
        if computed is None:
            raise ValueError(
                "Không có khung nào còn trống chữ để tiếp tục (cần có ảnh và ô chữ trống)."
            )
        start_frame = int(computed)
        effective_force = False
    elif payload.start_frame_index is not None:
        start_frame = int(payload.start_frame_index)
    else:
        start_frame = 0

    if not payload.dry_run:
        await asyncio.to_thread(container.pipeline_service.validate_ai_runtime_ready)

    job = await container.job_manager.enqueue_pipeline_batch(
        force=effective_force,
        dry_run=payload.dry_run,
        start_frame_index=start_frame,
    )
    return ApiResponse(data=job.to_dict())


@router.post("/render-video", response_model=ApiResponse)
async def render_video(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    job = await container.job_manager.enqueue_render_video()
    return ApiResponse(data=job.to_dict())


@router.post("/cancel-job/{job_id}", response_model=ApiResponse)
async def cancel_job(
    job_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=await container.job_manager.cancel(job_id))


@router.get("/states", response_model=ApiResponse)
def get_pipeline_states(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.get_pipeline_states())


@router.get("/error-frames", response_model=ApiResponse)
def get_error_frames(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    error_frames = container.pipeline_service.get_error_frames()
    return ApiResponse(data={"error_frames": error_frames, "total": len(error_frames)})
