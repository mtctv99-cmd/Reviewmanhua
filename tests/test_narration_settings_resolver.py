"""Stage 1 tests: resolve CallProfile from settings (defaults/migrate/override)."""

from app_backend.narration.ai.call_profile import CALL_SITES
from app_backend.narration.ai.settings_resolver import (
    resolve_call_profile,
    resolve_call_profiles,
)


def test_defaults_cover_all_call_sites():
    profiles = resolve_call_profiles(None)
    assert set(profiles.keys()) == set(CALL_SITES)
    # Copilot drives vision (free, multi-image, reads visual name tags well);
    # the provider drives text and serves as the vision fallback.
    assert profiles["vision"].backend == "copilot"
    assert profiles["writer"].backend == "provider"
    assert "provider" in profiles["vision"].fallback
    assert "copilot" in profiles["writer"].fallback


def test_v3_explicit_overrides_default():
    settings = {
        "narration_engine_v3": {
            "call_profiles": {
                "writer": {
                    "backend": "provider",
                    "model": "gpt-5.4",
                    "temperature": 0.7,
                    "max_tokens": 500,
                    "fallback": ["copilot"],
                },
            }
        }
    }
    p = resolve_call_profile(settings, "writer")
    assert p.model == "gpt-5.4"
    assert p.temperature == 0.7
    assert p.max_tokens == 500
    assert p.chain()[0] == "provider"


def test_migrate_from_legacy_stage_pools():
    settings = {
        "narration_pipeline": {
            "stage_pools": {
                "vision": {"model": "copilot", "provider": "copilot"},
                "writer": {"model": "gemini-3-flash", "provider": "openai_compatible"},
                "context": {"model": "ctx-model", "provider": "openai_compatible"},
            }
        }
    }
    profiles = resolve_call_profiles(settings)
    # writer migrated to provider backend with its model
    assert profiles["writer"].backend == "provider"
    assert profiles["writer"].model == "gemini-3-flash"
    # context legacy stage aliases onto summary
    assert profiles["summary"].model == "ctx-model"
    assert profiles["summary"].backend == "provider"
    # vision provider=copilot -> copilot backend
    assert profiles["vision"].backend == "copilot"


def test_v3_takes_precedence_over_legacy():
    settings = {
        "narration_pipeline": {
            "stage_pools": {"writer": {"model": "old", "provider": "openai_compatible"}}
        },
        "narration_engine_v3": {
            "call_profiles": {"writer": {"model": "new", "backend": "provider"}}
        },
    }
    assert resolve_call_profile(settings, "writer").model == "new"


def test_invalid_backend_falls_back_to_default():
    settings = {"narration_engine_v3": {"call_profiles": {"writer": {"backend": "nonsense"}}}}
    # invalid backend coerced to default (provider for writer)
    assert resolve_call_profile(settings, "writer").backend == "provider"


def test_chain_auto_expands_provider_then_copilot():
    settings = {"narration_engine_v3": {"call_profiles": {"summary": {"backend": "auto"}}}}
    assert resolve_call_profile(settings, "summary").chain()[:2] == ["provider", "copilot"]


def test_engine_mode_provider_flips_vision_default_to_provider():
    profiles = resolve_call_profiles({"engine_mode": "provider"})
    assert profiles["vision"].backend == "provider"
    assert profiles["vision"].fallback == ["copilot"]
    # Text sites already default to provider and remain provider.
    assert profiles["writer"].backend == "provider"


def test_explicit_call_profile_overrides_engine_mode():
    settings = {
        "engine_mode": "provider",
        "narration_engine_v3": {"call_profiles": {"vision": {"backend": "copilot"}}},
    }
    assert resolve_call_profile(settings, "vision").backend == "copilot"


def test_empty_call_site_model_uses_main_model_without_hidden_fallback_model():
    settings = {
        "models": {"main_model": "Review"},
        "narration_engine_v3": {
            "call_profiles": {
                "vision": {
                    "backend": "provider",
                    "model": "",
                    "fallback_models": ["kr/glm-5"],
                },
                "writer": {
                    "backend": "provider",
                    "model": "G/gemini-3.1-pro",
                    "fallback_models": ["kr/glm-5"],
                },
            }
        },
    }
    profiles = resolve_call_profiles(settings)
    assert profiles["vision"].model == "Review"
    assert profiles["writer"].model == "G/gemini-3.1-pro"
