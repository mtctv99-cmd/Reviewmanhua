"""
Tests for project manager core functionality.

Tests project creation, loading, saving, and frame management.
"""
import pytest
import tempfile
import os
from app_backend.core.project_manager import ProjectManager


def test_project_manager_initialization():
    """Test that ProjectManager initializes correctly."""
    manager = ProjectManager()
    assert manager.project_name == ""
    assert manager.file_path is None


def test_project_manager_new_project():
    """Test creating a new project."""
    manager = ProjectManager()
    manager.new_project()
    assert manager.project_name == ""
    assert manager.file_path is None


def test_project_manager_save_and_load():
    """Test saving and loading a project."""
    with tempfile.TemporaryDirectory() as tmpdir:
        project_file = os.path.join(tmpdir, "test_project.mk")

        # Create and save project
        manager = ProjectManager()
        manager.new_project()
        manager.project_name = "Test Project"
        manager.save_project(project_file)

        # Verify file exists
        assert os.path.exists(project_file)

        # Load project
        manager2 = ProjectManager()
        result = manager2.load_project(project_file)
        assert result is True
        assert manager2.project_name == "Test Project"
        assert manager2.file_path == project_file


def test_project_manager_has_unsaved_changes():
    """Test unsaved changes detection."""
    manager = ProjectManager()
    manager.new_project()

    # Check unsaved changes
    has_changes = manager.has_unsaved_changes()
    assert isinstance(has_changes, bool)


def test_project_manager_close_project():
    """Test closing a project."""
    manager = ProjectManager()
    manager.new_project()
    manager.project_name = "Test"

    manager.close_project()

    # After closing, project should be reset
    assert manager.project_name == ""
    assert manager.file_path is None


def test_project_manager_get_recent_projects():
    """Test getting recent projects list."""
    manager = ProjectManager()
    recent = manager.get_recent_projects()

    assert isinstance(recent, list)
    # Each item should be a dict with project info
    for item in recent:
        assert isinstance(item, dict)


def test_project_manager_story_context():
    """Test story context operations."""
    manager = ProjectManager()
    manager.new_project()

    # Get story context
    context = manager.get_story_context()
    assert isinstance(context, dict)
