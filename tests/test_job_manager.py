"""
Tests for job manager functionality.

Tests the job execution, cancellation, and error handling.
"""

import asyncio
from dataclasses import dataclass
from unittest.mock import AsyncMock, Mock, call

import pytest

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.core.story_context_service import StoryContextService
from app_backend.jobs.manager import JobManager
from app_backend.services.review_agent import ReviewAgentEngine


@dataclass(slots=True)
class StubReviewAgentResult:
    run_id: str = "run-stub"
    status: str = "completed"
    story_id: str = "story-stub"
    project_uid: str = "project-1"
    frame_total: int = 2
    scenes: list[dict] | None = None
    script_segments: list[dict] | None = None
    critic_report: dict | None = None
    character_links: list[dict] | None = None
    memory_suggestions: int = 0

    def __post_init__(self):
        if self.scenes is None:
            self.scenes = [{"id": "scene-stub"}]
        if self.script_segments is None:
            self.script_segments = [{"id": "segment-stub"}]
        if self.critic_report is None:
            self.critic_report = {"passed": True, "issues": []}
        if self.character_links is None:
            self.character_links = []


@pytest.fixture
def job_manager():
    """Create a JobManager with mocked dependencies."""
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    render_video_service = Mock()
    return JobManager(event_hub, project_service, render_video_service)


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
async def test_review_agent_runner_completes_full_workflow(tmp_path):
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    project_service.list_frames.return_value = [
        {"image": "frame_001.png"},
        {"image": "frame_002.png"},
        {"image": "frame_003.png"},
    ]
    project_service.manager.get_project_uid.return_value = "project-1"
    project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    project_service.manager.get_story_context.return_value = {}
    render_video_service = Mock()
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story_context.db"))
    story_context_service = StoryContextService(adapter)
    story = story_context_service.create_story("Test story for full workflow")
    story_context_service.bind_project_to_story(
        project_uid="project-1",
        project_name="test-project",
        story_id=story.story_id,
        project_path=str(tmp_path / "project.mkstudio"),
    )
    review_agent_engine = ReviewAgentEngine(
        db_adapter=adapter,
    )
    manager = JobManager(
        event_hub,
        project_service,
        render_video_service,
        review_agent_engine=review_agent_engine,
        story_context_service=story_context_service,
    )

    job = await manager.enqueue_review_agent_run(
        {
            "mode": "quick",
            "frame_start": 2,
            "frame_end": 3,
        }
    )
    await manager._tasks[job.id]

    assert job.status == "completed"
    assert job.progress == 100
    assert job.progress_detail["phase"] == "review_agent_completed"
    assert job.result["run_id"]
    assert job.result["frame_total"] == 2
    assert job.result["scene_count"] == 1
    assert job.result["segment_count"] == 2
    assert job.result["critic_report"]["passed"] is True

    run_id = job.result["run_id"]
    scenes = adapter.list_review_scenes(run_id=run_id)
    segments = adapter.list_review_script_segments(run_id)
    assert scenes[0]["run_id"] == run_id
    assert scenes[0]["frame_start"] == 2
    assert scenes[0]["frame_end"] == 3
    assert segments[0]["frame_start"] == 2
    assert segments[0]["frame_end"] == 2
    assert segments[0]["segment_index"] == 1
    assert segments[1]["frame_start"] == 3
    assert segments[1]["frame_end"] == 3
    assert segments[1]["segment_index"] == 2


@pytest.mark.asyncio
async def test_review_agent_runner_publishes_granular_progress(tmp_path):
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    project_service.list_frames.return_value = [
        {"image": "frame_001.png"},
        {"image": "frame_002.png"},
    ]
    project_service.manager.get_project_uid.return_value = "project-1"
    project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    story_context_service = Mock()
    story_context_service.list_stories.return_value = []
    story_context_service.create_story.return_value = Mock(story_id="story-stub")
    review_agent_engine = Mock()

    def run_full_workflow(**kwargs):
        kwargs["on_progress"](
            "write_script",
            85,
            {"phase": "write_script", "message": "Đang viết script review..."},
        )
        return StubReviewAgentResult()

    review_agent_engine.run_full_workflow.side_effect = run_full_workflow
    manager = JobManager(
        event_hub,
        project_service,
        Mock(),
        review_agent_engine=review_agent_engine,
        story_context_service=story_context_service,
    )

    job = await manager.enqueue_review_agent_run(
        {"mode": "quick", "frame_start": 1, "frame_end": 2}
    )
    await manager._tasks[job.id]

    published_jobs = [
        call.args[1] for call in event_hub.publish.await_args_list if call.args[0] == "job.updated"
    ]
    phases = [
        item.get("progress_detail", {}).get("phase")
        for item in published_jobs
        if isinstance(item.get("progress_detail"), dict)
    ]
    assert "write_script" in phases
    assert job.status == "completed"
    assert job.result["run_id"] == "run-stub"


@pytest.mark.asyncio
async def test_review_agent_runner_applies_segments_when_requested(tmp_path):
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    project_service.list_frames.return_value = [
        {"image": "frame_001.png"},
        {"image": "frame_002.png"},
    ]
    project_service.manager.get_project_uid.return_value = "project-1"
    project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    project_service.manager.get_story_context.return_value = {}
    project_service.manager.get_pipeline_settings.return_value = {}
    project_service.update_frame.side_effect = lambda frame_index, payload: {
        "index": frame_index,
        "text": payload["text"],
    }
    story_context_service = Mock()
    story_context_service.list_stories.return_value = []
    story_context_service.create_story.return_value = Mock(story_id="story-stub")
    review_agent_engine = Mock()
    review_agent_engine.run_full_workflow.return_value = StubReviewAgentResult(
        frame_total=2,
        script_segments=[
            {
                "id": "seg-1",
                "frame_start": 1,
                "frame_end": 1,
                "text_tts": "Text frame 1.",
                "status": "draft",
            },
            {
                "id": "seg-2",
                "frame_start": 2,
                "frame_end": 2,
                "text_tts": "Text frame 2.",
                "status": "draft",
            },
        ],
    )
    manager = JobManager(
        event_hub,
        project_service,
        Mock(),
        review_agent_engine=review_agent_engine,
        story_context_service=story_context_service,
    )

    job = await manager.enqueue_review_agent_run(
        {
            "mode": "quick",
            "frame_start": 1,
            "frame_end": 2,
            "write_policy": "apply_to_frames",
        }
    )
    await manager._tasks[job.id]

    assert job.status == "completed"
    assert job.result["write_policy"] == "apply_to_frames"
    assert job.result["applied_segment_count"] == 2
    assert job.result["applied_frame_count"] == 2
    assert project_service.update_frame.call_args_list == [
        call(0, {"text": "Text frame 1."}),
        call(1, {"text": "Text frame 2."}),
    ]


@pytest.mark.asyncio
async def test_review_agent_runner_marks_cancelled_from_engine_cancel_check(tmp_path):
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    project_service.list_frames.return_value = [{"image": "frame_001.png"}]
    project_service.manager.get_project_uid.return_value = "project-1"
    project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    story_context_service = Mock()
    story_context_service.list_stories.return_value = []
    story_context_service.create_story.return_value = Mock(story_id="story-stub")
    review_agent_engine = Mock()

    def run_full_workflow(**kwargs):
        kwargs["on_progress"]("scan", 20, {"phase": "scan", "message": "Đang scan..."})
        while not kwargs["cancel_check"]():
            pass
        raise InterruptedError("Review Agent đã được yêu cầu dừng.")

    review_agent_engine.run_full_workflow.side_effect = run_full_workflow
    manager = JobManager(
        event_hub,
        project_service,
        Mock(),
        review_agent_engine=review_agent_engine,
        story_context_service=story_context_service,
    )

    job = await manager.enqueue_review_agent_run(
        {"mode": "quick", "frame_start": 1, "frame_end": 1}
    )
    await asyncio.sleep(0.05)
    result = await manager.cancel(job.id)
    await manager._tasks[job.id]

    assert result["cancelled"] is True
    assert job.status == "cancelled"
    assert "yêu cầu dừng" in job.message


@pytest.mark.asyncio
async def test_review_agent_publish_job_completes_with_progress(tmp_path, monkeypatch):
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    project_file = tmp_path / "project.mkstudio"
    project_file.write_text("{}", encoding="utf-8")
    project_service.manager.file_path = str(project_file)
    project_service.list_frames.return_value = [{"index": 0, "image": str(image), "video_reup": ""}]
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story_context.db"))
    story_context_service = StoryContextService(adapter)
    story = story_context_service.create_story("Publish job story")
    adapter.upsert_review_agent_run(
        run_id="run-publish-job",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_review_scene(
        scene_id="scene-publish-job",
        run_id="run-publish-job",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=1,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1]},
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-publish-job",
        run_id="run-publish-job",
        story_id=story.story_id,
        scene_id="scene-publish-job",
        segment_index=1,
        frame_start=1,
        frame_end=1,
        text_tts="Một đoạn đã duyệt.",
        target_duration_sec=5.0,
        evidence_links=[{"frame": 1, "reason": "dựa trên scene outline"}],
        status="approved",
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    tts_service = Mock()

    async def synthesize_segment_to_file(text, out_file, *, engine, voice_id, segment_id):
        out_file.write_bytes(b"fake mp3 bytes")
        return {"duration_sec": 1.0}

    tts_service.synthesize_segment_to_file.side_effect = synthesize_segment_to_file
    render_video_service = Mock()

    def render_review_agent_plan(render_plan, output_file):
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"fake mp4 bytes")
        return {"output_path": output_file.relative_to(tmp_path).as_posix(), "duration_sec": 1.0}

    render_video_service.render_review_agent_plan.side_effect = render_review_agent_plan
    manager = JobManager(
        event_hub,
        project_service,
        render_video_service,
        story_context_service=story_context_service,
        tts_service=tts_service,
    )

    job = await manager.enqueue_review_agent_publish({"run_id": "run-publish-job"})
    await manager._tasks[job.id]

    assert job.status == "completed"
    assert job.progress == 100
    assert job.result["status"] == "completed"
    assert job.result["output_path"].startswith("review_agent_render/run-publish-job/")
    phases = [
        call.args[1].get("progress_detail", {}).get("phase")
        for call in event_hub.publish.await_args_list
        if call.args[0] == "job.updated" and isinstance(call.args[1].get("progress_detail"), dict)
    ]
    assert "review_publish_tts" in phases
    assert "review_publish_render" in phases
    assert "review_publish_completed" in phases


@pytest.mark.asyncio
async def test_hybrid_pipeline_progress_moves_from_prepare_to_processing(tmp_path):
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    project_service.list_frames.return_value = [{"index": 0, "image": "", "video_reup": ""}]
    project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    project_service.manager.get_story_context.return_value = {}
    render_video_service = Mock()

    class StubHybridResult:
        success = True
        frames = []
        passed_frames = 0
        total_frames = 1
        error_message = ""

        def to_dict(self):
            return {"success": True, "frames": [], "total_frames": 1}

    class StubHybridEngine:
        async def process_frames(self, *, frames, story_context, on_progress, cancel_check):
            on_progress(
                "processing",
                0,
                {"stage": "batch", "batch": 1, "total_batches": 1},
            )
            return StubHybridResult()

    manager = JobManager(
        event_hub,
        project_service,
        render_video_service,
        hybrid_pipeline_engine=StubHybridEngine(),
    )

    job = await manager.enqueue_hybrid_pipeline({"frame_start": 1, "frame_end": 1})
    await manager._tasks[job.id]

    published_jobs = [
        call.args[1]
        for call in event_hub.publish.await_args_list
        if call.args[0] == "job.updated"
    ]
    processing_updates = [
        item
        for item in published_jobs
        if isinstance(item.get("progress_detail"), dict)
        and item["progress_detail"].get("stage_key") == "processing"
    ]
    completed_updates = [
        item
        for item in published_jobs
        if isinstance(item.get("progress_detail"), dict)
        and item["progress_detail"].get("stage_key") == "completed"
    ]
    assert processing_updates
    assert processing_updates[0]["progress_detail"]["stage_label"] == "Xử lý"
    assert processing_updates[0]["progress_detail"]["message"] == "Đang bắt đầu xử lý Hybrid Pipeline..."
    assert any(
        item["progress_detail"].get("message") == "Đang xử lý batch 1/1"
        for item in processing_updates
    )
    assert completed_updates


@pytest.mark.asyncio
async def test_review_agent_publish_job_cancels_before_render(tmp_path, monkeypatch):
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    project_file = tmp_path / "project.mkstudio"
    project_file.write_text("{}", encoding="utf-8")
    project_service.manager.file_path = str(project_file)
    project_service.list_frames.return_value = [{"index": 0, "image": str(image), "video_reup": ""}]
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story_context.db"))
    story_context_service = StoryContextService(adapter)
    story = story_context_service.create_story("Publish cancel story")
    adapter.upsert_review_agent_run(
        run_id="run-publish-cancel",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_review_scene(
        scene_id="scene-publish-cancel",
        run_id="run-publish-cancel",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=1,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1]},
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-publish-cancel",
        run_id="run-publish-cancel",
        story_id=story.story_id,
        scene_id="scene-publish-cancel",
        segment_index=1,
        frame_start=1,
        frame_end=1,
        text_tts="Một đoạn đã duyệt.",
        target_duration_sec=5.0,
        evidence_links=[{"frame": 1, "reason": "dựa trên scene outline"}],
        status="approved",
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    tts_started = asyncio.Event()
    release_tts = asyncio.Event()
    tts_service = Mock()

    async def synthesize_segment_to_file(text, out_file, *, engine, voice_id, segment_id):
        tts_started.set()
        await release_tts.wait()
        out_file.write_bytes(b"fake mp3 bytes")
        return {"duration_sec": 1.0}

    tts_service.synthesize_segment_to_file.side_effect = synthesize_segment_to_file
    render_video_service = Mock()
    render_video_service.render_review_agent_plan.side_effect = AssertionError(
        "Không được render sau khi cancel"
    )
    manager = JobManager(
        event_hub,
        project_service,
        Mock(),
        render_video_service,
        story_context_service=story_context_service,
        tts_service=tts_service,
    )

    job = await manager.enqueue_review_agent_publish({"run_id": "run-publish-cancel"})
    await tts_started.wait()
    cancel_result = await manager.cancel(job.id)
    release_tts.set()
    await manager._tasks[job.id]

    assert cancel_result["cancelled"] is True
    assert job.status == "cancelled"
    assert render_video_service.render_review_agent_plan.call_count == 0
