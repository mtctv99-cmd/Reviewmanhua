from datetime import datetime, timezone

from fastapi import APIRouter

from app_backend.api.schemas.common import ApiResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=ApiResponse)
def get_health() -> ApiResponse:
    return ApiResponse(
        data={
            "status": "ok",
            "service": "mk-studio-backend",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )
