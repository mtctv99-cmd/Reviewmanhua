from typing import Any

from pydantic import BaseModel, Field

from app_backend.api.schemas.render_profile import RenderProfile


class OpenProjectRequest(BaseModel):
    path: str


class CreateProjectRequest(BaseModel):
    name: str
    path: str
    """Gắn dự án mới với story arc (UUID trong bảng stories). Rỗng = không bind ngay."""
    story_id: str | None = None


class UpdateCurrentProjectStoryRequest(BaseModel):
    story_id: str = Field(..., min_length=1)


class SaveProjectRequest(BaseModel):
    path: str | None = None


class CloseProjectRequest(BaseModel):
    save_changes: bool = False


class ImportMediaRequest(BaseModel):
    file_paths: list[str]
    append_mode: bool = True
    is_reup_target: bool = False


class ImportTextRequest(BaseModel):
    file_path: str
    append_mode: bool = True


class RenderZoomPoint(BaseModel):
    """Điểm neo zoom khi render (0–1 theo trục ảnh, góc trên-trái = 0,0)."""

    center_x: float = Field(ge=0.0, le=1.0)
    center_y: float = Field(ge=0.0, le=1.0)


class UpdateFrameRequest(BaseModel):
    image: str | None = None
    video_reup: str | None = None
    text: str | None = None
    text_export: str | None = None
    zin: Any = None
    render_zoom: RenderZoomPoint | None = None


class InsertFrameRequest(BaseModel):
    insert_at: int = Field(..., ge=0)


class ReorderFramesRequest(BaseModel):
    from_index: int = Field(..., ge=0)
    to_index: int = Field(..., ge=0)


class PipelineRunFrameRequest(BaseModel):
    frame_index: int = Field(..., ge=0)
    force: bool = False
    dry_run: bool = False


class PipelineRunBatchRequest(BaseModel):
    force: bool = False
    dry_run: bool = False
    continue_review: bool = False
    start_frame_index: int | None = None


class PipelineRenderVideoRequest(BaseModel):
    profile: RenderProfile | None = None
    force_tts: bool = False


class PipelineRenderFullRequest(BaseModel):
    force_text: bool = False
    force_tts: bool = False
    start_frame_index: int | None = None
    profile: RenderProfile | None = None


class RunToolRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


class UpdateProjectContextSettingsRequest(BaseModel):
    session_window_size: int = Field(..., ge=1, le=20)
