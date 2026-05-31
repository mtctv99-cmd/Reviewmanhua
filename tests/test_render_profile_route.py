"""GET /render/profile + POST /render/profile."""

import pytest
from fastapi.testclient import TestClient

from app_backend.core.settings import Settings
from app_backend.main import app


@pytest.fixture(autouse=True)
def isolated_settings_file(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(Settings, "_json_file", str(settings_path))
    yield
    monkeypatch.setattr(Settings, "_json_file", None)


@pytest.fixture
def client():
    return TestClient(app)


def test_get_render_profile_returns_defaults(client):
    response = client.get("/render/profile")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    profile = body["data"]["profile"]
    assert profile["tts"]["engine"] == "omnivoice"
    assert profile["output"]["resolution"] == "720p"
    assert "voices_by_engine" in body["data"]["options"]


def test_post_render_profile_persists(client):
    response = client.post(
        "/render/profile",
        json={
            "tts": {"engine": "google", "voice_id": "vi-VN-Wavenet-A"},
            "logo": {"enabled": True, "file_path": "x.png"},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["data"]["tts"]["engine"] == "google"
    assert body["data"]["logo"]["enabled"] is True

    follow = client.get("/render/profile")
    assert follow.json()["data"]["profile"]["tts"]["engine"] == "google"


def test_post_render_profile_clamps_invalid(client):
    response = client.post(
        "/render/profile",
        json={"audio": {"frame_silence_seconds": 99.0}},
    )
    assert response.status_code == 200
    assert response.json()["data"]["audio"]["frame_silence_seconds"] == 3.0
