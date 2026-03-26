"""
Integration tests for project lifecycle workflows.

Tests complete workflows from project creation to closing.
"""
import pytest
import tempfile
import os
from pathlib import Path


def test_project_lifecycle_create_save_close(client):
    """Test complete project lifecycle: create → save → close."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create project - path should be directory, not file
        response = client.post(
            "/projects/create",
            json={"name": "Test Project", "path": tmpdir}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["ok"] is True
        assert data["data"] is not None

        # Verify current project
        response = client.get("/projects/current")
        assert response.status_code == 200
        data = response.json()
        assert data["ok"] is True
        assert data["data"]["has_project"] is True
        assert data["data"]["name"] == "Test Project"

        # Save project
        response = client.post(
            "/projects/save",
            json={"path": None}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["ok"] is True

        # Verify file exists (project creates Test Project.mk in tmpdir)
        project_file = os.path.join(tmpdir, "Test Project.mk")
        assert os.path.exists(project_file)

        # Close project
        response = client.post(
            "/projects/close",
            json={"save_changes": False}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["ok"] is True

        # Verify no current project
        response = client.get("/projects/current")
        assert response.status_code == 200
        data = response.json()
        assert data["data"]["has_project"] is False


def test_project_open_existing(client):
    """Test opening an existing project file."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create and save a project first
        response = client.post(
            "/projects/create",
            json={"name": "Existing Project", "path": tmpdir}
        )
        assert response.status_code == 200

        response = client.post(
            "/projects/save",
            json={"path": None}
        )
        assert response.status_code == 200

        # Get the actual project file path
        project_file = os.path.join(tmpdir, "Existing Project.mk")
        assert os.path.exists(project_file)

        # Close it
        response = client.post(
            "/projects/close",
            json={"save_changes": False}
        )
        assert response.status_code == 200

        # Now open the existing project
        response = client.post(
            "/projects/open",
            json={"path": project_file}
        )
        assert response.status_code == 200
        data = response.json()
        assert data["ok"] is True
        assert data["data"] is not None

        # Verify it's the current project
        response = client.get("/projects/current")
        assert response.status_code == 200
        data = response.json()
        assert data["data"]["has_project"] is True
        assert data["data"]["name"] == "Existing Project"


def test_project_recent_list_updates(client):
    """Test that recent projects list updates correctly."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create first project
        response = client.post(
            "/projects/create",
            json={"name": "Project 1", "path": tmpdir}
        )
        assert response.status_code == 200

        response = client.post("/projects/save", json={"path": None})
        assert response.status_code == 200

        # Get recent projects
        response = client.get("/projects/recent")
        assert response.status_code == 200
        data = response.json()
        assert data["ok"] is True
        recent = data["data"]
        assert isinstance(recent, list)
        # Should have at least the project we just created
        assert len(recent) >= 1
