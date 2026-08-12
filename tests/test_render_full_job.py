import asyncio
import os
import tempfile
from pathlib import Path

import pytest

from app_backend.events.hub import EventHub
from app_backend.jobs.manager import JobManager


class FakeManager:
    file_path = str(Path.cwd() / "fake.mkstudio")

    def get_project_data(self):
        return []


class FakeProjectService:
    manager = FakeManager()

    def list_frames(self):
        img = str(Path.cwd() / "tests" / "test_frame.png")
        return [{"index": i, "text": "", "image": img, "pipeline_state": {}} for i in range(10)]


class FakePipelineService:
    def __init__(self):
        self.calls = []

    async def run_batch(self, **kwargs):
        self.calls.append(kwargs)
        # Gọi on_frame_text cho mỗi frame để mô phỏng
        on_frame_text = kwargs.get("on_frame_text")
        if on_frame_text:
            on_frame_text(0, "Narration 0")
            on_frame_text(1, "Narration 1")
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


class FakeTtsService:
    def __init__(self):
        self._tmp_dir = Path("tts")
        self._tmp_dir.mkdir(parents=True, exist_ok=True)

    def _write_fake_audio(self, frame_index):
        audio_path = self._tmp_dir / f"frame_{frame_index:05d}.mp3"
        src = Path(__file__).resolve().parent / "test_audio.mp3"
        if src.is_file():
            audio_path.write_bytes(src.read_bytes())
        else:
            audio_path.write_bytes(b"\xff\xf3\x18\x04")
        return audio_path

    async def synthesize_frame(self, frame_index, text, engine, voice_id, **kwargs):
        return await self.submit_frame_job(frame_index, text, engine, voice_id)

    async def submit_frame_job(self, frame_index, text, engine, voice_id):
        from app_backend.services.tts_service import SubmitFrameResult

        self._write_fake_audio(frame_index)
        return SubmitFrameResult(audio_path=f"tts/frame_{frame_index:05d}.mp3")

    async def await_frame_job(self, frame_index, text, engine, voice_id, job_id):
        self._write_fake_audio(frame_index)
        return {"audio_path": f"tts/frame_{frame_index:05d}.mp3", "skipped": False}


class FakeRenderVideoService:
    def __init__(self):
        self.tts = FakeTtsService()
        self.calls = []

    @staticmethod
    def resolve_render_config(profile, manager):
        from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin, resolve_ffprobe_bin

        ffmpeg = resolve_ffmpeg_bin()
        ffprobe = resolve_ffprobe_bin()
        return {
            "project_root": Path("."),
            "engine": "edge",
            "voice_id": "vi",
            "ffmpeg": ffmpeg,
            "ffprobe": ffprobe,
            "out_w": 1280,
            "out_h": 720,
            "fps": 30,
            "frame_silence_seconds": 0.35,
            "master_volume": 1.0,
            "auto_zoom_enabled": False,
            "draft_mode": False,
            "transition_type": "none",
            "transition_dur": 0.0,
            "blur_luma": 20,
            "blur_chroma": 4,
            "zoom_delta_max": 0.08,
            "zoom_speed": 1.0,
            "logo_block": {},
            "sub_block": {},
            "bgm_path": None,
            "bgm_volume": 0.3,
            "playback_speed": 1.0,
            "work_root": Path("."),
            "stamp": "test",
            "render_hash": "test_hash",
        }

    async def run(
        self, profile=None, force_tts=False, on_progress=None, cancel_check=None, **kwargs
    ):
        segment_map = {0: Path("seg_00000.mp4")}
        self.calls.append({"profile": profile, "segment_map": segment_map, "force_tts": force_tts})
        return {"output_path": "render/render_test.mp4", "status": "completed"}

    async def finalize_render(self, config, segment_map, sync_updates, frames, **kwargs):
        self.calls.append(
            {"config": config, "segment_map": segment_map, "sync_updates": sync_updates}
        )
        return {"output_path": "render/render_test.mp4", "segments": len(segment_map)}


async def _wait_job_done(manager: JobManager, job_id: str):
    for _ in range(500):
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
        assert len(render.calls[0].get("segment_map", {})) > 0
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
