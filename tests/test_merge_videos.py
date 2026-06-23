import asyncio
from unittest.mock import AsyncMock, Mock, patch
import pytest
from app_backend.jobs.manager import JobManager

@pytest.fixture
def job_manager():
    event_hub = Mock()
    event_hub.publish = AsyncMock()
    project_service = Mock()
    narration_pipeline_service = Mock()
    render_video_service = Mock()
    return JobManager(event_hub, project_service, narration_pipeline_service, render_video_service)

@pytest.mark.asyncio
async def test_merge_videos_tool_execution(job_manager):
    payload = {
        "input_files": ["video1.mp4", "video2.mp4"],
        "output_file": "output.mp4"
    }
    
    with patch("app_backend.utils.ffmpeg_locate.resolve_ffmpeg_bin", return_value="ffmpeg"), \
         patch("app_backend.services.ffmpeg_builder._concat_simple") as mock_concat:
        
        job = await job_manager.enqueue_tool("merge-videos", payload)
        assert job is not None
        assert job.type == "tool.merge-videos"
        
        # Wait for the task to finish
        await asyncio.sleep(0.5)
        
        updated_job = job_manager.get_job(job.id)
        assert updated_job.status == "completed"
        assert updated_job.result == {"output_file": updated_job.result["output_file"]}
        mock_concat.assert_called_once()
