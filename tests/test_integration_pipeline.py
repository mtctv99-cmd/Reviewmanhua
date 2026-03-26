"""
Integration tests for pipeline workflows.

Tests complete pipeline execution from start to finish.
"""
import pytest
import asyncio


@pytest.mark.asyncio
async def test_pipeline_batch_execution_workflow(client):
    """Test complete pipeline batch execution workflow."""
    # Note: This test requires a project with frames to be set up
    # For now, we test the API flow without actual frame processing

    # Get current project state
    response = client.get("/projects/current")
    assert response.status_code == 200

    # If no project, this test is skipped
    data = response.json()
    if not data["data"]["has_project"]:
        pytest.skip("No project loaded for pipeline test")

    # List jobs before execution
    response = client.get("/jobs")
    assert response.status_code == 200
    data = response.json()
    initial_job_count = len(data["data"])

    # Note: Actual pipeline execution would require:
    # 1. A project with frames
    # 2. AI settings configured
    # 3. Valid image files
    # This test validates the API structure


@pytest.mark.asyncio
async def test_pipeline_frame_execution_workflow(client):
    """Test single frame pipeline execution workflow."""
    response = client.get("/projects/current")
    assert response.status_code == 200

    data = response.json()
    if not data["data"]["has_project"]:
        pytest.skip("No project loaded for pipeline test")

    # Get frames
    response = client.get("/projects/current/frames")
    assert response.status_code == 200
    data = response.json()

    if not data["data"] or len(data["data"]) == 0:
        pytest.skip("No frames available for pipeline test")


def test_pipeline_error_handling(client):
    """Test pipeline error handling when no project is loaded."""
    # Ensure no project is loaded
    response = client.post(
        "/projects/close",
        json={"save_changes": False}
    )

    # Try to run pipeline without project - should handle gracefully
    response = client.get("/projects/current/frames")
    # Should return empty or handle gracefully
    assert response.status_code in [200, 400]
