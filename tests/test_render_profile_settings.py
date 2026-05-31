"""load_render_profile / save_render_profile + migration mem tu key cu."""

import pytest

from app_backend.core.settings import Settings


@pytest.fixture(autouse=True)
def isolated_settings_file(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(Settings, "_json_file", str(settings_path))
    yield
    monkeypatch.setattr(Settings, "_json_file", None)


def test_render_profile_default_when_missing():
    profile = Settings.load_render_profile()
    assert profile["tts"]["engine"] == "omnivoice"
    assert profile["audio"]["frame_silence_seconds"] == 0.35
    assert profile["logo"]["enabled"] is False
    assert profile["background"]["mode"] == "blur"
    assert profile["output"]["resolution"] == "720p"


def test_render_profile_save_round_trip():
    saved = Settings.save_render_profile(
        {
            "tts": {"engine": "vbee", "voice_id": "ngoc-huyen-id"},
            "audio": {"frame_silence_seconds": 0.6, "master_volume": 1.2},
            "logo": {"enabled": True, "file_path": "x.png"},
        }
    )
    assert saved["tts"]["engine"] == "vbee"
    assert saved["audio"]["frame_silence_seconds"] == 0.6
    assert saved["logo"]["enabled"] is True

    reloaded = Settings.load_render_profile()
    assert reloaded["tts"]["voice_id"] == "ngoc-huyen-id"
    assert reloaded["logo"]["file_path"] == "x.png"


def test_render_profile_save_clamps_invalid_values():
    saved = Settings.save_render_profile(
        {
            "audio": {"frame_silence_seconds": 99.0, "master_volume": -3.0},
            "logo": {"max_width_pct": 99.0, "margin_px": 9999},
        }
    )
    assert saved["audio"]["frame_silence_seconds"] == 3.0
    assert saved["audio"]["master_volume"] == 0.0
    assert saved["logo"]["max_width_pct"] == 45.0
    assert saved["logo"]["margin_px"] == 200


def test_render_profile_migrates_from_legacy_keys_when_profile_absent():
    Settings.save_tts_tool_defaults(engine="vbee", voice_id="legacy-vbee", mode="per_frame")
    Settings.save_render_tool_defaults(
        logo_enabled=True,
        logo_file_path="legacy_logo.png",
        logo_position="tl",
        logo_margin_px=24,
        logo_max_width_pct=20.0,
        frame_silence_seconds=0.7,
        auto_zoom_enabled=False,
    )

    profile = Settings.load_render_profile()
    assert profile["tts"]["engine"] == "vbee"
    assert profile["tts"]["voice_id"] == "legacy-vbee"
    assert profile["audio"]["frame_silence_seconds"] == 0.7
    assert profile["animation"]["auto_zoom_enabled"] is False
    assert profile["logo"]["enabled"] is True
    assert profile["logo"]["file_path"] == "legacy_logo.png"
    assert profile["logo"]["position"] == "tl"
    assert profile["logo"]["margin_px"] == 24
    assert profile["logo"]["max_width_pct"] == 20.0


def test_render_profile_does_not_overwrite_existing_profile_with_legacy():
    Settings.save_render_profile({"tts": {"engine": "google", "voice_id": "g-vi"}})
    Settings.save_tts_tool_defaults(engine="vbee", voice_id="legacy", mode="per_frame")

    profile = Settings.load_render_profile()
    assert profile["tts"]["engine"] == "google"
    assert profile["tts"]["voice_id"] == "g-vi"
