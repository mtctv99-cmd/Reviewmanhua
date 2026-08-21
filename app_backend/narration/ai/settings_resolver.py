"""Resolve CallProfile per call-site from app settings.

Reads ``narration_engine_v3.call_profiles`` block, and otherwise migrates
from the legacy ``narration_pipeline.stage_pools`` shape so existing
settings.json keep working. Pure functions — easy to unit test without
touching disk.
"""

from __future__ import annotations

from typing import Any

from app_backend.narration.ai.call_profile import (
    BACKEND_AUTO,
    BACKEND_COPILOT,
    BACKEND_PROVIDER,
    CALL_SITES,
    CallProfile,
)

# Sensible defaults tuned for quality: vision on Copilot (reads images well,
# cheap), writing/critique on a provider API (stable prose), each falling
# back to the other backend.
#
# max_tokens được nâng lên 80k cho tất cả site theo yêu cầu — model có chỗ
# thở khi prompt dài (few-shot Writer + scene history + evidence). Provider
# nào không hỗ trợ context đó sẽ tự clamp xuống mức của nó, không vỡ flow.
_MAX_TOKENS_DEFAULT = 120000

_DEFAULT_PROFILES: dict[str, dict[str, Any]] = {
    "scene_plan": {
        "backend": "provider",
        "model": "",
        "temperature": 0.4,
        "max_tokens": _MAX_TOKENS_DEFAULT,
        "fallback": [],
    },
    "vision": {
        "backend": "copilot",
        "model": "copilot",
        "temperature": 0.3,
        "max_tokens": _MAX_TOKENS_DEFAULT,
        "fallback": ["provider"],
    },
    "logic": {
        "backend": "provider",
        "model": "",
        "temperature": 0.2,
        "max_tokens": _MAX_TOKENS_DEFAULT,
        "fallback": ["copilot"],
    },
    "writer": {
        "backend": "provider",
        "model": "",
        "temperature": 0.55,
        "max_tokens": _MAX_TOKENS_DEFAULT,
        "fallback": ["copilot"],
    },
    "critic": {
        "backend": "provider",
        "model": "",
        "temperature": 0.0,
        "max_tokens": _MAX_TOKENS_DEFAULT,
        "fallback": [],
    },
    "repair": {
        "backend": "provider",
        "model": "",
        "temperature": 0.5,
        "max_tokens": _MAX_TOKENS_DEFAULT,
        "fallback": ["copilot"],
    },
    "summary": {
        "backend": "provider",
        "model": "",
        "temperature": 0.4,
        "max_tokens": _MAX_TOKENS_DEFAULT,
        "fallback": [],
    },
}

_VALID_BACKENDS = {BACKEND_COPILOT, BACKEND_PROVIDER, BACKEND_AUTO}


def _coerce_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _coerce_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coerce_backend(value: Any, default: str) -> str:
    v = str(value or "").strip().lower()
    return v if v in _VALID_BACKENDS else default


def _coerce_fallback(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        b = str(item or "").strip().lower()
        if b in _VALID_BACKENDS and b not in out:
            out.append(b)
    return out


def _coerce_fallback_models(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        s = str(item or "").strip()
        if s and s not in out:
            out.append(s)
    return out


def _profile_from_raw(call_site: str, raw: dict[str, Any], base: dict[str, Any]) -> CallProfile:
    return CallProfile(
        call_site=call_site,
        backend=_coerce_backend(raw.get("backend"), base["backend"]),
        model=str(raw.get("model") or base["model"]).strip(),
        temperature=_coerce_float(raw.get("temperature"), base["temperature"]),
        max_tokens=_coerce_int(raw.get("max_tokens"), base["max_tokens"]),
        provider_id=str(raw.get("provider_id") or "").strip(),
        provider_name=str(raw.get("provider_name") or "").strip(),
        fallback=_coerce_fallback(raw.get("fallback")) or list(base["fallback"]),
        fallback_models=_coerce_fallback_models(raw.get("fallback_models")) or [],
        fallback_providers=_coerce_fallback_models(raw.get("fallback_providers")) or [],
    )


def _migrate_from_stage_pools(ai_settings: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Best-effort map legacy stage_pools -> call_profiles raw dicts.

    Legacy ``stage_pools[stage] = {model, provider, ...}`` only carried a
    model and a provider label. We map ``provider`` -> backend (anything
    non-empty and non-copilot is treated as the provider API) and keep the
    model; temperature/max_tokens fall back to defaults.
    """
    pipeline = ai_settings.get("narration_pipeline")
    stage_pools = pipeline.get("stage_pools") if isinstance(pipeline, dict) else None
    if not isinstance(stage_pools, dict):
        return {}
    migrated: dict[str, dict[str, Any]] = {}
    # context/final_check legacy stages map onto logic/critic respectively.
    alias = {"context": "logic", "final_check": "critic"}
    for stage, pool in stage_pools.items():
        if not isinstance(pool, dict):
            continue
        site = alias.get(stage, stage)
        if site not in CALL_SITES:
            continue
        provider_label = str(pool.get("provider") or "").strip().lower()
        backend = (
            BACKEND_COPILOT
            if provider_label in {"", "copilot", "builtin_copilot"}
            else BACKEND_PROVIDER
        )
        migrated[site] = {"backend": backend, "model": str(pool.get("model") or "").strip()}
    return migrated


def resolve_call_profiles(ai_settings: dict[str, Any] | None) -> dict[str, CallProfile]:
    """Return a CallProfile for every known call site.

    Precedence: narration_engine_v3.call_profiles > migrated stage_pools >
    built-in defaults. Unknown/missing sites fall back to defaults so the
    engine always has a profile to use.

    Top-level ``engine_mode`` (``copilot`` | ``provider``) flips the
    default backend across all sites: ``provider`` makes the OpenAI-
    compatible provider primary everywhere (vision included) with Copilot
    as the fallback; ``copilot`` keeps vision on Copilot and text on the
    provider (the historical default). Per-site overrides in
    ``narration_engine_v3.call_profiles`` always win over the toggle.
    """
    ai_settings = ai_settings or {}
    engine_mode = str(ai_settings.get("engine_mode") or "").strip().lower()
    if engine_mode not in {BACKEND_COPILOT, BACKEND_PROVIDER}:
        engine_mode = BACKEND_COPILOT

    # Read from narration_engine_v3
    v3 = ai_settings.get("narration_engine_v3")
    explicit = v3.get("call_profiles") if isinstance(v3, dict) else None
    explicit = explicit if isinstance(explicit, dict) else {}
    migrated = _migrate_from_stage_pools(ai_settings)

    models_obj = ai_settings.get("models") if isinstance(ai_settings, dict) else {}
    raw_models = models_obj if isinstance(models_obj, dict) else {}
    main_model = str(raw_models.get("main_model") or "").strip()

    profiles: dict[str, CallProfile] = {}
    for site in CALL_SITES:
        base = dict(_DEFAULT_PROFILES[site])
        if engine_mode == BACKEND_PROVIDER and base.get("backend") == BACKEND_COPILOT:
            base["backend"] = BACKEND_PROVIDER
            base["fallback"] = [BACKEND_COPILOT]
        raw = {**migrated.get(site, {}), **(explicit.get(site) or {})}
        profile = _profile_from_raw(site, raw, base)
        raw_model = raw.get("model") if isinstance(raw, dict) else None
        if main_model and (
            ("model" in raw and not str(raw_model or "").strip()) or not profile.model
        ):
            profile.model = main_model
        # Thêm main_model làm fallback cuối nếu chưa có
        if main_model and main_model not in profile.fallback_models:
            profile.fallback_models.append(main_model)
        profiles[site] = profile
    return profiles


def resolve_call_profile(ai_settings: dict[str, Any] | None, call_site: str) -> CallProfile:
    profiles = resolve_call_profiles(ai_settings)
    if call_site in profiles:
        return profiles[call_site]
    return CallProfile(call_site=call_site, backend=BACKEND_AUTO)
