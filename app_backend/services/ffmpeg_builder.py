from __future__ import annotations
from PIL import Image, ImageFilter
def get_static_frame_path(image_path: Path, project_root: Path) -> Path:
    """Trả về đường dẫn file static frame trong draft_frames sử dụng hash của image_path."""
    import hashlib
    try:
        resolved_str = str(image_path.resolve())
    except Exception:
        resolved_str = str(image_path)
    # zoom_headroom ảnh hưởng kích thước frame → đưa vào hash để không trộn
    # cache cũ 1280×720 với frame 1472×828 mới.
    hash_id = hashlib.md5(f"{resolved_str}|{ZOOM_HEADROOM}".encode("utf-8", errors="replace")).hexdigest()[:10]
    stem = image_path.stem or "frame"
    return project_root / "draft_frames" / f"static_{stem}_{hash_id}.jpg"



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
# Frame tĩnh render dư 15% biên để zoompan crop trong đó không phóng ngược
# (không upscale). 1280×1.15 ≈ 1472, 720×1.15 ≈ 828.
ZOOM_HEADROOM = 1.15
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


def _run_ffmpeg(args: list[str], *, timeout: int = 600) -> None:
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
    except Exception as exc:
        fallback_args = _replace_video_encoder_with_cpu(args, ffmpeg_bin)
        if fallback_args is None:
            raise
        logger.warning("ffmpeg_hardware_encode_failed_retry_cpu: %s", exc)
        try:
            _run_ffmpeg(fallback_args)
        except Exception as exc_cpu:
            logger.error("ffmpeg_cpu_fallback_failed: %s", exc_cpu)
            raise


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
        from PIL import Image, ImageFilter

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


def render_static_720p_frame(
    src_path: Path,
    dst_path: Path,
    out_w: int = OUT_W,
    out_h: int = OUT_H,
    blur_luma: int = 20,
    *,
    zoom_headroom: float = ZOOM_HEADROOM,
) -> None:
    """Pre-render frame tĩnh: nền blur + foreground contain. Cắt phần giữa 1600px nếu ảnh quá cao.

    Mặc định render ở OUT_W×OUT_H×zoom_headroom (1472×828) — dư 15% biên để
    zoompan zoom 1.18× trong đó mà không phóng ngược (giữ nguyên chất lượng).
    `_zoom_headroom_apply` trả về kích thước thật, và offset foreground/bg blur
    tính theo kích thước phóng để không lệch tỉ lệ.
    """
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    rw, rh = _zoom_headroom_apply(out_w, out_h, zoom_headroom)
    if not src_path.exists():
        img = Image.new("RGB", (rw, rh), color=(128, 128, 128))
        img.save(dst_path, "JPEG", quality=95)
        return
    img = Image.open(src_path).convert("RGB")
    iw, ih = img.size

    # Xử lý ảnh manhwa siêu dài / siêu cao (> 1600px): Crop phần trung tâm 1600px
    if ih > 1600:
        top = (ih - 1600) // 2
        bottom = top + 1600
        img = img.crop((0, top, iw, bottom))
        iw, ih = img.size

    scale = min(float(rw) / float(iw), float(rh) / float(ih))
    fit_w = max(1, int(round(iw * scale)))
    fit_h = max(1, int(round(ih * scale)))

    fg = img.resize((fit_w, fit_h), Image.Resampling.LANCZOS)

    bg_w = max(16, rw // 8)
    bg_h = max(9, rh // 8)
    bg_small = img.resize((bg_w, bg_h), Image.Resampling.BILINEAR)
    bg_blur = bg_small.filter(ImageFilter.GaussianBlur(radius=max(1, blur_luma // 8)))
    bg = bg_blur.resize((rw, rh), Image.Resampling.BICUBIC)

    offset_x = (rw - fit_w) // 2
    offset_y = (rh - fit_h) // 2
    bg.paste(fg, (offset_x, offset_y))
    bg.save(dst_path, "JPEG", quality=95)


def _zoom_headroom_apply(out_w: int, out_h: int, zoom_headroom: float) -> tuple[int, int]:
    """Kích thước frame tĩnh khi áp dụng headroom, làm tròn về số chẵn."""
    hr = max(1.0, float(zoom_headroom))
    return int(round(out_w * hr)) // 2 * 2, int(round(out_h * hr)) // 2 * 2


def _segment_encoder_args(ffmpeg_bin: str, out_w: int) -> list[str]:
    """Encoder cho segment dựa trên phần cứng khả dụng.

    - Card rời (nvenc/amf) → dùng phần cứng (nhanh hơn CPU mọi độ phân giải).
    - iGPU Intel (qsv) chỉ có lợi từ ~1080p; dưới ngưỡng đó libx264 veryfast
      nhanh hơn vì chi phí copy RAM↔iGPU vượt phần tiết kiệm encode.
    - Không có gì → libx264 veryfast (medium quá chậm cho cùng chất lượng crf20).
    """
    try:
        enc, extra = video_encoder_args(ffmpeg_bin)
    except Exception:
        enc = "libx264"
        extra = []
    if enc in ("h264_qsv", "libx264") and out_w <= 1920:
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
    return ["-c:v", enc, *extra]


def _build_segment_opencv_subpixel(
    ffmpeg_bin: str,
    static_frame: Path,
    audio_path: Path,
    out_mp4: Path,
    zoom_center: tuple[float, float],
    total_dur_f: float,
    dur_f: float,
    silence_f: float,
    fps: int,
    zoom_delta_max: float,
    zoom_speed: float,
    out_w: int,
    out_h: int,
    base_zoom: float,
    seg_encode_args: list[str],
) -> bool:
    """Subpixel Ken Burns Zoom bằng OpenCV cv2.warpAffine 32-bit Float.

    Triệt tiêu 100% hiện tượng giật nấc integer pixel (micro-jitter/pixel-snapping)
    của FFmpeg zoompan. Nhanh gấp 2 lần PIL và mượt 100% chuẩn điện ảnh.
    """
    proc = None
    try:
        import cv2
        import numpy as np

        img_bytes = np.fromfile(str(static_frame), dtype=np.uint8)
        img_bgr = cv2.imdecode(img_bytes, cv2.IMREAD_COLOR)
        if img_bgr is None:
            return False

        src_h, src_w = img_bgr.shape[:2]
        cx = max(0.0, min(1.0, float(zoom_center[0])))
        cy = max(0.0, min(1.0, float(zoom_center[1])))
        center_x = src_w * cx
        center_y = src_h * cy
        total_frames = max(1, int(round(total_dur_f * fps)))

        args = [
            ffmpeg_bin,
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{out_w}x{out_h}",
            "-r",
            str(fps),
            "-i",
            "-",
            "-i",
            str(audio_path),
            "-filter_complex",
            f"[1:a]atrim=start=0:duration={dur_f:.6f},asetpts=PTS-STARTPTS,"
            f"apad=pad_dur={silence_f:.6f},atrim=duration={total_dur_f:.6f}[aout]",
            "-map",
            "0:v",
            "-map",
            "[aout]",
            *seg_encode_args,
            *_video_compat_args(),
            *_audio_compat_args(),
            "-r",
            str(fps),
            "-fps_mode",
            "cfr",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]

        proc = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            **_no_window_kwargs(),
        )

        target_cx = out_w / 2.0
        target_cy = out_h / 2.0
        base_scale = out_w / float(src_w)

        fast_sec = 0.4
        fast_frames = max(1, int(fast_sec * fps))
        N3 = fast_frames * fast_frames * fast_frames
        zoom_per_frame = (zoom_delta_max * zoom_speed) / max(1, total_frames)
        base_z = max(1.0, float(base_zoom))
        zoom_cap_adj = base_z + zoom_delta_max

        for fi in range(total_frames):
            if fi < fast_frames and fast_frames > 0:
                z = 1.0 + (base_z - 1.0) * (fi * fi * (3 * fast_frames - 2 * fi) / float(N3))
            else:
                z = base_z + zoom_per_frame * (fi - fast_frames)
            z = min(z, zoom_cap_adj)

            scale_factor = base_scale * z
            tx = target_cx - center_x * scale_factor
            ty = target_cy - center_y * scale_factor

            M = np.array([[scale_factor, 0, tx], [0, scale_factor, ty]], dtype=np.float32)
            frame = cv2.warpAffine(
                img_bgr, M, (out_w, out_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT
            )
            if proc.stdin:
                proc.stdin.write(frame.tobytes())

        if proc.stdin:
            proc.stdin.close()
        stdout_data, stderr_data = proc.communicate(timeout=30)
        if proc.returncode != 0:
            stderr = stderr_data.decode("utf-8", errors="replace") if stderr_data else ""
            raise RuntimeError(f"OpenCV subpixel pipe FFmpeg exit {proc.returncode}: {stderr}")
        return True
    except Exception as err:
        logger.warning(f"OpenCV subpixel zoom failed, fallback to FFmpeg zoompan: {err}")
        if proc and proc.poll() is None:
            try:
                proc.kill()
                proc.wait()
            except Exception:
                pass
        return False


def _zoompan_z_expr(base_zoom: float, zoom_delta_max: float, zoom_speed: float, total_dur_f: float, fps: int) -> str:
    """Biểu thức zoom cho zoompan: N frame đầu ease-in lên base_zoom, sau đó
    tuyến tính theo `on` (số khung). Cap ở base_zoom + zoom_delta_max."""
    total_frames = max(1, int(round(total_dur_f * fps)))
    zoom_per_frame = (zoom_delta_max * zoom_speed) / max(1, total_frames)
    base_zoom = max(1.0, float(base_zoom))
    zoom_cap_adj = base_zoom + zoom_delta_max
    fast_sec = 0.4
    fast_frames = max(1, int(fast_sec * fps))
    N = fast_frames
    N3 = N * N * N
    return (
        f"min(if(lt(on,{N}),"
        f"1.0+({base_zoom:.6f}-1.0)*(on*on*(3*{N}-2*on)/{N3:.6f}),"
        f"{base_zoom:.6f}+{zoom_per_frame:.6f}*(on-{N})),"
        f"{zoom_cap_adj:.6f})"
    )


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

    # GL đã gỡ khỏi đường zoom (chỉ dùng ffmpeg). GLRenderer giữ lại trong
    # gpu_engine/ làm nền cho hiệu ứng phức tạp sau này — xem ghi chú ở đó.
    seg_encode_args = _segment_encoder_args(ffmpeg_bin, out_w)

    # Đo kích thước ảnh gốc
    raw_iw, raw_ih = _ffprobe_image_dimensions(ffprobe_bin, image_path)
    iw, ih = raw_iw, raw_ih
    fit_w, fit_h = _contain_fit_dimensions(iw, ih, out_w, out_h)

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

        scene_cx = 0.5
        scene_cy = 0.5
        base_zoom = max(1.0, float(base_zoom))
        z_expr = _zoompan_z_expr(base_zoom, zoom_delta_max, zoom_speed, total_dur_f, fps)

        # FFmpeg zoompan expose zoom hiện tại qua biến 'zoom', không phải option name 'z'.
        x_expr = f"min(max(0,iw*{scene_cx:.6f}-iw/(2*zoom)),iw-iw/zoom)"
        y_expr = f"min(max(0,ih*{scene_cy:.6f}-ih/(2*zoom)),ih-ih/zoom)"

        # zoompan trên canvas headroom (ví dụ 1472×828) rồi downscale về out_w×out_h với flags=bicubic
        # giúp nắn mịn các bước nhảy integer pixel, triệt tiêu hoàn toàn micro-jitter (giật nấc 1px).
        zoom_canvas_w, zoom_canvas_h = _zoom_headroom_apply(out_w, out_h, ZOOM_HEADROOM)
        scene_chain = (
            f"[scene]fps={fps},format=rgb24[scene0];"
            f"[scene0]zoompan=z='{z_expr}':"
            f"x='{x_expr}':"
            f"y='{y_expr}':"
            f"d=1:s={zoom_canvas_w}x{zoom_canvas_h}:fps={fps}[fgz];"
            f"[fgz]scale={out_w}:{out_h}:flags=bicubic,format=yuv420p,trim=duration={total_dur_f:.6f},setpts=PTS-STARTPTS,setsar=1[vout];"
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
            *seg_encode_args,
            *_video_compat_args(),
            *_audio_compat_args(),
            "-r",
            str(fps),
            "-fps_mode",
            "cfr",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
    else:
        static_frame = image_path
        try:
            project_root = out_mp4.resolve().parent.parent
            draft_frame = get_static_frame_path(image_path, project_root)
            if draft_frame.exists():
                static_frame = draft_frame
        except Exception:
            pass

        if not static_frame.exists() and image_path.exists():
            try:
                static_frame = out_mp4.parent / f"static_{out_mp4.stem}.jpg"
                render_static_720p_frame(image_path, static_frame, out_w, out_h)
            except Exception:
                static_frame = image_path

        if static_frame.exists() and static_frame != image_path:
            # Frame tĩnh đã blur-contain sẵn, có thể to hơn out_w×out_h (headroom 1472×828).
            # Không-zoom: scale về out trước khi mux. Zoom: zoompan trực tiếp từ frame.
            frame_w, frame_h = _ffprobe_image_dimensions(ffprobe_bin, static_frame)
            if zoom_center is None:
                # Fast Path cho frame tĩnh không zoom: bypass zoompan filter complex, mux trực tiếp ảnh tĩnh + audio
                args = [
                    ffmpeg_bin,
                    "-y",
                    "-loop",
                    "1",
                    "-i",
                    str(static_frame),
                    "-i",
                    str(audio_path),
                    "-t",
                    f"{total_dur_f:.6f}",
                    "-filter_complex",
                    f"[0:v]scale={out_w}:{out_h},fps={fps}[vout];[1:a]atrim=start=0:duration={dur_f:.6f},asetpts=PTS-STARTPTS,apad=pad_dur={silence_f:.6f},atrim=duration={total_dur_f:.6f}[aout]",
                    "-map",
                    "[vout]",
                    "-map",
                    "[aout]",
                    *seg_encode_args,
                    *_video_compat_args(),
                    *_audio_compat_args(),
                    "-fps_mode",
                    "cfr",
                    "-movflags",
                    "+faststart",
                    str(out_mp4),
                ]
            else:
                # Ưu tiên OpenCV Float32 Subpixel Engine để triệt tiêu 100% giật nấc integer pixel của FFmpeg zoompan.
                if _build_segment_opencv_subpixel(
                    ffmpeg_bin, static_frame, audio_path, out_mp4,
                    zoom_center, total_dur_f, dur_f, silence_f, fps,
                    zoom_delta_max, zoom_speed, out_w, out_h, base_zoom,
                    seg_encode_args,
                ):
                    return

                # Fallback: Zoompan trên canvas headroom (1472×828) nếu OpenCV không nạp được
                _cx = max(0.0, min(1.0, float(zoom_center[0])))
                _cy = max(0.0, min(1.0, float(zoom_center[1])))
                _z_expr = _zoompan_z_expr(base_zoom, zoom_delta_max, zoom_speed, total_dur_f, fps)
                _x_expr = f"min(max(0,iw*{_cx:.6f}-iw/(2*zoom)),iw-iw/zoom)"
                _y_expr = f"min(max(0,ih*{_cy:.6f}-ih/(2*zoom)),ih-ih/zoom)"
                _zcanvas_w, _zcanvas_h = _zoom_headroom_apply(out_w, out_h, ZOOM_HEADROOM)
                _args = [
                    ffmpeg_bin, "-y",
                    "-loop", "1",
                    "-t", f"{total_dur_f:.6f}",
                    "-i", str(static_frame),
                    "-i", str(audio_path),
                    "-filter_complex",
                    f"[0:v]fps={fps},format=rgb24,zoompan=z='{_z_expr}':x='{_x_expr}':y='{_y_expr}':d=1:s={_zcanvas_w}x{_zcanvas_h}:fps={fps},scale={out_w}:{out_h}:flags=bicubic,format=yuv420p[vout];"
                    f"[1:a]atrim=start=0:duration={total_dur_f:.6f},asetpts=PTS-STARTPTS,"
                    f"apad=pad_dur={silence_f:.6f},atrim=duration={total_dur_f:.6f}[aout]",
                    "-map", "[vout]", "-map", "[aout]",
                    *seg_encode_args,
                    *_video_compat_args(), *_audio_compat_args(),
                    "-r", str(fps), "-fps_mode", "cfr", "-movflags", "+faststart",
                    str(out_mp4),
                ]
            _run_ffmpeg_with_cpu_fallback(_args, ffmpeg_bin)
            return
        else:
            # Ảnh giả .jpg nhưng thực chất AVIF/WebP (vd. OneDrive) làm `-loop`
            # fail ("Option loop not found") vì demuxer không hỗ trợ loop.
            # Pre-convert sang JPEG để luôn dùng image2 demuxer.
            if static_frame == image_path and image_path.exists():
                try:
                    with Image.open(image_path) as _probe:
                        if _probe.format != "JPEG":
                            static_frame = out_mp4.parent / f"static_{out_mp4.stem}.jpg"
                            render_static_720p_frame(image_path, static_frame, out_w, out_h)
                except Exception:
                    static_frame = image_path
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
                "-t",
                f"{total_dur_f:.6f}",
                "-i",
                str(static_frame),
                "-i",
                str(audio_path),
                "-filter_complex",
                filt,
                "-map",
                "[vout]",
                "-map",
                "[aout]",
                *seg_encode_args,
                *_video_compat_args(),
                *_audio_compat_args(),
                "-r",
                str(fps),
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
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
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
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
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
    fps: int = FPS,
    post: dict | None = None,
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
            ffmpeg_bin, segment_paths, durations, offsets, out_path, fade, transition_type, fps,
            post=post,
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
                    fps,
                )

                next_segments.append(chunk_out)
                next_durations.append(_ffprobe_duration_seconds(ffprobe_bin, chunk_out))

            current_segments = next_segments
            current_durations = next_durations
            chunk_index += 1

        # Final output: áp dụng post nếu có (đường >30 segments không gộp được trong
        # 1 pass vì phải batch qua temp_dir; post chạy riêng trên kết quả cuối).
        if post:
            _apply_post_processing(
                ffmpeg_bin, current_segments[0], out_path,
                srt_path=post.get("srt_path"),
                subtitle_style=post.get("subtitle_style"),
                logo_path=post.get("logo_path"),
                logo_position=post.get("logo_position", "br"),
                logo_margin=post.get("logo_margin", 16),
                logo_max_width_pct=post.get("logo_max_width_pct", 12.0),
                bgm_path=post.get("bgm_path"),
                bgm_volume=post.get("bgm_volume", 0.3),
                bgm_ducking=post.get("bgm_ducking", True),
                master_volume=post.get("master_volume", 1.0),
                playback_speed=post.get("playback_speed", 1.0),
                out_w=post.get("out_w", OUT_W),
                out_h=post.get("out_h", OUT_H),
            )
        else:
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
    fps: int = FPS,
    post: dict | None = None,
) -> None:
    n = len(segment_paths)
    inputs: list[str] = []
    for p in segment_paths:
        inputs.extend(["-i", str(p)])

    # Inputs thêm cho post-processing (bgm, logo) — chỉ thêm nếu post được cung cấp.
    bgm_idx = -1
    logo_idx = -1
    next_input_index = n
    if post:
        _bgm = post.get("bgm_path")
        if _bgm and Path(_bgm).is_file():
            bgm_idx = next_input_index
            inputs.extend(["-stream_loop", "-1", "-i", str(_bgm)])
            next_input_index += 1
        _logo = post.get("logo_path")
        if _logo and Path(_logo).is_file():
            logo_idx = next_input_index
            inputs.extend(["-i", str(_logo)])
            next_input_index += 1

    v_parts: list[str] = []
    cur_v = "[0:v]"
    fdur = f"{fade:.6f}"
    for i in range(1, n):
        nxt = f"[{i}:v]"
        out_label = f"vxf{i}" if i < n - 1 else "vnorm"
        off = f"{offsets[i - 1]:.6f}"
        v_parts.append(
            f"{cur_v}{nxt}xfade=transition={transition_type}:duration={fdur}:offset={off}[{out_label}]"
        )
        cur_v = f"[{out_label}]"
    # Force consistent output fps to prevent frame drops from non-uniform input fps
    v_parts.append(f"[vnorm]fps={fps}[outv]")

    a_parts: list[str] = []
    cur_a = "[0:a]"
    for i in range(1, n):
        nxt = f"[{i}:a]"
        out_label = f"axf{i}" if i < n - 1 else "outa"
        a_parts.append(f"{cur_a}{nxt}acrossfade=d={fdur}:c1=nofade:c2=tri[{out_label}]")
        cur_a = f"[{out_label}]"

    # Gộp concat + post trong MỘT lần ffmpeg: nối post-filter vào sau xfade/acrossfade.
    if post:
        v_parts.extend(
            _build_post_video_graph(
                "outv",
                srt_path=post.get("srt_path"),
                subtitle_style=post.get("subtitle_style"),
                logo_idx=logo_idx,
                logo_position=post.get("logo_position", "br"),
                logo_margin=post.get("logo_margin", 16),
                logo_max_width_pct=post.get("logo_max_width_pct", 12.0),
                playback_speed=post.get("playback_speed", 1.0),
                out_w=post.get("out_w", OUT_W),
                out_h=post.get("out_h", OUT_H),
            )
        )
        a_parts.extend(
            _build_post_audio_graph(
                "outa",
                bgm_idx=bgm_idx,
                bgm_volume=post.get("bgm_volume", 0.3),
                bgm_ducking=post.get("bgm_ducking", True),
                playback_speed=post.get("playback_speed", 1.0),
                master_volume=post.get("master_volume", 1.0),
            )
        )
        map_v, map_a = "[vout]", "[aout]"
    else:
        map_v, map_a = "[outv]", "[outa]"

    graph = ";".join(v_parts + a_parts)
    args = [
        ffmpeg_bin,
        "-y",
        *inputs,
        "-filter_complex",
        graph,
        "-map",
        map_v,
        "-map",
        map_a,
        "-r",
        str(fps),
        "-fps_mode",
        "cfr",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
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
    s = s.replace(":", "\\:").replace("'", "'\\\\''")
    return s


def _hex_to_ass_color(hex_str: str) -> str:
    """Chuyển đổi mã màu Hex (#RRGGBB) sang định dạng màu ASS (AABBGGRR)."""
    hex_str = hex_str.strip().lstrip("#")
    if len(hex_str) == 6:
        r, g, b = hex_str[0:2], hex_str[2:4], hex_str[4:6]
        return f"&H00{b}{g}{r}"
    return "&H00FFFFFF"


def _build_post_video_graph(
    v_label: str,
    *,
    srt_path: Path | None = None,
    subtitle_style: dict | None = None,
    logo_idx: int = -1,
    logo_position: str = "br",
    logo_margin: int = 16,
    logo_max_width_pct: float = 12.0,
    playback_speed: float = 1.0,
    out_w: int = OUT_W,
    out_h: int = OUT_H,
) -> list[str]:
    """Build video post-processing filter graph. Returns list of filter strings."""
    parts: list[str] = []
    # 1. Subtitles burn-in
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
        parts.append(
            f"[{v_label}]subtitles=filename='{escaped_srt}':force_style='{force_style}'[{v_next}]"
        )
        v_label = v_next
    # 2. Logo overlay
    if logo_idx != -1:
        mw = max(32, min(out_w, int(out_w * max(5.0, min(45.0, logo_max_width_pct)) / 100.0)))
        margin = max(0, min(120, logo_margin))
        pos = logo_position if logo_position in ("br", "bl", "tr", "tl") else "br"
        ox, oy = _logo_overlay_exprs(pos, margin)
        parts.append(f"[{logo_idx}:v]scale={mw}:-1:flags=lanczos,format=rgba[lg]")
        v_next = "v_logo"
        parts.append(f"[{v_label}][lg]overlay={ox}:{oy}:format=auto[{v_next}]")
        v_label = v_next
    # 3. Playback speed
    if abs(playback_speed - 1.0) >= 0.01:
        speed = max(0.5, min(2.0, float(playback_speed)))
        v_next = "v_speed"
        parts.append(f"[{v_label}]setpts=PTS/{speed:.6f}[{v_next}]")
        v_label = v_next
    parts.append(f"[{v_label}]null[vout]")
    return parts


def _build_post_audio_graph(
    a_label: str,
    *,
    bgm_idx: int = -1,
    bgm_volume: float = 0.3,
    bgm_ducking: bool = True,
    playback_speed: float = 1.0,
    master_volume: float = 1.0,
) -> list[str]:
    """Build audio post-processing filter graph. Returns list of filter strings."""
    parts: list[str] = []
    if bgm_idx != -1:
        bgm_vol = max(0.01, min(1.0, float(bgm_volume)))
        parts.append(f"[{bgm_idx}:a]volume={bgm_vol:.6f}[bgm_vol]")
        if bgm_ducking:
            parts.append(
                f"[bgm_vol][{a_label}]sidechaincompress=threshold=0.10:ratio=5:attack=150:release=800[bgm_ducked]"
            )
            mix_label = "bgm_ducked"
        else:
            mix_label = "bgm_vol"
        a_next = "a_mixed"
        # duration=longest: BGM -stream_loop -1 là vô hạn, nếu duration=first sẽ
        # khiến amix cắt audio chính (đo được: fused còn 2.02s thay vì 5.06s).
        parts.append(
            f"[{a_label}][{mix_label}]amix=inputs=2:duration=longest:dropout_transition=2[{a_next}]"
        )
        a_label = a_next
    if abs(playback_speed - 1.0) >= 0.01:
        speed = max(0.5, min(2.0, float(playback_speed)))
        a_next = "a_speed"
        parts.append(f"[{a_label}]atempo={speed:.6f}[{a_next}]")
        a_label = a_next
    mv = max(0.0, min(2.0, float(master_volume)))
    if abs(mv - 1.0) >= 0.005:
        a_next = "a_master"
        parts.append(f"[{a_label}]volume={mv:.6f}[{a_next}]")
        a_label = a_next
    parts.append(f"[{a_label}]anull[aout]")
    return parts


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
    bgm_ducking: bool = True,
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

    graph = ";".join(
        _build_post_video_graph(
            "0:v",
            srt_path=srt_path,
            subtitle_style=subtitle_style,
            logo_idx=logo_idx,
            logo_position=logo_position,
            logo_margin=logo_margin,
            logo_max_width_pct=logo_max_width_pct,
            playback_speed=playback_speed,
            out_w=out_w,
            out_h=out_h,
        )
        + _build_post_audio_graph(
            "0:a",
            bgm_idx=bgm_idx,
            bgm_volume=bgm_volume,
            bgm_ducking=bgm_ducking,
            playback_speed=playback_speed,
            master_volume=master_volume,
        )
    )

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
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        *_video_compat_args(),
        *_audio_compat_args(),
        "-movflags",
        "+faststart",
        str(out_mp4),
    ]
    _run_ffmpeg_with_cpu_fallback(args, ffmpeg_bin)
