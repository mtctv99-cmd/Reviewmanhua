"""Review Agent API routes — powered by Narrator Agent under the hood."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.review_agent import ReviewAgentRunRequest
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/review-agent", tags=["review-agent"])


@router.get("/state", response_model=ApiResponse)
def get_review_agent_state(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(
        data={
            "status": "ready",
            "projectLoaded": bool(
                container.project_service.get_current_project_summary().get("has_project")
            ),
            "capabilities": {
                "scene_planning": True,
                "script_writing": True,
                "quality_critic": True,
                "tts_formatting": True,
            },
        }
    )


@router.post("/run", response_model=ApiResponse)
async def run_review_agent(
    payload: ReviewAgentRunRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    data = payload.model_dump()
    result = await container.narrator_agent_service.run_narrator_agent(data)
    return ApiResponse(data=result)
