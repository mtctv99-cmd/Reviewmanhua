"""
Tests for project manager core functionality.

Tests project creation, loading, saving, and frame management.
"""

import os
import tempfile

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


def test_project_manager_save_keeps_previous_backup():
    """Saving over an existing project should keep the previous valid file."""
    with tempfile.TemporaryDirectory() as tmpdir:
        project_file = os.path.join(tmpdir, "test_project.mk")
        backup_file = project_file + ".bak"

        manager = ProjectManager()
        manager.new_project()
        manager.project_name = "First"
        manager.save_project(project_file)

        manager.project_name = "Second"
        manager.save_project(project_file)

        current = ProjectManager()
        assert current.load_project(project_file) is True
        assert current.project_name == "Second"

        previous = ProjectManager()
        assert os.path.exists(backup_file)
        assert previous.load_project(backup_file) is True
        assert previous.project_name == "First"


def test_project_manager_save_failure_leaves_current_file_intact():
    """Invalid data must fail before touching the existing project file."""
    with tempfile.TemporaryDirectory() as tmpdir:
        project_file = os.path.join(tmpdir, "test_project.mk")

        manager = ProjectManager()
        manager.new_project()
        manager.project_name = "Stable"
        manager.save_project(project_file)
        before = open(project_file, "rb").read()

        manager.project_settings["bad"] = object()
        try:
            manager.save_project(project_file)
        except TypeError:
            pass
        else:
            raise AssertionError("Expected non-serializable project data to fail")

        assert open(project_file, "rb").read() == before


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


def test_project_manager_update_pipeline_settings_ignores_control_flags():
    """Control flags should affect behavior, not be persisted into pipeline settings."""
    manager = ProjectManager()
    manager.new_project()

    manager.update_pipeline_settings(
        record_history=False,
        emit_change=False,
        agent_runtime_state={"chapter_script": "abc"},
    )

    pipeline = manager.get_pipeline_settings()
    assert pipeline["agent_runtime_state"]["chapter_script"] == "abc"
    assert "record_history" not in pipeline
    assert "emit_change" not in pipeline
