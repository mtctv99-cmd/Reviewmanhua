"""Segment building — blur/contain backgrounds for each frame."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from app_backend.services.ffmpeg.shared import (
    BG_BOXBLUR_CHROMA,
    BG_BOXBLUR_LUMA,
    BG_UPSCALE_DEN,
    BG_UPSCALE_NUM,
    DEFAULT_FRAME_SILENCE_SECONDS,
    FPS,
    OUT_H,
    OUT_W,
    ZOOM_DELTA_MAX,
    ZOOM_DELTA_PER_SECOND,
    ZOOM_UPSCALE_W,
    _audio_compat_args,
    _clamp01,
    _ffconcat_escape,
    _logo_overlay_exprs,
    _no_window_kwargs,
    _subprocess_text,
    _video_compat_args,
    logger,
)
from app_backend.utils.ffmpeg_locate import resolve_ffprobe_bin, video_encode_cli_args


def _ffprobe_image_dimensions(ffprobe_bin: str, image_path: Path) -> tuple[int, int]:
    try:
        from PIL import Image
        with Image.open(image_path) as img:
            return img.size[0], img.size[1]
    except Exception:
        pass
    import subprocess as _sp
    args = [
        ffprobe_bin, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0",
        str(image_path),
    ]
    r = _sp.run(args, capture_output=True, text=True, encoding="utf-8",
                errors="replace", check=False, **_no_window_kwargs())
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe ảnh lỗi: {r.stderr or r.stdout}")
    line = (r.stdout or "").strip().lower().replace(" ", "")
    if "x" not in line:
        raise RuntimeError("Không đọc được width/height ảnh.")
    w_str, h_str = line.split("x", 1)
    return max(1, int(w_str)), max(1, int(h_str))


def _contain_fit_dimensions(src_w: int, src_h: int, box_w: int, box_h: int) -> tuple[int, int]:
    scale = min(float(box_w) / float(src_w), float(box_h) / float(src_h))
    return max(1, int(round(float(src_w) * scale))), max(1, int(round(float(src_h) * scale)))


def _infer_auto_zoom_center(image_path: Path) -> tuple[float, float]:
    return (0.5, 0.5)


def _manual_zoom_center(frame_state: dict[str, Any]) -> tuple[float, float] | None:
    rz = frame_state.get("render_zoom")
    if not isinstance(rz, dict):
        return None
    try:
        raw_cx = rz.get("center_x")
        raw_cy = rz.get("center_y")
        if raw_cx is None or raw_cy is None:
            return None
        return (_clamp01(float(raw_cx)), _clamp01(float(raw_cy)))
    except (TypeError, ValueError):
        return None


_duration_cache: dict[str, tuple[float, float]] = {}


def _ffprobe_duration_seconds(ffprobe_bin: str, media_path: Path) -> float:
    path_str = str(media_path.resolve())
    try:
        mtime = media_path.stat().st_mtime
    except OSError:
        mtime = 0.0
    cache_key = path_str
    if cache_key in _duration_cache:
        cached_mtime, cached_dur = _duration_cache[cache_key]
        if cached_mtime == mtime:
            return cached_dur
    try:
        import mutagen
        meta = mutagen.File(media_path)
        if meta and getattr(meta, "info", None) and hasattr(meta.info, "length"):
            dur = max(0.1, float(meta.info.length))
            _duration_cache[cache_key] = (mtime, dur)
            return dur
    except Exception:
        pass
    import subprocess as _sp
    args = [
        ffprobe_bin, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(media_path),
    ]
    r = _sp.run(args, capture_output=True, text=True, encoding="utf-8",
                errors="replace", check=False, **_no_window_kwargs())
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe lỗi: {r.stderr or r.stdout}")
    try:
        dur = max(0.1, float((r.stdout or "").strip()))
        _duration_cache[cache_key] = (mtime, dur)
        return dur
    except ValueError as exc:
        raise RuntimeError("Không đọc được độ dài media.") from exc


def _xfade_offsets(durations: list[float], fade: float) -> list[float]:
    if len(durations) < 2:
        return []
    offsets: list[float] = []
    cum = durations[0]
    for i in range(1, len(durations)):
        offsets.append(cum - fade)
        cum = cum + durations[i] - fade
    return offsets


def _build_segment_blur_contain(
    ffmpeg_bin: str,
    image_path: Path,
    audio_path: Path | None,
    out_path: Path,
    zoom_center: tuple[float, float] | None = None,
    frame_silence_seconds: float = DEFAULT_FRAME_SILENCE_SECONDS,
    fps: int = FPS,
    *,  # remaining params keyword-only
    out_w: int = OUT_W,
    out_h: int = OUT_H,
    base_zoom: float = 1.0,
    target_zoom: float = 1.0,
    zoom_delta_per_second: float = ZOOM_DELTA_PER_SECOND,
    zoom_delta_max: float = ZOOM_DELTA_MAX,
    zoom_upscale_w: int = ZOOM_UPSCALE_W,
) -> None:
    """Build a single segment with blur-bg + zoom-pan."""
    # Support both positional tuple and legacy zoom_center_x/zoom_center_y
    if zoom_center is not None and len(zoom_center) >= 2:
        zoom_cx = float(zoom_center[0])
        zoom_cy = float(zoom_center[1])
    else:
        zoom_cx = 0.5
        zoom_cy = 0.5
    audio_duration = _ffprobe_duration_seconds(ffmpeg_bin, audio_path) if audio_path else frame_silence_seconds
    img_w, img_h = _ffprobe_image_dimensions(ffmpeg_bin, image_path)
    fit_w, fit_h = _contain_fit_dimensions(img_w, img_h, out_w, out_h)
    zoom = max(1.0, min(3.0, float(base_zoom) + float(target_zoom))) if base_zoom > 0 else 1.0
    zoom = max(zoom, 1.0)
    zoom_factor = max(1.0, min(3.0, zoom))
    upscale = max(1, int(zoom_upscale_w))
    center_x = f"{float(zoom_cx or 0.5) * 100:.1f}%"
    center_y = f"{float(zoom_cy or 0.5) * 100:.1f}%"
    vf = (
        f"[0:v]scale={out_w}:{out_h * BG_UPSCALE_NUM // BG_UPSCALE_DEN}:force_original_aspect_ratio=increase,"
        f"crop={out_w}:{out_h},boxblur={BG_BOXBLUR_LUMA}:{BG_BOXBLUR_CHROMA}[bg];"
        f"[0:v]scale={fit_w}:{fit_h}:force_original_aspect_ratio=decrease,"
        f"scale={upscale}:-1,"
        f"zoompan=z='min(zoom+{zoom_delta_per_second:.6f},{zoom_factor:.6f})':"
        f"d={int(audio_duration * fps + 1)}:"
        f"fps={fps}:"
        f"s={out_w}x{out_h}:"
        f"x=iw/2-(iw/zoom/2):y=ih/2-(ih/zoom/2)"
        f"[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2[v]"
    )
    inputs = ["-i", str(image_path)]
    audio_inputs = []
    if audio_path:
        audio_inputs.extend(["-i", str(audio_path)])
        vf = f"[1:a]adelay=1s,apad=whole_dur={audio_duration + 1}[aud];{vf}"
    args = [
        ffmpeg_bin, "-y", *inputs, *audio_inputs,
        "-filter_complex", vf,
        "-map", "[v]",
        *video_encode_cli_args(ffmpeg_bin),
        *_video_compat_args(),
    ]
    if audio_path:
        args.extend(["-map", "[aud]", *_audio_compat_args()])
    else:
        args.extend(["-an"])
    args.extend(["-t", f"{audio_duration:.3f}", str(out_path)])
    from .concat import _run_ffmpeg_with_cpu_fallback
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)
