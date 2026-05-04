"""Tests for vision chunk size API endpoints."""
import pytest
from fastapi.testclient import TestClient
from app_backend.main import create_app
from app_backend.core.settings import Settings


@pytest.fixture
def client():
    """Create test client."""
    app = create_app()
    return TestClient(app)


def test_get_vision_chunk_size_endpoint(client):
    """Test GET /settings/vision-chunk-size endpoint."""
    response = client.get("/settings/vision-chunk-size")
    assert response.status_code == 200

    data = response.json()
    assert data["ok"] is True
    assert "chunk_size" in data["data"]
    assert data["data"]["chunk_size"] in [3, 5, 10]


def test_set_vision_chunk_size_endpoint_valid(client):
    """Test POST /settings/vision-chunk-size with valid values."""
    for size in [3, 5, 10]:
        response = client.post(
            "/settings/vision-chunk-size",
            json={"chunk_size": size}
        )
        assert response.status_code == 200

        data = response.json()
        assert data["ok"] is True
        assert data["data"]["chunk_size"] == size

        # Verify it was saved
        assert Settings.get_vision_chunk_size() == size


def test_set_vision_chunk_size_endpoint_invalid(client):
    """Test POST /settings/vision-chunk-size with invalid value."""
    response = client.post(
        "/settings/vision-chunk-size",
        json={"chunk_size": 7}
    )
    assert response.status_code == 200

    data = response.json()
    assert data["ok"] is False
    assert "không hợp lệ" in data["error"]


def test_set_vision_chunk_size_endpoint_missing_field(client):
    """Test POST /settings/vision-chunk-size without chunk_size field."""
    response = client.post(
        "/settings/vision-chunk-size",
        json={}
    )
    assert response.status_code == 200

    data = response.json()
    assert data["ok"] is False
    assert "Thiếu chunk_size" in data["error"]


def test_vision_chunk_size_persists_across_requests(client):
    """Test that vision chunk size persists across multiple requests."""
    # Set to 10
    response = client.post(
        "/settings/vision-chunk-size",
        json={"chunk_size": 10}
    )
    assert response.json()["ok"] is True

    # Get and verify
    response = client.get("/settings/vision-chunk-size")
    assert response.json()["data"]["chunk_size"] == 10

    # Set to 3
    response = client.post(
        "/settings/vision-chunk-size",
        json={"chunk_size": 3}
    )
    assert response.json()["ok"] is True

    # Get and verify again
    response = client.get("/settings/vision-chunk-size")
    assert response.json()["data"]["chunk_size"] == 3
