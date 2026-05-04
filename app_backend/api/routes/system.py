from fastapi import APIRouter, Depends

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/capabilities", response_model=ApiResponse)
def get_capabilities(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(data=container.system_capabilities.snapshot())
