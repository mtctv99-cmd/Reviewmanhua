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
from app_backend.narration.tools.learner_tool import LearnerTool
from app_backend.narration.tools.rag_tool import RagTool
from app_backend.narration.tools.scene_director import SceneDirectorTool
from app_backend.narration.tools.scene_planner import ScenePlanner
from app_backend.narration.tools.vision_tool import VisionTool
from app_backend.narration.tools.writer_tool import WriterTool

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
    # Per-site CallProfile.model can be empty (UI option "Dùng Model chính");
    # the adapter falls back to this main_model so the user's pick actually
    # flows through. ``runtime["models"]`` đã bị _build_preset_models map sang
    # role keys (vision_facts, narrator…) và KHÔNG còn key main_model. Vì vậy
    # phải đọc thẳng từ ai_settings (raw settings.json).
    main_model = ""
    if isinstance(ai_settings, dict):
        raw_models = (
            ai_settings.get("models") if isinstance(ai_settings.get("models"), dict) else {}
        )
        main_model = str(raw_models.get("main_model") or "").strip()
    return ProviderChatAdapter(client, default_model=main_model)


def _build_copilot_adapter(project_dir: Path) -> CopilotChatAdapter | None:
    """Build the rotating Copilot client used as the vision-tool fallback.

    Self-contained in the narration package — no dependency on the legacy
    streaming pipeline. Returns ``None`` when no Copilot accounts are set, so
    the agent simply runs on the provider only.
    """
    accounts = Settings.load_copilot_accounts()
    headless = os.environ.get("MK_STUDIO_COPILOT_HEADLESS", "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not accounts:
        from app_backend.copilot_engine.client import BuiltinCopilotClient

        logger.info("narration.copilot.default_profile_enabled project_dir=%s", project_dir)
        return CopilotChatAdapter(BuiltinCopilotClient(timeout_sec=120))

    from app_backend.narration.copilot_runtime import (
        AccountRotator,
        RotatingCopilotClient,
    )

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
        provider_adapter = _build_provider_adapter(runtime, ai_settings=ai_settings)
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
    """Build the character registry + story_id từ binding của project.

    Returns ``({}, "")`` khi project chưa bind story — agent vẫn chạy,
    chỉ thiếu character registry + RAG. Đọc story_id từ file ``.mk``,
    rồi dùng StoryContextService + Story Brain để build registry.
    """
    manager = getattr(project_service, "manager", None)
    get_ctx = getattr(manager, "get_story_context", None) if manager else None
    if not callable(get_ctx):
        return {}, ""
    try:
        story_ctx = get_ctx() or {}
        story_id = str(story_ctx.get("story_id") or "").strip()
    except Exception:
        return {}, ""
    if not story_id:
        return {}, ""

    current_chapter = 1
    try:
        if hasattr(project_service, "get_pipeline_settings"):
            pipeline_settings = project_service.get_pipeline_settings() or {}
            current_chapter = int(
                pipeline_settings.get("current_chapter")
                or pipeline_settings.get("chapter_index")
                or current_chapter
            )
        manager_settings = getattr(getattr(project_service, "manager", None), "project_settings", {}) or {}
        story_settings = manager_settings.get("story") or {}
        current_chapter = int(
            story_settings.get("current_chapter")
            or story_settings.get("chapter_index")
            or current_chapter
        )
    except Exception:
        current_chapter = 1

    try:
        from app_backend.core.story_context_service import StoryContextService
        from app_backend.story_brain.loader import load_seed

        seed = load_seed(story_id, StoryContextService.get_instance())
    except Exception:
        logger.warning("engine_builder.story_seed_failed story=%s", story_id)
        return {}, story_id

    # VisionTool registry expects dict[char_id, dict] với usage_rule + descriptors.
    registry: dict[str, Any] = {}
    for c in seed.characters:
        descriptors: list[str] = []
        if c.appearance:
            descriptors.append(f"ngoai_hinh: {c.appearance}")
        if c.role:
            descriptors.append(f"vai_tro: {c.role}")
        if c.aliases:
            descriptors.append("alias: " + ", ".join(c.aliases[:5]))
        if c.status_notes:
            descriptors.append(f"trang_thai: {c.status_notes}")
        revealed_at_chapter = int(getattr(c, "revealed_at_chapter", 1) or 1)
        if current_chapter < revealed_at_chapter:
            usage_rule = "describe_only"
            character_reference_lock = ""
        else:
            usage_rule = "can_name" if c.confidence >= 0.75 else "neutral_ref"
            character_reference_lock = c.canonical_name if usage_rule == "can_name" else ""
        registry[c.character_id] = {
            "display_name": c.canonical_name,
            "role": c.role,
            "visual_descriptors": descriptors,
            "usage_rule": usage_rule,
            "character_reference_lock": character_reference_lock,
            "revealed_at_chapter": revealed_at_chapter,
            "current_chapter": current_chapter,
            "relationships": {
                "speech_style": c.speech_style,
                "role": c.role,
                "aliases": ", ".join(c.aliases[:8]) if c.aliases else "",
            },
        }

    # Inject legacy `xung_ho_policy` if no characters found
    if not registry and hasattr(project_service, "get_pipeline_settings"):
        try:
            pl = project_service.get_pipeline_settings() or {}
            gen = pl.get("generator") or {}
            bible = gen.get("story_bible") or {}
            policy = bible.get("xung_ho_policy") or {}

            mapping = {
                "protagonist_male": ("Nam chính", "main"),
                "protagonist_female": ("Nữ chính", "main"),
                "antagonist": ("Phản diện", "antagonist"),
            }
            for k, (disp, role) in mapping.items():
                names = policy.get(k) or []
                if names and isinstance(names, list) and str(names[0]).strip():
                    primary = str(names[0]).strip()
                    registry[f"legacy_{k}"] = {
                        "display_name": disp,
                        "visual_descriptors": [f"vai_tro: {role}"],
                        "usage_rule": "can_name",
                        "character_reference_lock": primary,
                        "relationships": {"role": role, "aliases": ", ".join(names)},
                    }
        except Exception:
            pass

    return registry, story_id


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

    # Diagnostic: log model that engine ACTUALLY uses per call site, để user
    # verify settings save có landing không. Đối chiếu với UI sau khi save.
    main_model_log = str((runtime.get("models") or {}).get("main_model") or "")
    profile_models_log = {site: p.model for site, p in profiles.items()}
    logger.info(
        "engine_builder.boot main_model=%r call_profiles=%s base_url=%s",
        main_model_log,
        profile_models_log,
        runtime.get("base_url"),
    )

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
        vision_images_per_call=max(1, min(5, int(v3.get("vision_images_per_call", 5) or 5))),
        story_id=story_id,
    )

    learner_tool = LearnerTool(router, prof("critic"))

    return NarrationAgent(
        scene_planner=ScenePlanner(
            router,
            prof("scene_plan"),
            max_scene_frames=config.vision_images_per_call,
        ),
        vision_tool=VisionTool(router, prof("vision")),
        scene_director=SceneDirectorTool(router, prof("scene_plan")),
        rag_tool=rag_tool,
        character_tool=CharacterTool(),
        writer_tool=WriterTool(router, prof("writer")),
        critic_tool=CriticTool(
            router,
            prof("critic"),
            prof("repair"),
            threshold=config.critic_threshold,
        ),
        learner_tool=learner_tool,
        event_hub=event_hub,
        config=config,
        registry=registry,
        story_context_service=story_context_service,
        project_dir=project_dir,
    )
