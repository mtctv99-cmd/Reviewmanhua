"""
Tests for API endpoints.

Tests the health check and basic API functionality.
"""
import pytest


def test_health_endpoint(client):
    """Test that health endpoint returns OK."""
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    # Health endpoint returns ApiResponse format
    assert data["ok"] is True
    assert data["data"] is not None


def test_cors_headers(client):
    """Test that CORS headers are set correctly."""
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        }
    )
    assert response.status_code == 200
    assert "access-control-allow-origin" in response.headers


def test_invalid_endpoint(client):
    """Test that invalid endpoints return 404."""
    response = client.get("/invalid-endpoint")
    assert response.status_code == 404
