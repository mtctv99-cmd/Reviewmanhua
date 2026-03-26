from fastapi import APIRouter, Depends, HTTPException

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.projects import (
    CloseProjectRequest,
    CreateProjectRequest,
    ImportMediaRequest,
    ImportTextRequest,
    OpenProjectRequest,
    ReorderFramesRequest,
    SaveProjectRequest,
    UpdateFrameRequest,
)
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/projects", tags=["projects"])


@router.get("/recent", response_model=ApiResponse)
def get_recent_projects(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.get_recent_projects())


@router.get("/current", response_model=ApiResponse)
def get_current_project(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.get_current_project_summary())


@router.post("/open", response_model=ApiResponse)
def open_project(
    payload: OpenProjectRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    project = container.project_service.open_project(payload.path)
    return ApiResponse(data=project)


@router.post("/create", response_model=ApiResponse)
def create_project(
    payload: CreateProjectRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    project = container.project_service.create_project(payload.name, payload.path)
    return ApiResponse(data=project)


@router.post("/save", response_model=ApiResponse)
def save_project(
    payload: SaveProjectRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.save_project(payload.path))


@router.post("/close", response_model=ApiResponse)
def close_project(
    payload: CloseProjectRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    if payload.save_changes:
        container.project_service.save_project(None)
    return ApiResponse(data=container.project_service.close_project())


@router.get("/current/frames", response_model=ApiResponse)
def list_frames(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.list_frames())


@router.get("/current/frames/{frame_index}", response_model=ApiResponse)
def get_frame(
    frame_index: int,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    frame = container.project_service.get_frame(frame_index)
    if frame is None:
        raise HTTPException(status_code=404, detail="frame_not_found")
    return ApiResponse(data=frame)


@router.patch("/current/frames/{frame_index}", response_model=ApiResponse)
def update_frame(
    frame_index: int,
    payload: UpdateFrameRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    frame = container.project_service.update_frame(frame_index, payload.model_dump())
    if frame is None:
        raise HTTPException(status_code=404, detail="frame_not_found")
    return ApiResponse(data=frame)


@router.post("/current/frames/import-images", response_model=ApiResponse)
def import_images(
    payload: ImportMediaRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    result = container.project_service.import_media(
        payload.file_paths,
        append_mode=payload.append_mode,
        is_reup_target=False,
    )
    return ApiResponse(data=result)


@router.post("/current/frames/import-videos", response_model=ApiResponse)
def import_videos(
    payload: ImportMediaRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    result = container.project_service.import_media(
        payload.file_paths,
        append_mode=payload.append_mode,
        is_reup_target=True,
    )
    return ApiResponse(data=result)


@router.post("/current/frames/import-text", response_model=ApiResponse)
def import_text(
    payload: ImportTextRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(
        data=container.project_service.import_text(
            payload.file_path,
            append_mode=payload.append_mode,
        )
    )


@router.post("/current/frames/reorder", response_model=ApiResponse)
def reorder_frames(
    payload: ReorderFramesRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(
        data=container.project_service.reorder_frames(
            payload.from_index,
            payload.to_index,
        )
    )


@router.post("/current/frames/{frame_index}/delete", response_model=ApiResponse)
def delete_frame(
    frame_index: int,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.delete_frame(frame_index))
