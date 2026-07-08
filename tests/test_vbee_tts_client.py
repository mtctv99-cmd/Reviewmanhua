"""Tests for Vbee TTS client."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from app_backend.services.vbee_tts_client import fetch_vbee_voices_from_server, get_effective_vbee_tts_url


def test_get_effective_vbee_tts_url_returns_string():
    url = get_effective_vbee_tts_url()
    assert isinstance(url, str)


@patch("app_backend.services.vbee_tts_client.requests.get")
def test_fetch_vbee_voices_mocked(mock_get):
    mock_get.return_value.status_code = 200
    mock_get.return_value.json.return_value = {"data": [{"code": "test_voice", "name": "Test Voice"}]}
    voices = fetch_vbee_voices_from_server("https://vbee.example.com", "test-key")
    assert isinstance(voices, list)
    mock_get.assert_called_once()
