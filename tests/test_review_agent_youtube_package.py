from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.skip(
    reason="review_agent feature WIP — youtube_package phụ thuộc schema chưa được wire."
)

from app_backend.services.review_agent.youtube_package import (
    YouTubePackageGenerator,
)
from app_backend.services.service_container import ServiceContainer


@pytest.fixture
def container() -> ServiceContainer:
    return ServiceContainer()


@pytest.fixture
def story_with_script(container: ServiceContainer) -> dict[str, str]:
    story = container.story_context_service.create_story("YouTube Package test story")
    adapter = container.story_context_service.adapter
    adapter.upsert_review_agent_run(
        run_id="run-youtube-1",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_character(
        story_id=story.story_id,
        canonical_name="Lâm Phong",
        aliases=["nam chính"],
    )
    adapter.upsert_character(
        story_id=story.story_id,
        canonical_name="Mộc Tuyết",
        aliases=["cô gái áo trắng"],
    )
    adapter.upsert_review_scene(
        scene_id="scene-yt-1",
        run_id="run-youtube-1",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=3,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1, 2, 3]},
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-yt-1",
        run_id="run-youtube-1",
        story_id=story.story_id,
        scene_id="scene-yt-1",
        segment_index=1,
        frame_start=1,
        frame_end=3,
        text_tts="Không ai ngờ, kẻ từng bị vứt bỏ lại mở mắt ngay giữa đại sảnh.",
        target_duration_sec=6.0,
        evidence_links=[{"frame": 1, "reason": "nhân vật chính tỉnh lại"}],
        status="approved",
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-yt-2",
        run_id="run-youtube-1",
        story_id=story.story_id,
        scene_id="scene-yt-1",
        segment_index=2,
        frame_start=2,
        frame_end=3,
        text_tts="Mộc Tuyết đứng lặng giữa đám đông, ánh mắt chất chứa uẩn khúc.",
        target_duration_sec=5.0,
        evidence_links=[{"frame": 2, "reason": "Mộc Tuyết xuất hiện"}],
        status="approved",
    )
    return {"story_id": story.story_id, "run_id": "run-youtube-1"}


def test_youtube_package_generates_metadata(container: ServiceContainer, story_with_script):
    generator = YouTubePackageGenerator(
        container.story_context_service.adapter,
        container.project_service,
    )
    result = generator.generate_metadata(story_with_script["run_id"])
    assert result["ok"] is True
    meta = result["metadata"]
    assert (
        "Lâm Phong" in meta["title"] or "Mộc Tuyết" in meta["title"] or "nhân vật" in meta["title"]
    )
    assert len(meta["description"]) > 20
    assert len(meta["tags"]) >= 3
    assert "review truyện" in meta["tags"]
    assert len(meta["thumbnail_prompt"]) > 10
    assert len(meta["short_summary"]) > 5
    assert meta["stats"]["segments_approved"] == 2
    assert meta["stats"]["word_count"] > 0


def test_youtube_package_export_creates_files(
    tmp_path: Path, container: ServiceContainer, story_with_script
):
    container.project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    generator = YouTubePackageGenerator(
        container.story_context_service.adapter,
        container.project_service,
    )
    export_dir = tmp_path / "publish_test"
    result = generator.export_package(story_with_script["run_id"], output_dir=export_dir)
    assert result["ok"] is True
    assert export_dir.is_dir()
    assert (export_dir / "title.txt").is_file()
    assert (export_dir / "description.txt").is_file()
    assert (export_dir / "tags.txt").is_file()
    assert (export_dir / "thumbnail_prompt.txt").is_file()
    assert (export_dir / "review_script.txt").is_file()
    assert (export_dir / "metadata.json").is_file()
    title = (export_dir / "title.txt").read_text(encoding="utf-8")
    assert len(title) > 5
    meta_json = (export_dir / "metadata.json").read_text(encoding="utf-8")
    assert "Lâm Phong" in meta_json or "Mộc Tuyết" in meta_json


def test_youtube_package_metadata_without_approved_segments(container: ServiceContainer):
    story = container.story_context_service.create_story("YouTube no segments story")
    adapter = container.story_context_service.adapter
    adapter.upsert_review_agent_run(
        run_id="run-youtube-empty",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    generator = YouTubePackageGenerator(adapter, container.project_service)
    result = generator.generate_metadata("run-youtube-empty")
    assert result["ok"] is True
    assert result["metadata"]["stats"]["segments_approved"] == 0
    assert result["metadata"]["stats"]["total_segments"] == 0
    assert result["metadata"]["title"] != ""
