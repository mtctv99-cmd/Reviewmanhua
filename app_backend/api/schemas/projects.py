from typing import Any

from pydantic import BaseModel, Field


class OpenProjectRequest(BaseModel):
    path: str


class CreateProjectRequest(BaseModel):
    name: str
    path: str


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


class UpdateFrameRequest(BaseModel):
    image: str | None = None
    video_reup: str | None = None
    text: str | None = None
    text_export: str | None = None
    zin: Any = None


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


class RunToolRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
