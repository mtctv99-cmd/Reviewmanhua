from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse

from app_backend.api.deps import get_container
from app_backend.bootstrap import CONFIG
from app_backend.services.image_optimizer import get_image_optimizer
from app_backend.services.service_container import ServiceContainer
from app_backend.utils.media_path_resolver import (
    normalize_media_path,
    project_media_allowed_roots,
    resolve_media_path,
)

router = APIRouter(tags=["assets"])

_allowed_roots_cache: dict[str, tuple[list[Path], float]] = {}
_ALLOWED_ROOTS_CACHE_TTL = 5.0


def _normalize_unicode_path(s: str) -> str:
    """Chuẩn hóa Unicode (NFC) — tránh lệch tên file so với URL trên Windows."""
    return normalize_media_path(s)


def _roots_from_referenced_media_paths(container: ServiceContainer) -> list[Path]:
    """
    Mỗi đường dẫn tuyệt đối trong image/video_reup → thêm thư mục cha (và ông) làm root.

    Cần khi file .mk nằm trong workspace (vd. MK Studio v1) nhưng ảnh vẫn ở OneDrive
    hoặc ổ đĩa khác — lúc đó proj_dir không bao phủ được đường dẫn media.
    """
    roots: list[Path] = []
    try:
        rows = container.project_service.manager.get_project_data()
    except Exception:
        return roots
    for row in rows[:100]:
        if not row:
            continue
        for idx in (0, 1):
            if len(row) <= idx:
                continue
            p = row[idx]
            if not p or not isinstance(p, str):
                continue
            s = _normalize_unicode_path(p.strip())
            if not s:
                continue
            path = Path(s)
            if not path.is_absolute():
                continue
            try:
                resolved = path.resolve(strict=False)
                parent = resolved.parent
                roots.append(parent)
                gp = parent.parent
                if gp != parent:
                    roots.append(gp)
            except OSError:
                continue
    return roots


def _roots_from_download_crop_sessions(container: ServiceContainer) -> list[Path]:
    """
    Cho phép phục vụ ảnh đã được tham chiếu bởi session download-crop, kể cả khi
    session được tạo ở bản workspace khác (vd. bản review trên ổ G:).
    """
    roots: list[Path] = []
    service = getattr(container, "image_workflow_service", None)
    base_dir = getattr(service, "_base_dir", None)
    if base_dir is None:
        return roots

    try:
        session_root = Path(base_dir)
        if not session_root.exists():
            return roots
        session_files = session_root.glob("*/session.json")
    except OSError:
        return roots

    for session_file in session_files:
        try:
            payload = json.loads(session_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue

        for key in ("download_dir", "cropped_dir"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                roots.append(Path(_normalize_unicode_path(value.strip())))

        for key in ("downloaded_files", "cropped_files"):
            items = payload.get(key)
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                raw_path = item.get("path")
                if isinstance(raw_path, str) and raw_path.strip():
                    roots.append(Path(_normalize_unicode_path(raw_path.strip())).parent)

    return roots


def _allowed_roots(container: ServiceContainer) -> list[Path]:
    cache_key = container.project_service.manager.file_path or "__no_project__"
    now = time.monotonic()
    cached = _allowed_roots_cache.get(cache_key)
    if cached is not None:
        roots, ts = cached
        if now - ts < _ALLOWED_ROOTS_CACHE_TTL:
            return roots

    roots: list[Path] = []
    current = container.project_service.manager.file_path
    roots.extend(
        project_media_allowed_roots(
            project_file=current,
            workspace_root=CONFIG.workspace_root.resolve(),
        )
    )
    roots.extend(_roots_from_referenced_media_paths(container))
    roots.extend(_roots_from_download_crop_sessions(container))
    seen: set[str] = set()
    out: list[Path] = []
    for r in roots:
        try:
            key = str(r.resolve(strict=False))
        except OSError:
            continue
        if key not in seen:
            seen.add(key)
            out.append(r)

    _allowed_roots_cache[cache_key] = (out, now)
    return out


def _is_path_under_roots(resolved: Path, roots: list[Path]) -> bool:
    resolved = resolved.resolve(strict=False)
    for root in roots:
        root_r = root.resolve()
        try:
            resolved.relative_to(root_r)
            return True
        except ValueError:
            continue
    return False


def _get_draft_frame_if_exists(existing: Path, container: ServiceContainer) -> Path | None:
    if existing.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
        return None
    project_fp = container.project_service.manager.file_path
    if not project_fp:
        return None
    try:
        from app_backend.services.ffmpeg_builder import (
            get_static_frame_path,
            render_static_720p_frame,
        )

        project_root = Path(project_fp).resolve().parent
        draft_frame = get_static_frame_path(existing, project_root)
        if draft_frame.exists():
            return draft_frame

        # Render static 720p draft frame on-demand (takes ~15ms) if background task has not reached it yet
        render_static_720p_frame(existing, draft_frame)
        if draft_frame.exists():
            return draft_frame
    except Exception:
        pass
    return None


def _resolve_asset_file(raw: str, container: ServiceContainer) -> Path | None:
    roots = _allowed_roots(container)
    project_fp = container.project_service.manager.file_path
    existing = resolve_media_path(
        raw,
        project_file=project_fp,
        workspace_root=CONFIG.workspace_root,
        extra_roots=roots,
    )
    if existing is None:
        return None
    try:
        check = existing.resolve(strict=False)
    except OSError:
        return None
    if not _is_path_under_roots(check, roots):
        return None
    return existing


def _get_best_format(accept_header: str) -> str:
    """
    Determine best image format based on Accept header.

    Returns 'webp' if supported, else 'jpeg' for maximum compatibility.
    """
    accept = accept_header.lower() if accept_header else ""
    # WebP has good support, use it if available
    if "image/webp" in accept:
        return "webp"
    # Default to JPEG for compatibility
    return "jpeg"


@router.get("/assets/preview/{file_path:path}")
def get_preview_image(
    file_path: str,
    width: int = Query(800, ge=100, le=2000),
    request: Request = None,
    container: ServiceContainer = Depends(get_container),
):
    """
    Serve optimized preview image with resizing and format negotiation.

    - Detects browser support for WebP (smaller files)
    - Falls back to JPEG for compatibility
    - Default width=800 for editor preview, adjustable with ?width=200 for thumbnail
    - Files cached with long TTL
    - Supports responsive images via srcSet
    """
    raw = _normalize_unicode_path(unquote(file_path.strip()))
    if not raw or raw.endswith("..") or "/.." in raw.replace("\\", "/"):
        raise HTTPException(status_code=404, detail="asset_not_found")

    optimizer = get_image_optimizer()

    # Determine best format based on browser capabilities
    accept_header = request.headers.get("accept", "") if request else ""
    best_format = _get_best_format(accept_header)

    existing = _resolve_asset_file(raw, container)
    if existing is not None:
        raw_requested = bool(request and request.query_params.get("raw"))
        target_file = existing
        if not raw_requested:
            draft_frame = _get_draft_frame_if_exists(existing, container)
            if draft_frame is not None:
                target_file = draft_frame

        optimized = optimizer.get_optimized_image(str(target_file), width=width, format=best_format)
        if optimized is not None:
            return FileResponse(
                optimized,
                headers={"Cache-Control": "public, max-age=2592000, immutable"},
            )

        return FileResponse(
            target_file,
            headers={"Cache-Control": "public, max-age=2592000, immutable"},
        )

    raise HTTPException(status_code=404, detail="asset_not_found")


@router.get("/assets/{file_path:path}")
def get_asset(
    file_path: str,
    request: Request,
    container: ServiceContainer = Depends(get_container),
):
    """
    Phục vụ file media trong phạm vi an toàn (luôn dùng original cache):
    - Dưới MK_STUDIO_WORKSPACE_ROOT
    - Dưới thư mục project / thư mục cha của project
    - Dưới thư mục của mọi đường dẫn tuyệt đối đã ghi trong image/video_reup của project

    Không phục vụ đường dẫn nằm ngoài các vùng trên.

    Lưu ý: Endpoint này KHÔNG tối ưu hóa ảnh (dùng original, tránh timeout).
           Dùng /optimized-image?file_path=... nếu cần ảnh tối ưu.
    """
    raw = _normalize_unicode_path(unquote(file_path.strip()))
    if not raw or raw.endswith("..") or "/.." in raw.replace("\\", "/"):
        raise HTTPException(status_code=404, detail="asset_not_found")

    existing = _resolve_asset_file(raw, container)
    if existing is not None:
        raw_requested = bool(request and request.query_params.get("raw"))
        if not raw_requested:
            draft_frame = _get_draft_frame_if_exists(existing, container)
            if draft_frame is not None:
                return FileResponse(
                    draft_frame,
                    headers={"Cache-Control": "no-cache, must-revalidate"},
                )

        # File gốc chưa có draft: cache ngắn (5s) để khi background render xong sẽ tự đổi sang draft frame 720p
        return FileResponse(
            existing,
            headers={"Cache-Control": "public, max-age=5"},
        )

    raise HTTPException(status_code=404, detail="asset_not_found")
