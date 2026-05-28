import asyncio
from pathlib import Path

from app_backend.events.hub import EventHub
from app_backend.jobs.manager import JobManager


class FakeManager:
    file_path = str(Path.cwd() / "fake.mkstudio")


class FakeProjectService:
    manager = FakeManager()


class FakePipelineService:
    def __init__(self):
        self.calls = []

    async def run_batch(self, **kwargs):
        self.calls.append(kwargs)
        return {"summary": {"completed": 2, "failed": 0, "skipped": 0, "total": 2}}


class PausedPipelineService(FakePipelineService):
    async def run_batch(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "status": "paused",
            "reason": "all_rate_limited",
            "message": "Tất cả tài khoản Copilot đã bị rate limit.",
            "total_frames": 10,
            "narrations": [],
        }


class FakeRenderVideoService:
    def __init__(self):
        self.calls = []

    async def run(self, **kwargs):
        self.calls.append(kwargs)
        return {"output_path": "render/render_test.mp4", "segments": 2}


async def _wait_job_done(manager: JobManager, job_id: str):
    for _ in range(50):
        job = manager.get_job(job_id)
        if job and job.status in {"completed", "failed", "cancelled"}:
            return job
        await asyncio.sleep(0.01)
    raise AssertionError("job did not finish")


def test_render_full_runs_text_then_render():
    pipeline = FakePipelineService()
    render = FakeRenderVideoService()
    manager = JobManager(EventHub(), FakeProjectService(), pipeline, render)

    async def run():
        job = await manager.enqueue_render_full(force_text=False, start_frame_index=1)
        done = await _wait_job_done(manager, job.id)
        assert done.status == "completed"
        assert pipeline.calls[0]["force"] is False
        assert pipeline.calls[0]["start_frame_index"] == 1
        assert render.calls
        assert render.calls[0]["cancel_check"] is not None
        assert done.result["output_path"] == "render/render_test.mp4"

    asyncio.run(run())


def test_render_full_pauses_before_video_when_text_pipeline_pauses():
    pipeline = PausedPipelineService()
    render = FakeRenderVideoService()
    manager = JobManager(EventHub(), FakeProjectService(), pipeline, render)

    async def run():
        job = await manager.enqueue_render_full(force_text=False, start_frame_index=4)
        done = await _wait_job_done(manager, job.id)
        assert done.status == "cancelled"
        assert done.result["status"] == "paused"
        assert done.result["reason"] == "all_rate_limited"
        assert pipeline.calls[0]["start_frame_index"] == 4
        assert not render.calls

    asyncio.run(run())
