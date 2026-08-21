"""engine_builder — construct the NarrationPipeline (V3 unified) from app settings.

Pure wiring: reads AI settings, builds a ChatRouter (provider only),
resolves profiles, assembles the unified multimodal pipeline.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.core.settings import Settings
from app_backend.narration.ai.chat_adapters import ProviderChatAdapter
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.ai.settings_resolver import resolve_call_profiles
from app_backend.narration.character_bible import CharacterBible

logger = logging.getLogger("MKStudio.Narration.EngineBuilder")


def _build_provider_adapter(
    runtime: dict[str, Any],
    *,
    ai_settings: dict[str, Any] | None = None,
) -> ProviderChatAdapter | None:
    base_url = str(runtime.get("base_url") or "").strip()
    if not base_url:
        return None
    client = OpenAICompatibleClient(
        base_url=base_url,
        api_key=str(runtime.get("api_key") or "").strip(),
        transport_profile=str(runtime.get("transport_override") or "auto").strip() or "auto",
    )
    main_model = ""
    if isinstance(ai_settings, dict):
        models_obj = ai_settings.get("models")
        raw_models = models_obj if isinstance(models_obj, dict) else {}
        main_model = str(raw_models.get("main_model") or "").strip()
    return ProviderChatAdapter(client, default_model=main_model)


def _build_provider_adapters(
    runtime: dict[str, Any],
    *,
    ai_settings: dict[str, Any] | None = None,
) -> dict[str, ProviderChatAdapter]:
    """Build a dict of named provider adapters from runtime["providers"] list."""
    main_model = ""
    if isinstance(ai_settings, dict):
        models_obj = ai_settings.get("models")
        raw_models = models_obj if isinstance(models_obj, dict) else {}
        main_model = str(raw_models.get("main_model") or "").strip()

    providers: dict[str, ProviderChatAdapter] = {}
    for entry in runtime.get("providers", []):
        if not isinstance(entry, dict):
            continue
        pid = str(entry.get("id") or "").strip()
        name = str(entry.get("name") or "").strip()
        base_url = str(entry.get("base_url") or "").strip()
        if not base_url:
            continue
        client = OpenAICompatibleClient(
            base_url=base_url,
            api_key=str(entry.get("api_key") or "").strip(),
            transport_profile=str(entry.get("transport_override") or "auto").strip() or "auto",
        )
        adapter = ProviderChatAdapter(client, default_model=main_model)
        if pid:
            providers[pid] = adapter
        if name and name != pid:
            providers[name] = adapter
    return providers


def build_chat_router(
    *,
    ai_settings: dict[str, Any] | None = None,
    runtime: dict[str, Any] | None = None,
    project_dir: Path | None = None,
    provider_adapter: Any | None = None,
) -> ChatRouter:
    if runtime is None:
        runtime = Settings.resolve_ai_runtime()
    if provider_adapter is None:
        provider_adapter = _build_provider_adapter(runtime, ai_settings=ai_settings)
    named_adapters = _build_provider_adapters(runtime, ai_settings=ai_settings)
    return ChatRouter(provider=provider_adapter, **named_adapters)


def _load_story_id(project_service: Any) -> str:
    try:
        manager = getattr(project_service, "manager", None)
        get_ctx = getattr(manager, "get_story_context", None) if manager else None
        if callable(get_ctx):
            story_ctx = get_ctx() or {}
            return str(story_ctx.get("story_id") or "").strip()
    except Exception:
        pass
    return ""


def build_v3_pipeline(
    *,
    project_service: Any,
    event_hub: Any,
    project_dir: Path,
    ai_settings: dict[str, Any] | None = None,
    story_context_service: Any | None = None,
    router: ChatRouter | None = None,
) -> Any:
    """Assemble a ready-to-run NarrationPipeline (V3 unified) from app settings."""
    from app_backend.narration.pipeline import NarrationPipeline

    ai_settings = ai_settings if ai_settings is not None else Settings.load_ai_settings()
    runtime = Settings.resolve_ai_runtime()
    if router is None:
        router = build_chat_router(
            ai_settings=ai_settings, runtime=runtime, project_dir=project_dir
        )

    profiles = resolve_call_profiles(ai_settings)

    if story_context_service is None:
        from app_backend.core.story_context_service import StoryContextService

        story_context_service = StoryContextService.get_instance()

    story_id = _load_story_id(project_service)
    bible = CharacterBible(
        story_context_service=story_context_service,
        story_id=story_id,
    )

    return NarrationPipeline(
        router=router,
        profiles=profiles,
        character_bible=bible,
        project_service=project_service,
        event_hub=event_hub,
        story_context_service=story_context_service,
    )
