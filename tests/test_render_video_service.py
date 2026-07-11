"""Unit tests cho ghép offset xfade (render video)."""

from app_backend.services.ffmpeg_builder import (
    MAX_XFADE_SEGMENTS,
    _audio_compat_args,
    _build_segment_blur_contain,
    _contain_fit_dimensions,
    _infer_auto_zoom_center,
    _manual_zoom_center,
    _replace_video_encoder_with_cpu,
    _run_ffmpeg,
    _run_ffmpeg_with_cpu_fallback,
    _video_compat_args,
    _xfade_offsets,
)


def test_contain_fit_dimensions_portrait():
    w, h = _contain_fit_dimensions(100, 200, 1280, 720)
    assert w == 360
    assert h == 720


def test_contain_fit_dimensions_landscape():
    w, h = _contain_fit_dimensions(1600, 900, 1280, 720)
    assert w == 1280
    assert h == 720


def test_xfade_offsets_three_clips():
    off = _xfade_offsets([5.0, 5.0, 5.0], 0.5)
    assert len(off) == 2
    assert abs(off[0] - 4.5) < 1e-6
    assert abs(off[1] - 9.0) < 1e-6


def test_xfade_offsets_two_clips():
    off = _xfade_offsets([10.0, 3.0], 0.45)
    assert len(off) == 1
    assert abs(off[0] - (10.0 - 0.45)) < 1e-6


def test_large_render_batches_skip_xfade_command_limit():
    assert MAX_XFADE_SEGMENTS < 499


def test_manual_zoom_center_clamps_values():
    assert _manual_zoom_center({"render_zoom": {"center_x": 1.4, "center_y": -0.2}}) == (
        1.0,
        0.0,
    )
    assert _manual_zoom_center({"render_zoom": None}) is None


def test_auto_zoom_center_defaults_to_image_center(tmp_path):
    assert _infer_auto_zoom_center(tmp_path / "missing.png") == (0.5, 0.5)


def test_replace_video_encoder_with_cpu_for_hardware_args(monkeypatch):
    monkeypatch.setattr(
        "app_backend.services.render_video_service.video_encoder_args",
        lambda _ffmpeg: (
            "h264_nvenc",
            ["-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "20", "-b:v", "0"],
        ),
    )
    args = [
        "ffmpeg",
        "-i",
        "in.png",
        "-c:v",
        "h264_nvenc",
        "-preset",
        "p4",
        "-tune",
        "hq",
        "-rc",
        "vbr",
        "-cq",
        "20",
        "-b:v",
        "0",
        "-c:a",
        "aac",
        "out.mp4",
    ]

    replaced = _replace_video_encoder_with_cpu(args, "ffmpeg")

    assert replaced is not None
    assert "h264_nvenc" not in replaced
    assert replaced[replaced.index("-c:v") + 1] == "libx264"
    assert "-c:a" in replaced


def test_run_ffmpeg_with_cpu_fallback_retries_hardware_failure(monkeypatch):
    calls = []

    def fake_run(args, **_kwargs):
        calls.append(args)

        class R:
            stdout = ""

        if args[args.index("-c:v") + 1] == "h264_nvenc":
            R.stderr = "CUDA_ERROR_NO_DEVICE"
            R.returncode = 1
        else:
            R.stderr = ""
            R.returncode = 0
        return R()

    monkeypatch.setattr("app_backend.services.ffmpeg_builder.subprocess.run", fake_run)
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder.video_encoder_args",
        lambda _ffmpeg: ("h264_nvenc", ["-preset", "p4"]),
    )

    _run_ffmpeg_with_cpu_fallback(
        ["ffmpeg", "-i", "in.png", "-c:v", "h264_nvenc", "-preset", "p4", "out.mp4"],
        "ffmpeg",
    )

    assert len(calls) == 2
    assert calls[1][calls[1].index("-c:v") + 1] == "libx264"


def test_run_ffmpeg_timeout_becomes_runtime_error(monkeypatch):
    import subprocess

    def fake_run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=1, stderr="hung")

    monkeypatch.setattr("app_backend.services.ffmpeg_builder.subprocess.run", fake_run)

    try:
        _run_ffmpeg(["ffmpeg"], timeout=1)
    except RuntimeError as exc:
        assert "quá thời gian" in str(exc)
    else:
        raise AssertionError("Expected RuntimeError")


def test_segment_builder_adds_silence_and_compatible_mp4_args(monkeypatch, tmp_path):
    captured = {}

    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder.resolve_ffprobe_bin", lambda: "ffprobe"
    )
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder._ffprobe_duration_seconds",
        lambda _ffprobe, _path: 1.0,
    )
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder._ffprobe_image_dimensions",
        lambda _ffprobe, _path: (800, 1200),
    )
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder.video_encode_cli_args",
        lambda _ffmpeg: ["-c:v", "libx264", "-preset", "medium", "-crf", "20"],
    )

    def fake_run(args, _ffmpeg):
        captured["args"] = args

    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder._run_ffmpeg_with_cpu_fallback",
        fake_run,
    )

    _build_segment_blur_contain(
        "ffmpeg",
        tmp_path / "image.jpg",
        tmp_path / "voice.mp3",
        tmp_path / "out.mp4",
        None,
        0.5,
    )

    args = captured["args"]
    filt = args[args.index("-filter_complex") + 1]
    assert "apad=pad_dur=0.500000" in filt
    assert "trim=duration=1.500000" in filt
    for token in _video_compat_args():
        assert token in args
    for token in _audio_compat_args():
        assert token in args


def test_segment_builder_zoom_applies_to_full_video_canvas(monkeypatch, tmp_path):
    captured = {}

    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder.resolve_ffprobe_bin", lambda: "ffprobe"
    )
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder._ffprobe_duration_seconds",
        lambda _ffprobe, _path: 2.0,
    )
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder._ffprobe_image_dimensions",
        lambda _ffprobe, _path: (800, 1200),
    )
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder.video_encode_cli_args",
        lambda _ffmpeg: ["-c:v", "libx264"],
    )

    def fake_run(args, _ffmpeg):
        captured["args"] = args

    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder._run_ffmpeg_with_cpu_fallback",
        fake_run,
    )

    _build_segment_blur_contain(
        "ffmpeg",
        tmp_path / "image.jpg",
        tmp_path / "voice.mp3",
        tmp_path / "out.mp4",
        (0.5, 0.5),
        0.0,
        base_zoom=1.25,
    )

    filt = captured["args"][captured["args"].index("-filter_complex") + 1]
    assert "[bg2][fgs]overlay=x=(W-w)/2:y=(H-h)/2,setsar=1[scene];" in filt
    assert "[scene]fps=30,format=rgb24[scene0];" in filt
    assert "s=3840x2160:fps=30" in filt
    assert "1.250000+" in filt
    assert "s=360x720" not in filt


def test_resolve_frame_image_path_center_crops_tall_images(tmp_path, monkeypatch):
    from PIL import Image
    from app_backend.services.render_video_service import RenderVideoService
    from app_backend.bootstrap import CONFIG

    monkeypatch.setattr(CONFIG, "workspace_root", tmp_path)

    orig_img_path = tmp_path / "tall_image.png"
    im = Image.new("RGB", (1000, 3000), color="blue")
    im.save(orig_img_path)

    class DummyManager:
        file_path = None

    class DummyPS:
        manager = DummyManager()
        def list_frames(self):
            return []

    service = RenderVideoService(DummyPS(), None)
    frame = {"index": 0, "image": str(orig_img_path)}

    work_dir = tmp_path / "work"
    work_dir.mkdir()

    result_path, base_zoom = service._resolve_frame_image_path(frame, work_dir)
    assert result_path is not None
    assert result_path.exists()
    assert result_path != orig_img_path
    assert base_zoom == 3000.0 / 1600.0

    with Image.open(result_path) as cropped_im:
        w, h = cropped_im.size
        assert w == 1000
        assert h == 1600

def test_segment_builder_crop_above_1600(monkeypatch, tmp_path):
    captured = {}

    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder.resolve_ffprobe_bin", lambda: "ffprobe"
    )
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder._ffprobe_duration_seconds",
        lambda _ffprobe, _path: 2.0,
    )
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder._ffprobe_image_dimensions",
        lambda _ffprobe, _path: (1000, 2000),
    )
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder.video_encode_cli_args",
        lambda _ffmpeg: ["-c:v", "libx264"],
    )

    def fake_run(args, _ffmpeg):
        captured["args"] = args

    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder._run_ffmpeg_with_cpu_fallback",
        fake_run,
    )

    _build_segment_blur_contain(
        "ffmpeg",
        tmp_path / "image.jpg",
        tmp_path / "voice.mp3",
        tmp_path / "out.mp4",
        (0.5, 0.5),
        0.0,
        base_zoom=1.25,
    )

    filt = captured["args"][captured["args"].index("-filter_complex") + 1]
    assert "[scene]fps=30,format=rgb24[scene0];" in filt
    assert "s=3840x2160:fps=30" in filt
    assert "1.250000" in filt
    assert "s=360x720" not in filt
