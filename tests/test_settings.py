"""
Tests for settings API endpoints.

Tests settings retrieval and updates.
"""
import pytest


def test_get_ai_settings(client):
    """Test getting AI settings."""
    response = client.get("/settings/ai")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert "data" in data
    assert isinstance(data["data"], dict)


def test_load_models_without_base_url(client):
    """Test loading models without providing base URL."""
    response = client.post(
        "/settings/ai/load-models",
        json={"base_url": "", "api_key": ""}
    )
    # Should return 400 or 422 for validation error
    assert response.status_code in [400, 422]
