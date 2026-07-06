"""Logo overlay and speed adjustment operations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .shared import (
    DEFAULT_FRAME_SILENCE_SECONDS,
    FPS,
    OUT_H,
    OUT_W,
    _audio_compat_args,
    _escape_ffmpeg_path,
    _hex_to_ass_color,
    _logo_overlay_exprs,
    _no_window_kwargs,
    _subprocess_text,
    _video_compat_args,
    logger,
)
from app_backend.utils.ffmpeg_locate import video_encode_cli_args

from .concat import _run_ffmpeg_with_cpu_fallback


def _apply_speed(
    ffmpeg_bin: str,
    video_in: Path,
    out_mp4: Path,
    *,
    speed: float = 1.0,
) -> None:
    speed = max(0.5, min(2.0, float(speed)))
    args = [
        ffmpeg_bin, "-y", "-i", str(video_in),
        "-filter_complex",
        f"[0:v]setpts=PTS/{speed:.6f}[v];[0:a]atempo={speed:.6f}[a]",
        "-map", "[v]", "-map", "[a]",
        *video_encode_cli_args(ffmpeg_bin),
        *_video_compat_args(), *_audio_compat_args(),
        "-movflags", "+faststart", str(out_mp4),
    ]
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)


def _apply_logo_overlay(
    ffmpeg_bin: str,
    video_in: Path,
    out_mp4: Path,
    *,
    logo_path: Path,
    position: str = "br",
    margin: int = 16,
    logo_max_width_pct: float = 12.0,
    out_w: int = OUT_W,
    out_h: int = OUT_H,
) -> None:
    mw = max(32, min(out_w, int(out_w * max(5.0, min(45.0, logo_max_width_pct)) / 100.0)))
    margin_px = max(0, min(120, margin))
    pos = position if position in ("br", "bl", "tr", "tl") else "br"
    ox, oy = _logo_overlay_exprs(pos, margin_px)
    args = [
        ffmpeg_bin, "-y", "-i", str(video_in), "-i", str(logo_path),
        "-filter_complex",
        f"[1:v]scale={mw}:-1:flags=lanczos,format=rgba[lg];"
        f"[0:v][lg]overlay={ox}:{oy}:format=auto[v]",
        "-map", "[v]", "-map", "0:a",
        *video_encode_cli_args(ffmpeg_bin),
        *_video_compat_args(), *_audio_compat_args(),
        "-movflags", "+faststart", str(out_mp4),
    ]
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)


def _apply_post_processing(
    ffmpeg_bin: str,
    video_in: Path,
    out_mp4: Path,
    *,
    srt_path: Path | None = None,
    subtitle_style: dict | None = None,
    logo_path: Path | None = None,
    logo_position: str = "br",
    logo_margin: int = 16,
    logo_max_width_pct: float = 12.0,
    bgm_path: Path | None = None,
    bgm_volume: float = 0.3,
    playback_speed: float = 1.0,
    out_w: int = OUT_W,
    out_h: int = OUT_H,
) -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    inputs = ["-i", str(video_in)]
    v_input_idx = 0
    bgm_idx = -1
    if bgm_path and bgm_path.is_file():
        inputs.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
        bgm_idx = len(inputs) // 2 - 1
    logo_idx = -1
    if logo_path and logo_path.is_file():
        inputs.extend(["-i", str(logo_path)])
        logo_idx = len(inputs) // 2 - 1
    filter_complex_parts = []
    v_label = f"{v_input_idx}:v"
    if srt_path and srt_path.is_file():
        escaped_srt = _escape_ffmpeg_path(srt_path)
        style_parts = []
        if subtitle_style:
            font = subtitle_style.get("font") or "Arial"
            size = subtitle_style.get("size") or 28
            color = _hex_to_ass_color(subtitle_style.get("color") or "#FFFFFF")
            stroke = subtitle_style.get("stroke", True)
            position = subtitle_style.get("position") or "bottom"
            style_parts.append(f"Fontname={font}")
            style_parts.append(f"FontSize={size}")
            style_parts.append(f"PrimaryColour={color}")
            style_parts.append(f"Outline={2 if stroke else 0}")
            style_parts.append(f"Alignment={6 if position == 'top' else 2}")
            style_parts.append("MarginV=25")
        force_style = ",".join(style_parts)
        v_next = "v_sub"
        filter_complex_parts.append(
            f"[{v_label}]subtitles=filename='{escaped_srt}':force_style='{force_style}'[{v_next}]"
        )
        v_label = v_next
    if logo_idx != -1:
        mw = max(32, min(out_w, int(out_w * max(5.0, min(45.0, logo_max_width_pct)) / 100.0)))
        margin = max(0, min(120, logo_margin))
        pos = logo_position if logo_position in ("br", "bl", "tr", "tl") else "br"
        ox, oy = _logo_overlay_exprs(pos, margin)
        filter_complex_parts.append(f"[{logo_idx}:v]scale={mw}:-1:flags=lanczos,format=rgba[lg]")
        v_next = "v_logo"
        filter_complex_parts.append(f"[{v_label}][lg]overlay={ox}:{oy}:format=auto[{v_next}]")
        v_label = v_next
    if abs(playback_speed - 1.0) >= 0.01:
        speed = max(0.5, min(2.0, float(playback_speed)))
        v_next = "v_speed"
        filter_complex_parts.append(f"[{v_label}]setpts=PTS/{speed:.6f}[{v_next}]")
        v_label = v_next
    filter_complex_parts.append(f"[{v_label}]null[vout]")
    a_label = f"{v_input_idx}:a"
    if bgm_idx != -1:
        bgm_vol = max(0.01, min(1.0, float(bgm_volume)))
        filter_complex_parts.append(f"[{bgm_idx}:a]volume={bgm_vol:.6f}[bgm_vol]")
        filter_complex_parts.append(
            f"[bgm_vol][{a_label}]sidechaincompress=threshold=0.10:ratio=5:attack=150:release=800[bgm_ducked]"
        )
        a_next = "a_mixed"
        filter_complex_parts.append(
            f"[{a_label}][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=2[{a_next}]"
        )
        a_label = a_next
    if abs(playback_speed - 1.0) >= 0.01:
        speed = max(0.5, min(2.0, float(playback_speed)))
        a_next = "a_speed"
        filter_complex_parts.append(f"[{a_label}]atempo={speed:.6f}[{a_next}]")
        a_label = a_next
    filter_complex_parts.append(f"[{a_label}]anull[aout]")
    graph = ";".join(filter_complex_parts)
    args = [
        ffmpeg_bin, "-y", *inputs, "-filter_complex", graph,
        "-map", "[vout]", "-map", "[aout]",
        *video_encode_cli_args(ffmpeg_bin),
        *_video_compat_args(), *_audio_compat_args(),
        "-movflags", "+faststart", str(out_mp4),
    ]
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)
