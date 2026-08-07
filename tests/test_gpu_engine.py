"""Tests for GPUProbe and GLRenderer fallback logic."""

import sys
from unittest.mock import MagicMock, patch

import numpy as np

import app_backend.services.ffmpeg_builder as fb
from app_backend.services.gpu_engine.gl_renderer import GLRenderer
from app_backend.services.gpu_engine.gpu_probe import (
    GPUCapabilities,
    GPUTier,
    _probe_opengl,
    probe_gpu_capabilities,
)


def test_probe_gpu_tier_1():
    with patch("app_backend.services.gpu_engine.gpu_probe._probe_opengl", return_value=True), \
         patch("app_backend.services.gpu_engine.gpu_probe.resolve_ffmpeg_bin", return_value="ffmpeg"), \
         patch("app_backend.services.gpu_engine.gpu_probe.video_encoder_args", return_value=("h264_nvenc", ["-c:v", "h264_nvenc"])):
        caps = probe_gpu_capabilities()
        assert caps.tier == GPUTier.TIER_1
        assert caps.has_opengl is True
        assert caps.hw_encoder == "h264_nvenc"


def test_probe_gpu_tier_2():
    with patch("app_backend.services.gpu_engine.gpu_probe._probe_opengl", return_value=True), \
         patch("app_backend.services.gpu_engine.gpu_probe.resolve_ffmpeg_bin", return_value="ffmpeg"), \
         patch("app_backend.services.gpu_engine.gpu_probe.video_encoder_args", return_value=("libx264", ["-c:v", "libx264"])):
        caps = probe_gpu_capabilities()
        assert caps.tier == GPUTier.TIER_2
        assert caps.has_opengl is True
        assert caps.hw_encoder == "libx264"


def test_probe_gpu_tier_3():
    with patch("app_backend.services.gpu_engine.gpu_probe._probe_opengl", return_value=False), \
         patch("app_backend.services.gpu_engine.gpu_probe.resolve_ffmpeg_bin", return_value="ffmpeg"), \
         patch("app_backend.services.gpu_engine.gpu_probe.video_encoder_args", return_value=("hevc_nvenc", ["-c:v", "hevc_nvenc"])):
        caps = probe_gpu_capabilities()
        assert caps.tier == GPUTier.TIER_3
        assert caps.has_opengl is False
        assert caps.hw_encoder == "hevc_nvenc"


def test_probe_gpu_tier_4():
    with patch("app_backend.services.gpu_engine.gpu_probe._probe_opengl", return_value=False), \
         patch("app_backend.services.gpu_engine.gpu_probe.resolve_ffmpeg_bin", return_value="ffmpeg"), \
         patch("app_backend.services.gpu_engine.gpu_probe.video_encoder_args", return_value=(None, [])):
        caps = probe_gpu_capabilities()
        assert caps.tier == GPUTier.TIER_4
        assert caps.has_opengl is False
        assert caps.hw_encoder is None


def test_probe_opengl_failure_handling():
    mock_moderngl = MagicMock()
    mock_moderngl.create_standalone_context.side_effect = Exception("GL context failed")
    with patch.dict(sys.modules, {"moderngl": mock_moderngl}):
        assert _probe_opengl() is False


def test_gl_renderer_mocked():
    mock_moderngl = MagicMock()
    mock_ctx = MagicMock()
    mock_fbo = MagicMock()
    mock_fbo.read.return_value = b"\x00" * (100 * 100 * 4)
    mock_ctx.framebuffer.return_value = mock_fbo
    mock_moderngl.create_standalone_context.return_value = mock_ctx

    with patch.dict(sys.modules, {"moderngl": mock_moderngl}):
        renderer = GLRenderer(width=100, height=100)
        img_np = np.zeros((50, 50, 3), dtype=np.uint8)

        kb_out = renderer.render_ken_burns(img_np, (0.0, 0.0, 1.0, 1.0))
        assert kb_out.shape == (100, 100, 4)

        blur_out = renderer.render_blur_contain(img_np, blur_radius=5.0)
        assert blur_out.shape == (100, 100, 4)

        renderer.close()
        mock_ctx.release.assert_called_once()


def test_segment_encoder_args_qsv_low_res_uses_cpu(monkeypatch):
    """iGPU qsv ở ≤1080p → dùng libx264 veryfast (đo: qsv chậm hơn CPU ở 720p)."""
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder.video_encoder_args",
        lambda _ffmpeg: ("h264_qsv", ["-preset", "medium", "-global_quality", "20"]),
    )
    args = fb._segment_encoder_args("ffmpeg", out_w=1280)
    assert args == ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]


def test_segment_encoder_args_hw_over_threshold(monkeypatch):
    """Card rời / qsv ≥1080p → giữ encoder phần cứng."""
    monkeypatch.setattr(
        "app_backend.services.ffmpeg_builder.video_encoder_args",
        lambda _ffmpeg: ("h264_nvenc", ["-preset", "p4", "-cq", "20"]),
    )
    args = fb._segment_encoder_args("ffmpeg", out_w=1920)
    assert args[0:2] == ["-c:v", "h264_nvenc"]
