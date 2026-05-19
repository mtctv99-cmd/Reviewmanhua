from pathlib import Path
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skip(
    reason="review_agent feature WIP — publisher phụ thuộc schema/adapter chưa được wire."
)

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.services.review_agent.publisher import ReviewAgentPublisher


def _make_project_service(tmp_path: Path, frames: list[dict]):
    project_file = tmp_path / "project.mkstudio"
    project_file.write_text("{}", encoding="utf-8")
    project_service = Mock()
    project_service.manager.file_path = str(project_file)
    project_service.list_frames.return_value = frames
    return project_service


def _seed_run(
    adapter: StoryContextSQLiteAdapter,
    *,
    status: str = "approved",
    text: str = "Một biến cố mới mở ra.",
):
    story = adapter.upsert_story("Publisher story")
    adapter.upsert_review_agent_run(
        run_id="run-publish-1",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_review_scene(
        scene_id="scene-1",
        run_id="run-publish-1",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=2,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1, 2]},
    )
    adapter.upsert_review_script_segment(
        segment_id="segment-1",
        run_id="run-publish-1",
        story_id=story.story_id,
        scene_id="scene-1",
        segment_index=1,
        frame_start=1,
        frame_end=2,
        text_tts=text,
        target_duration_sec=6.0,
        evidence_links=[{"frame": 1, "reason": "dựa trên scene outline"}],
        status=status,
    )


def test_review_agent_publisher_preflight_accepts_approved_segments_with_media(
    tmp_path, monkeypatch
):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )

    result = ReviewAgentPublisher(adapter, project_service).preflight("run-publish-1")

    assert result["ok"] is True
    assert result["run_id"] == "run-publish-1"
    assert result["segment_count"] == 1
    assert result["frame_count"] == 2
    assert result["segments"][0]["text_tts"] == "Một biến cố mới mở ra."
    assert result["issues"] == []


def test_review_agent_publisher_preflight_blocks_unapproved_or_empty_segments(
    tmp_path, monkeypatch
):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    _seed_run(adapter, status="draft", text="")
    project_service = _make_project_service(
        tmp_path, [{"index": 0, "image": str(image), "video_reup": ""}]
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )

    result = ReviewAgentPublisher(adapter, project_service).preflight("run-publish-1")

    assert result["ok"] is False
    issue_codes = {issue["code"] for issue in result["issues"]}
    assert "segment_not_approved" in issue_codes
    assert "empty_text_tts" in issue_codes


def test_review_agent_publisher_builds_tts_plan_from_approved_segments(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )

    result = ReviewAgentPublisher(adapter, project_service).build_tts_plan(
        "run-publish-1",
        tts_defaults={"engine": "edge", "voice_id": "vi-VN-HoaiMyNeural"},
    )

    assert result["ok"] is True
    assert result["tts"]["engine"] == "edge"
    assert result["tts"]["voice_id"] == "vi-VN-HoaiMyNeural"
    assert result["tts"]["audio_count"] == 1
    audio_job = result["tts"]["audio_jobs"][0]
    assert audio_job["segment_id"] == "segment-1"
    assert audio_job["text_tts"] == "Một biến cố mới mở ra."
    assert audio_job["audio_path"].startswith("review_agent_tts/run-publish-1/")


def test_review_agent_publisher_tts_plan_blocks_missing_voice(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path, [{"index": 0, "image": str(image), "video_reup": ""}]
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )

    result = ReviewAgentPublisher(adapter, project_service).build_tts_plan(
        "run-publish-1",
        tts_defaults={"engine": "edge", "voice_id": ""},
    )

    assert result["ok"] is False
    assert "tts_voice_missing" in {issue["code"] for issue in result["issues"]}
    assert result["tts"]["audio_jobs"] == []


@pytest.mark.asyncio
async def test_review_agent_publisher_generates_audio_from_tts_plan(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    generated: list[tuple[str, Path]] = []

    async def fake_synthesize(job: dict, out_file: Path) -> dict:
        out_file.write_bytes(b"fake mp3 bytes")
        generated.append((job["segment_id"], out_file))
        return {"duration_sec": 1.25}

    result = await ReviewAgentPublisher(adapter, project_service).generate_tts_audio(
        "run-publish-1",
        tts_defaults={"engine": "edge", "voice_id": "vi-VN-HoaiMyNeural"},
        synthesize=fake_synthesize,
    )

    assert result["ok"] is True
    assert result["tts"]["generated"] == 1
    assert result["tts"]["reused_existing"] == 0
    audio = result["tts"]["audio_files"][0]
    assert audio["segment_id"] == "segment-1"
    assert audio["audio_path"].startswith("review_agent_tts/run-publish-1/")
    assert audio["duration_sec"] == 1.25
    assert generated[0][1].is_file()


@pytest.mark.asyncio
async def test_review_agent_publisher_reuses_existing_audio_file(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    publisher = ReviewAgentPublisher(adapter, project_service)
    plan = publisher.build_tts_plan(
        "run-publish-1",
        tts_defaults={"engine": "edge", "voice_id": "vi-VN-HoaiMyNeural"},
    )
    existing = tmp_path / plan["tts"]["audio_jobs"][0]["audio_path"]
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_bytes(b"existing mp3 bytes")

    async def should_not_synthesize(job: dict, out_file: Path) -> dict:
        raise AssertionError("Không được synthesize lại audio đã có")

    result = await publisher.generate_tts_audio(
        "run-publish-1",
        tts_defaults={"engine": "edge", "voice_id": "vi-VN-HoaiMyNeural"},
        synthesize=should_not_synthesize,
    )

    assert result["ok"] is True
    assert result["tts"]["generated"] == 0
    assert result["tts"]["reused_existing"] == 1
    assert result["tts"]["audio_files"][0]["reused_existing"] is True


@pytest.mark.asyncio
async def test_review_agent_publisher_uses_tts_service_segment_adapter(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    calls = []

    class FakeTtsService:
        async def synthesize_segment_to_file(
            self, text: str, out_file: Path, *, engine: str, voice_id: str, segment_id: str
        ):
            calls.append(
                {
                    "text": text,
                    "out_file": out_file,
                    "engine": engine,
                    "voice_id": voice_id,
                    "segment_id": segment_id,
                }
            )
            out_file.write_bytes(b"fake mp3 bytes")
            return {"duration_sec": 2.5, "adapter": "tts_service"}

    result = await ReviewAgentPublisher(adapter, project_service).generate_tts_audio(
        "run-publish-1",
        tts_defaults={"engine": "edge", "voice_id": "vi-VN-HoaiMyNeural"},
        tts_service=FakeTtsService(),
    )

    assert result["ok"] is True
    assert result["tts"]["generated"] == 1
    assert result["tts"]["audio_files"][0]["adapter"] == "tts_service"
    assert result["tts"]["audio_files"][0]["duration_sec"] == 2.5
    assert calls[0]["text"] == "Một biến cố mới mở ra."
    assert calls[0]["engine"] == "edge"
    assert calls[0]["voice_id"] == "vi-VN-HoaiMyNeural"
    assert calls[0]["segment_id"] == "segment-1"
    assert calls[0]["out_file"].is_file()


@pytest.mark.asyncio
async def test_review_agent_publisher_reports_tts_generation_error(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )

    async def failing_synthesize(job: dict, out_file: Path) -> dict:
        raise RuntimeError("engine unavailable")

    result = await ReviewAgentPublisher(adapter, project_service).generate_tts_audio(
        "run-publish-1",
        tts_defaults={"engine": "edge", "voice_id": "vi-VN-HoaiMyNeural"},
        synthesize=failing_synthesize,
    )

    assert result["ok"] is False
    assert "tts_generation_failed" in {issue["code"] for issue in result["issues"]}
    assert result["tts"]["audio_files"] == []


def test_review_agent_publisher_builds_render_plan_from_audio_files(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    audio = tmp_path / "review_agent_tts" / "run-publish-1" / "segment.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fake mp3 bytes")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )

    result = ReviewAgentPublisher(adapter, project_service).build_render_plan(
        "run-publish-1",
        audio_files=[
            {
                "segment_id": "segment-1",
                "audio_path": "review_agent_tts/run-publish-1/segment.mp3",
                "duration_sec": 1.25,
            }
        ],
    )

    assert result["ok"] is True
    assert result["render"]["clip_count"] == 1
    clip = result["render"]["clips"][0]
    assert clip["segment_id"] == "segment-1"
    assert clip["audio_path"] == "review_agent_tts/run-publish-1/segment.mp3"
    assert clip["media_frames"][0]["frame"] == 1
    assert clip["media_frames"][1]["frame"] == 2
    assert result["render"]["output_path"].startswith("review_agent_render/run-publish-1/")


def test_review_agent_publisher_render_plan_blocks_missing_audio(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )

    result = ReviewAgentPublisher(adapter, project_service).build_render_plan(
        "run-publish-1",
        audio_files=[],
    )

    assert result["ok"] is False
    assert "render_audio_missing" in {issue["code"] for issue in result["issues"]}
    assert result["render"]["clips"] == []


@pytest.mark.asyncio
async def test_review_agent_publisher_executes_render_plan(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    audio = tmp_path / "review_agent_tts" / "run-publish-1" / "segment.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fake mp3 bytes")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )

    async def fake_render(render_plan: dict, output_file: Path) -> dict:
        output_file.write_bytes(b"fake mp4 bytes")
        return {"duration_sec": 1.25}

    result = await ReviewAgentPublisher(adapter, project_service).execute_render_plan(
        "run-publish-1",
        audio_files=[
            {
                "segment_id": "segment-1",
                "audio_path": "review_agent_tts/run-publish-1/segment.mp3",
                "duration_sec": 1.25,
            }
        ],
        render=fake_render,
    )

    assert result["ok"] is True
    assert result["render"]["output_exists"] is True
    assert result["render"]["reused_existing"] is False
    assert result["render"]["duration_sec"] == 1.25
    assert (tmp_path / result["render"]["output_path"]).is_file()


@pytest.mark.asyncio
async def test_review_agent_publisher_reuses_existing_render_output(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    audio = tmp_path / "review_agent_tts" / "run-publish-1" / "segment.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fake mp3 bytes")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    publisher = ReviewAgentPublisher(adapter, project_service)
    plan = publisher.build_render_plan(
        "run-publish-1",
        audio_files=[
            {"segment_id": "segment-1", "audio_path": "review_agent_tts/run-publish-1/segment.mp3"}
        ],
    )
    existing = tmp_path / plan["render"]["output_path"]
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_bytes(b"existing mp4 bytes")

    async def should_not_render(render_plan: dict, output_file: Path) -> dict:
        raise AssertionError("Không được render lại output đã có")

    result = await publisher.execute_render_plan(
        "run-publish-1",
        audio_files=[
            {"segment_id": "segment-1", "audio_path": "review_agent_tts/run-publish-1/segment.mp3"}
        ],
        render=should_not_render,
    )

    assert result["ok"] is True
    assert result["render"]["output_exists"] is True
    assert result["render"]["reused_existing"] is True


@pytest.mark.asyncio
async def test_review_agent_publisher_reports_render_error(tmp_path, monkeypatch):
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    audio = tmp_path / "review_agent_tts" / "run-publish-1" / "segment.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fake mp3 bytes")
    _seed_run(adapter)
    project_service = _make_project_service(
        tmp_path,
        [
            {"index": 0, "image": str(image), "video_reup": ""},
            {"index": 1, "image": str(image), "video_reup": ""},
        ],
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )

    async def failing_render(render_plan: dict, output_file: Path) -> dict:
        raise RuntimeError("ffmpeg failed")

    result = await ReviewAgentPublisher(adapter, project_service).execute_render_plan(
        "run-publish-1",
        audio_files=[
            {"segment_id": "segment-1", "audio_path": "review_agent_tts/run-publish-1/segment.mp3"}
        ],
        render=failing_render,
    )

    assert result["ok"] is False
    assert "render_failed" in {issue["code"] for issue in result["issues"]}
    assert result["render"]["output_exists"] is False
