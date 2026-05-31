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
    engine: Literal["edge", "google", "vbee", "omnivoice"] = "omnivoice"
    voice_id: str = Field(
        description="Edge: ShortName; Google: mã ngôn ngữ; Vbee: mã giọng Ngọc Huyền; OmniVoice: ngoc_huyen"
    )
    ref_audio_path: str = ""
    ref_text: str = ""
    omnivoice_num_step: int | None = None
    omnivoice_guidance_scale: float | None = None
