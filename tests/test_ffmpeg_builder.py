"""Tests for ffmpeg_builder utilities."""

from __future__ import annotations

from pathlib import Path

import pytest

import app_backend.services.ffmpeg_builder as fb
from app_backend.services.ffmpeg_builder import _no_window_kwargs, _subprocess_text, _rel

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


# Test _rel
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
    monkeypatch.setattr(fb, "video_encode_cli_args", lambda *_: ["-c:v", "libx264"])
    monkeypatch.setattr(
        fb,
        "_run_ffmpeg_with_cpu_fallback",
        lambda args, _ffmpeg_bin: captured.setdefault("filter", args[args.index("-filter_complex") + 1]),
    )

    fb._build_segment_blur_contain(
        "ffmpeg",
        tmp_path / "image.jpg",
        tmp_path / "audio.wav",
        tmp_path / "out.mp4",
        zoom_center=(0.5, 0.5),
    )

    assert "/(2*zoom)" in captured["filter"]
    assert "/(2*z)" not in captured["filter"]
