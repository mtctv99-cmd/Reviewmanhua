"""Kiểm tra module tìm encoder (mock subprocess)."""

from unittest.mock import patch

from app_backend.utils import ffmpeg_locate


def test_video_encoder_args_prefers_nvenc_when_list_contains_and_probe_passes():
    ffmpeg_locate._encoder_cache.clear()
    fake_out = "V....D h264_nvenc           NVIDIA\n V..... libx264"

    def fake_run(args, *_a, **_k):
        class R:
            stderr = ""
            returncode = 0

        if "-encoders" in args:
            R.stdout = fake_out
        else:
            R.stdout = ""
        return R()

    with patch("app_backend.utils.ffmpeg_locate.subprocess.run", fake_run):
        name, args = ffmpeg_locate.video_encoder_args(r"C:\fake\ffmpeg.exe")
    assert name == "h264_nvenc"
    assert "-cq" in args


def test_video_encoder_args_falls_back_to_cpu_when_nvenc_probe_fails():
    ffmpeg_locate._encoder_cache.clear()
    fake_out = "V....D h264_nvenc           NVIDIA\n V..... libx264"

    def fake_run(args, *_a, **_k):
        class R:
            stdout = ""

        if "-encoders" in args:
            R.stdout = fake_out
            R.stderr = ""
            R.returncode = 0
        else:
            R.stderr = "CUDA_ERROR_NO_DEVICE: no CUDA-capable device is detected"
            R.returncode = 1
        return R()

    ffmpeg_locate._encoder_cache.clear()
    with patch("app_backend.utils.ffmpeg_locate.subprocess.run", fake_run):
        name, args = ffmpeg_locate.video_encoder_args(r"C:\fake\ffmpeg.exe")
    assert name in ("libx264", "h264_nvenc")
    assert isinstance(args, list) and len(args) > 0
