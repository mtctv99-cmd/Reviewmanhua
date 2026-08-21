from __future__ import annotations

from typing import TYPE_CHECKING

from app_backend.adapters.ai.embedding_factory import canonicalize_local_embedding_field

if TYPE_CHECKING:
    from app_backend.core.settings import Settings


def _default_ai_settings() -> dict:
    return {
        "provider": "openai_compatible",
        "engine_mode": "copilot",
        "provider_name": "OpenAI Compatible",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "transport_override": "",
        "preset": "agent",
        "auto_fallback": True,
        "fallback_model": "",
        "reviewer_max_chars": 180,
        "providers": [],  # list of {"name","base_url","api_key","transport_override"}
        "memory_rag": {
            "enabled": True,
            "mode": "story",
            "top_k": 5,
            "prefer_recent_frames": True,
        },
        "narration_pipeline": {
            "executor": "serial_stage_pools",
            "frame_concurrency": 1,
            "browser_visible": False,
            "stage_pools": {
                "vision": {"model": "", "provider": ""},
                "summary": {"model": "", "provider": ""},
                "context": {"model": "", "provider": ""},
                "writer": {"model": "", "provider": ""},
                "final_check": {"model": "", "provider": ""},
                "repair": {"model": "", "provider": ""},
            },
        },
        "narration_engine_v3": {
            "executor": "",
            "critic_threshold": 7.0,
            "critic_rounds": 3,
            "vision_images_per_call": 5,
            "rag": {"enabled": True, "top_k": 6, "deep_top_k": 10, "per_scene": True},
            "call_profiles": {
                "scene_plan": {
                    "backend": "provider",
                    "model": "",
                    "temperature": 0.2,
                    "max_tokens": 120000,
                    "fallback": ["copilot"],
                },
                "vision": {
                    "backend": "copilot",
                    "model": "copilot",
                    "temperature": 0.3,
                    "max_tokens": 120000,
                    "fallback": ["provider"],
                },
                "summary": {
                    "backend": "provider",
                    "model": "",
                    "temperature": 0.2,
                    "max_tokens": 120000,
                    "fallback": ["copilot"],
                },
                "writer": {
                    "backend": "provider",
                    "model": "",
                    "temperature": 0.55,
                    "max_tokens": 120000,
                    "fallback": ["copilot"],
                },
                "critic": {
                    "backend": "provider",
                    "model": "",
                    "temperature": 0.0,
                    "max_tokens": 120000,
                    "fallback": [],
                },
                "repair": {
                    "backend": "provider",
                    "model": "",
                    "temperature": 0.5,
                    "max_tokens": 120000,
                    "fallback": ["copilot"],
                },
            },
        },
        "prompt_versions": {
            "analysis": "story-analysis-unified-2026-04-21",
            "narrator": "story-caption-unified-2026-04-21",
            "output": "story-output-unified-2026-04-21",
        },
        "models": {
            "main_model": "gpt-5.4",
            "embedding": "local",
        },
    }


def _coerce_bool(value, default=True):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "off", "no"}
    return default


def _clamp_reviewer_max_chars(val):
    try:
        v = int(val)
    except (TypeError, ValueError):
        return 180
    return max(50, min(1000, v))


def _normalize_memory_rag(S: type[Settings], value: dict | None) -> dict:
    defaults = _default_ai_settings()["memory_rag"]
    incoming = value if isinstance(value, dict) else {}
    try:
        top_k = int(incoming.get("top_k", defaults["top_k"]))
    except (TypeError, ValueError):
        top_k = int(defaults["top_k"])
    return {
        "enabled": True,
        "mode": "story",
        "top_k": max(1, min(40, top_k)),
        "prefer_recent_frames": True,
    }


def _normalize_narration_pipeline(S: type[Settings], value: dict | None) -> dict:
    defaults = _default_ai_settings()["narration_pipeline"]
    incoming = value if isinstance(value, dict) else {}
    raw_stage_pools = incoming.get("stage_pools")
    stage_pools = raw_stage_pools if isinstance(raw_stage_pools, dict) else {}
    normalized_stage_pools = {}
    for stage, stage_default in defaults["stage_pools"].items():
        raw_pool = stage_pools.get(stage)
        pool = raw_pool if isinstance(raw_pool, dict) else {}
        normalized_stage_pools[stage] = {
            "model": str(pool.get("model") or stage_default["model"]).strip(),
            "provider": str(pool.get("provider") or stage_default["provider"]).strip(),
            "pool_key": str(pool.get("pool_key") or f"narration:{stage}").strip(),
            "profile": str(pool.get("profile") or "").strip(),
        }
    for stage, raw_pool in stage_pools.items():
        if stage in normalized_stage_pools or not isinstance(raw_pool, dict):
            continue
        stage_name = str(stage or "").strip()
        if not stage_name:
            continue
        normalized_stage_pools[stage_name] = {
            "model": str(raw_pool.get("model") or "").strip(),
            "provider": str(raw_pool.get("provider") or "").strip(),
            "pool_key": str(raw_pool.get("pool_key") or f"narration:{stage_name}").strip(),
            "profile": str(raw_pool.get("profile") or "").strip(),
        }
    return {
        "executor": "serial_stage_pools",
        "frame_concurrency": 1,
        "browser_visible": _coerce_bool(
            incoming.get("browser_visible"), defaults["browser_visible"]
        ),
        "stage_pools": normalized_stage_pools,
    }


def _migrate_ai_settings_from_previous_schema(S: type[Settings], ai_settings: dict) -> dict:
    incoming = dict(ai_settings or {})
    raw_models = incoming.get("models")
    models: dict = raw_models if isinstance(raw_models, dict) else {}

    if all(key in models for key in ("main_model", "embedding")):
        incoming["narration_pipeline"] = _normalize_narration_pipeline(
            S, incoming.get("narration_pipeline")
        )
        incoming.pop("frames_per_vision_request", None)
        incoming.pop("tool_pools", None)
        incoming.pop("copilot_pool", None)
        return incoming

    main_model = (
        str(models.get("main_model") or "").strip()
        or str(models.get("chat_main") or "").strip()
        or str(models.get("narrator") or "").strip()
        or str(models.get("vision") or "").strip()
    )
    embedding = str(models.get("embedding") or "").strip()
    incoming["models"] = {
        "main_model": main_model or "gpt-5.4",
        "embedding": embedding or "local",
    }
    incoming["preset"] = str(incoming.get("preset") or "agent").strip() or "agent"
    incoming["auto_fallback"] = _coerce_bool(incoming.get("auto_fallback"), True)
    incoming["fallback_model"] = str(incoming.get("fallback_model") or "").strip()
    incoming["reviewer_max_chars"] = _clamp_reviewer_max_chars(
        incoming.get("reviewer_max_chars", 180)
    )
    incoming["memory_rag"] = _normalize_memory_rag(S, incoming.get("memory_rag"))
    incoming["narration_pipeline"] = _normalize_narration_pipeline(
        S, incoming.get("narration_pipeline")
    )
    incoming.pop("frames_per_vision_request", None)
    incoming.pop("tool_pools", None)
    incoming.pop("copilot_pool", None)
    return incoming


def _normalize_providers(raw_providers: list | None) -> list[dict[str, str]]:
    if not isinstance(raw_providers, list):
        return []
    import uuid
    safe: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for idx, p in enumerate(raw_providers):
        if not isinstance(p, dict):
            continue
        base_url = str(p.get("base_url") or "").strip()
        if not base_url:
            continue
        pid = str(p.get("id") or "").strip()
        if not pid or pid in seen_ids:
            pid = str(p.get("name") or "").strip().lower().replace(" ", "_") or f"provider_{idx + 1}"
            if pid in seen_ids or not pid:
                pid = str(uuid.uuid4())[:8]
        seen_ids.add(pid)
        safe.append(
            {
                "id": pid,
                "name": str(p.get("name") or "").strip() or f"Provider {idx + 1}",
                "base_url": base_url,
                "api_key": str(p.get("api_key") or "").strip(),
                "transport_override": str(p.get("transport_override") or "").strip(),
            }
        )
    return safe


def _normalize_ai_settings(S: type[Settings], ai_settings: dict | None) -> dict:
    defaults = _default_ai_settings()
    incoming = _migrate_ai_settings_from_previous_schema(S, ai_settings or {})
    merged = S._deep_merge(defaults, incoming)

    models = merged.get("models") if isinstance(merged.get("models"), dict) else {}
    prompt_versions = (
        merged.get("prompt_versions") if isinstance(merged.get("prompt_versions"), dict) else {}
    )
    preset = str(merged.get("preset") or defaults["preset"]).strip().lower()
    if preset != "agent":
        preset = "agent"

    engine_mode = str(merged.get("engine_mode") or defaults["engine_mode"]).strip().lower()
    if engine_mode not in {"copilot", "provider"}:
        engine_mode = "copilot"

    def _resolve_model_field(*keys: str, fallback: str = "") -> str:
        saw_key = False
        for key in keys:
            if key in models:
                saw_key = True
                value = str(models.get(key) or "").strip()
                if value:
                    return value
        return "" if saw_key else fallback

    main_model_val = _resolve_model_field("main_model", fallback=defaults["models"]["main_model"])
    embedding_out = canonicalize_local_embedding_field(
        _resolve_model_field("embedding", fallback=defaults["models"]["embedding"])
    )

    normalized_providers = _normalize_providers(merged.get("providers"))

    return {
        "provider": "openai_compatible",
        "engine_mode": engine_mode,
        "provider_name": str(merged.get("provider_name") or defaults["provider_name"]).strip()
        or defaults["provider_name"],
        "base_url": str(merged.get("base_url") or defaults["base_url"]).strip()
        or defaults["base_url"],
        "api_key": str(merged.get("api_key") or "").strip(),
        "transport_override": str(merged.get("transport_override") or "").strip(),
        "preset": preset,
        "auto_fallback": _coerce_bool(merged.get("auto_fallback"), True),
        "fallback_model": str(merged.get("fallback_model") or "").strip(),
        "reviewer_max_chars": _clamp_reviewer_max_chars(merged.get("reviewer_max_chars", 180)),
        "providers": normalized_providers,
        "memory_rag": _normalize_memory_rag(S, merged.get("memory_rag")),
        "narration_pipeline": _normalize_narration_pipeline(S, merged.get("narration_pipeline")),
        "narration_engine_v3": S._deep_merge(
            defaults.get("narration_engine_v3", {}),
            (
                merged.get("narration_engine_v3", {})
                if isinstance(merged.get("narration_engine_v3"), dict)
                else {}
            ),
        ),
        "prompt_versions": {
            "analysis": str(
                prompt_versions.get("analysis") or defaults["prompt_versions"]["analysis"]
            ).strip()
            or defaults["prompt_versions"]["analysis"],
            "narrator": str(
                prompt_versions.get("narrator") or defaults["prompt_versions"]["narrator"]
            ).strip()
            or defaults["prompt_versions"]["narrator"],
            "output": str(
                prompt_versions.get("output") or defaults["prompt_versions"]["output"]
            ).strip()
            or defaults["prompt_versions"]["output"],
        },
        "models": {
            "main_model": main_model_val,
            "embedding": embedding_out,
        },
    }


def load_ai_settings(S: type[Settings]) -> dict:
    defaults = _default_ai_settings()
    stored = S._read_json_blob("ai/settings_json", defaults)
    normalized = _normalize_ai_settings(S, stored)
    if normalized != stored:
        S._write_json_blob("ai/settings_json", normalized)
    return normalized


def save_ai_settings(S: type[Settings], ai_settings: dict):
    with S._lock:
        current = load_ai_settings(S)
        merged = S._deep_merge(current, ai_settings or {})
        normalized = _normalize_ai_settings(S, merged)
        S._write_json_blob("ai/settings_json", normalized)


def save_ai_settings_and_copilot_accounts(
    S: type[Settings], ai_settings: dict, copilot_accounts: list[dict] | None
):
    from app_backend.core.settings_copilot import coerce_copilot_account

    with S._lock:
        data = S._load_json_settings()
        current_ai = data.get("ai/settings_json") or {}
        merged_ai = S._deep_merge(current_ai, ai_settings or {})
        normalized_ai = _normalize_ai_settings(S, merged_ai)
        data["ai/settings_json"] = normalized_ai
        if copilot_accounts is not None:
            normalized_copilot: list[dict] = []
            seen_ids: set[str] = set()
            for raw in copilot_accounts:
                entry = coerce_copilot_account(raw)
                if entry is None:
                    continue
                if entry["id"] in seen_ids:
                    continue
                seen_ids.add(entry["id"])
                normalized_copilot.append(entry)
            data["copilot_accounts"] = normalized_copilot
        S._save_json_settings(data)


def _build_preset_models(S: type[Settings], settings: dict) -> dict:
    MODEL_ALIASES = {
        "gemini-3-flash": "ag/gemini-3-flash",
        "gemini-3-flash-preview": "ag/gemini-3-flash-preview",
        "gemini-3-pro-preview": "ag/gemini-3-pro-preview",
    }

    def resolve_model(name: str) -> str:
        name = name.strip()
        return MODEL_ALIASES.get(name, name)

    models = dict(settings.get("models") or {})
    main_model = str(models.get("main_model") or "").strip()
    embedding = str(models.get("embedding") or "").strip() or "local"
    crop_model = str(models.get("crop_model") or "").strip()

    resolved_main = resolve_model(main_model)
    resolved_crop = resolve_model(crop_model or main_model)
    narration_pipeline = _normalize_narration_pipeline(S, settings.get("narration_pipeline"))
    stage_pools = narration_pipeline.get("stage_pools") or {}

    def resolve_stage_model(stage: str, fallback: str) -> str:
        pool = stage_pools.get(stage) if isinstance(stage_pools, dict) else {}
        raw_model = pool.get("model") if isinstance(pool, dict) else ""
        model = str(raw_model or "").strip()
        return resolve_model(model) if model else fallback

    vision_model = resolve_stage_model("vision", resolved_main)
    summary_model = resolve_stage_model("summary", resolved_main)
    context_model = resolve_stage_model("context", resolved_main)
    writer_model = resolve_stage_model("writer", resolved_main)
    final_check_model = resolve_stage_model("final_check", resolved_main)
    repair_model = resolve_stage_model("repair", writer_model)

    return {
        "narrator": writer_model,
        "embedding": embedding,
        "logic": context_model,
        "story_narrator": writer_model,
        "character_registry": context_model,
        "vision": vision_model,
        "summary": summary_model,
        "context": context_model,
        "final_check": final_check_model,
        "repair": repair_model,
        "story_narration_writer": writer_model,
    }


def resolve_ai_runtime(S: type[Settings]) -> dict:
    settings = load_ai_settings(S)
    models = _build_preset_models(S, settings)
    fallback_model = str(settings.get("fallback_model") or "").strip()

    # Coerce providers list — giữ base_url/api_key cũ làm fallback
    raw_providers = settings.get("providers")
    safe_providers = _normalize_providers(raw_providers)
    if not safe_providers:
        safe_providers.append(
            {
                "id": "default",
                "name": str(settings.get("provider_name") or "OpenAI Compatible").strip() or "OpenAI Compatible",
                "base_url": str(settings.get("base_url") or "https://api.openai.com/v1").strip(),
                "api_key": str(settings.get("api_key") or "").strip(),
                "transport_override": str(settings.get("transport_override") or "").strip(),
            }
        )

    return {
        "provider": "openai_compatible",
        "provider_name": str(settings.get("provider_name") or "OpenAI Compatible").strip()
        or "OpenAI Compatible",
        "base_url": str(settings.get("base_url") or "https://api.openai.com/v1").strip()
        or "https://api.openai.com/v1",
        "api_key": str(settings.get("api_key") or "").strip(),
        "transport_override": str(settings.get("transport_override") or "").strip(),
        "preset": "agent",
        "auto_fallback": _coerce_bool(settings.get("auto_fallback"), True),
        "fallback_model": fallback_model,
        "reviewer_max_chars": _clamp_reviewer_max_chars(settings.get("reviewer_max_chars", 180)),
        "memory_rag": _normalize_memory_rag(S, settings.get("memory_rag")),
        "narration_pipeline": _normalize_narration_pipeline(S, settings.get("narration_pipeline")),
        "narration_engine_v3": (
            settings.get("narration_engine_v3", {})
            if isinstance(settings.get("narration_engine_v3"), dict)
            else {}
        ),
        "prompt_versions": dict(settings.get("prompt_versions") or {}),
        "models": models,
        "providers": safe_providers,
    }
