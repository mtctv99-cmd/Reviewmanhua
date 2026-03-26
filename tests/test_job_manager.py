"""
Tests for job manager functionality.

Tests the job execution, cancellation, and error handling.
"""
import pytest
import asyncio
from unittest.mock import Mock

from app_backend.jobs.manager import JobManager
from app_backend.jobs.models import Job


@pytest.fixture
def job_manager():
    """Create a JobManager with mocked dependencies."""
    event_hub = Mock()
    project_service = Mock()
    pipeline_service = Mock()
    return JobManager(event_hub, project_service, pipeline_service)


@pytest.mark.asyncio
async def test_job_execution(job_manager):
    """Test that jobs execute successfully."""
    manager = job_manager

    async def dummy_task():
        await asyncio.sleep(0.1)
        return "success"

    job_id = await manager.submit_job("test", dummy_task)
    assert job_id is not None

    # Wait for job to complete
    await asyncio.sleep(0.2)

    job = manager.get_job(job_id)
    assert job is not None
    assert job.status in ["running", "completed"]


@pytest.mark.asyncio
async def test_job_cancellation(job_manager):
    """Test that jobs can be cancelled."""
    manager = job_manager

    async def long_task():
        await asyncio.sleep(10)
        return "should not complete"

    job_id = await manager.submit_job("test", long_task)
    await asyncio.sleep(0.1)  # Let job start

    # Cancel the job
    await manager.cancel_job(job_id)

    job = manager.get_job(job_id)
    assert job is not None
    assert job.status == "cancelled"


@pytest.mark.asyncio
async def test_job_error_handling(job_manager):
    """Test that job errors are handled correctly."""
    manager = job_manager

    async def failing_task():
        raise ValueError("Test error")

    job_id = await manager.submit_job("test", failing_task)

    # Wait for job to fail
    await asyncio.sleep(0.2)

    job = manager.get_job(job_id)
    assert job is not None
    assert job.status == "failed"
    assert "Test error" in job.error


@pytest.mark.asyncio
async def test_job_list(job_manager):
    """Test listing all jobs."""
    manager = job_manager

    async def dummy_task():
        return "success"

    # Submit multiple jobs
    job_id1 = await manager.submit_job("test1", dummy_task)
    job_id2 = await manager.submit_job("test2", dummy_task)

    jobs = manager.list_jobs()
    assert len(jobs) >= 2
    job_ids = [job.id for job in jobs]
    assert job_id1 in job_ids
    assert job_id2 in job_ids
