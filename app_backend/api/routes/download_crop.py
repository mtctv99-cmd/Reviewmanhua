from fastapi import APIRouter, Depends

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.download_crop import (
    CreateDownloadCropSessionRequest,
    DownloadCropDraftRequest,
    DownloadCropDownloadRequest,
    DownloadCropFinalizeRequest,
    DownloadCropLoadFromDirRequest,
    DownloadCropSaveRequest,
)
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/workflows/download-crop", tags=["download-crop"])


@router.post("/session", response_model=ApiResponse)
def create_session(
    payload: CreateDownloadCropSessionRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.download_crop_service.create_session(payload.launch_origin))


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
        auto_next=payload.auto_next,
        headless=payload.headless,
        allow_url_increment=payload.allow_url_increment,
        advanced_mode=payload.advanced_mode,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/suggest", response_model=ApiResponse)
def suggest_crop(
    session_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.download_crop_service.suggest_crop(session_id)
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
    )
    return ApiResponse(data=data)
