"""Test writer batch size API endpoints."""
import json
import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from app_backend.core.settings import Settings
from app_backend.main import create_app


@pytest.fixture
def temp_settings_file():
    """Create temporary settings file."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        temp_path = f.name
        f.write('{}')

    # Override settings file path
    original_file = Settings._json_file
    Settings._json_file = temp_path

    yield temp_path

    # Restore original and cleanup
    Settings._json_file = original_file
    if os.path.exists(temp_path):
        os.unlink(temp_path)


@pytest.fixture
def client(temp_settings_file):
    """Create test client."""
    app = create_app()
    return TestClient(app)


def test_get_writer_batch_size_default(client):
    """Test GET returns default batch size."""
    response = client.get("/settings/writer-batch-size")
    assert response.status_code == 200

    data = response.json()
    assert data["ok"] is True
    assert data["data"]["batch_size"] == 25


def test_set_writer_batch_size_valid(client):
    """Test POST with valid batch sizes."""
    for size in [25, 50, 75, 100]:
        response = client.post(
            "/settings/writer-batch-size",
            json={"batch_size": size}
        )
        assert response.status_code == 200

        data = response.json()
        assert data["ok"] is True
        assert data["data"]["batch_size"] == size

        # Verify it persists
        get_response = client.get("/settings/writer-batch-size")
        get_data = get_response.json()
        assert get_data["data"]["batch_size"] == size


def test_set_writer_batch_size_invalid(client):
    """Test POST with invalid batch size."""
    response = client.post(
        "/settings/writer-batch-size",
        json={"batch_size": 30}
    )
    assert response.status_code == 200

    data = response.json()
    assert data["ok"] is False
    assert "không hợp lệ" in data["error"]


def test_set_writer_batch_size_missing_field(client):
    """Test POST without batch_size field."""
    response = client.post(
        "/settings/writer-batch-size",
        json={}
    )
    assert response.status_code == 200

    data = response.json()
    assert data["ok"] is False
    assert "Thiếu batch_size" in data["error"]


def test_set_writer_batch_size_invalid_type(client):
    """Test POST with invalid type."""
    response = client.post(
        "/settings/writer-batch-size",
        json={"batch_size": "invalid"}
    )
    assert response.status_code == 200

    data = response.json()
    assert data["ok"] is False


def test_writer_batch_size_persistence(client):
    """Test batch size persists across requests."""
    # Set to 75
    client.post("/settings/writer-batch-size", json={"batch_size": 75})

    # Get multiple times
    for _ in range(3):
        response = client.get("/settings/writer-batch-size")
        data = response.json()
        assert data["data"]["batch_size"] == 75


def test_writer_batch_size_boundary_values(client):
    """Test boundary values."""
    # Minimum
    response = client.post("/settings/writer-batch-size", json={"batch_size": 25})
    assert response.json()["ok"] is True

    # Maximum
    response = client.post("/settings/writer-batch-size", json={"batch_size": 100})
    assert response.json()["ok"] is True

    # Below minimum
    response = client.post("/settings/writer-batch-size", json={"batch_size": 10})
    assert response.json()["ok"] is False

    # Above maximum
    response = client.post("/settings/writer-batch-size", json={"batch_size": 200})
    assert response.json()["ok"] is False


def test_writer_batch_size_sequence(client):
    """Test setting different sizes in sequence."""
    sizes = [25, 50, 75, 100, 50, 25]

    for size in sizes:
        # Set
        post_response = client.post(
            "/settings/writer-batch-size",
            json={"batch_size": size}
        )
        assert post_response.json()["ok"] is True

        # Verify
        get_response = client.get("/settings/writer-batch-size")
        assert get_response.json()["data"]["batch_size"] == size
