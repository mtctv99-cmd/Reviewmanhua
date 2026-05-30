"""engine_builder — construct the NarrationAgent from app settings.

Pure wiring: it reads the existing AI settings, builds a ChatRouter over the
provider (OpenAI-compatible) and/or Copilot backends, resolves per-call
profiles, and assembles the tools + agent. No network call happens at
construction time (clients connect lazily on first ``complete``), so this is
unit-testable without a live backend.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.core.settings import Settings
from app_backend.narration.agent import AgentConfig, NarrationAgent
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_adapters import CopilotChatAdapter, ProviderChatAdapter
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.ai.settings_resolver import resolve_call_profiles
from app_backend.narration.tools.character_tool import CharacterTool
from app_backend.narration.tools.critic_tool import CriticTool
from app_backend.narration.tools.rag_tool import RagTool
from app_backend.narration.tools.scene_planner import ScenePlanner
from app_backend.narration.tools.vision_tool import VisionTool
from app_backend.narration.tools.writer_tool import WriterTool

logger = logging.getLogger("MKStudio.Narration.EngineBuilder")


def _build_provider_adapter(runtime: dict[str, Any]) -> ProviderChatAdapter | None:
    base_url = str(runtime.get("base_url") or "").strip()
    if not base_url:
        return None
    client = OpenAICompatibleClient(
        base_url=base_url,
        api_key=str(runtime.get("api_key") or "").strip(),
        transport_profile=str(runtime.get("transport_override") or "auto").strip() or "auto",
    )
    # Per-site CallProfile.model can be empty (UI option "Dùng Model chính");
    # the adapter falls back to this runtime main_model so the user's pick
    # actually flows through.
    main_model = str((runtime.get("models") or {}).get("main_model") or "").strip()
    return ProviderChatAdapter(client, default_model=main_model)


def _build_copilot_adapter(project_dir: Path) -> CopilotChatAdapter | None:
    """Build the rotating Copilot client used as the vision-tool fallback.

    Self-contained in the narration package — no dependency on the legacy
    streaming pipeline. Returns ``None`` when no Copilot accounts are set, so
    the agent simply runs on the provider only.
    """
    accounts = Settings.load_copilot_accounts()
    if not accounts:
        return None
    from app_backend.narration.copilot_runtime import (
        AccountRotator,
        RotatingCopilotClient,
    )

    headless = os.environ.get("MK_STUDIO_COPILOT_HEADLESS", "1").strip().lower() in {
        "1", "true", "yes", "on",
    }
    rotator = AccountRotator(accounts)
    client = RotatingCopilotClient(
        rotator=rotator,
        pool_name="agent",
        profile_root=project_dir / ".narration_engine" / "profiles",
        pool_profile_name="agent",
        headless=headless,
    )
    return CopilotChatAdapter(client)


def build_chat_router(
    *,
    ai_settings: dict[str, Any] | None = None,
    runtime: dict[str, Any] | None = None,
    project_dir: Path | None = None,
    provider_adapter: Any | None = None,
    copilot_adapter: Any | None = None,
) -> ChatRouter:
    """Build a ChatRouter over the available backends.

    Adapters can be injected (tests) or constructed from settings.
    """
    if runtime is None:
        runtime = Settings.resolve_ai_runtime()
    if provider_adapter is None:
        provider_adapter = _build_provider_adapter(runtime)
    if copilot_adapter is None and project_dir is not None:
        copilot_adapter = _build_copilot_adapter(project_dir)
    return ChatRouter(provider=provider_adapter, copilot=copilot_adapter)


def _build_embedder(runtime: dict[str, Any]):
    """Embedder for RAG queries; None on any failure (RAG fails soft)."""
    field = str((runtime.get("models") or {}).get("embedding") or "local").strip()
    if not field:
        return None
    try:
        from app_backend.adapters.ai.embedding_factory import build_embedding_model

        client = OpenAICompatibleClient(
            base_url=str(runtime.get("base_url") or "").strip() or "http://localhost",
            api_key=str(runtime.get("api_key") or "").strip(),
        )
        return build_embedding_model(embedding_field=field, client=client)
    except Exception:
        logger.warning("engine_builder.embedder_unavailable field=%s", field)
        return None


def _registry_from_story(project_service: Any) -> tuple[dict[str, Any], str]:
    """Build the character registry + story_id from the project's story seed.

    Returns ``({}, "")`` when the project has no story arc bound — the agent
    still runs, just without seeded names or RAG.
    """
    try:
        from app_backend.narration.story_context_bridge import load_story_context_seed

        seed = load_story_context_seed(project_service)
    except Exception:
        logger.warning("engine_builder.story_seed_failed")
        return {}, ""
    if seed is None:
        return {}, ""
    return dict(seed.characters), seed.story_id


def build_agent(
    *,
    project_service: Any,
    event_hub: Any,
    project_dir: Path,
    ai_settings: dict[str, Any] | None = None,
    story_context_service: Any | None = None,
    router: ChatRouter | None = None,
) -> NarrationAgent:
    """Assemble a ready-to-run NarrationAgent from app settings."""
    ai_settings = ai_settings if ai_settings is not None else Settings.load_ai_settings()
    runtime = Settings.resolve_ai_runtime()
    if router is None:
        router = build_chat_router(
            ai_settings=ai_settings, runtime=runtime, project_dir=project_dir
        )

    profiles = resolve_call_profiles(ai_settings)

    def prof(site: str) -> CallProfile:
        return profiles.get(site) or CallProfile(call_site=site)

    registry, story_id = _registry_from_story(project_service)

    v3 = ai_settings.get("narration_engine_v3") if isinstance(ai_settings, dict) else None
    v3 = v3 if isinstance(v3, dict) else {}
    rag_cfg = v3.get("rag") if isinstance(v3.get("rag"), dict) else {}
    rag_enabled = bool(rag_cfg.get("enabled", True))
    top_k = int(rag_cfg.get("top_k", 6) or 6)

    if story_context_service is None:
        from app_backend.core.story_context_service import StoryContextService

        story_context_service = StoryContextService.get_instance()

    rag_tool = RagTool(
        story_context_service=story_context_service if rag_enabled else None,
        embedder=_build_embedder(runtime) if rag_enabled else None,
        top_k=top_k,
        enabled=rag_enabled,
    )

    config = AgentConfig(
        critic_threshold=float(v3.get("critic_threshold", 7.0) or 7.0),
        max_critic_rounds=int(v3.get("critic_rounds", 3) or 3),
        rag_top_k=top_k,
        rag_deep_top_k=max(top_k, int(rag_cfg.get("deep_top_k", 10) or 10)),
        story_id=story_id,
    )

    return NarrationAgent(
        scene_planner=ScenePlanner(router, prof("scene_plan")),
        vision_tool=VisionTool(router, prof("vision")),
        rag_tool=rag_tool,
        character_tool=CharacterTool(),
        writer_tool=WriterTool(router, prof("writer")),
        critic_tool=CriticTool(
            router, prof("critic"), prof("repair"),
            threshold=config.critic_threshold,
        ),
        event_hub=event_hub,
        config=config,
        registry=registry,
    )
