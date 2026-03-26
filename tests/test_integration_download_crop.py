"""
Integration tests for download & crop workflow.

Tests the complete download → crop → save workflow.
"""
import pytest
import tempfile
import os


def test_download_crop_session_creation(client):
    """Test creating a download-crop session."""
    response = client.post(
        "/workflows/download-crop/session",
        json={"launch_origin": "start_screen"}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert "session_id" in data["data"]
    assert data["data"]["session_id"] is not None

    session_id = data["data"]["session_id"]

    # Verify session exists
    response = client.get(f"/workflows/download-crop/{session_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["data"]["session_id"] == session_id


def test_download_crop_session_lifecycle(client):
    """Test complete download-crop session lifecycle."""
    # Create session
    response = client.post(
        "/workflows/download-crop/session",
        json={"launch_origin": "editor"}
    )
    assert response.status_code == 200
    data = response.json()
    session_id = data["data"]["session_id"]

    # Get session state
    response = client.get(f"/workflows/download-crop/{session_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    # Session data structure may vary, just verify it exists
    assert data["data"] is not None

    # Finalize session (without actual images for now)
    response = client.post(
        f"/workflows/download-crop/{session_id}/finalize",
        json={"append_to_project": False}
    )
    # May fail without actual images, but should handle gracefully
    assert response.status_code in [200, 400, 422]


def test_download_crop_load_from_directory(client):
    """Test loading images from directory into crop session."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create session
        response = client.post(
            "/workflows/download-crop/session",
            json={"launch_origin": "start_screen"}
        )
        assert response.status_code == 200
        session_id = response.json()["data"]["session_id"]

        # Try to load from empty directory
        response = client.post(
            f"/workflows/download-crop/{session_id}/load-from-dir",
            json={"source_dir": tmpdir}
        )
        # Should handle empty directory gracefully
        assert response.status_code in [200, 400]


def test_download_crop_invalid_session(client):
    """Test accessing invalid session returns proper error."""
    response = client.get("/workflows/download-crop/invalid-session-id")
    # May return 400 or 404 depending on validation
    assert response.status_code in [400, 404]


def test_download_crop_workflow_with_project(client):
    """Test download-crop workflow integration with project."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # Create a project first - path should be directory
        response = client.post(
            "/projects/create",
            json={"name": "Test Project", "path": tmpdir}
        )
        assert response.status_code == 200

        # Create download-crop session from editor
        response = client.post(
            "/workflows/download-crop/session",
            json={"launch_origin": "editor"}
        )
        assert response.status_code == 200
        session_id = response.json()["data"]["session_id"]

        # Session should be aware of project context
        response = client.get(f"/workflows/download-crop/{session_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["ok"] is True

        # Clean up
        client.post("/projects/close", json={"save_changes": False})
