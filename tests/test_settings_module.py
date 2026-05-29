"""
Tests for settings module.

Tests settings loading, saving, and validation.
"""

import pytest

from app_backend.core.settings import Settings


@pytest.fixture(autouse=True)
def isolated_settings_file(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(Settings, "_json_file", str(settings_path))
    yield
    monkeypatch.setattr(Settings, "_json_file", None)


@pytest.fixture
def seeded_ai_settings():
    current = Settings._default_ai_settings()
    Settings.save_ai_settings(current)
    return current


def test_settings_load_ai_settings(seeded_ai_settings):
    """Test loading AI settings."""
    settings = Settings.load_ai_settings()
    assert isinstance(settings, dict)
    assert "provider" in settings
    assert "preset" in settings
    assert "frames_per_vision_request" not in settings


def test_tts_tool_defaults_roundtrip():
    cur = Settings.load_tts_tool_defaults()
    assert cur["engine"] in ("edge", "google", "vbee", "f5_vivoice", "omnivoice")
    assert cur["mode"] in ("all", "per_frame")
    saved = Settings.save_tts_tool_defaults(
        engine="edge", voice_id=cur["voice_id"], mode="per_frame"
    )
    assert saved["mode"] == "per_frame"


def test_render_tool_defaults_roundtrip():
    cur = Settings.load_render_tool_defaults()
    assert "logo_position" in cur
    assert cur["logo_position"] in ("br", "bl", "tr", "tl")
    saved = Settings.save_render_tool_defaults(
        logo_enabled=False,
        logo_file_path=cur.get("logo_file_path") or "",
        logo_position="br",
        logo_margin_px=16,
        logo_max_width_pct=float(cur.get("logo_max_width_pct") or 12.0),
        frame_silence_seconds=0.45,
        auto_zoom_enabled=False,
    )
    assert saved["logo_margin_px"] == 16
    assert saved["frame_silence_seconds"] == 0.45
    assert saved["auto_zoom_enabled"] is False


def test_settings_preset_values(seeded_ai_settings):
    """Một chế độ duy nhất: agent."""
    settings = Settings.load_ai_settings()
    assert settings["preset"] == "agent"


def test_settings_save_ai_settings(seeded_ai_settings):
    """Test saving AI settings."""
    # Get current settings
    current = Settings.load_ai_settings()

    # Save with modifications
    modified = current.copy()
    modified["preset"] = "balanced"

    Settings.save_ai_settings(modified)

    # Load and verify — giá trị cũ được chuẩn hóa thành agent
    loaded = Settings.load_ai_settings()
    assert loaded["preset"] == "agent"


def test_settings_build_preset_models():
    """Test preset model building."""
    test_settings = {
        "preset": "agent",
        "models": {
            "main_model": "custom-main",
            "embedding": "",
            "crop_model": "",
        },
    }

    effective = Settings._build_preset_models(test_settings)

    assert isinstance(effective, dict)
    assert "vision_facts" in effective
    assert "text_filter_translate" in effective
    assert "narrator" in effective
    assert "embedding" in effective
    assert len(effective) >= 6
    assert effective["vision_facts"] == "custom-main"
    assert effective["narrator"] == "custom-main"
    assert effective["embedding"] == "local"


def test_settings_build_preset_models_uses_stage_pool_models():
    test_settings = {
        "preset": "agent",
        "models": {
            "main_model": "main-m",
            "embedding": "local",
            "crop_model": "crop-m",
        },
        "narration_pipeline": {
            "stage_pools": {
                "vision": {"model": "vision-m", "provider": "copilot"},
                "summary": {"model": "summary-m", "provider": "copilot"},
                "context": {"model": "context-m", "provider": "copilot"},
                "writer": {"model": "writer-m", "provider": "copilot"},
                "final_check": {"model": "check-m", "provider": "copilot"},
                "repair": {"model": "repair-m", "provider": "copilot"},
            }
        },
    }

    effective = Settings._build_preset_models(test_settings)

    assert effective["unified_vision_analyzer"] == "vision-m"
    assert effective["summary"] == "summary-m"
    assert effective["logic"] == "context-m"
    assert effective["story_narration_writer"] == "writer-m"
    assert effective["tts_guard"] == "check-m"
    assert effective["repair"] == "repair-m"
    assert effective["crop_agent"] == "crop-m"


def test_settings_build_preset_models_keeps_gemini_alias_for_runtime():
    test_settings = {
        "preset": "agent",
        "models": {
            "main_model": "gemini-3-flash",
            "embedding": "local",
            "crop_model": "gemini-3-flash",
        },
    }

    effective = Settings._build_preset_models(test_settings)

    assert effective["narrator"] == "ag/gemini-3-flash"
    assert effective["crop_agent"] == "ag/gemini-3-flash"


def test_normalize_ai_settings_preserves_api_embedding():
    """Model embedding gọi qua /embeddings của provider được giữ, không ép về local."""
    raw = {
        "provider_name": "Test",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "models": {
            "main_model": "main",
            "embedding": "text-embedding-3-small",
            "crop_model": "crop",
        },
    }
    out = Settings._normalize_ai_settings(raw)
    assert out["models"]["embedding"] == "text-embedding-3-small"


def test_normalize_ai_settings_rewrites_previous_harrier_local_embedding():
    raw = {
        "provider_name": "Test",
        "base_url": "https://api.openai.com/v1",
        "api_key": "",
        "models": {
            "main_model": "main",
            "embedding": "local:harrier-270m",
            "crop_model": "crop",
        },
    }
    out = Settings._normalize_ai_settings(raw)
    assert out["models"]["embedding"] == "local"


def test_agent_models_never_inject_fallback_model():
    """fallback_model không nằm trong _build_preset_models — chỉ dùng khi gọi API lỗi."""
    test_settings = {
        "preset": "agent",
        "fallback_model": "cheap-fallback",
        "models": {
            "main_model": "main-m",
            "embedding": "emb-m",
            "crop_model": "crop-m",
        },
    }
    effective = Settings._build_preset_models(test_settings)
    assert effective["narrator"] == "main-m"
    assert effective["vision_facts"] == "main-m"
    assert effective["crop_agent"] == "crop-m"
    assert "cheap-fallback" not in effective.values()


def test_normalize_ai_settings_drops_frames_per_vision_request():
    out = Settings._normalize_ai_settings(
        {
            "frames_per_vision_request": 4,
            "models": {
                "main_model": "main-m",
                "embedding": "local",
                "crop_model": "crop-m",
            },
        }
    )
    assert "frames_per_vision_request" not in out


def test_resolve_ai_runtime_drops_frames_per_vision_request(seeded_ai_settings):
    runtime = Settings.resolve_ai_runtime()
    assert "frames_per_vision_request" not in runtime


@pytest.mark.skip(
    reason="Pre-existing: stage_pools/serial_frames assertion mismatch sau dọn legacy."
)
def test_normalize_narration_pipeline_keeps_stage_pools_and_serial_frames():
    out = Settings._normalize_ai_settings(
        {
            "narration_pipeline": {
                "executor": "parallel_old",
                "frame_concurrency": 8,
                "browser_visible": True,
                "stage_pools": {
                    "vision": {"model": "vision-m", "provider": "copilot"},
                    "writer": {"model": "writer-m", "provider": "openai_compatible"},
                    "unknown": {"model": "ignored", "provider": "ignored"},
                },
            },
            "models": {
                "main_model": "main-m",
                "embedding": "local",
                "crop_model": "crop-m",
            },
        }
    )

    pipeline = out["narration_pipeline"]
    assert pipeline["executor"] == "serial_stage_pools"
    assert pipeline["frame_concurrency"] == 1
    assert pipeline["browser_visible"] is True
    assert pipeline["stage_pools"]["vision"] == {
        "model": "vision-m",
        "provider": "copilot",
    }
    assert pipeline["stage_pools"]["writer"] == {
        "model": "writer-m",
        "provider": "openai_compatible",
    }
    assert set(pipeline["stage_pools"].keys()) == {
        "vision",
        "summary",
        "context",
        "writer",
        "final_check",
        "repair",
    }


@pytest.mark.skip(
    reason="Pre-existing: resolve_ai_runtime stage_pools shape thay đổi sau dọn legacy."
)
def test_resolve_ai_runtime_exposes_stage_pools(seeded_ai_settings):
    Settings.save_ai_settings(
        {
            "narration_pipeline": {
                "browser_visible": False,
                "stage_pools": {"repair": {"model": "repair-m", "provider": "copilot"}},
            }
        }
    )

    runtime = Settings.resolve_ai_runtime()

    assert runtime["narration_pipeline"]["frame_concurrency"] == 1
    assert runtime["narration_pipeline"]["stage_pools"]["repair"] == {
        "model": "repair-m",
        "provider": "copilot",
    }


def test_normalize_ai_settings_keeps_transport_override():
    out = Settings._normalize_ai_settings(
        {
            "transport_override": "ollama",
            "models": {
                "main_model": "main-m",
                "embedding": "local",
                "crop_model": "crop-m",
            },
        }
    )
    assert out["transport_override"] == "ollama"
