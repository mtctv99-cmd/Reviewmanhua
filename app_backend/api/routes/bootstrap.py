from fastapi import APIRouter, Depends

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.bootstrap import CONFIG
from app_backend.services.service_container import ServiceContainer

router = APIRouter(tags=["bootstrap"])


@router.get("/bootstrap", response_model=ApiResponse)
def get_bootstrap(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    project = container.project_service.get_current_project_summary()
    return ApiResponse(
        data={
            "app": {
                "name": "MK Studio",
                "backend_version": "0.1.0",
                "workspace_root": str(CONFIG.workspace_root),
            },
            "backend": {
                "host": CONFIG.host,
                "port": CONFIG.port,
            },
            "project": project,
            "tools": container.project_service.get_tool_catalog(),
            "capabilities_endpoint": "/system/capabilities",
        }
    )
