"""
Tests for projects API endpoints.

Tests project creation, opening, saving, and frame management.
"""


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


def test_list_frames_falls_back_to_pipeline_narration_when_row_text_empty():
    from app_backend.services.project_service import ProjectService

    service = ProjectService()
    service.manager.new_project()
    service.manager.add_rows([("frame.png", "", "", "", None)])
    service.manager.update_frame_pipeline_state(
        0,
        {
            "status": "completed",
            "caption": "",
            "narration_text": "Text đã sinh nhưng row text bị stale.",
        },
    )

    frames = service.list_frames()

    assert frames[0]["text"] == "Text đã sinh nhưng row text bị stale."
    assert frames[0]["pipeline_state"]["status"] == "completed"


def test_project_service_clears_and_saves_generated_text():
    from app_backend.services.project_service import ProjectService

    service = ProjectService()
    service.manager.new_project()
    service.manager.add_rows([("frame.png", "", "Text cũ", "", None)])
    service.manager.update_frame_pipeline_state(
        0,
        {
            "status": "completed",
            "caption": "Caption cũ",
            "narration_text": "Text cũ",
            "needs_review": True,
        },
    )

    service.clear_generated_frame_texts(0)
    cleared = service.list_frames()[0]

    assert cleared["text"] == ""
    assert cleared["pipeline_state"]["caption"] == ""
    assert cleared["pipeline_state"]["narration_text"] == ""
    assert cleared["pipeline_state"]["needs_review"] is False

    service.save_generated_frame_text(0, "Text mới")
    updated = service.list_frames()[0]

    assert updated["text"] == "Text mới"
    assert updated["pipeline_state"]["caption"] == "Text mới"
    assert updated["pipeline_state"]["narration_text"] == "Text mới"
    assert updated["pipeline_state"]["status"] == "completed"
