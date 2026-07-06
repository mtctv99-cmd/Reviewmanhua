"""Crop editor routes — crop operations, suggest, finalize."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.download_crop import (
    DownloadCropDraftRequest,
    DownloadCropFeedbackRequest,
    DownloadCropFinalizeRequest,
    DownloadCropSaveDirRequest,
    DownloadCropSaveRequest,
    LinkProjectDownloadCropSessionRequest,
)
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/workflows/download-crop", tags=["download-crop"])


@router.get("/{session_id}", response_model=ApiResponse)
def get_session(session_id: str, container: ServiceContainer = Depends(get_container)) -> ApiResponse:
    return ApiResponse(data=container.image_workflow_service.get_session(session_id))


@router.post("/{session_id}/suggest", response_model=ApiResponse)
def suggest_crop(
    session_id: str, tier: str = Query("balanced"),
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.image_workflow_service.suggest_crop(session_id, tier=tier)
    return ApiResponse(data=data)


@router.post("/{session_id}/feedback", response_model=ApiResponse)
def record_feedback(
    session_id: str, payload: DownloadCropFeedbackRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.image_workflow_service.record_feedback(
        session_id, ai_excluded=payload.ai_excluded, user_excluded=payload.user_excluded,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/crop/save", response_model=ApiResponse)
def save_crops(
    session_id: str, payload: DownloadCropSaveRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.image_workflow_service.save_crops(
        session_id, cuts=payload.cuts,
        excluded_sections=payload.excluded_sections,
        excluded_ranges=payload.excluded_ranges,
        blur_areas=[item.model_dump() for item in payload.blur_areas],
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/crop/save-dir", response_model=ApiResponse)
def save_crop_dir(
    session_id: str, payload: DownloadCropSaveDirRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.image_workflow_service.set_session_save_dir(
        session_id, save_dir=payload.save_dir,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/project-link", response_model=ApiResponse)
def link_project_session(
    session_id: str, payload: LinkProjectDownloadCropSessionRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.image_workflow_service.link_session_to_current_project(
        session_id, save_dir=payload.save_dir, session_name=payload.session_name,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/crop/draft", response_model=ApiResponse)
def save_crop_draft(
    session_id: str, payload: DownloadCropDraftRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.image_workflow_service.save_crop_draft(
        session_id, cuts=payload.cuts,
        excluded_sections=payload.excluded_sections,
        excluded_ranges=payload.excluded_ranges,
        blur_areas=[item.model_dump() for item in payload.blur_areas],
        blur_radius=payload.blur_radius, preview_zoom=payload.preview_zoom,
        step=payload.step, finalize_mode=payload.finalize_mode,
        save_dir=payload.save_dir, project_name=payload.project_name,
        project_path=payload.project_path,
    )
    return ApiResponse(data=data)


@router.post("/{session_id}/finalize", response_model=ApiResponse)
def finalize(
    session_id: str, payload: DownloadCropFinalizeRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = container.image_workflow_service.finalize(
        session_id, target_mode=payload.target_mode, save_dir=payload.save_dir,
        project_name=payload.project_name, project_path=payload.project_path,
        story_id=payload.story_id,
    )
    return ApiResponse(data=data)
