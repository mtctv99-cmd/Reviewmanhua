"""Tìm ffmpeg/ffprobe: biến môi trường (Electron bundle), thư mục resources, PATH."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger("MKStudio.FFmpegLocate")

_encoder_cache: dict[str, tuple[str, list[str]]] = {}

_CPU_ENCODER = ("libx264", ["-preset", "medium", "-crf", "20"])

_HARDWARE_ENCODERS: tuple[tuple[str, str, list[str]], ...] = (
    (
        "h264_nvenc",
        "NVIDIA",
        ["-preset", "p4", "-tune", "hq", "-rc", "vbr", "-cq", "20", "-b:v", "0"],
    ),
    ("h264_amf", "AMD", ["-quality", "quality", "-rc", "vbr_latency", "-b:v", "8M"]),
    ("h264_qsv", "Intel", ["-preset", "medium", "-global_quality", "20"]),
    ("h264_videotoolbox", "Apple", ["-q:v", "65"]),
)


def _win_exe(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def _no_window_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
    return {}


def resolve_ffmpeg_bin() -> str:
    p = os.environ.get("MK_STUDIO_FFMPEG_PATH", "").strip()
    if p and Path(p).is_file():
        return p
    d = os.environ.get("MK_STUDIO_FFMPEG_DIR", "").strip()
    if d:
        cand = Path(d) / _win_exe("ffmpeg")
        if cand.is_file():
            return str(cand)
    res = os.environ.get("MK_STUDIO_RESOURCES_PATH", "").strip()
    if res:
        cand = Path(res) / "ffmpeg" / _win_exe("ffmpeg")
        if cand.is_file():
            return str(cand)
    w = shutil.which("ffmpeg")
    if w:
        return w
    raise RuntimeError(
        "Không tìm thấy ffmpeg. Ứng dụng desktop nên cài gói ffmpeg-static; "
        "hoặc đặt MK_STUDIO_FFMPEG_PATH / thêm ffmpeg vào PATH."
    )


def resolve_ffprobe_bin() -> str:
    p = os.environ.get("MK_STUDIO_FFPROBE_PATH", "").strip()
    if p and Path(p).is_file():
        return p
    d = os.environ.get("MK_STUDIO_FFMPEG_DIR", "").strip()
    if d:
        cand = Path(d) / _win_exe("ffprobe")
        if cand.is_file():
            return str(cand)
    res = os.environ.get("MK_STUDIO_RESOURCES_PATH", "").strip()
    if res:
        cand = Path(res) / "ffmpeg" / _win_exe("ffprobe")
        if cand.is_file():
            return str(cand)
    ffmpeg_path = os.environ.get("MK_STUDIO_FFMPEG_PATH", "").strip()
    if ffmpeg_path:
        sib = Path(ffmpeg_path).parent / _win_exe("ffprobe")
        if sib.is_file():
            return str(sib)
    w = shutil.which("ffprobe")
    if w:
        return w
    raise RuntimeError(
        "Không tìm thấy ffprobe. Đặt MK_STUDIO_FFPROBE_PATH hoặc cài FFmpeg đầy đủ trong PATH."
    )


def _probe_hardware_encoder(ffmpeg_bin: str, encoder: str, extra_args: list[str]) -> bool:
    """Kiểm tra encoder phần cứng có chạy được thật, không chỉ được build vào ffmpeg."""
    try:
        r = subprocess.run(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=256x256:d=0.1",
                "-an",
                "-frames:v",
                "1",
                "-c:v",
                encoder,
                *extra_args,
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
            check=False,
            **_no_window_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning("video_encode_probe_failed encoder=%s error=%s", encoder, exc)
        return False

    if r.returncode == 0:
        return True

    tail = ((r.stderr or "") + (r.stdout or ""))[-600:].strip()
    logger.info("video_encode_probe_unavailable encoder=%s output=%s", encoder, tail)
    return False


def video_encoder_args(ffmpeg_bin: str) -> tuple[str, list[str]]:
    """Chọn encoder: NVENC / AMF / QSV nếu có, không thì libx264."""
    if ffmpeg_bin in _encoder_cache:
        return _encoder_cache[ffmpeg_bin]
    
    # Try reading from Settings cache
    try:
        from app_backend.core.settings import Settings
        from app_backend.api.schemas.system_settings import AppMode
        hardware = Settings._read_json_blob("system", {}).get("hardware", {})
        if hardware.get("ffmpeg_bin") == ffmpeg_bin and "encoder" in hardware:
            enc = hardware["encoder"]
            extra = hardware.get("extra_args", [])
            logger.info("video_encode: loaded from settings cache: %s", enc)
            t = (enc, extra)
            _encoder_cache[ffmpeg_bin] = t
            return t
    except Exception as exc:
        pass

    try:
        r = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            check=False,
            **_no_window_kwargs(),
        )
        blob = (r.stdout or "") + (r.stderr or "")
    except OSError as exc:
        logger.warning("ffmpeg_encoders_probe_failed: %s", exc)
        blob = ""

    for encoder, label, extra in _HARDWARE_ENCODERS:
        if encoder not in blob:
            continue
        if _probe_hardware_encoder(ffmpeg_bin, encoder, extra):
            logger.info("video_encode: using %s (%s)", encoder, label)
            t = (encoder, extra)
            break
        logger.info(
            "video_encode: %s listed by ffmpeg but unavailable, trying next encoder", encoder
        )
    else:
        logger.info("video_encode: using libx264 (CPU)")
        t = _CPU_ENCODER

    _encoder_cache[ffmpeg_bin] = t
    try:
        from app_backend.core.settings import Settings
        system = Settings._read_json_blob("system", {})
        system["hardware"] = {"ffmpeg_bin": ffmpeg_bin, "encoder": t[0], "extra_args": t[1]}
        Settings._write_json_blob("system", system)
    except Exception:
        pass

    return t


def video_encode_cli_args(ffmpeg_bin: str) -> list[str]:
    """Đối số sau -c:v (gồm -c:v và preset/chất lượng)."""
    enc, extra = video_encoder_args(ffmpeg_bin)
    return ["-c:v", enc, *extra]


def cpu_video_encode_cli_args() -> list[str]:
    """Đối số encode H.264 bằng CPU, dùng làm fallback ổn định trên mọi máy."""
    enc, extra = _CPU_ENCODER
    return ["-c:v", enc, *extra]


def hardware_video_encoder_names() -> set[str]:
    return {encoder for encoder, _label, _extra in _HARDWARE_ENCODERS}
