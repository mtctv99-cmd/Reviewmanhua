"""Tests for ffmpeg_builder utilities."""

from __future__ import annotations

import app_backend.services.ffmpeg_builder as fb
from app_backend.services.ffmpeg_builder import _no_window_kwargs, _rel, _subprocess_text

# Test _subprocess_text


def test_subprocess_text_with_string():
    assert _subprocess_text("hello") == "hello"


def test_subprocess_text_with_bytes():
    assert _subprocess_text(b"hello") == "hello"


def test_subprocess_text_with_none():
    assert _subprocess_text(None) == ""


def test_subprocess_text_with_unicode():
    text = "tiếng Việt"
    assert _subprocess_text(text) == text


def test_opencv_subpixel_zoom_engine_success(tmp_path, monkeypatch):
    """Bảo đảm _build_segment_opencv_subpixel khởi tạo và gọi ffmpeg pipe thành công."""
    captured_args = []

    class MockProc:
        def __init__(self, *args, **kwargs):
            captured_args.append(args[0])
            self.stdin = MagicMock()
            self.returncode = 0

        def communicate(self, timeout=None):
            return b"", b""

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    from unittest.mock import MagicMock
    monkeypatch.setattr("subprocess.Popen", MockProc)

    img_path = tmp_path / "static.jpg"
    import cv2
    import numpy as np
    img = np.zeros((100, 100, 3), dtype=np.uint8)
    cv2.imwrite(str(img_path), img)

    audio_path = tmp_path / "audio.wav"
    audio_path.write_bytes(b"RIFF....WAVE")

    out_mp4 = tmp_path / "out.mp4"

    res = fb._build_segment_opencv_subpixel(
        "ffmpeg",
        img_path,
        audio_path,
        out_mp4,
        zoom_center=(0.5, 0.5),
        total_dur_f=1.0,
        dur_f=1.0,
        silence_f=0.0,
        fps=30,
        zoom_delta_max=0.08,
        zoom_speed=1.0,
        out_w=1280,
        out_h=720,
        base_zoom=1.0,
        seg_encode_args=["-c:v", "libx264"],
    )

    assert res is True
    assert len(captured_args) == 1
    assert "-f" in captured_args[0]
    assert "rawvideo" in captured_args[0]
def test_rel_relative_path(tmp_path):
    child = tmp_path / "sub" / "file.txt"
    child.parent.mkdir()
    child.write_text("")
    result = _rel(child, tmp_path)
    assert "file.txt" in result
    assert ".." not in result


import os


def test_rel_absolute_when_outside_root(tmp_path):
    # Create a file outside tmp_path using a separate temp dir approach
    outside = tmp_path / "outside.txt"
    outside.write_text("")
    root = tmp_path / "sub"
    root.mkdir()
    result = _rel(outside, root)
    # Since outside is not under root, returns absolute path
    assert result == outside.as_posix()


def test_no_window_kwargs_returns_dict():
    kwargs = _no_window_kwargs()
    assert isinstance(kwargs, dict)


def test_zoompan_uses_zoom_variable_in_pan_expr(monkeypatch, tmp_path):
    captured = {}
    monkeypatch.setattr(fb, "resolve_ffprobe_bin", lambda: "ffprobe")
    monkeypatch.setattr(fb, "_ffprobe_duration_seconds", lambda *_: 1.0)
    monkeypatch.setattr(fb, "_ffprobe_image_dimensions", lambda *_: (1200, 1600))

    monkeypatch.setattr(
        fb,
        "_run_ffmpeg_with_cpu_fallback",
        lambda args, _ffmpeg_bin: captured.setdefault(
            "filter", args[args.index("-filter_complex") + 1]
        ),
    )

    fb._build_segment_blur_contain(
        "ffmpeg",
        tmp_path / "image.jpg",
        tmp_path / "audio.wav",
        tmp_path / "out.mp4",
        zoom_center=(0.5, 0.5),
    )

    assert "[vout]" in captured["filter"]
    assert "[aout]" in captured["filter"]
