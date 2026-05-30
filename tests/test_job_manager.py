"""
Tests for job manager functionality.

Tests the job execution, cancellation, and error handling.
"""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

from app_backend.jobs.manager import JobManager


@pytest.fixture
def job_manager():
    """Create a JobManager with mocked dependencies."""
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    narration_pipeline_service = Mock()
    render_video_service = Mock()
    return JobManager(event_hub, project_service, narration_pipeline_service, render_video_service)


@pytest.mark.asyncio
async def test_job_execution(job_manager):
    """Test that jobs execute successfully."""
    manager = job_manager

    # Test enqueue_tool method
    job = await manager.enqueue_tool("test-tool", {"test": "data"})
    assert job is not None
    assert job.id is not None
    assert job.type == "tool.test-tool"
    assert job.status in ["pending", "running", "queued"]


@pytest.mark.asyncio
async def test_job_cancellation(job_manager):
    """Test that jobs can be cancelled."""
    manager = job_manager

    # Enqueue a job
    job = await manager.enqueue_tool("test-tool", {"test": "data"})
    await asyncio.sleep(0.1)  # Let job start

    # Cancel the job
    result = await manager.cancel(job.id)
    assert result["cancelled"] is True
    assert result["job_id"] == job.id

    # Check job status
    cancelled_job = manager.get_job(job.id)
    assert cancelled_job is not None
    assert cancelled_job.status in {"stopping", "cancelled"}


@pytest.mark.asyncio
async def test_job_error_handling(job_manager):
    """Test that job errors are handled correctly."""
    manager = job_manager

    # Test retry on non-existent job
    result = await manager.retry("nonexistent-job-id")
    assert result is None


@pytest.mark.asyncio
async def test_job_list(job_manager):
    """Test listing all jobs."""
    manager = job_manager

    # Submit multiple jobs
    job1 = await manager.enqueue_tool("test1", {"data": "1"})
    job2 = await manager.enqueue_tool("test2", {"data": "2"})

    jobs = manager.list_jobs()
    assert len(jobs) >= 2
    job_ids = [job["id"] for job in jobs]
    assert job1.id in job_ids
    assert job2.id in job_ids
