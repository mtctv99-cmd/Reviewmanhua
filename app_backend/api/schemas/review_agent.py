from typing import Any

from pydantic import BaseModel, Field, model_validator

from app_backend.services.review_agent.contracts import ReviewAgentRunConfig, ReviewMode


class ReviewAgentRunRequest(BaseModel):
    project_id: str = "current"
    story_id: str | None = None
    mode: ReviewMode = "engaging"
    frame_start: int = Field(default=1, ge=1)
    frame_end: int | None = Field(default=None, ge=1)
    auto_render: bool = False
    write_policy: str = "draft_only"
    model_overrides: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_frame_range(self) -> "ReviewAgentRunRequest":
        if self.frame_end is not None and self.frame_end < self.frame_start:
            raise ValueError("frame_end phải lớn hơn hoặc bằng frame_start.")
        return self

    def to_config(self) -> ReviewAgentRunConfig:
        return ReviewAgentRunConfig.from_dict(self.model_dump())


class ReviewCharacterPatchRequest(BaseModel):
    story_id: str | None = None
    canonical_name: str | None = None
    aliases: list[str] | None = None
    role: str | None = None
    appearance_summary: str | None = None
    relationship_notes: str | None = None
    user_confirmed: bool | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class ReviewAgentCriticRunRequest(BaseModel):
    run_id: str


class ReviewScriptPatchRequest(BaseModel):
    run_id: str
    text_tts: str | None = None
    status: str | None = None
    user_edited: bool = False


class ReviewSceneRewriteRequest(BaseModel):
    run_id: str
    scene_id: str


class ReviewAgentRenderRequest(BaseModel):
    run_id: str
    options: dict[str, Any] = Field(default_factory=dict)


class ReviewAgentYoutubePackageRequest(BaseModel):
    run_id: str
    output_dir: str | None = None


class ReviewAgentApplyRequest(BaseModel):
    run_id: str
    segment_ids: list[str] | None = None
    overwrite_user_edited: bool = False


class HybridPipelineRequest(BaseModel):
    """Request schema for hybrid pipeline batch text generation."""

    project_id: str = "current"
    story_id: str | None = None
    frame_start: int = Field(default=1, ge=1)
    frame_end: int | None = Field(default=None, ge=1)
    write_policy: str = "apply_to_frames"
    frames: list[dict[str, Any]] = Field(default_factory=list)
    story_context: dict[str, Any] = Field(default_factory=dict)
    batch_size: int = Field(default=8, ge=1, le=16)
    enable_batch_writer: bool = True
    enable_post_processing: bool = True
    enable_validation: bool = True
    max_repair_attempts: int = Field(default=1, ge=0, le=3)

    @model_validator(mode="after")
    def validate_frame_range(self) -> "HybridPipelineRequest":
        if self.frame_end is not None and self.frame_end < self.frame_start:
            raise ValueError("frame_end phải lớn hơn hoặc bằng frame_start.")
        if self.write_policy not in {"apply_to_frames", "draft_only"}:
            raise ValueError("write_policy phải là apply_to_frames hoặc draft_only.")
        return self
