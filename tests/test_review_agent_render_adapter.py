import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from app_backend.services.render_video_service import RenderVideoService
from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin, resolve_ffprobe_bin


def _make_project_service(tmp_path: Path):
    project_file = tmp_path / "project.mkstudio"
    project_file.write_text("{}", encoding="utf-8")
    project_service = Mock()
    project_service.manager.file_path = str(project_file)
    project_service.manager.project_settings = {"pipeline": {"frames": {}}}
    return project_service


def test_render_review_agent_plan_builds_segments_without_legacy_state(tmp_path, monkeypatch):
    image = tmp_path / "frame_001.png"
    audio = tmp_path / "review_agent_tts" / "run-render" / "segment.mp3"
    image.write_bytes(b"fake image")
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"fake mp3")
    segment_calls = []
    concat_calls = []

    monkeypatch.setattr(
        "app_backend.services.render_video_service.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    monkeypatch.setattr(
        "app_backend.services.render_video_service.resolve_ffprobe_bin", lambda: "ffprobe"
    )
    monkeypatch.setattr(
        "app_backend.services.render_video_service.video_encoder_args",
        lambda ffmpeg: ("libx264", []),
    )

    def fake_build_segment(
        ffmpeg, image_path, audio_path, out_mp4, zoom_center, frame_silence_seconds
    ):
        segment_calls.append((image_path, audio_path, out_mp4, zoom_center, frame_silence_seconds))
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(b"fake segment mp4")

    def fake_concat(ffmpeg, ffprobe, segment_paths, out_path, fade):
        concat_calls.append((segment_paths, out_path, fade))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"fake final mp4")

    monkeypatch.setattr(
        "app_backend.services.render_video_service._build_segment_blur_contain",
        fake_build_segment,
    )
    monkeypatch.setattr(
        "app_backend.services.render_video_service._concat_xfade_acrossfade",
        fake_concat,
    )

    project_service = _make_project_service(tmp_path)
    service = RenderVideoService(project_service, Mock())
    output_file = tmp_path / "review_agent_render" / "run-render" / "out.mp4"
    render_plan = {
        "clips": [
            {
                "segment_id": "segment-1",
                "audio_path": "review_agent_tts/run-render/segment.mp3",
                "media_frames": [{"frame": 1, "media_path": str(image)}],
            }
        ]
    }

    result = service.render_review_agent_plan(render_plan, output_file)

    assert result["segments"] == 1
    assert result["output_path"] == "review_agent_render/run-render/out.mp4"
    assert output_file.is_file()
    assert segment_calls[0][0] == image
    assert segment_calls[0][1] == audio
    assert concat_calls[0][1] == output_file
    assert project_service.manager.project_settings == {"pipeline": {"frames": {}}}


def test_render_review_agent_plan_blocks_missing_media(tmp_path, monkeypatch):
    audio = tmp_path / "review_agent_tts" / "run-render" / "segment.mp3"
    audio.parent.mkdir(parents=True)
    audio.write_bytes(b"fake mp3")
    monkeypatch.setattr(
        "app_backend.services.render_video_service.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    monkeypatch.setattr(
        "app_backend.services.render_video_service.resolve_ffprobe_bin", lambda: "ffprobe"
    )
    monkeypatch.setattr(
        "app_backend.services.render_video_service.video_encoder_args",
        lambda ffmpeg: ("libx264", []),
    )

    service = RenderVideoService(_make_project_service(tmp_path), Mock())
    render_plan = {
        "clips": [
            {
                "segment_id": "segment-1",
                "audio_path": "review_agent_tts/run-render/segment.mp3",
                "media_frames": [{"frame": 1, "media_path": str(tmp_path / "missing.png")}],
            }
        ]
    }

    try:
        service.render_review_agent_plan(
            render_plan,
            tmp_path / "review_agent_render" / "run-render" / "out.mp4",
        )
    except ValueError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected missing media to block render")

    assert "Không có clip Review Agent hợp lệ" in message


def test_render_review_agent_plan_smoke_creates_real_mp4(tmp_path):
    try:
        ffmpeg = resolve_ffmpeg_bin()
        ffprobe = resolve_ffprobe_bin()
    except Exception as exc:
        pytest.skip(f"ffmpeg/ffprobe unavailable: {exc}")

    image = tmp_path / "frame_001.png"
    audio = tmp_path / "review_agent_tts" / "run-smoke" / "segment.wav"
    audio.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x480:d=0.2",
            "-frames:v",
            "1",
            str(image),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.25",
            "-ar",
            "48000",
            "-ac",
            "2",
            str(audio),
        ],
        check=True,
        capture_output=True,
        text=True,
    )

    project_service = _make_project_service(tmp_path)
    service = RenderVideoService(project_service, Mock())
    output_file = tmp_path / "review_agent_render" / "run-smoke" / "out.mp4"
    render_plan = {
        "clips": [
            {
                "segment_id": "segment-smoke",
                "audio_path": "review_agent_tts/run-smoke/segment.wav",
                "media_frames": [{"frame": 1, "media_path": str(image)}],
            }
        ]
    }

    result = service.render_review_agent_plan(render_plan, output_file)

    assert result["segments"] == 1
    assert output_file.is_file()
    assert output_file.stat().st_size > 0
    probe = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(output_file),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert float(probe.stdout.strip()) > 0
    assert project_service.manager.project_settings == {"pipeline": {"frames": {}}}
