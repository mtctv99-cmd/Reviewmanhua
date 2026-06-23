from fastapi import APIRouter, Depends, Query

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.download_crop import (
    CreateDownloadCropSessionRequest,
    CreateDownloadSeriesRequest,
    CreateProjectDownloadCropSessionRequest,
    DownloadCropDownloadRequest,
    DownloadCropDraftRequest,
    DownloadCropFeedbackRequest,
    DownloadCropFinalizeRequest,
    DownloadCropLoadFromDirRequest,
    DownloadCropSaveDirRequest,
    DownloadCropSaveRequest,
    LinkProjectDownloadCropSessionRequest,
    SuggestSectionRequest,
    SuggestSectionsAsyncRequest,
    UpdateDownloadSeriesLinkRequest,
)
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/workflows/download-crop", tags=["download-crop"])


@router.get("/sessions", response_model=ApiResponse)
def list_sessions(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    """List all download-crop sessions sorted by updated_at (newest first)."""
    return ApiResponse(data=container.download_crop_service.list_sessions())


@router.get("/project-sessions", response_model=ApiResponse)
def list_project_sessions(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.download_crop_service.list_project_sessions())


@router.post("/session", response_model=ApiResponse)
def create_session(
    payload: CreateDownloadCropSessionRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.download_crop_service.create_session(payload.launch_origin))


@router.post("/project-sessions", response_model=ApiResponse)
def create_project_session(
    payload: CreateProjectDownloadCropSessionRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(
        data=container.download_crop_service.create_project_session(
            payload.launch_origin,
            source_dir=payload.source_dir,
            save_dir=payload.save_dir,
        )
    )


@router.get("/series", response_model=ApiResponse)
def list_series(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.download_series_service.list_series())


@router.post("/series", response_model=ApiResponse)
def create_series(
    payload: CreateDownloadSeriesRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(
        data=container.download_series_service.create_series(payload.name, payload.source_url)
    )


@router.get("/series/{series_id}", response_model=ApiResponse)
def get_series(
    series_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.download_series_service.get_series(series_id))


@router.post("/series/{series_id}/touch", response_model=ApiResponse)
def touch_series(
    series_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    """Bump last_accessed_at để series này lên đầu MRU."""
    return ApiResponse(data=container.download_series_service.touch_series(series_id))


@router.get("/series/{series_id}/chapters", response_model=ApiResponse)
def list_series_chapters(
    series_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.download_series_service.list_chapters(series_id))


@router.post("/series/{series_id}/link", response_model=ApiResponse)
def update_series_link(
    series_id: str,
    payload: UpdateDownloadSeriesLinkRequest,
    SuggestSectionRequest,
    SuggestSectionsAsyncRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(
        data=container.download_series_service.update_series_link(series_id, payload.source_url)
    )


@router.delete("/series/{series_id}", response_model=ApiResponse)
def delete_series(
    series_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.download_series_service.delete_series(series_id))


@router.get("/{session_id}", response_model=ApiResponse)
def get_session(
    session_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.download_crop_service.get_session(session_id))


@router.post("/{session_id}/load-from-dir", response_model=ApiResponse)
def load_from_directory(
    session_id: str,
    payload: DownloadCropLoadFromDirRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.load_images_from_directory(
        session_id,
        source_dir=payload.source_dir,
        append=payload.append,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/download", response_model=ApiResponse)
def start_download(
    session_id: str,
    payload: DownloadCropDownloadRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.start_download(
        session_id,
        source_url=payload.source_url,
        series_id=payload.series_id,
        auto_next=payload.auto_next,
        headless=payload.headless,
        allow_url_increment=payload.allow_url_increment,
        browser_cookie_header=payload.browser_cookie_header,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/suggest", response_model=ApiResponse)
def suggest_crop(
    session_id: str,
    tier: str = Query("balanced", description="Tier: fast, balanced, best"),
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.suggest_crop(session_id, tier=tier)
    return ApiResponse(data=data)


@router.post("/{session_id}/suggest-section", response_model=ApiResponse)
def suggest_section(
    session_id: str,
    payload: SuggestSectionRequest,
    SuggestSectionsAsyncRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.suggest_section(
        session_id,
        index=payload.index,
        y0=payload.y0,
        y1=payload.y1,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/suggest-sections-async", response_model=ApiResponse)
def suggest_sections_async(
    session_id: str,
    payload: SuggestSectionsAsyncRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    """Kich hoat background task AI Vision cho danh sach khuc dai, ket qua gui qua SSE."""
    sections_data = payload.sections if hasattr(payload, "sections") else []
    data = container.download_crop_service.suggest_sections_async(
        session_id,
        sections=sections_data,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/feedback", response_model=ApiResponse)
def record_feedback(
    session_id: str,
    payload: DownloadCropFeedbackRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.record_feedback(
        session_id,
        ai_excluded=payload.ai_excluded,
        user_excluded=payload.user_excluded,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/crop/save", response_model=ApiResponse)
def save_crops(
    session_id: str,
    payload: DownloadCropSaveRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.save_crops(
        session_id,
        cuts=payload.cuts,
        excluded_sections=payload.excluded_sections,
        blur_areas=[item.model_dump() for item in payload.blur_areas],
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/crop/save-dir", response_model=ApiResponse)
def save_crop_dir(
    session_id: str,
    payload: DownloadCropSaveDirRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.set_session_save_dir(
        session_id,
        save_dir=payload.save_dir,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/project-link", response_model=ApiResponse)
def link_project_session(
    session_id: str,
    payload: LinkProjectDownloadCropSessionRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.link_session_to_current_project(
        session_id,
        save_dir=payload.save_dir,
        session_name=payload.session_name,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/crop/draft", response_model=ApiResponse)
def save_crop_draft(
    session_id: str,
    payload: DownloadCropDraftRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.save_crop_draft(
        session_id,
        cuts=payload.cuts,
        excluded_sections=payload.excluded_sections,
        blur_areas=[item.model_dump() for item in payload.blur_areas],
        blur_radius=payload.blur_radius,
        preview_zoom=payload.preview_zoom,
        step=payload.step,
        finalize_mode=payload.finalize_mode,
        save_dir=payload.save_dir,
        project_name=payload.project_name,
        project_path=payload.project_path,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/finalize", response_model=ApiResponse)
def finalize(
    session_id: str,
    payload: DownloadCropFinalizeRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.finalize(
        session_id,
        target_mode=payload.target_mode,
        save_dir=payload.save_dir,
        project_name=payload.project_name,
        project_path=payload.project_path,
        story_id=payload.story_id,
    )
    return ApiResponse(data=data)
