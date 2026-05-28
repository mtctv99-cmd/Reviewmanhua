from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

ReviewMode = Literal["quick", "engaging", "detailed"]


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
