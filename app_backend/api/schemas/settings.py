from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class AgentModelMapping(BaseModel):
    main_model: str = ""
    crop_model: str = ""


class MemoryRagSettings(BaseModel):
    top_k: int = 5


class NarrationStagePoolSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = ""
    provider: str = ""
    pool_key: str = ""
    profile: str = ""


class NarrationPipelineSettings(BaseModel):
    model_config = ConfigDict(extra="allow")

    executor: str = "serial_stage_pools"
    frame_concurrency: int = 1
    browser_visible: bool = False
    stage_pools: dict[str, NarrationStagePoolSettings] = Field(default_factory=dict)


class SaveAISettingsRequest(BaseModel):
    provider_name: str = ""
    base_url: str = ""
    api_key: str = ""
    transport_override: str = ""
    preset: str = "agent"
    auto_fallback: bool = True
    fallback_model: str = ""
    reviewer_max_chars: Optional[int] = 180
    memory_rag: MemoryRagSettings = Field(default_factory=MemoryRagSettings)
    narration_pipeline: NarrationPipelineSettings = Field(
        default_factory=NarrationPipelineSettings
    )
    models: AgentModelMapping = Field(default_factory=AgentModelMapping)


class LoadAIModelsRequest(BaseModel):
    base_url: str = ""
    api_key: str = ""
    transport_override: str = ""


class TestAISettingsRequest(SaveAISettingsRequest):
    __test__ = False


class SaveVbeeTtsRequest(BaseModel):
    """API key Vbee. url tùy chọn; không gửi = giữ url cũ trong settings."""

    url: Optional[str] = None
    api_key: str = ""


class SaveTtsToolDefaultsRequest(BaseModel):
    """Mặc định cho công cụ TTS / render (engine, giọng, phạm vi đọc)."""

    engine: str = "edge"
    voice_id: str = ""
    mode: str = "per_frame"
    f5_model_dir: Optional[str] = None
    f5_ref_audio_path: Optional[str] = None
    f5_ref_text: Optional[str] = None


class SaveRenderToolDefaultsRequest(BaseModel):
    """Logo và tùy chọn render video (lưu global settings.json)."""

    logo_enabled: bool = False
    logo_file_path: str = ""
    logo_position: str = "br"
    logo_margin_px: int = 16
    logo_max_width_pct: float = 12.0
    frame_silence_seconds: float = 0.35
    auto_zoom_enabled: bool = True
