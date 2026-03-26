from fastapi import APIRouter, Depends, HTTPException

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("", response_model=ApiResponse)
def list_jobs(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.job_manager.list_jobs())


@router.get("/{job_id}", response_model=ApiResponse)
def get_job(
    job_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    job = container.job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job_not_found")
    return ApiResponse(data=job.to_dict())


@router.post("/{job_id}/retry", response_model=ApiResponse)
async def retry_job(
    job_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    job = await container.job_manager.retry(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job_not_found")
    return ApiResponse(data=job.to_dict())


@router.post("/{job_id}/cancel", response_model=ApiResponse)
async def cancel_job(
    job_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    if container.job_manager.get_job(job_id) is None:
        raise HTTPException(status_code=404, detail="job_not_found")
    return ApiResponse(data=await container.job_manager.cancel(job_id))
