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
    job = await container.job_manager.enqueue_pipeline_batch(
        force=payload.force,
        dry_run=payload.dry_run,
    )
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
