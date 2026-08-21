from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class AgentModelMapping(BaseModel):
    main_model: str = ""
    crop_model: str = ""


class MemoryRagSettings(BaseModel):
    top_k: int = 24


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


class ProviderConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str = ""
    name: str = ""
    base_url: str = ""
    api_key: str = ""
    transport_override: str = ""


class CallProfileSettings(BaseModel):
    """One narration call site (scene_plan/vision/writer/critic/repair).

    ``model`` empty = use the runtime main_model fallback (resolved at
    adapter level). Extra fields are tolerated for forward-compat so
    older renderers can keep posting fields the schema does not name.
    """

    model_config = ConfigDict(extra="allow")

    backend: str = "provider"
    provider_id: str = ""
    provider_name: str = ""
    model: str = ""
    temperature: float = 0.0
    max_tokens: int = 120000
    fallback: List[str] = Field(default_factory=list)
    fallback_providers: List[str] = Field(default_factory=list)
    fallback_models: List[str] = Field(default_factory=list)


class NarrationEngineV3Settings(BaseModel):
    """Block stored at ``ai/settings_json.narration_engine_v3``.

    Only ``call_profiles`` is exposed via the modal today; the other
    knobs (critic_threshold/rounds, RAG, vision_images_per_call) keep
    their existing defaults and are tolerated as extra so the renderer
    can round-trip without dropping data.
    """

    model_config = ConfigDict(extra="allow")

    executor: str = ""
    critic_threshold: float = 7.0
    critic_rounds: int = 3
    vision_images_per_call: int = 5
    rag: dict = Field(default_factory=dict)
    call_profiles: Dict[str, CallProfileSettings] = Field(default_factory=dict)


class SaveAISettingsRequest(BaseModel):
    engine_mode: str = "copilot"
    provider_name: str = ""
    base_url: str = ""
    api_key: str = ""
    transport_override: str = ""
    preset: str = "agent"
    auto_fallback: bool = True
    fallback_model: str = ""
    reviewer_max_chars: Optional[int] = 180
    providers: List[ProviderConfig] = Field(default_factory=list)
    memory_rag: MemoryRagSettings = Field(default_factory=MemoryRagSettings)
    narration_pipeline: NarrationPipelineSettings = Field(default_factory=NarrationPipelineSettings)
    narration_engine_v3: Optional[NarrationEngineV3Settings] = None
    models: AgentModelMapping = Field(default_factory=AgentModelMapping)
    copilot_accounts: Optional[List[CopilotAccountInput]] = None


class TestProviderRequest(BaseModel):
    id: str = ""
    name: str = ""
    base_url: str = ""
    api_key: str = ""
    transport_override: str = ""
    model: str = ""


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

    engine: str = "omnivoice"
    voice_id: str = ""
    mode: str = "per_frame"
    ref_audio_path: Optional[str] = None
    ref_text: Optional[str] = None
    omnivoice_num_step: Optional[int] = None
    omnivoice_guidance_scale: Optional[float] = None


class SaveRenderToolDefaultsRequest(BaseModel):
    """Logo và tùy chọn render video (lưu global settings.json)."""

    logo_enabled: bool = False
    logo_file_path: str = ""
    logo_position: str = "br"
    logo_margin_px: int = 16
    logo_max_width_pct: float = 12.0
    frame_silence_seconds: float = 0.35
    auto_zoom_enabled: bool = True


class CopilotAccountInput(BaseModel):
    """One Copilot account that the streaming pipeline can rotate through.

    Email/password are optional. When omitted, the pool will pop a visible
    browser for the user to log in interactively and reuse the cookie
    afterwards. ``id`` is a stable handle the renderer keeps across edits;
    ``label`` is a human-readable hint shown in the UI list.
    """

    id: str = Field(..., min_length=1)
    label: str = ""
    email: str = ""
    password: str = ""


class SaveCopilotAccountsRequest(BaseModel):
    accounts: List[CopilotAccountInput] = Field(default_factory=list)
