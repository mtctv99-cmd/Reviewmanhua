"""RenderVideoService.run(profile=...) -- resolve dung nguon, khong ghi dia."""

import pytest

from app_backend.core.settings import Settings
from app_backend.services.render_video_service import RenderVideoService


@pytest.fixture(autouse=True)
def isolated_settings_file(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(Settings, "_json_file", str(settings_path))
    yield
    monkeypatch.setattr(Settings, "_json_file", None)


def test_resolve_profile_prefers_body_then_global():
    Settings.save_render_profile({"tts": {"engine": "edge", "voice_id": "global-v"}})
    body_profile = {"tts": {"engine": "google", "voice_id": "body-v"}}
    resolved = RenderVideoService._resolve_profile(body_profile)
    assert resolved["tts"]["engine"] == "google"
    assert resolved["tts"]["voice_id"] == "body-v"


def test_resolve_profile_falls_back_to_global_when_body_none():
    Settings.save_render_profile({"tts": {"engine": "vbee", "voice_id": "g"}})
    resolved = RenderVideoService._resolve_profile(None)
    assert resolved["tts"]["engine"] == "vbee"


def test_resolve_profile_ephemeral_does_not_persist():
    Settings.save_render_profile({"tts": {"engine": "edge", "voice_id": "global-v"}})
    body_profile = {"tts": {"engine": "google", "voice_id": "ephemeral-v"}}

    RenderVideoService._resolve_profile(body_profile)

    on_disk = Settings.load_render_profile()
    assert on_disk["tts"]["engine"] == "edge"
    assert on_disk["tts"]["voice_id"] == "global-v"


def test_resolve_profile_clamps_through_schema():
    body_profile = {"audio": {"frame_silence_seconds": 99.0}}
    resolved = RenderVideoService._resolve_profile(body_profile)
    assert resolved["audio"]["frame_silence_seconds"] == 3.0
