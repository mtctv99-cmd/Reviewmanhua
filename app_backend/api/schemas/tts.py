from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class TtsVoiceInfo(BaseModel):
    id: str
    name: str
    locale: str | None = None


class TtsEngineInfo(BaseModel):
    id: str
    name: str


class TtsOptionsResponse(BaseModel):
    engines: list[TtsEngineInfo]
    voices_by_engine: dict[str, list[TtsVoiceInfo]]


class RunTtsRequest(BaseModel):
    mode: Literal["all", "per_frame"] = Field(
        description="all: ghép text; per_frame: mỗi dòng một file"
    )
    engine: Literal["edge", "google", "vbee", "f5_vivoice", "omnivoice"] = "edge"
    voice_id: str = Field(
        description="Edge: ShortName; Google: mã ngôn ngữ; Vbee: mã giọng Ngọc Huyền; F5: ngoc_huyen"
    )
    f5_model_dir: str = ""
    f5_ref_audio_path: str = ""
    f5_ref_text: str = ""
    omnivoice_num_step: int | None = None
    omnivoice_guidance_scale: float | None = None
