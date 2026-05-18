"""
Test configuration and fixtures for MK Studio backend.

This module provides pytest configuration and common fixtures
for testing backend services.
"""

import pytest
from fastapi.testclient import TestClient

from app_backend.core.settings import Settings
from app_backend.main import create_app


@pytest.fixture
def client():
    """
    Create a FastAPI test client.

    Returns:
        TestClient: FastAPI test client for making requests

    Example:
        >>> def test_health(client):
        ...     response = client.get("/health")
        ...     assert response.status_code == 200
    """
    app = create_app()
    return TestClient(app)


@pytest.fixture(autouse=True)
def isolated_settings_file(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(Settings, "_json_file", str(settings_path))


@pytest.fixture
def mock_settings(tmp_path):
    """
    Create a temporary settings file for testing.

    Args:
        tmp_path: pytest temporary directory fixture

    Returns:
        str: Path to temporary settings file

    Example:
        >>> def test_settings(mock_settings):
        ...     # Use mock_settings path for testing
        ...     pass
    """
    settings_file = tmp_path / "settings.json"
    settings_file.write_text("{}")
    return str(settings_file)


@pytest.fixture
def sample_project_data():
    """
    Provide sample project data for testing.

    Returns:
        dict: Sample project data

    Example:
        >>> def test_project_creation(sample_project_data):
        ...     project = create_project(sample_project_data)
        ...     assert project["name"] == sample_project_data["name"]
    """
    return {
        "name": "Test Project",
        "frames": [{"image": "test_image.jpg", "text": "Test text", "status": "pending"}],
        "metadata": {"created_at": "2026-03-26T03:30:00Z"},
    }
