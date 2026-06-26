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


@pytest.fixture(autouse=True)
def isolated_story_db(tmp_path, monkeypatch):
    """Cô lập story DB cho mỗi test: trỏ env path → tmp + reset singleton.

    Trước fix này, mọi test gọi StoryContextService.get_instance() đều ghi
    vào data/story_context/story_context.db ở repo root, đẻ ra hàng nghìn
    story arc rác (1827 entries từ pytest fixtures). Giờ mỗi test có DB
    riêng dưới tmp_path và singleton bị reset trước+sau.
    """
    db_path = tmp_path / "story_context.db"
    monkeypatch.setenv("MK_STUDIO_STORY_DB_PATH", str(db_path))
    from app_backend.core.story_context_service import StoryContextService

    StoryContextService.reset_instance()
    yield
    StoryContextService.reset_instance()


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
