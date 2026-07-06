"""Shared constants and helpers for ffmpeg operations."""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger("MKStudio.FFmpegBuilder")

OUT_W = 1280
OUT_H = 720
FPS = 30
XFADE_SEC = 0.45
ZOOM_UPSCALE_W = 8000
ZOOM_DELTA_MAX = 0.18
ZOOM_DELTA_PER_SECOND = 0.015
BG_UPSCALE_NUM = 5
BG_UPSCALE_DEN = 2
BG_BOXBLUR_LUMA = 20
BG_BOXBLUR_CHROMA = 4
DEFAULT_FRAME_SILENCE_SECONDS = 0.35
MAX_XFADE_SEGMENTS = 80


def _no_window_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _subprocess_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _ffconcat_escape(path: Path) -> str:
    return path.resolve().as_posix().replace("'", "'\\''")


def _video_compat_args() -> list[str]:
    return ["-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.0"]


def _audio_compat_args(*, copy: bool = False) -> list[str]:
    if copy:
        return ["-c:a", "copy"]
    return ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _hex_to_ass_color(hex_str: str) -> str:
    raw = str(hex_str or "").strip().lstrip("#")
    if len(raw) == 6:
        r, g, b = raw[0:2], raw[2:4], raw[4:6]
        return f"&H00{b}{g}{r}"
    return "&H00FFFFFF"


_escape_ffmpeg_path = _ffconcat_escape


_logo_overlay_exprs_cache: dict[str, tuple[str, str]] = {}


def _logo_overlay_exprs(position: str, margin: int) -> tuple[str, str]:
    key = f"{position}:{margin}"
    if key in _logo_overlay_exprs_cache:
        return _logo_overlay_exprs_cache[key]
    m = str(margin)
    if position == "tl":
        out = (m, m)
    elif position == "tr":
        out = (f"W-w-{m}", m)
    elif position == "bl":
        out = (m, f"H-h-{m}")
    else:
        out = (f"W-w-{m}", f"H-h-{m}")
    _logo_overlay_exprs_cache[key] = out
    return out
