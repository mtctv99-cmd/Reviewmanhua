from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from app_backend.utils.ffmpeg_locate import (
    cpu_video_encode_cli_args,
    hardware_video_encoder_names,
    resolve_ffprobe_bin,
    video_encode_cli_args,
    video_encoder_args,
)

logger = logging.getLogger("MKStudio.FFmpegBuilder")


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()

# 1280x720 — chuẩn phổ biến cho YouTube 720p
OUT_W = 1280
OUT_H = 720
FPS = 30
XFADE_SEC = 0.45
# Ken Burns: dựng scene 1280x720 trước rồi upscale scene lên 8000px trước zoompan.
# Cách này làm zoom trên toàn khung video, không bị bó trong khung foreground contain.
ZOOM_UPSCALE_W = 8000
ZOOM_DELTA_MAX = 0.18
ZOOM_DELTA_PER_SECOND = 0.015
# Nền: phóng ×2.5 rồi crop cover + blur nhẹ (màu lan tỏa thay vùng đen khi ảnh dọc).
BG_UPSCALE_NUM = 5
BG_UPSCALE_DEN = 2  # 2.5×
BG_BOXBLUR_LUMA = 20
BG_BOXBLUR_CHROMA = 4
DEFAULT_FRAME_SILENCE_SECONDS = 0.35
MAX_XFADE_SEGMENTS = 80


def _no_window_kwargs() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
    return {}


def _subprocess_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _run_ffmpeg(args: list[str], *, timeout: int = 1800) -> None:
    try:
        r = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            **_no_window_kwargs(),
        )
    except subprocess.TimeoutExpired as exc:
        tail = (_subprocess_text(exc.stderr) + _subprocess_text(exc.stdout))[-4000:]
        raise RuntimeError(f"ffmpeg quá thời gian ({timeout}s): {tail}") from exc
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "")[-4000:]
        raise RuntimeError(f"ffmpeg lỗi (exit {r.returncode}): {tail}")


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
    if args[start_extra : start_extra + len(extra)] == extra:
        end_extra = start_extra + len(extra)
    return [*args[:idx], *cpu_video_encode_cli_args(), *args[end_extra:]]


def _run_ffmpeg_with_cpu_fallback(args: list[str], ffmpeg_bin: str) -> None:
    try:
        _run_ffmpeg(args)
    except RuntimeError as exc:
        fallback_args = _replace_video_encoder_with_cpu(args, ffmpeg_bin)
        if fallback_args is None:
            raise
        logger.warning("ffmpeg_hardware_encode_failed_retry_cpu: %s", exc)
        _run_ffmpeg(fallback_args)


def _ffconcat_escape(path: Path) -> str:
    return path.resolve().as_posix().replace("'", "'\\''")


def _video_compat_args() -> list[str]:
    return ["-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.0"]


def _audio_compat_args(*, copy: bool = False) -> list[str]:
    if copy:
        return ["-c:a", "copy"]
    return ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]


def _ffprobe_image_dimensions(ffprobe_bin: str, image_path: Path) -> tuple[int, int]:
    # Check if we can use PIL to bypass ffprobe overhead
    try:
        from PIL import Image
        with Image.open(image_path) as img:
            return img.size[0], img.size[1]
    except Exception as e:
        pass

    args = [
        ffprobe_bin,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "csv=s=x:p=0",
        str(image_path),
    ]
    r = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        **_no_window_kwargs(),
    )
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe ảnh lỗi: {r.stderr or r.stdout}")
    line = (r.stdout or "").strip().lower().replace(" ", "")
    if "x" not in line:
        raise RuntimeError("Không đọc được width/height ảnh.")
    w_str, h_str = line.split("x", 1)
    return max(1, int(w_str)), max(1, int(h_str))


def _contain_fit_dimensions(src_w: int, src_h: int, box_w: int, box_h: int) -> tuple[int, int]:
    """Kích thước sau scale=decrease vào khung box (cùng logic object-fit: contain)."""
    scale = min(float(box_w) / float(src_w), float(box_h) / float(src_h))
    fit_w = max(1, int(round(float(src_w) * scale)))
    fit_h = max(1, int(round(float(src_h) * scale)))
    return fit_w, fit_h


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _infer_auto_zoom_center(image_path: Path) -> tuple[float, float]:
    """Auto zoom mặc định neo ngay tâm ảnh khi người dùng chưa đặt chấm đỏ."""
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


_duration_cache: dict[str, tuple[float, float]] = {}  # cache_key -> (mtime, duration)

def _ffprobe_duration_seconds(ffprobe_bin: str, media_path: Path) -> float:
    # Check if we can use a lightweight library or cached file
    # For generated segments we can read the duration from manifest if available
    # Or just run ffprobe as fallback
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

    # 1. Fallback: mutagen (fast for audio)
    try:
        import mutagen
        meta = mutagen.File(media_path)
        if meta and getattr(meta, "info", None) and hasattr(meta.info, "length"):
            dur = max(0.1, float(meta.info.length))
            _duration_cache[cache_key] = (mtime, dur)
            return dur
    except Exception:
        pass

    args = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    r = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        **_no_window_kwargs(),
    )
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
    audio_path: Path,
    out_mp4: Path,
    zoom_center: tuple[float, float] | None,
    frame_silence_seconds: float = DEFAULT_FRAME_SILENCE_SECONDS,
    fps: int = 30,
    blur_luma: int = 20,
    blur_chroma: int = 4,
    zoom_delta_max: float = 0.5,
    zoom_speed: float = 1.0,
) -> None:
    """
    Hai lớp từ cùng một ảnh:
    - Nền: phóng ×2.5, crop cover 16:9, blur nhẹ — màu lan tỏa thay vùng đen hai bên.
    - Trước: contain (scale đúng fit_w×fit_h), không pad đen; overlay căn giữa trên nền để lộ blur.
    - Có render_zoom: dựng scene 16:9 hoàn chỉnh rồi Ken Burns trên toàn khung video.
    - Đồng bộ A/V: trim/atrim theo duration ffprobe.
    """
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    ffprobe_bin = resolve_ffprobe_bin()
    dur = _ffprobe_duration_seconds(ffprobe_bin, audio_path)
    dur_f = float(dur)
    silence_f = max(0.0, min(3.0, float(frame_silence_seconds)))
    total_dur_f = dur_f + silence_f
    iw, ih = _ffprobe_image_dimensions(ffprobe_bin, image_path)
    fit_w, fit_h = _contain_fit_dimensions(iw, ih, OUT_W, OUT_H)

    fg_chain = (
        "[raw_fg]scale=%d:%d:force_original_aspect_ratio=decrease,setsar=1[fg0];"
        "[fg0]fps=%d,format=yuv420p[fgzu];"
        "[fgzu]trim=duration=%f,setpts=PTS-STARTPTS[fgs];"
    ) % (
        fit_w,
        fit_h,
        fps,
        total_dur_f,
    )

    scene_chain: str
    if zoom_center is None:
        scene_chain = "[scene]format=yuv420p,setsar=1[vout];"
    else:
        cx, cy = zoom_center
        cx = max(0.0, min(1.0, float(cx)))
        cy = max(0.0, min(1.0, float(cy)))
        zoom_cap = 1.0 + zoom_delta_max
        scene_cx = ((OUT_W - fit_w) / 2.0 + cx * fit_w) / float(OUT_W)
        scene_cy = ((OUT_H - fit_h) / 2.0 + cy * fit_h) / float(OUT_H)
        scene_cx = max(0.0, min(1.0, scene_cx))
        scene_cy = max(0.0, min(1.0, scene_cy))
        zoom_per_frame = (ZOOM_DELTA_PER_SECOND * zoom_speed) / float(fps)
        scene_chain = (
            "[scene]fps=%d,format=rgb24[scene0];"
            "[scene0]scale=%d:-2[scene_hi];"
            "[scene_hi]zoompan=z='min(1+%f*on,%f)':"
            "x='(iw-iw/zoom)*%f':y='(ih-ih/zoom)*%f':"
            "d=1:s=%dx%d:fps=%d[fgz];"
            "[fgz]trim=duration=%f,setpts=PTS-STARTPTS,format=yuv420p,setsar=1[vout];"
        ) % (
            fps,
            ZOOM_UPSCALE_W,
            zoom_per_frame,
            zoom_cap,
            scene_cx,
            scene_cy,
            OUT_W,
            OUT_H,
            fps,
            total_dur_f,
        )

    audio_chain = (
        "[1:a]atrim=start=0:duration=%f,asetpts=PTS-STARTPTS,"
        "apad=pad_dur=%f,atrim=duration=%f[aout]"
    ) % (dur_f, silence_f, total_dur_f)
    filt = (
        "[0:v]split=2[raw_bg][raw_fg];"
        "[raw_bg]scale=iw*%d/%d:ih*%d/%d,"
        "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d,"
        "boxblur=%d:%d,setsar=1[bg];"
        "[bg]trim=duration=%f,setpts=PTS-STARTPTS[bg2];"
        "%s"
        "[bg2][fgs]overlay=x=(W-w)/2:y=(H-h)/2,setsar=1[scene];"
        "%s"
        "%s"
    ) % (
        BG_UPSCALE_NUM,
        BG_UPSCALE_DEN,
        BG_UPSCALE_NUM,
        BG_UPSCALE_DEN,
        OUT_W,
        OUT_H,
        OUT_W,
        OUT_H,
        blur_luma,
        blur_chroma,
        total_dur_f,
        fg_chain,
        scene_chain,
        audio_chain,
    )

    args = [
        ffmpeg_bin,
        "-y",
        "-loop",
        "1",
        "-framerate",
        str(fps),
        "-i",
        str(image_path),
        "-i",
        str(audio_path),
        "-filter_complex",
        filt,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        *video_encode_cli_args(ffmpeg_bin),
        *_video_compat_args(),
        *_audio_compat_args(),
        "-fps_mode",
        "cfr",
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)


def _logo_overlay_exprs(position: str, margin: int) -> tuple[str, str]:
    m = margin
    if position == "bl":
        return (str(m), f"H-h-{m}")
    if position == "tr":
        return (f"W-w-{m}", str(m))
    if position == "tl":
        return (str(m), str(m))
    return (f"W-w-{m}", f"H-h-{m}")


def _apply_logo_overlay(
    ffmpeg_bin: str,
    video_in: Path,
    logo_path: Path,
    out_mp4: Path,
    position: str,
    margin_px: int,
    max_width_pct: float,
) -> None:
    """Ghép logo PNG (có alpha) lên toàn bộ video đã ghép; giữ luồng âm thanh từ video."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    mw = max(32, min(OUT_W, int(OUT_W * max(5.0, min(45.0, max_width_pct)) / 100.0)))
    margin = max(0, min(120, margin_px))
    pos = position if position in ("br", "bl", "tr", "tl") else "br"
    ox, oy = _logo_overlay_exprs(pos, margin)
    filt = (
        "[1:v]scale=%d:-1:flags=lanczos,format=rgba[lg];" "[0:v][lg]overlay=%s:%s:format=auto[vout]"
    ) % (mw, ox, oy)
    args = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(video_in),
        "-i",
        str(logo_path),
        "-filter_complex",
        filt,
        "-map",
        "[vout]",
        "-map",
        "0:a",
        *video_encode_cli_args(ffmpeg_bin),
        *_video_compat_args(),
        *_audio_compat_args(copy=True),
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)


def _apply_speed(
    ffmpeg_bin: str,
    video_in: Path,
    out_mp4: Path,
    speed: float,
) -> None:
    """Thay doi toc do video: setpts cho video, atempo cho audio."""
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    speed = max(0.5, min(2.0, float(speed)))
    if abs(speed - 1.0) < 0.01:
        import shutil
        shutil.copy2(str(video_in), str(out_mp4))
        return
    # atempo chi ho tro 0.5-100.0; neu < 0.5 can chain nhieu lan
    # o day speed range la 0.5-2.0 nen 1 lan la du
    filt = (
        "[0:v]setpts=PTS/%f[vout];"
        "[0:a]atempo=%f[aout]"
    ) % (speed, speed)
    args = [
        ffmpeg_bin,
        "-y",
        "-i",
        str(video_in),
        "-filter_complex",
        filt,
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        *video_encode_cli_args(ffmpeg_bin),
        *_video_compat_args(),
        *_audio_compat_args(),
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)


def _extract_video_frame(ffmpeg_bin: str, video_path: Path, out_png: Path) -> None:
    out_png.parent.mkdir(parents=True, exist_ok=True)
    args = [
        ffmpeg_bin,
        "-y",
        "-ss",
        "0",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(out_png),
    ]
    _run_ffmpeg(args)


def _concat_simple(ffmpeg_bin: str, segment_paths: list[Path], out_path: Path) -> None:
    """Ghép nối tiếp không hiệu ứng (dự phòng)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    list_file = out_path.parent / "concat_list.txt"
    lines = []
    for p in segment_paths:
        esc = _ffconcat_escape(p)
        lines.append(f"file '{esc}'")
    list_file.write_text("\n".join(lines), encoding="utf-8")
    args = [
        ffmpeg_bin,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c",
        "copy",
        str(out_path),
    ]
    try:
        _run_ffmpeg(args)
    finally:
        try:
            list_file.unlink(missing_ok=True)
        except OSError:
            pass


def _concat_xfade_acrossfade(
    ffmpeg_bin: str,
    ffprobe_bin: str,
    segment_paths: list[Path],
    out_path: Path,
    fade: float,
    transition_type: str = "fade",
) -> None:
    n = len(segment_paths)
    if n == 0:
        raise ValueError("Không có đoạn video.")
    if n == 1:
        shutil.copy2(segment_paths[0], out_path)
        return

    durations = [_ffprobe_duration_seconds(ffprobe_bin, p) for p in segment_paths]
    offsets = _xfade_offsets(durations, fade)
    if len(offsets) != n - 1:
        raise RuntimeError("Lỗi nội bộ: offset xfade.")

    # Generate an intermediate script/file if too many segments, or build a complex filter directly.
    # To handle large number of inputs without exceeding command-line limits, we use chunking/batching.
    batch_size = 30
    if n <= batch_size:
        _concat_xfade_acrossfade_batch(ffmpeg_bin, segment_paths, durations, offsets, out_path, fade, transition_type)
        return

    # Batching logic: combine segments in chunks, then combine the chunks
    import tempfile
    import os
    
    temp_dir = out_path.parent / f"temp_xfade_{os.getpid()}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    
    try:
        current_segments = segment_paths.copy()
        current_durations = durations.copy()
        
        chunk_index = 0
        while len(current_segments) > 1:
            next_segments = []
            next_durations = []
            
            # Group into chunks
            for i in range(0, len(current_segments), batch_size):
                chunk_paths = current_segments[i:i+batch_size]
                chunk_durs = current_durations[i:i+batch_size]
                
                if len(chunk_paths) == 1:
                    next_segments.append(chunk_paths[0])
                    next_durations.append(chunk_durs[0])
                    continue
                
                chunk_out = temp_dir / f"chunk_{chunk_index}_{i//batch_size}.mp4"
                chunk_offsets = _xfade_offsets(chunk_durs, fade)
                
                _concat_xfade_acrossfade_batch(
                    ffmpeg_bin, chunk_paths, chunk_durs, chunk_offsets, chunk_out, fade, transition_type
                )
                
                next_segments.append(chunk_out)
                next_durations.append(_ffprobe_duration_seconds(ffprobe_bin, chunk_out))
                
            current_segments = next_segments
            current_durations = next_durations
            chunk_index += 1
            
        # Final output
        shutil.copy2(current_segments[0], out_path)
        
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

def _concat_xfade_acrossfade_batch(
    ffmpeg_bin: str,
    segment_paths: list[Path],
    durations: list[float],
    offsets: list[float],
    out_path: Path,
    fade: float,
    transition_type: str = "fade",
) -> None:
    n = len(segment_paths)
    inputs: list[str] = []
    for p in segment_paths:
        inputs.extend(["-i", str(p)])

    v_parts: list[str] = []
    cur_v = "[0:v]"
    fdur = f"{fade:.6f}"
    for i in range(1, n):
        nxt = f"[{i}:v]"
        out_label = f"vxf{i}" if i < n - 1 else "outv"
        off = f"{offsets[i - 1]:.6f}"
        v_parts.append(
            f"{cur_v}{nxt}xfade=transition={transition_type}:duration={fdur}:offset={off}[{out_label}]"
        )
        cur_v = f"[{out_label}]"

    a_parts: list[str] = []
    cur_a = "[0:a]"
    for i in range(1, n):
        nxt = f"[{i}:a]"
        out_label = f"axf{i}" if i < n - 1 else "outa"
        a_parts.append(f"{cur_a}{nxt}acrossfade=d={fdur}:c1=nofade:c2=tri[{out_label}]")
        cur_a = f"[{out_label}]"

    graph = ";".join(v_parts + a_parts)
    args = [
        ffmpeg_bin,
        "-y",
        *inputs,
        "-filter_complex",
        graph,
        "-map",
        "[outv]",
        "-map",
        "[outa]",
        *video_encode_cli_args(ffmpeg_bin),
        *_video_compat_args(),
        *_audio_compat_args(),
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)
