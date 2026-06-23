from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class CreateDownloadCropSessionRequest(BaseModel):
    launch_origin: Literal["start_screen", "editor"] = "start_screen"


class CreateDownloadSeriesRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=512)
    source_url: str = Field(..., min_length=1)


class UpdateDownloadSeriesLinkRequest(BaseModel):
    source_url: str = Field(..., min_length=1)


class DownloadCropLoadFromDirRequest(BaseModel):
    source_dir: str = Field(..., min_length=1)
    append: bool = False


class CreateProjectDownloadCropSessionRequest(BaseModel):
    launch_origin: Literal["start_screen", "editor"] = "editor"
    source_dir: str = Field(..., min_length=1)
    save_dir: str = Field(..., min_length=1)


class DownloadCropDownloadRequest(BaseModel):
    source_url: str = Field(..., min_length=1)
    series_id: str | None = None
    auto_next: int = Field(default=0, ge=0, le=50)
    headless: bool = False
    allow_url_increment: bool = True
    # Dán chuỗi Cookie từ trình duyệt (sau khi đã tick Cloudflare trên Chrome) — áp dụng cho happymh.com
    browser_cookie_header: str | None = Field(default=None, max_length=16384)


class DownloadCropBlurArea(BaseModel):
    x: int = Field(..., ge=0)
    y: int = Field(..., ge=0)
    radius: int = Field(..., ge=1)


class DownloadCropSaveRequest(BaseModel):
    cuts: list[int] = Field(default_factory=list)
    excluded_sections: list[int] = Field(default_factory=list)
    blur_areas: list[DownloadCropBlurArea] = Field(default_factory=list)


class DownloadCropSaveDirRequest(BaseModel):
    save_dir: str = Field(..., min_length=1)


class LinkProjectDownloadCropSessionRequest(BaseModel):
    save_dir: str | None = None
    session_name: str | None = None


class DownloadCropDraftRequest(BaseModel):
    """Một slot nháp UI cắt (đường cắt, mờ, zoom, bước) — lưu trong session.json."""

    cuts: list[int] = Field(default_factory=list)
    excluded_sections: list[int] = Field(default_factory=list)
    blur_areas: list[DownloadCropBlurArea] = Field(default_factory=list)
    blur_radius: int = Field(default=80, ge=0, le=180)
    preview_zoom: float = Field(default=0.28, ge=0.1, le=2.5)
    step: Literal["crop", "finish"] = "crop"
    finalize_mode: (
        Literal[
            "append_current_project",
            "save_only",
            "create_project",
            "open_existing_project",
        ]
        | None
    ) = None
    save_dir: str | None = None
    project_name: str | None = None
    project_path: str | None = None


class DownloadCropFinalizeRequest(BaseModel):
    target_mode: Literal[
        "append_current_project",
        "save_only",
        "save_downloads_only",
        "create_project",
        "open_existing_project",
    ]
    save_dir: str | None = None
    project_name: str | None = None
    project_path: str | None = None
    story_id: str | None = None


class SuggestSectionRequest(BaseModel):
    index: int
    y0: int
    y1: int


class SuggestSectionsAsyncRequest(BaseModel):
    sections: list[dict]


class DownloadCropFeedbackRequest(BaseModel):
    """User feedback về AI suggestions để cải thiện model."""

    ai_excluded: list[int] = Field(default_factory=list, description="Sections mà AI gợi ý loại bỏ")
    user_excluded: list[int] = Field(
        default_factory=list, description="Sections mà user thực tế loại bỏ"
    )
