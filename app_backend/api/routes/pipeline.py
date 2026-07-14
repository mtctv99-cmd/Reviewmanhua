import asyncio

from fastapi import APIRouter, Depends

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.projects import (
    PipelineRenderFullRequest,
    PipelineRenderVideoRequest,
    PipelineRunBatchRequest,
    PipelineRunFrameRequest,
)
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/pipeline", tags=["pipeline"])


def _find_continue_review_start_index(container: ServiceContainer) -> int | None:
    """Find the first frame that has an image but no text (empty narration).

    Mirrors ``ProjectService._row_to_frame``'s display logic: a frame counts
    as "already has text" when either ``text_reup`` (column 2, user-edited)
    OR the persisted ``pipeline_state.narration_text`` is non-empty. This
    matters now that the streaming pipeline writes narration into
    ``pipeline_state`` rather than column 2 — without this check, continue
    review would re-process frames the AI already finished but the user
    hasn't manually touched.
    """
    rows = container.project_service.manager.get_project_data()
    for row_index, row in enumerate(rows):
        image_path = str(row[0] if len(row) > 0 else "").strip()
        text_value = str(row[2] if len(row) > 2 else "").strip()
        if not image_path:
            continue
        if text_value:
            continue
        pipeline_state = container.project_service.manager.get_frame_pipeline_state_by_row(
            row_index
        )
        narration = ""
        if isinstance(pipeline_state, dict):
            narration = str(
                pipeline_state.get("narration_text") or pipeline_state.get("caption") or ""
            ).strip()
        if narration:
            continue
        return row_index
    return None


def _get_error_frames(container: ServiceContainer) -> list[int]:
    """Get frame indices where pipeline state is 'failed'."""
    rows = container.project_service.manager.get_project_data()
    results: list[int] = []
    for row_index in range(len(rows)):
        frame_state = container.project_service.manager.get_frame_pipeline_state_by_row(row_index)
        if (
            isinstance(frame_state, dict)
            and str(frame_state.get("status") or "").strip() == "failed"
        ):
            results.append(row_index)
    return results


@router.post("/run-frame", response_model=ApiResponse)
async def run_frame(
    payload: PipelineRunFrameRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    if not payload.dry_run:
        await asyncio.to_thread(container.narration_pipeline_service.validate_ai_runtime_ready)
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
        computed = _find_continue_review_start_index(container)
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
        await asyncio.to_thread(container.narration_pipeline_service.validate_ai_runtime_ready)

    job = await container.job_manager.enqueue_pipeline_batch(
        force=effective_force,
        dry_run=payload.dry_run,
        start_frame_index=start_frame,
    )
    return ApiResponse(data=job.to_dict())


@router.post("/render-video", response_model=ApiResponse)
async def render_video(
    payload: PipelineRenderVideoRequest = PipelineRenderVideoRequest(),
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    profile_dict = payload.profile.model_dump() if payload.profile is not None else None
    job = await container.job_manager.enqueue_render_video(
        profile=profile_dict,
        force_tts=bool(payload.force_tts),
    )
    return ApiResponse(data=job.to_dict())


@router.post("/render-full", response_model=ApiResponse)
async def render_full(
    payload: PipelineRenderFullRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    profile_dict = payload.profile.model_dump() if payload.profile is not None else None
    job = await container.job_manager.enqueue_render_full(
        force_text=bool(payload.force_text),
        force_tts=bool(payload.force_tts),
        start_frame_index=payload.start_frame_index,
        profile=profile_dict,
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


@router.get("/error-frames", response_model=ApiResponse)
def get_error_frames(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    error_frames = _get_error_frames(container)
    return ApiResponse(data={"error_frames": error_frames, "total": len(error_frames)})


@router.post("/retry-failed", response_model=ApiResponse)
async def retry_failed(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    error_frames = _get_error_frames(container)
    if not error_frames:
        return ApiResponse(data={"retried": 0, "message": "Không có khung lỗi nào."})
    first_failed = min(error_frames)
    job = await container.job_manager.enqueue_pipeline_batch(
        force=False,
        dry_run=False,
        start_frame_index=first_failed,
    )
    return ApiResponse(
        data={
            "retried": len(error_frames),
            "first_failed_index": first_failed,
            "job_id": job.id,
        }
    )
