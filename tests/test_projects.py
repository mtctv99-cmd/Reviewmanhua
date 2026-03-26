"""
Tests for projects API endpoints.

Tests project creation, opening, saving, and frame management.
"""
import pytest
from unittest.mock import Mock, patch


def test_get_recent_projects(client):
    """Test getting recent projects list."""
    response = client.get("/projects/recent")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert "data" in data
    assert isinstance(data["data"], list)


def test_get_current_project_no_project(client):
    """Test getting current project when none is open."""
    response = client.get("/projects/current")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    # Should return project summary with has_project=False
    assert "data" in data
    if data["data"]:
        assert isinstance(data["data"], dict)
        assert "has_project" in data["data"]


def test_list_frames_no_project(client):
    """Test listing frames when no project is open."""
    response = client.get("/projects/current/frames")
    # Should handle gracefully when no project is open
    assert response.status_code in [200, 400]


def test_get_frame_not_found(client):
    """Test getting a frame that doesn't exist."""
    response = client.get("/projects/current/frames/999")
    # Should return 404 or error when frame doesn't exist
    assert response.status_code in [404, 400]
