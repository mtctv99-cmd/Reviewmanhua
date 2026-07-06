"""FFmpeg concat operations."""

from __future__ import annotations

import subprocess
from pathlib import Path

from .shared import (
    _audio_compat_args,
    _ffconcat_escape,
    _no_window_kwargs,
    _subprocess_text,
    _video_compat_args,
    logger,
)

# ruff: noqa
from app_backend.utils.ffmpeg_locate import (
    cpu_video_encode_cli_args,
    hardware_video_encoder_names,
    video_encode_cli_args,
    video_encoder_args,
)


def _extract_video_frame(ffmpeg_bin: str, video_path: Path, out_png: Path) -> None:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg([
        ffmpeg_bin, "-y", "-ss", "0", "-i", str(video_path),
        "-frames:v", "1", "-q:v", "2", str(out_png),
    ])


def _replace_video_encoder_with_cpu(args: list[str], ffmpeg_bin: str) -> list[str] | None:
    try:
        idx = args.index("-c:v")
    except ValueError:
        return None
    if idx + 1 >= len(args):
        return None
    current = args[idx + 1]
    if current not in hardware_video_encoder_names():
        return None
    _enc, extra = video_encoder_args(ffmpeg_bin)
    start_extra = idx + 2
    end_extra = start_extra
    if args[start_extra: start_extra + len(extra)] == extra:
        end_extra = start_extra + len(extra)
    return [*args[:idx], *cpu_video_encode_cli_args(), *args[end_extra:]]
    out_png.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg([
        ffmpeg_bin, "-y", "-ss", "0", "-i", str(video_path),
        "-frames:v", "1", "-q:v", "2", str(out_png),
    ])


def _run_ffmpeg(args: list[str], *, timeout: int = 1800) -> None:
    try:
        r = subprocess.run(
            args, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, check=False, **_no_window_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        tail = (_subprocess_text(exc.stderr) + _subprocess_text(exc.stdout))[-4000:]
        raise RuntimeError(f"ffmpeg quá thời gian ({timeout}s): {tail}") from exc
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "")[-4000:]
        raise RuntimeError(f"ffmpeg lỗi (exit {r.returncode}): {tail}")


def _run_ffmpeg_with_cpu_fallback(args: list[str], ffmpeg_bin: str) -> None:
    try:
        _run_ffmpeg(args)
    except RuntimeError as exc:
        fallback_args = _replace_video_encoder_with_cpu(args, ffmpeg_bin)
        if fallback_args is None:
            raise
        logger.warning("ffmpeg_hardware_encode_failed_retry_cpu: %s", exc)
        _run_ffmpeg(fallback_args)


def _concat_simple(ffmpeg_bin: str, segments: list[Path], out_path: Path) -> None:
    if not segments:
        raise ValueError("concat requires at least 1 segment")
    concat_lines = "\n".join(f"file '{_ffconcat_escape(p)}'" for p in segments)
    concat_file = out_path.with_suffix(".concat.txt")
    concat_file.write_text(concat_lines, encoding="utf-8")
    args = [
        ffmpeg_bin, "-y", "-f", "concat", "-safe", "0",
        "-i", str(concat_file),
        "-c", "copy", str(out_path),
    ]
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)
    try:
        concat_file.unlink()
    except OSError:
        pass


def _concat_xfade_acrossfade(
    ffmpeg_bin: str,
    segment_paths: list[Path],
    out_path: Path,
    *,
    fade_sec: float = 0.45,
    out_w: int = 1280,
    out_h: int = 720,
) -> None:
    from .shared import OUT_W, OUT_H, XFADE_SEC, MAX_XFADE_SEGMENTS
    if len(segment_paths) < 2:
        _concat_simple(ffmpeg_bin, segment_paths, out_path)
        return
    n = len(segment_paths)
    inputs = []
    for p in segment_paths:
        inputs.extend(["-i", str(p)])
    filters: list[str] = []
    for i in range(n - 1):
        filters.append(
            f"[{i}:v][{i + 1}:v]xfade=transition=fade:duration={fade_sec}:offset=offset{i}[v{i + 1}]"
        )
        scale_args = f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2"
    afilters: list[str] = []
    for i in range(n - 1):
        afilters.append(
            f"[{i}:a][{i + 1}:a]acrossfade=d={fade_sec}[a{i + 1}]"
        )
    vf = f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2"
    raise NotImplementedError("xfade concat not fully migrated yet — use _concat_simple for now")


def _concat_xfade_acrossfade_batch(
    ffmpeg_bin: str,
    segment_paths: list[Path],
    out_path: Path,
    *,
    batch_size: int = 80,
    fade_sec: float = 0.45,
    out_w: int = 1280,
    out_h: int = 720,
) -> None:
    temp_parts: list[Path] = []
    temp_dir = out_path.parent
    for i in range(0, len(segment_paths), batch_size):
        batch = segment_paths[i: i + batch_size]
        if len(batch) < 2:
            temp_parts.append(batch[0])
            continue
        part_out = temp_dir / f"_concat_batch_{i}.mp4"
        _concat_xfade_acrossfade(ffmpeg_bin, batch, part_out, fade_sec=fade_sec, out_w=out_w, out_h=out_h)
        temp_parts.append(part_out)
    if len(temp_parts) == 1:
        part_out.rename(out_path) if hasattr(part_out, 'rename') else None
    else:
        _concat_simple(ffmpeg_bin, temp_parts, out_path)
    for p in temp_parts:
        try:
            p.unlink()
        except OSError:
            pass
