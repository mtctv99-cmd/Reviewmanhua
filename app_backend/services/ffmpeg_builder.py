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


def _run_ffmpeg(args: list[str], *, timeout: int = 60) -> None:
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
    except Exception:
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
    zoom_delta_max: float = ZOOM_DELTA_MAX,
    zoom_speed: float = 1.0,
    video_path: Path | None = None,
    out_w: int = OUT_W,
    out_h: int = OUT_H,
    base_zoom: float = 1.0,
) -> None:
    """
    Hai lớp từ cùng một ảnh hoặc từ video gốc:
    - Nền: Fast Boxblur (scale nhỏ xuống 1/8, blur nhanh, phóng to lại) - mượt và nhanh hơn 15 lần.
    - Trước: contain (scale đúng fit_w×fit_h), không pad đen; overlay căn giữa trên nền.
    - Có render_zoom: dựng scene rồi Ken Burns trên toàn khung video sử dụng Dynamic Upscale (tiết kiệm RAM).
    - Đồng bộ A/V: trim/atrim theo duration ffprobe, apad thêm khoảng lặng.
    - Nếu có video_path (Dynamic Video Reup): loop video lặp lại hoặc trim để khớp thời lượng thoại.
    """
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    ffprobe_bin = resolve_ffprobe_bin()
    dur = _ffprobe_duration_seconds(ffprobe_bin, audio_path)
    dur_f = float(dur)
    silence_f = max(0.0, min(3.0, float(frame_silence_seconds)))
    total_dur_f = dur_f + silence_f

    # Đo kích thước ảnh gốc
    raw_iw, raw_ih = _ffprobe_image_dimensions(ffprobe_bin, image_path)
    iw, ih = raw_iw, raw_ih
    fit_w, fit_h = _contain_fit_dimensions(iw, ih, out_w, out_h)

    # Tính toán kích thước zoompan động để tránh giật hình (jitter)
    # Bộ lọc zoompan của FFmpeg yêu cầu canvas lớn để giảm sai số làm tròn điểm ảnh (pixel snapping)
    zoom_cap = 1.0 + zoom_delta_max
    is_draft = out_w < 1000
    if is_draft:
        dynamic_upscale_w = 2000
    elif video_path:
        # Nếu là video reup, dùng 3000px để tránh quá tải CPU/GPU
        dynamic_upscale_w = 3000
    else:
        # Với ảnh tĩnh (truyện tranh), dùng 3840px (4K) để đảm bảo hiệu ứng zoompan siêu mượt mà không bị giật và nhanh hơn
        dynamic_upscale_w = 3840

    # Tính toán tham số Fast Boxblur cho ảnh nền
    bg_small_w = max(16, out_w // 8)
    bg_small_h = max(9, out_h // 8)
    small_blur_luma = max(1, blur_luma // 8)
    small_blur_chroma = max(1, blur_chroma // 8)

    # Định nghĩa nguồn của Nền (luôn dùng ảnh tĩnh image_path để tối ưu tốc độ)
    bg_source = "[2:v]" if video_path else "[raw_bg]"
    fg_source = "[0:v]" if video_path else "[raw_fg]"

    # Tạo nền mờ nhanh
    bg_chain = (
        f"{bg_source}scale={bg_small_w}:{bg_small_h}:force_original_aspect_ratio=increase,crop={bg_small_w}:{bg_small_h},"
        f"boxblur={small_blur_luma}:{small_blur_chroma},scale={out_w}:{out_h},fps={fps},setsar=1[bg];"
        f"[bg]trim=duration={total_dur_f:.6f},setpts=PTS-STARTPTS[bg2];"
    )

    # Foreground chain (ảnh tĩnh hoặc video reup động)
    fg_chain = (
        f"{fg_source}scale={fit_w}:{fit_h}:force_original_aspect_ratio=decrease,setsar=1[fg0];"
        f"[fg0]fps={fps},format=yuv420p[fgzu];"
        f"[fgzu]trim=duration={total_dur_f:.6f},setpts=PTS-STARTPTS[fgs];"
    )

    # Đè foreground lên nền mờ
    overlay_chain = "[bg2][fgs]overlay=x=(W-w)/2:y=(H-h)/2,setsar=1[scene];"

    # Zoompan chain
    scene_chain: str
    if zoom_center is None:
        scene_chain = f"[scene]fps={fps},format=yuv420p,setsar=1[vout];"
    else:
        cx, cy = zoom_center
        cx = max(0.0, min(1.0, float(cx)))
        cy = max(0.0, min(1.0, float(cy)))

        scene_cx = ((out_w - fit_w) / 2.0 + cx * fit_w) / float(out_w)
        scene_cy = ((out_h - fit_h) / 2.0 + cy * fit_h) / float(out_h)
        scene_cx = max(0.0, min(1.0, scene_cx))
        scene_cy = max(0.0, min(1.0, scene_cy))
        zoom_per_frame = (ZOOM_DELTA_PER_SECOND * zoom_speed) / float(fps)
        base_zoom = max(1.0, float(base_zoom), float(raw_ih) / 1600.0)
        zoom_cap_adj = base_zoom + zoom_delta_max
        fast_sec = 0.4
        fast_frames = max(1, int(fast_sec * fps))
        N = fast_frames
        N3 = N * N * N

        # Zoom mượt transition: N frame đầu zoom nhanh từ 1.0 lên base_zoom. Sau đó zoom chậm.
        z_expr = (
            f"min(if(lt(on,{N}),"
            f"1.0+({base_zoom:.6f}-1.0)*(on*on*(3*{N}-2*on)/{N3:.6f}),"
            f"{base_zoom:.6f}+{zoom_per_frame:.6f}*(on-{N})),"
            f"{zoom_cap_adj:.6f})"
        )

        # FFmpeg zoompan expose zoom hiện tại qua biến 'zoom', không phải option name 'z'.
        x_expr = f"min(max(0,iw*{scene_cx:.6f}-iw/(2*zoom)),iw-iw/zoom)"
        y_expr = f"min(max(0,ih*{scene_cy:.6f}-ih/(2*zoom)),ih-ih/zoom)"

        dynamic_upscale_h = int(round(dynamic_upscale_w * out_h / out_w)) // 2 * 2
        scene_chain = (
            f"[scene]fps={fps},format=rgb24[scene0];"
            f"[scene0]scale={dynamic_upscale_w}:{dynamic_upscale_h}[scene_hi];"
            f"[scene_hi]zoompan=z='{z_expr}':"
            f"x='{x_expr}':"
            f"y='{y_expr}':"
            f"d=1:s={dynamic_upscale_w}x{dynamic_upscale_h}:fps={fps}[fgz];"
            f"[fgz]scale={out_w}:{out_h}:flags=bicubic,format=yuv420p[fgz_scaled];"
            f"[fgz_scaled]trim=duration={total_dur_f:.6f},setpts=PTS-STARTPTS,setsar=1[vout];"
        )

    audio_chain = (
        f"[1:a]atrim=start=0:duration={dur_f:.6f},asetpts=PTS-STARTPTS,"
        f"apad=pad_dur={silence_f:.6f},atrim=duration={total_dur_f:.6f}[aout]"
    )

    if video_path:
        filt = bg_chain + fg_chain + overlay_chain + scene_chain + audio_chain
        args = [
            ffmpeg_bin,
            "-y",
            "-stream_loop",
            "-1",
            "-i",
            str(video_path),
            "-i",
            str(audio_path),
            "-i",
            str(image_path),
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
    else:
        filt = (
            "[0:v]split=2[raw_bg][raw_fg];"
            + bg_chain
            + fg_chain
            + overlay_chain
            + scene_chain
            + audio_chain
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
    filt = ("[0:v]setpts=PTS/%f[vout];" "[0:a]atempo=%f[aout]") % (speed, speed)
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


def _concat_simple(ffmpeg_bin: str, segment_paths: list[Path], out_path: Path, *, timeout: int = 600) -> None:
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
        _run_ffmpeg(args, timeout=timeout)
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
        _concat_xfade_acrossfade_batch(
            ffmpeg_bin, segment_paths, durations, offsets, out_path, fade, transition_type
        )
        return

    # Batching logic: combine segments in chunks, then combine the chunks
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
                chunk_paths = current_segments[i : i + batch_size]
                chunk_durs = current_durations[i : i + batch_size]

                if len(chunk_paths) == 1:
                    next_segments.append(chunk_paths[0])
                    next_durations.append(chunk_durs[0])
                    continue

                chunk_out = temp_dir / f"chunk_{chunk_index}_{i//batch_size}.mp4"
                chunk_offsets = _xfade_offsets(chunk_durs, fade)

                _concat_xfade_acrossfade_batch(
                    ffmpeg_bin,
                    chunk_paths,
                    chunk_durs,
                    chunk_offsets,
                    chunk_out,
                    fade,
                    transition_type,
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


def _escape_ffmpeg_path(path: Path) -> str:
    """Thoát chuỗi đường dẫn tệp tin đặc biệt cho bộ lọc subtitles của FFmpeg (đặc biệt trên Windows)."""
    s = path.resolve().as_posix()
    s = s.replace(":", "\\:")
    return s


def _hex_to_ass_color(hex_str: str) -> str:
    """Chuyển đổi mã màu Hex (#RRGGBB) sang định dạng màu ASS (AABBGGRR)."""
    hex_str = hex_str.strip().lstrip("#")
    if len(hex_str) == 6:
        r, g, b = hex_str[0:2], hex_str[2:4], hex_str[4:6]
        return f"&H00{b}{g}{r}"
    return "&H00FFFFFF"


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
    master_volume: float = 1.0,
    playback_speed: float = 1.0,
    out_w: int = OUT_W,
    out_h: int = OUT_H,
) -> None:
    """
    Áp dụng toàn bộ hiệu ứng hậu kỳ (Phụ đề burn-in + logo overlay + nhạc nền BGM ducking + chỉnh tốc độ)
    trong MỘT LẦN CHẠY FFMPEG DUY NHẤT để tối ưu tối đa tốc độ (tiết kiệm 2-3 lần re-encode).
    """
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    inputs = ["-i", str(video_in)]
    next_input_index = 1

    # BGM input
    bgm_idx = -1
    if bgm_path and bgm_path.is_file():
        bgm_idx = next_input_index
        inputs.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
        next_input_index += 1

    # Logo input
    logo_idx = -1
    if logo_path and logo_path.is_file():
        logo_idx = next_input_index
        inputs.extend(["-i", str(logo_path)])
        next_input_index += 1

    filter_complex_parts = []
    v_label = f"{v_input_idx}:v"

    # 1. Phụ đề Burn-in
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

    # 2. Logo overlay
    if logo_idx != -1:
        mw = max(32, min(out_w, int(out_w * max(5.0, min(45.0, logo_max_width_pct)) / 100.0)))
        margin = max(0, min(120, logo_margin))
        pos = logo_position if logo_position in ("br", "bl", "tr", "tl") else "br"
        ox, oy = _logo_overlay_exprs(pos, margin)

        filter_complex_parts.append(f"[{logo_idx}:v]scale={mw}:-1:flags=lanczos,format=rgba[lg]")
        v_next = "v_logo"
        filter_complex_parts.append(f"[{v_label}][lg]overlay={ox}:{oy}:format=auto[{v_next}]")
        v_label = v_next

    # 3. Thay đổi tốc độ phát (Video)
    if abs(playback_speed - 1.0) >= 0.01:
        speed = max(0.5, min(2.0, float(playback_speed)))
        v_next = "v_speed"
        filter_complex_parts.append(f"[{v_label}]setpts=PTS/{speed:.6f}[{v_next}]")
        v_label = v_next

    # Gán nhãn đầu ra video
    filter_complex_parts.append(f"[{v_label}]null[vout]")

    # 4. Âm thanh (Audio Ducking BGM & Tốc độ phát)
    a_label = f"{v_input_idx}:a"

    if bgm_idx != -1:
        bgm_vol = max(0.01, min(1.0, float(bgm_volume)))
        filter_complex_parts.append(f"[{bgm_idx}:a]volume={bgm_vol:.6f}[bgm_vol]")
        # Ducking: Nén nhạc nền khi có giọng thoại [a_label]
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

    # Master volume: clamp 0.0 to 2.0
    mv = max(0.0, min(2.0, float(master_volume)))
    if abs(mv - 1.0) >= 0.005:
        a_next = "a_master"
        filter_complex_parts.append(f"[{a_label}]volume={mv:.6f}[{a_next}]")
        a_label = a_next

    filter_complex_parts.append(f"[{a_label}]anull[aout]")

    graph = ";".join(filter_complex_parts)

    args = [
        ffmpeg_bin,
        "-y",
        *inputs,
        "-filter_complex",
        graph,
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
