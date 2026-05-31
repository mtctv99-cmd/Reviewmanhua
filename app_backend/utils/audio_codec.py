"""Tiện ích audio dùng chung: chuyển WAV → MP3 qua ffmpeg.

Tách ra khỏi engine cụ thể để các adapter TTS (OmniVoice, …) dùng
chung mà không phải import lẫn nhau.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin

_WIN32 = sys.platform == "win32"


def _no_window_kwargs() -> dict:
    if _WIN32:
        return {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
    return {}


def wav_to_mp3(wav_path: Path, mp3_path: Path) -> None:
    ffmpeg = resolve_ffmpeg_bin()
    mp3_path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(wav_path),
            "-codec:a",
            "libmp3lame",
            "-qscale:a",
            "2",
            str(mp3_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        check=False,
        **_no_window_kwargs(),
    )
    if r.returncode != 0 or not mp3_path.is_file():
        err = (r.stderr or r.stdout or "").strip()
        raise RuntimeError(f"ffmpeg chuyển sang MP3 thất bại: {err or r.returncode}")
