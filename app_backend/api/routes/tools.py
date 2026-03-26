from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.projects import RunToolRequest
from app_backend.services.service_container import ServiceContainer

router = APIRouter(tags=["tools"])


@router.get("/tools", response_model=ApiResponse)
def list_tools(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.get_tool_catalog())


@router.post("/tools/{tool_id}/run", response_model=ApiResponse)
async def run_tool(
    tool_id: str,
    payload: RunToolRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    job = await container.job_manager.enqueue_tool(tool_id, payload.payload)
    return ApiResponse(data=job.to_dict())


@router.get("/tools/path-memory", response_model=ApiResponse)
def get_path_memory(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.get_path_memory())


@router.post("/tools/path-memory", response_model=ApiResponse)
def set_path_memory(
    payload: RunToolRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.update_path_memory(payload.payload))


@router.get("/events/stream")
async def stream_events(
    container: ServiceContainer = Depends(get_container),
) -> StreamingResponse:
    return StreamingResponse(
        container.event_hub.stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )
