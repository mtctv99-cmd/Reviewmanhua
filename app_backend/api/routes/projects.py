from fastapi import APIRouter, Depends, HTTPException, Query

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.projects import (
    CloseProjectRequest,
    CreateProjectRequest,
    InsertFrameRequest,
    ImportMediaRequest,
    ImportTextRequest,
    OpenProjectRequest,
    ReorderFramesRequest,
    SaveProjectRequest,
    UpdateCurrentProjectStoryRequest,
    UpdateFrameRequest,
    UpdateProjectContextSettingsRequest,
)
from app_backend.services.image_optimizer import get_image_optimizer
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


@router.get("/current/context-settings", response_model=ApiResponse)
def get_current_project_context_settings(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.get_context_settings())


@router.patch("/current/context-settings", response_model=ApiResponse)
def update_current_project_context_settings(
    payload: UpdateProjectContextSettingsRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(
        data=container.project_service.update_context_settings(
            session_window_size=payload.session_window_size
        )
    )


@router.patch("/current/story-context", response_model=ApiResponse)
def update_current_project_story_context(
    payload: UpdateCurrentProjectStoryRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(
        data=container.project_service.update_current_project_story_context(
            story_id=payload.story_id
        )
    )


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
    project = container.project_service.create_project(
        payload.name,
        payload.path,
        story_id=(payload.story_id or "").strip() or None,
    )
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
    return ApiResponse(
        data=container.project_service.close_project(save_changes=payload.save_changes)
    )


@router.post("/cleanup-cache", response_model=ApiResponse)
def cleanup_cache(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    """Clear thumbnail and optimization cache to free up memory."""
    try:
        optimizer = get_image_optimizer()
        cleared = optimizer.clear_cache()
        return ApiResponse(data={"cleared_items": cleared, "status": "success"})
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Cleanup failed: {str(e)}")


@router.get("/current/frames", response_model=ApiResponse)
def list_frames(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.list_frames())


@router.get("/current/frames/paginated", response_model=ApiResponse)
def list_frames_paginated(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    """Lấy frames với pagination support"""
    return ApiResponse(data=container.project_service.list_frames_paginated(skip, limit))


@router.get("/current/frames/{frame_index}", response_model=ApiResponse)
def get_frame(
    frame_index: int,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    frame = container.project_service.get_frame(frame_index)
    if frame is None:
        raise HTTPException(status_code=404, detail="frame_not_found")
    return ApiResponse(data=frame)


@router.post("/current/frames", response_model=ApiResponse)
def insert_frame(
    payload: InsertFrameRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.insert_frame(payload.insert_at))


@router.patch("/current/frames/{frame_index}", response_model=ApiResponse)
def update_frame(
    frame_index: int,
    payload: UpdateFrameRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    frame = container.project_service.update_frame(
        frame_index, payload.model_dump(exclude_unset=True)
    )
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


@router.post("/current/frames/clear-all", response_model=ApiResponse)
def clear_all_frames(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.clear_all_frames())


@router.post("/current/undo", response_model=ApiResponse)
def undo_project(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.undo())


@router.post("/current/redo", response_model=ApiResponse)
def redo_project(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.project_service.redo())
