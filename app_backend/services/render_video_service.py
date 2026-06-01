from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from app_backend.bootstrap import CONFIG
from app_backend.core.settings import Settings
from app_backend.services.frame_sync import compute_frame_sync, render_settings_hash
from app_backend.services.project_service import ProjectService
from app_backend.services.tts_service import TtsService
from app_backend.services.vbee_tts_client import DEFAULT_VBEE_VOICE_CODE
from app_backend.utils.ffmpeg_locate import (
    cpu_video_encode_cli_args,
    hardware_video_encoder_names,
    resolve_ffmpeg_bin,
    resolve_ffprobe_bin,
    video_encode_cli_args,
    video_encoder_args,
)
from app_backend.utils.media_path_resolver import resolve_media_path

logger = logging.getLogger("MKStudio.RenderVideo")

ProgressCb = Callable[[str, int, dict[str, Any] | None], None]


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


def _ffprobe_duration_seconds(ffprobe_bin: str, media_path: Path) -> float:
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
        return max(0.1, float((r.stdout or "").strip()))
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
        FPS,
        total_dur_f,
    )

    scene_chain: str
    if zoom_center is None:
        scene_chain = "[scene]format=yuv420p,setsar=1[vout];"
    else:
        cx, cy = zoom_center
        cx = max(0.0, min(1.0, float(cx)))
        cy = max(0.0, min(1.0, float(cy)))
        zoom_cap = 1.0 + ZOOM_DELTA_MAX
        scene_cx = ((OUT_W - fit_w) / 2.0 + cx * fit_w) / float(OUT_W)
        scene_cy = ((OUT_H - fit_h) / 2.0 + cy * fit_h) / float(OUT_H)
        scene_cx = max(0.0, min(1.0, scene_cx))
        scene_cy = max(0.0, min(1.0, scene_cy))
        zoom_per_frame = ZOOM_DELTA_PER_SECOND / float(FPS)
        scene_chain = (
            "[scene]fps=%d,format=rgb24[scene0];"
            "[scene0]scale=%d:-2[scene_hi];"
            "[scene_hi]zoompan=z='min(1+%f*on,%f)':"
            "x='(iw-iw/zoom)*%f':y='(ih-ih/zoom)*%f':"
            "d=1:s=%dx%d:fps=%d[fgz];"
            "[fgz]trim=duration=%f,setpts=PTS-STARTPTS,format=yuv420p,setsar=1[vout];"
        ) % (
            FPS,
            ZOOM_UPSCALE_W,
            zoom_per_frame,
            zoom_cap,
            scene_cx,
            scene_cy,
            OUT_W,
            OUT_H,
            FPS,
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
        BG_BOXBLUR_LUMA,
        BG_BOXBLUR_CHROMA,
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
        str(FPS),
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
        a_parts.append(f"{cur_a}{nxt}acrossfade=d={fdur}:c1=tri:c2=tri[{out_label}]")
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


class RenderVideoService:
    def __init__(self, project_service: ProjectService, tts_service: TtsService) -> None:
        self._ps = project_service
        self._tts = tts_service

    def _project_root(self) -> Path:
        fp = self._ps.manager.file_path
        if not fp:
            raise ValueError("Chưa mở project.")
        return Path(fp).resolve().parent

    @staticmethod
    def _resolve_profile(profile):
        """Body profile (ephemeral) thắng; ngược lại đọc global đã migrate."""
        from app_backend.api.schemas.render_profile import RenderProfile

        if profile is not None:
            return RenderProfile.model_validate(profile).model_dump()
        return Settings.load_render_profile()

    def _frame_extra_roots(self) -> list[Path]:
        """
        Quét absolute paths trong image/video_reup của project → thêm parent +
        grandparent làm allowed root. Cần khi user import ảnh từ OneDrive hoặc
        ổ khác (ngoài workspace + project dir).
        Logic này khớp với assets route _roots_from_referenced_media_paths.
        """
        roots: list[Path] = []
        try:
            rows = self._ps.manager.get_project_data()
        except Exception:
            return roots
        for row in rows:
            if not row:
                continue
            for idx in (0, 1):
                if len(row) <= idx:
                    continue
                p = row[idx]
                if not p or not isinstance(p, str):
                    continue
                s = p.strip()
                if not s:
                    continue
                path = Path(s)
                if not path.is_absolute():
                    continue
                try:
                    resolved = path.resolve(strict=False)
                    parent = resolved.parent
                    roots.append(parent)
                    gp = parent.parent
                    if gp != parent:
                        roots.append(gp)
                except OSError:
                    continue
        return roots

    def _resolve_frame_image_path(self, frame: dict[str, Any], work_dir: Path) -> Path | None:
        img = (frame.get("image") or "").strip()
        vid = (frame.get("video_reup") or "").strip()
        extra_roots = self._frame_extra_roots()
        if img:
            return resolve_media_path(
                img,
                project_file=self._ps.manager.file_path,
                workspace_root=CONFIG.workspace_root,
                extra_roots=extra_roots,
            )
        if vid:
            p = resolve_media_path(
                vid,
                project_file=self._ps.manager.file_path,
                workspace_root=CONFIG.workspace_root,
                extra_roots=extra_roots,
            )
            if p is None or not p.is_file():
                return None
            tmp = work_dir / f"thumb_{int(frame.get('index', 0)):05d}.png"
            ffmpeg = resolve_ffmpeg_bin()
            _extract_video_frame(ffmpeg, p, tmp)
            return tmp
        return None

    def _ffmpeg_stages(
        self,
        stamp: str,
        engine: str,
        on_progress: ProgressCb | None = None,
        cancel_check=None,
        profile: dict | None = None,
    ) -> dict[str, Any]:
        def prog(msg: str, pct: int, detail: dict[str, Any] | None = None) -> None:
            if on_progress:
                on_progress(msg, pct, detail)

        ffmpeg = resolve_ffmpeg_bin()
        ffprobe = resolve_ffprobe_bin()
        enc_name, _ = video_encoder_args(ffmpeg)
        rt_profile = profile if profile is not None else Settings.load_render_profile()
        audio_block = rt_profile.get("audio") or {}
        animation_block = rt_profile.get("animation") or {}
        logo_block = rt_profile.get("logo") or {}
        frame_silence_seconds = float(
            audio_block.get("frame_silence_seconds") or DEFAULT_FRAME_SILENCE_SECONDS
        )
        auto_zoom_enabled = bool(animation_block.get("auto_zoom_enabled", True))
        root = self._project_root()
        frames = self._ps.list_frames()
        work_root = root / "render_work"
        work_root.mkdir(parents=True, exist_ok=True)
        batch_dir = work_root / f"batch_{stamp}"
        batch_dir.mkdir(parents=True, exist_ok=True)

        segments: list[Path] = []
        skipped: list[dict[str, Any]] = []
        manual_zoom_count = 0
        auto_zoom_count = 0

        render_hash = render_settings_hash(
            frame_silence_seconds=frame_silence_seconds,
            auto_zoom_enabled=auto_zoom_enabled,
        )
        reused_segment_count = 0
        regenerated_segment_count = 0
        sync_updates: list[tuple[int, dict[str, Any]]] = []

        valid_count = 0
        for fr in frames:
            if cancel_check and cancel_check():
                return {"status": "cancelled", "message": "Đã dừng render video."}
            idx = int(fr.get("index", 0))
            text = (fr.get("text") or "").strip()
            pst = fr.get("pipeline_state") or {}
            tts_meta = (pst.get("tts") or {}) if isinstance(pst, dict) else {}
            audio_rel = (tts_meta.get("audio_path") or "").strip()
            if not text or not audio_rel:
                reason = "no_text" if not text else "no_audio_path"
                logger.warning(
                    f"render:frame_skipped idx={idx} reason={reason} "
                    f"text_len={len(text)} audio_rel='{audio_rel}' "
                    f"pst_keys={list(pst.keys()) if isinstance(pst, dict) else 'none'}"
                )
                skipped.append({"frame_index": idx, "reason": reason})
                continue
            img_path = self._resolve_frame_image_path(fr, batch_dir)
            if img_path is None:
                logger.warning(
                    f"render:frame_skipped idx={idx} reason=no_media "
                    f"image='{fr.get('image')}' video_reup='{fr.get('video_reup')}'"
                )
                skipped.append({"frame_index": idx, "reason": "no_media"})
                continue
            audio_path = root / audio_rel
            if not audio_path.is_file():
                logger.warning(
                    f"render:frame_skipped idx={idx} reason=audio_missing "
                    f"audio_path='{audio_path}' root='{root}' audio_rel='{audio_rel}'"
                )
                skipped.append({"frame_index": idx, "reason": "audio_missing"})
                continue

            sync_state = compute_frame_sync(
                text=text,
                image_path=fr.get("image"),
                video_reup_path=fr.get("video_reup"),
                pipeline_state=pst,
                render_hash=render_hash,
                segment_exists=bool(
                    (pst.get("sync") or {}).get("segment_path")
                    and (root / str((pst.get("sync") or {}).get("segment_path"))).is_file()
                )
                if isinstance(pst, dict)
                else False,
            )
            old_segment_rel = str(sync_state.get("segment_path") or "")
            old_segment_path = root / old_segment_rel if old_segment_rel else None
            if bool(sync_state.get("segment_valid")) and old_segment_path and old_segment_path.is_file():
                segments.append(old_segment_path)
                reused_segment_count += 1
                valid_count += 1
                continue

            seg_path = work_root / f"seg_{idx:05d}.mp4"
            pct = 35 + min(50, int((valid_count / max(1, len(frames))) * 50))
            prog(
                f"Ghép khung {valid_count + 1}/{len(frames)}…",
                pct,
                {
                    "phase": "render_segments",
                    "stage": "ffmpeg_segment",
                    "current": valid_count + 1,
                    "total_frames": len(frames),
                    "message": f"Ghép khung {valid_count + 1}/{len(frames)}…",
                },
            )
            zoom_center = _manual_zoom_center(pst) if isinstance(pst, dict) else None
            if zoom_center is not None:
                manual_zoom_count += 1
            elif auto_zoom_enabled:
                zoom_center = _infer_auto_zoom_center(img_path)
                auto_zoom_count += 1
            _build_segment_blur_contain(
                ffmpeg,
                img_path,
                audio_path,
                seg_path,
                zoom_center,
                frame_silence_seconds,
            )
            segments.append(seg_path)
            regenerated_segment_count += 1
            sync_updates.append(
                (
                    idx,
                    compute_frame_sync(
                        text=text,
                        image_path=fr.get("image"),
                        video_reup_path=fr.get("video_reup"),
                        pipeline_state=pst,
                        segment_path=_rel(seg_path, root),
                        segment_exists=True,
                        render_hash=render_hash,
                    )
                    | {"segment_valid": True, "video_stale": False, "image_stale": False},
                )
            )
            valid_count += 1

        for frame_index, sync_state in sync_updates:
            self._ps.manager.update_frame_pipeline_state(
                frame_index,
                {"sync": sync_state},
                record_history=False,
                emit_change=False,
            )
        if sync_updates:
            self._ps.manager.save_project()

        if not segments:
            raise ValueError(
                "Không có khung hợp lệ: cần ảnh (hoặc video), chữ, và file TTS. "
                f"Đã bỏ qua: {len(skipped)} khung."
            )

        if cancel_check and cancel_check():
            return {"status": "cancelled", "message": "Đã dừng render video."}

        out_dir = root / "render"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"render_{stamp}.mp4"

        prog(
            "Đang ghép video + chuyển cảnh…",
            88,
            {
                "phase": "render_concat",
                "stage": "ffmpeg_concat",
                "segments": len(segments),
                "skipped": len(skipped),
                "manual_zoom": manual_zoom_count,
                "auto_zoom": auto_zoom_count,
                "reused_segments": reused_segment_count,
                "regenerated_segments": regenerated_segment_count,
                "message": "Đang ghép video + chuyển cảnh…",
            },
        )
        try:
            transition_block = resolved_profile.get("transition") or {}
            transition_type = transition_block.get("type", "fade")
            transition_dur = float(transition_block.get("duration", XFADE_SEC))
            
            if transition_type == "none" or transition_dur <= 0.05:
                _concat_simple(ffmpeg, segments, out_file)
            elif len(segments) > MAX_XFADE_SEGMENTS:
                logger.info(
                    "xfade_skipped_too_many_segments segments=%s max=%s",
                    len(segments),
                    MAX_XFADE_SEGMENTS,
                )
                _concat_simple(ffmpeg, segments, out_file)
            else:
                _concat_xfade_acrossfade(ffmpeg, ffprobe, segments, out_file, transition_dur, transition_type)
        except Exception as first_exc:
            logger.warning("xfade_concat_failed fallback_simple: %s", first_exc)
            _concat_simple(ffmpeg, segments, out_file)

        logo_applied = False
        if bool(logo_block.get("enabled")):
            lp = str(logo_block.get("file_path") or "").strip()
            if lp:
                logo_path = Path(lp)
                if logo_path.is_file():
                    prog(
                        "Đang gắn logo…",
                        93,
                        {
                            "phase": "render_logo",
                            "stage": "logo_overlay",
                            "message": "Đang gắn logo…",
                        },
                    )
                    tmp_logo = out_file.with_suffix(".tmp_logo.mp4")
                    try:
                        _apply_logo_overlay(
                            ffmpeg,
                            out_file,
                            logo_path,
                            tmp_logo,
                            str(logo_block.get("position") or "br"),
                            int(logo_block.get("margin_px") or 16),
                            float(logo_block.get("max_width_pct") or 12.0),
                        )
                        out_file.unlink(missing_ok=True)
                        tmp_logo.rename(out_file)
                        logo_applied = True
                    except Exception as exc:
                        tmp_logo.unlink(missing_ok=True)
                        logger.warning("logo_overlay_failed: %s", exc)

        rel = out_file.resolve().relative_to(root).as_posix()
        prog(
            "Hoàn tất render.",
            100,
            {
                "phase": "completed",
                "stage": "completed",
                "segments": len(segments),
                "skipped": len(skipped),
                "manual_zoom": manual_zoom_count,
                "auto_zoom": auto_zoom_count,
                "reused_segments": reused_segment_count,
                "regenerated_segments": regenerated_segment_count,
                "message": "Hoàn tất render.",
            },
        )
        try:
            self._ps.record_last_render_video(rel, stamp)
        except Exception as exc:
            logger.warning("record_last_render_video: %s", exc)
        return {
            "output_path": rel,
            "absolute_path": str(out_file.resolve()),
            "segments": len(segments),
            "skipped_frames": skipped,
            "tts_engine": engine,
            "video_encoder": enc_name,
            "frame_silence_seconds": frame_silence_seconds,
            "logo_applied": logo_applied,
            "auto_zoom_enabled": auto_zoom_enabled,
            "manual_zoom": manual_zoom_count,
            "auto_zoom": auto_zoom_count,
            "reused_segments": reused_segment_count,
            "regenerated_segments": regenerated_segment_count,
        }

    async def run(
        self,
        on_progress: ProgressCb | None = None,
        cancel_check=None,
        profile: dict | None = None,
    ) -> dict[str, Any]:
        from app_backend.core.project_state_manager import ProjectStateManager

        # Initialize state manager
        project_root = self._project_root()
        state_manager = ProjectStateManager(project_root)

        resolved_profile = self._resolve_profile(profile)

        # Check dependencies
        frames = self._ps.list_frames()
        total_frames = len(frames)
        state = state_manager.load_state()

        # Verify all phases are completed
        deps_ready = {
            "vision": True,
            "writer": True,
            "zoom": True,
            "tts": True,
        }
        for phase in ["vision", "writer", "zoom", "tts"]:
            summary = state.get("summary", {}).get(phase, {})
            completed = summary.get("completed", 0)
            if completed < total_frames:
                deps_ready[phase] = False
                logger.warning(
                    f"render:dependency_not_ready phase={phase} "
                    f"completed={completed}/{total_frames}"
                )

        # Start render tracking
        render_id = f"render_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        render_settings = {
            "resolution": f"{OUT_W}x{OUT_H}",
            "fps": FPS,
            "codec": "h264",
            "engine": "ffmpeg",
        }

        state_manager.start_render(render_id, render_settings, total_frames)

        try:
            if cancel_check and cancel_check():
                return {"status": "cancelled", "message": "Đã dừng render video."}

            tts_block = resolved_profile.get("tts") or {}
            engine = str(tts_block.get("engine") or "edge")
            voice_id = str(tts_block.get("voice_id") or "").strip()
            if engine == "vbee":
                voice_id = voice_id or DEFAULT_VBEE_VOICE_CODE
            elif not voice_id:
                raise ValueError("Chưa có giọng mặc định TTS. Mở Render → tab TTS → Lưu mặc định.")

            if on_progress:
                on_progress(
                    "Đang kiểm tra audio TTS đã có…",
                    5,
                    {
                        "phase": "tts",
                        "stage": "tts_scan",
                        "message": "Đang kiểm tra audio TTS đã có…",
                    },
                )
            tts_result = await self._tts.run(
                mode="per_frame",
                engine=engine,
                voice_id=voice_id,
                skip_existing_per_frame_files=True,
                progress_callback=on_progress,
                cancel_check=cancel_check,
            )
            logger.info(
                "render:tts_result reused=%s generated=%s skipped=%s",
                tts_result.get("reused_existing", 0) if isinstance(tts_result, dict) else "?",
                tts_result.get("generated", 0) if isinstance(tts_result, dict) else "?",
                tts_result.get("skipped", 0) if isinstance(tts_result, dict) else "?",
            )
            if isinstance(tts_result, dict) and tts_result.get("status") == "cancelled":
                return tts_result
            if cancel_check and cancel_check():
                return {"status": "cancelled", "message": "Đã dừng render video."}

            if on_progress:
                reused = int(tts_result.get("reused_existing") or 0)
                generated = int(tts_result.get("generated") or 0)
                skipped = int(tts_result.get("skipped") or 0)
                tts_done_message = (
                    f"TTS xong: dùng lại {reused}, tạo mới {generated}, bỏ qua {skipped}."
                )
                on_progress(
                    tts_done_message,
                    32,
                    {
                        "phase": "tts_completed",
                        "stage": "tts_completed",
                        "message": tts_done_message,
                        "reused_existing": reused,
                        "generated": generated,
                        "skipped": skipped,
                        "total_frames": len(self._ps.list_frames()),
                    },
                )

            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            result = await asyncio.to_thread(
                self._ffmpeg_stages,
                stamp,
                engine,
                on_progress,
                cancel_check,
                resolved_profile,
            )
            if result.get("status") == "cancelled":
                return result
            result["tts"] = {
                "reused_existing": tts_result.get("reused_existing", 0),
                "generated": tts_result.get("generated", 0),
                "skipped": tts_result.get("skipped", 0),
            }

            # Complete render tracking
            output_path = result.get("output_path", "")
            output_size = 0
            output_duration = 0.0

            if output_path:
                output_file = project_root / output_path
                if output_file.exists():
                    output_size = output_file.stat().st_size
                    # Get duration from result or estimate
                    output_duration = result.get("duration_seconds", 0.0)

            state_manager.complete_render(
                render_id,
                output_path,
                output_size,
                output_duration,
            )

            result["render_id"] = render_id
            return result

        except Exception as exc:
            # Mark render as failed
            state_manager.fail_render(render_id, str(exc))
            raise
