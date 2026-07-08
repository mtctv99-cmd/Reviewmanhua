"""Tests for Vbee TTS client."""

from __future__ import annotations

from unittest.mock import patch, ANY

from app_backend.services.vbee_tts_client import (
    _extract_audio_bytes,
    _resolve_timeout_seconds,
    fetch_vbee_voices_from_server,
    get_effective_vbee_tts_url,
)


class FakeResponse:
    def __init__(self, data=None, content=b"", content_type="application/json"):
        self._data = data
        self.content = content
        self.headers = {"content-type": content_type}

    def json(self):
        return self._data

    def raise_for_status(self):
        return None


def test_get_effective_vbee_tts_url_returns_string():
    url = get_effective_vbee_tts_url()
    assert isinstance(url, str)


def test_local_vbee_timeout_defaults_to_30_seconds(monkeypatch):
    monkeypatch.delenv("VBEE_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setattr(
        "app_backend.services.vbee_tts_client._resolve_tts_url",
        lambda: "http://192.168.1.117:8090",
    )

    assert _resolve_timeout_seconds() == 30


@patch("app_backend.services.vbee_tts_client.requests.get")
def test_fetch_vbee_voices_mocked(mock_get):
    mock_get.return_value.status_code = 200
    mock_get.return_value.json.return_value = {"data": [{"code": "test_voice", "name": "Test Voice"}]}
    voices = fetch_vbee_voices_from_server("https://vbee.example.com", "test-key")
    assert isinstance(voices, list)
    mock_get.assert_called_once()


@patch("app_backend.services.vbee_tts_client.time.sleep", lambda _seconds: None)
@patch("app_backend.services.vbee_tts_client.requests.get")
def test_extract_audio_bytes_polls_task_before_fetching_relative_audio_url(mock_get):
    mock_get.side_effect = [
        FakeResponse({"status": "PROCESSING", "result_audio_path": None}),
        FakeResponse({"status": "COMPLETED", "result_audio_path": "/tmp/out.wav"}),
        FakeResponse(content=b"ID3 audio", content_type="audio/mpeg"),
    ]
    resp = FakeResponse(
        {
            "task_id": "0798d45e-5897-4510-aed9-82883fbce044",
            "status": "PENDING",
            "task_url": "/api/tasks/0798d45e-5897-4510-aed9-82883fbce044",
            "audio_url": "/api/tasks/0798d45e-5897-4510-aed9-82883fbce044/audio",
        }
    )

    audio = _extract_audio_bytes(resp, base_url="http://192.168.1.117:8090/api/tts/text")

    assert audio == b"ID3 audio"
    assert mock_get.call_args_list[0].args[0] == (
        "http://192.168.1.117:8090/api/tasks/0798d45e-5897-4510-aed9-82883fbce044"
    )
    assert mock_get.call_args_list[-1].args[0] == (
        "http://192.168.1.117:8090/api/tasks/0798d45e-5897-4510-aed9-82883fbce044/audio"
    )
    assert mock_get.call_args_list[-1].kwargs == {"headers": ANY, "timeout": 300}
