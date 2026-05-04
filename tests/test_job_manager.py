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
    pipeline_service = Mock()
    pipeline_service.run_batch = AsyncMock(return_value={"total": 0})
    pipeline_service.run_frame = AsyncMock(return_value={"status": "completed"})
    render_video_service = Mock()
    return JobManager(event_hub, project_service, pipeline_service, render_video_service)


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


@pytest.mark.asyncio
async def test_pipeline_frame_runner_forwards_dry_run(job_manager):
    job = await job_manager.enqueue_pipeline_frame(frame_index=2, force=True, dry_run=True)
    await asyncio.sleep(0)

    job_manager._pipeline_service.run_frame.assert_awaited()
    assert job_manager._pipeline_service.run_frame.await_args.kwargs["dry_run"] is True
    assert job.status == "completed"


@pytest.mark.asyncio
async def test_pipeline_batch_runner_forwards_dry_run(job_manager):
    job = await job_manager.enqueue_pipeline_batch(
        force=False,
        dry_run=True,
        start_frame_index=3,
    )
    await asyncio.sleep(0)

    job_manager._pipeline_service.run_batch.assert_awaited()
    assert job_manager._pipeline_service.run_batch.await_args.kwargs["dry_run"] is True
    assert job.status == "completed"


@pytest.mark.asyncio
async def test_pipeline_batch_runner_sets_summary_message(job_manager):
    job_manager._pipeline_service.run_batch = AsyncMock(
        return_value={
            "summary": {"completed": 2, "total": 3, "failed": 1, "skipped": 0, "cancelled": 0}
        }
    )
    job = await job_manager.enqueue_pipeline_batch(
        force=False,
        dry_run=False,
        start_frame_index=0,
    )
    await asyncio.sleep(0)

    assert job.status == "completed"
    assert "Hoàn tất batch" in job.message
    assert job.progress_detail["completed"] == 2
    assert job.progress_detail["failed"] == 1


@pytest.mark.asyncio
async def test_pipeline_batch_runner_sets_cancelled_message(job_manager):
    job_manager._pipeline_service.run_batch = AsyncMock(
        return_value={"status": "cancelled", "completed": 1, "failed": 2, "skipped": 3}
    )
    job = await job_manager.enqueue_pipeline_batch(
        force=False,
        dry_run=False,
        start_frame_index=0,
    )
    await asyncio.sleep(0)

    assert job.status == "cancelled"
    assert "Đã dừng batch" in job.message
    assert "1 xong" in job.message


@pytest.mark.asyncio
async def test_pipeline_enqueue_reuses_active_pipeline_job(job_manager):
    started = asyncio.Event()
    release = asyncio.Event()

    async def run_batch(**_kwargs):
        started.set()
        await release.wait()
        return {"summary": {"completed": 1, "total": 1, "failed": 0, "skipped": 0, "cancelled": 0}}

    job_manager._pipeline_service.run_batch = AsyncMock(side_effect=run_batch)
    first = await job_manager.enqueue_pipeline_batch(
        force=False,
        dry_run=False,
        start_frame_index=0,
    )
    await started.wait()

    second = await job_manager.enqueue_pipeline_batch(
        force=True,
        dry_run=False,
        start_frame_index=5,
    )
    frame = await job_manager.enqueue_pipeline_frame(frame_index=1, force=True, dry_run=False)

    release.set()
    await asyncio.sleep(0)

    assert second.id == first.id
    assert frame.id == first.id
    assert job_manager._pipeline_service.run_batch.await_count == 1
    assert job_manager._pipeline_service.run_frame.await_count == 0


@pytest.mark.asyncio
async def test_pipeline_frame_runner_marks_failed_on_exception(job_manager):
    job_manager._pipeline_service.run_frame = AsyncMock(side_effect=RuntimeError("boom"))
    job = await job_manager.enqueue_pipeline_frame(frame_index=1, force=False, dry_run=False)
    await asyncio.sleep(0)

    assert job.status == "failed"
    assert job.error == "boom"


@pytest.mark.asyncio
async def test_pipeline_progress_callback_updates_job_state(job_manager):
    async def run_frame(**kwargs):
        kwargs["on_progress"]("Đang chạy", 42, {"step": "vision"})
        await asyncio.sleep(0)
        return {"status": "completed"}

    job_manager._pipeline_service.run_frame = AsyncMock(side_effect=run_frame)
    job = await job_manager.enqueue_pipeline_frame(frame_index=2, force=False, dry_run=False)
    await asyncio.sleep(0.05)

    assert job.status == "completed"
    assert job.progress == 100
    assert job_manager._event_hub.publish.await_count >= 3


@pytest.mark.asyncio
async def test_cancel_marks_job_as_stopping_before_worker_ack(job_manager):
    job = await job_manager.enqueue_pipeline_batch(
        force=False,
        dry_run=False,
        start_frame_index=0,
    )

    result = await job_manager.cancel(job.id)

    assert result["cancelled"] is True
    assert result["cancel_requested"] is True
    assert job.cancel_requested is True
    assert job.status == "stopping"
    assert job.message == "Đang yêu cầu dừng tác vụ..."
    assert job_manager._event_hub.publish.await_count >= 2


@pytest.mark.asyncio
async def test_cancel_does_not_rewrite_finished_job(job_manager):
    job = await job_manager.enqueue_pipeline_frame(frame_index=0, force=False, dry_run=False)
    await asyncio.sleep(0)

    result = await job_manager.cancel(job.id)

    assert job.status == "completed"
    assert result == {"cancelled": False, "job_id": job.id, "cancel_requested": False}


@pytest.mark.asyncio
async def test_pipeline_batch_marks_cancelled_when_worker_returns_cancelled(job_manager):
    started = asyncio.Event()
    release = asyncio.Event()

    async def run_batch(**kwargs):
        started.set()
        await release.wait()
        return {"status": "cancelled", "completed": 1, "failed": 0, "skipped": 2}

    job_manager._pipeline_service.run_batch = AsyncMock(side_effect=run_batch)
    job = await job_manager.enqueue_pipeline_batch(
        force=False,
        dry_run=False,
        start_frame_index=0,
    )
    await started.wait()

    result = await job_manager.cancel(job.id)
    release.set()
    await asyncio.sleep(0)

    assert result["cancelled"] is True
    assert job.cancel_requested is True
    assert job.status == "cancelled"
    assert "Đã dừng batch" in job.message


@pytest.mark.asyncio
async def test_retry_normalizes_string_payload_flags(job_manager):
    original = await job_manager.enqueue_pipeline_batch(
        force=False,
        dry_run=False,
        start_frame_index=0,
    )
    await asyncio.sleep(0)
    original.payload = {
        "force": "false",
        "dry_run": "0",
        "start_frame_index": "4",
    }

    retried = await job_manager.retry(original.id)
    await asyncio.sleep(0)

    assert retried is not None
    job_manager._pipeline_service.run_batch.assert_awaited()
    kwargs = job_manager._pipeline_service.run_batch.await_args.kwargs
    assert kwargs["force"] is False
    assert kwargs["dry_run"] is False


@pytest.mark.asyncio
async def test_retry_reuses_active_pipeline_job(job_manager):
    started = asyncio.Event()
    release = asyncio.Event()

    async def run_batch(**_kwargs):
        started.set()
        await release.wait()
        return {"summary": {"completed": 1, "total": 1, "failed": 0, "skipped": 0, "cancelled": 0}}

    job_manager._pipeline_service.run_batch = AsyncMock(side_effect=run_batch)
    original = await job_manager.enqueue_pipeline_batch(
        force=False,
        dry_run=False,
        start_frame_index=0,
    )
    await started.wait()

    retried = await job_manager.retry(original.id)

    release.set()
    await asyncio.sleep(0)

    assert retried is not None
    assert retried.id == original.id
    assert job_manager._pipeline_service.run_batch.await_count == 1


@pytest.mark.asyncio
async def test_retry_normalizes_nullable_frame_index(job_manager):
    original = await job_manager.enqueue_pipeline_frame(frame_index=2, force=True, dry_run=False)
    await asyncio.sleep(0)
    original.payload = {"frame_index": None, "force": "true", "dry_run": "false"}

    retried = await job_manager.retry(original.id)
    await asyncio.sleep(0)

    assert retried is not None
    job_manager._pipeline_service.run_frame.assert_awaited()
    kwargs = job_manager._pipeline_service.run_frame.await_args.kwargs
    assert kwargs["frame_index"] == 0
    assert kwargs["force"] is True
    assert kwargs["dry_run"] is False
