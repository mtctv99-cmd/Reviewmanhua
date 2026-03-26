from pydantic import BaseModel, Field


class AgentModelMapping(BaseModel):
    vision_facts: str = ""
    text_filter_translate: str = ""
    narrator: str = ""
    chapter_writer: str = ""
    embedding: str = ""
    crop_agent: str = ""


class SaveAISettingsRequest(BaseModel):
    provider_name: str = ""
    base_url: str = ""
    api_key: str = ""
    preset: str = "balanced"
    auto_fallback: bool = True
    fallback_model: str = ""
    models: AgentModelMapping = Field(default_factory=AgentModelMapping)


class LoadAIModelsRequest(BaseModel):
    base_url: str = ""
    api_key: str = ""


class TestAISettingsRequest(SaveAISettingsRequest):
    pass
