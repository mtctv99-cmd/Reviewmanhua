from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pathlib import Path
import os
from typing import Optional

from app_backend.api.deps import get_container
from app_backend.services.service_container import ServiceContainer

router = APIRouter(tags=["assets"])

@router.get("/assets/{file_path:path}")
async def get_asset(
    file_path: str,
    container: ServiceContainer = Depends(get_container),
):
    """
    Phục vụ các file media của project. 
    Thứ tự ưu tiên:
    1. Nếu là đường dẫn tuyệt đối và tồn tại -> trả về.
    2. Nếu tồn tại trong thư mục project hiện tại -> trả về.
    """
    
    # 1. Kiểm tra nếu là đường dẫn tuyệt đối (Windows/Unix)
    potential_raw_path = Path(file_path)
    if potential_raw_path.is_absolute() and potential_raw_path.exists():
        return FileResponse(potential_raw_path)

    # 2. Kiểm tra trong thư mục project
    current_project_path = container.project_service.manager.file_path
    if current_project_path:
        project_dir = Path(current_project_path).parent
        project_asset_path = project_dir / file_path
        if project_asset_path.exists():
            return FileResponse(project_asset_path)

    # 3. Fallback: Nếu frontend gửi đường dẫn chứa ổ đĩa nhưng bị FastAPI parse sai (ví dụ: D/MK...)
    # Thử sửa lỗi parse ổ đĩa Windows (biến 'D/path' thành 'D:/path')
    if len(file_path) >= 2 and file_path[1] == '/' and file_path[0].isalpha():
        win_path = file_path[0] + ":" + file_path[1:]
        win_potential = Path(win_path)
        if win_potential.exists():
            return FileResponse(win_potential)

    raise HTTPException(status_code=404, detail="asset_not_found")
