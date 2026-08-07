from __future__ import annotations

import asyncio
import logging
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from app_backend.bootstrap import CONFIG
from app_backend.core.settings import Settings
from app_backend.services.ffmpeg_builder import (
    _ffprobe_duration_seconds,
    DEFAULT_FRAME_SILENCE_SECONDS,
    _apply_post_processing,
    _concat_simple,
    _concat_xfade_acrossfade,
    _extract_video_frame,
)
from app_backend.services.frame_sync import render_settings_hash
from app_backend.services.project_service import ProjectService
from app_backend.services.tts_service import TtsService
from app_backend.services.vbee_tts_client import DEFAULT_VBEE_VOICE_CODE
from app_backend.utils.ffmpeg_locate import (
    resolve_ffmpeg_bin,
    resolve_ffprobe_bin,
)
from app_backend.utils.media_path_resolver import resolve_media_path

logger = logging.getLogger("MKStudio.RenderVideo")

ProgressCb = Callable[[str, int, dict[str, Any] | None], None]


def resolve_frame_image_path(
    frame: dict[str, Any],
    work_dir: Path,
    manager: Any,
) -> tuple[Path | None, float]:
    """Standalone — used by manager gối đầu."""
    from app_backend.utils.media_path_resolver import resolve_media_path

    img = (frame.get("image") or "").strip()
    vid = (frame.get("video_reup") or "").strip()
    idx = int(frame.get("index", 0))

    extra_roots: list[Path] = []
    try:
        rows = manager.get_project_data()
    except Exception:
        rows = None
    if rows:
        for row in rows:
            if not row:
                continue
            for ci in (0, 1):
                if len(row) <= ci:
                    continue
                p = row[ci]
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
                    extra_roots.append(parent)
                    gp = parent.parent
                    if gp != parent:
                        extra_roots.append(gp)
                except OSError:
                    continue

    if img:
        p = resolve_media_path(
            img,
            project_file=manager.file_path,
            workspace_root=CONFIG.workspace_root,
            extra_roots=extra_roots,
        )
        if p and p.is_file():
            try:
                from PIL import Image
                with Image.open(p) as im:
                    w_orig, h_orig = im.size
                    if h_orig > 1600:
                        top = (h_orig - 1600) // 2
                        bottom = top + 1600
                        work_dir.mkdir(parents=True, exist_ok=True)
                        tmp_scaled = work_dir / f"scaled_{idx:05d}.jpg"
                        im_cropped = im.crop((0, top, w_orig, bottom))
                        im_cropped.save(tmp_scaled, "JPEG", quality=95)
                        return tmp_scaled, float(h_orig) / 1600.0
            except Exception as exc:
                logger.warning("Không thể pre-scale ảnh frame %s bằng PIL: %s", idx, exc)
        return p, 1.0
    if vid:
        p = resolve_media_path(
            vid,
            project_file=manager.file_path,
            workspace_root=CONFIG.workspace_root,
            extra_roots=extra_roots,
        )
        if p is None or not p.is_file():
            return None, 1.0
        tmp = work_dir / f"thumb_{idx:05d}.png"
        from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin
        ffmpeg = resolve_ffmpeg_bin()
        _extract_video_frame(ffmpeg, p, tmp)
        try:
            from PIL import Image
            with Image.open(tmp) as im:
                w_orig, h_orig = im.size
                if h_orig > 1600:
                    top = (h_orig - 1600) // 2
                    bottom = top + 1600
                    work_dir.mkdir(parents=True, exist_ok=True)
                    tmp_scaled = work_dir / f"scaled_thumb_{idx:05d}.png"
                    im_cropped = im.crop((0, top, w_orig, bottom))
                    im_cropped.save(tmp_scaled, "PNG")
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass
                    return tmp_scaled, float(h_orig) / 1600.0
        except Exception:
            pass
        return tmp, 1.0
    return None, 1.0


def resolve_frame_video_path(frame: dict[str, Any], manager: Any) -> Path | None:
    """Standalone — used by manager gối đầu."""
    from app_backend.utils.media_path_resolver import resolve_media_path

    vid = (frame.get("video_reup") or "").strip()
    if not vid:
        return None
    extra_roots: list[Path] = []
    try:
        rows = manager.get_project_data()
    except Exception:
        rows = None
    if rows:
        for row in rows:
            if not row:
                continue
            for ci in (0, 1):
                if len(row) <= ci:
                    continue
                p = row[ci]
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
                    extra_roots.append(parent)
                    gp = parent.parent
                    if gp != parent:
                        extra_roots.append(gp)
                except OSError:
                    continue
    return resolve_media_path(
        vid,
        project_file=manager.file_path,
        workspace_root=CONFIG.workspace_root,
        extra_roots=extra_roots,
    )


class RenderVideoService:
    def __init__(self, project_service: ProjectService, tts_service: TtsService) -> None:
        self._ps = project_service
        self._tts = tts_service

    @property
    def tts(self) -> TtsService:
        """Expose TtsService cho manager gối đầu."""
        return self._tts

    def _project_root(self) -> Path:
        fp = self._ps.manager.file_path
        if not fp:
            raise ValueError("Chưa mở project.")
        return Path(fp).resolve().parent

    @staticmethod
    def _resolve_profile(profile):
        from app_backend.api.schemas.render_profile import RenderProfile

        if profile is not None:
            return RenderProfile.model_validate(profile).model_dump()
        return Settings.load_render_profile()

    def _frame_extra_roots(self) -> list[Path]:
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

    def _resolve_frame_image_path(self, frame: dict[str, Any], work_dir: Path) -> tuple[Path | None, float]:
        return resolve_frame_image_path(frame, work_dir, self._ps.manager)

    def _resolve_frame_video_path(self, frame: dict[str, Any]) -> Path | None:
        return resolve_frame_video_path(frame, self._ps.manager)

    @staticmethod
    def resolve_render_config(
        profile: dict | None,
        manager: Any,
    ) -> dict[str, Any]:
        """Resolve render profile → flat config dict (no services needed).

        Dùng bởi cả run() (sequential) và _run_render_full (gối đầu).
        """
        resolved_profile = RenderVideoService._resolve_profile(profile)
        project_root = RenderVideoService._project_root_static(manager)

        tts_block = resolved_profile.get("tts") or {}
        engine = str(tts_block.get("engine") or "edge")
        voice_id = str(tts_block.get("voice_id") or "").strip()
        if engine == "vbee":
            voice_id = voice_id or DEFAULT_VBEE_VOICE_CODE
        elif not voice_id:
            raise ValueError("Chưa có giọng mặc định TTS.")

        ffmpeg = resolve_ffmpeg_bin()
        ffprobe = resolve_ffprobe_bin()
        audio_block = resolved_profile.get("audio") or {}
        animation_block = resolved_profile.get("animation") or {}
        logo_block = resolved_profile.get("logo") or {}
        playback_block = resolved_profile.get("playback") or {}
        transition_block = resolved_profile.get("transition") or {}
        background_block = resolved_profile.get("background") or {}
        output_block = resolved_profile.get("output") or {}
        aspect_block = resolved_profile.get("aspect") or {}
        bgm_block = resolved_profile.get("bgm") or {}
        sub_block = resolved_profile.get("subtitle") or {}
        draft_mode = bool(resolved_profile.get("draft_mode", False))
        ratio = str(aspect_block.get("ratio") or "16:9").strip()

        out_w, out_h = 1280, 720
        if ratio == "9:16":
            out_w, out_h = 720, 1280
        elif ratio == "1:1":
            out_w, out_h = 720, 720
        fps = int(output_block.get("fps") or 30)
        if draft_mode:
            fps = 15
            out_w = out_w // 2
            out_h = out_h // 2

        bgm_path = None
        bgm_path_raw = str(bgm_block.get("file_path") or "").strip()
        if bgm_path_raw:
            bp = Path(bgm_path_raw)
            if bp.is_file():
                bgm_path = bp
            else:
                bp_resolved = resolve_media_path(
                    bgm_path_raw,
                    project_file=manager.file_path,
                    workspace_root=CONFIG.workspace_root,
                )
                if bp_resolved and bp_resolved.is_file():
                    bgm_path = bp_resolved

        zoom_delta_max = float(animation_block.get("zoom_delta_max") or 0.08)
        zoom_delta_max = max(0.0, min(0.2, zoom_delta_max))
        zoom_speed = float(animation_block.get("zoom_speed") or 1.0)
        auto_zoom_enabled = bool(animation_block.get("auto_zoom_enabled", True))

        work_root = project_root / "render_work"
        work_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        return {
            "project_root": project_root,
            "resolved_profile": resolved_profile,
            "engine": engine,
            "voice_id": voice_id,
            "ffmpeg": ffmpeg,
            "ffprobe": ffprobe,
            "out_w": out_w,
            "out_h": out_h,
            "fps": fps,
            "frame_silence_seconds": float(audio_block.get("frame_silence_seconds") or DEFAULT_FRAME_SILENCE_SECONDS),
            "master_volume": float(audio_block.get("master_volume") or 1.0),
            "auto_zoom_enabled": auto_zoom_enabled,
            "draft_mode": draft_mode,
            "transition_type": str(transition_block.get("type") or "none").strip(),
            "transition_dur": float(transition_block.get("duration") or 0.0),
            "blur_luma": int(background_block.get("blur_luma") or 20),
            "blur_chroma": int(background_block.get("blur_chroma") or 4),
            "zoom_delta_max": zoom_delta_max,
            "zoom_speed": zoom_speed,
            "logo_block": logo_block,
            "sub_block": sub_block,
            "bgm_path": bgm_path,
            "bgm_volume": float(bgm_block.get("volume") or 0.3),
            "bgm_ducking": bool(bgm_block.get("ducking", True)),
            "playback_speed": float(playback_block.get("speed") or 1.0),
            "work_root": work_root,
            "stamp": stamp,
            "render_hash": render_settings_hash(
                frame_silence_seconds=float(audio_block.get("frame_silence_seconds") or DEFAULT_FRAME_SILENCE_SECONDS),
                auto_zoom_enabled=auto_zoom_enabled and not draft_mode,
                fps=fps,
                blur_luma=int(background_block.get("blur_luma") or 20),
                blur_chroma=int(background_block.get("blur_chroma") or 4),
                zoom_delta_max=zoom_delta_max,
                zoom_speed=zoom_speed,
                aspect_ratio=ratio,
                draft_mode=draft_mode,
            ),
        }

    @staticmethod
    def _project_root_static(manager: Any) -> Path:
        fp = manager.file_path
        if not fp:
            raise ValueError("Chưa mở project.")
        return Path(fp).resolve().parent

    async def finalize_render(
        self,
        config: dict[str, Any],
        segment_map: dict[int, Path],
        sync_updates: list[tuple[int, dict[str, Any]]],
        frames: list[dict[str, Any]],
        on_progress: ProgressCb | None = None,
    ) -> dict[str, Any]:
        """Giai đoạn cuối: concat + post-processing.

        Dùng bởi cả run() và _run_render_full gối đầu.
        """
        project_root = config["project_root"]
        ffmpeg = config["ffmpeg"]
        ffprobe = config["ffprobe"]
        out_w = config["out_w"]
        out_h = config["out_h"]
        transition_type = config["transition_type"]
        transition_dur = config["transition_dur"]
        stamp = config["stamp"]

        for frame_index, sync_s in sync_updates:
            self._ps.manager.update_frame_pipeline_state(
                frame_index,
                {"sync": sync_s},
                record_history=False,
                emit_change=False,
            )
        if sync_updates:
            self._ps.manager.save_project()

        sorted_indices = sorted(segment_map.keys())
        segments = [segment_map[i] for i in sorted_indices]
        if not segments:
            raise ValueError("Không có khung hợp lệ.")

        project_name = self._ps.manager.project_name
        if not project_name and self._ps.manager.file_path:
            project_name = Path(self._ps.manager.file_path).stem
        if not project_name:
            project_name = "render"
        import re
        safe_project_name = re.sub(r'[\\/*?:"<>|]', "_", project_name).strip()
        if not safe_project_name:
            safe_project_name = "render"

        out_dir = project_root / "render"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"{safe_project_name}.mp4"
        raw_concat_file = out_dir / f"raw_concat_{stamp}.mp4"

        if on_progress:
            on_progress("Đang ghép nối video (Quét hình và xuất phim, có thể mất vài phút)...", 88, {"phase": "render_concat", "stage": "ffmpeg_concat"})

        srt_overlap = transition_dur if transition_type != "none" and transition_dur > 0.05 else 0.0

        sub_block = config["sub_block"]
        srt_path = None
        if bool(sub_block.get("enabled")):
            try:
                if on_progress:
                    on_progress("Đang tạo phụ đề...", 90, {"phase": "subtitle_gen", "stage": "srt_gen"})
                srt_content = _generate_srt_content(segments, ffprobe, srt_overlap, frames, sorted_indices)
                srt_path = config["work_root"] / f"temp_subtitle_{stamp}.srt"
                srt_path.write_text(srt_content, encoding="utf-8")
            except Exception as e:
                logger.error("Lỗi tạo phụ đề: %s", e)

        if on_progress:
            on_progress("Đang xử lý hậu kỳ...", 93, {"phase": "post_processing", "stage": "ffmpeg_post"})

        logo_block = config["logo_block"]
        logo_path_resolved = None
        if bool(logo_block.get("enabled")):
            lp = str(logo_block.get("file_path") or "").strip()
            if lp and Path(lp).is_file():
                logo_path_resolved = Path(lp)

        _post_needed = (
            srt_path is not None
            or logo_path_resolved is not None
            or config["bgm_path"] is not None
            or abs(float(config.get("playback_speed", 1.0)) - 1.0) >= 0.01
            or abs(float(config.get("master_volume", 1.0)) - 1.0) >= 0.005
        )

        if srt_overlap > 0.0:
            # Có transition → concat + post (nếu cần) gộp vào MỘT lần ffmpeg.
            post_dict = None
            if _post_needed:
                post_dict = {
                    "srt_path": srt_path,
                    "subtitle_style": sub_block if bool(sub_block.get("enabled")) else None,
                    "logo_path": logo_path_resolved,
                    "logo_position": str(logo_block.get("position") or "br"),
                    "logo_margin": int(logo_block.get("margin_px") or 16),
                    "logo_max_width_pct": float(logo_block.get("max_width_pct") or 12.0),
                    "bgm_path": config["bgm_path"],
                    "bgm_volume": float(config.get("bgm_volume", 0.3)),
                    "bgm_ducking": config.get("bgm_ducking", True),
                    "master_volume": config["master_volume"],
                    "playback_speed": config["playback_speed"],
                    "out_w": out_w,
                    "out_h": out_h,
                }
            try:
                await asyncio.to_thread(
                    _concat_xfade_acrossfade, ffmpeg, ffprobe, segments, out_file,
                    transition_dur, transition_type, config["fps"], post=post_dict,
                )
            except Exception:
                # Fallback: concat không post → raw_concat_file, rồi post riêng.
                await asyncio.to_thread(_concat_simple, ffmpeg, segments, raw_concat_file)
                if _post_needed:
                    await asyncio.to_thread(
                        _apply_post_processing,
                        ffmpeg, raw_concat_file, out_file,
                        srt_path=srt_path,
                        subtitle_style=sub_block if bool(sub_block.get("enabled")) else None,
                        logo_path=logo_path_resolved,
                        logo_position=str(logo_block.get("position") or "br"),
                        logo_margin=int(logo_block.get("margin_px") or 16),
                        logo_max_width_pct=float(logo_block.get("max_width_pct") or 12.0),
                        bgm_path=config["bgm_path"],
                        bgm_volume=float(config.get("bgm_volume", 0.3)),
                        bgm_ducking=config.get("bgm_ducking", True),
                        master_volume=config["master_volume"],
                        playback_speed=config["playback_speed"],
                        out_w=out_w, out_h=out_h,
                    )
                else:
                    raw_concat_file.replace(out_file)
        else:
            # Không transition: concat_simple (-c copy) miễn phí, post riêng nếu cần.
            await asyncio.to_thread(_concat_simple, ffmpeg, segments, raw_concat_file)
            if _post_needed:
                await asyncio.to_thread(
                    _apply_post_processing,
                    ffmpeg, raw_concat_file, out_file,
                    srt_path=srt_path,
                    subtitle_style=sub_block if bool(sub_block.get("enabled")) else None,
                    logo_path=logo_path_resolved,
                    logo_position=str(logo_block.get("position") or "br"),
                    logo_margin=int(logo_block.get("margin_px") or 16),
                    logo_max_width_pct=float(logo_block.get("max_width_pct") or 12.0),
                    bgm_path=config["bgm_path"],
                    bgm_volume=float(config.get("bgm_volume", 0.3)),
                    bgm_ducking=config.get("bgm_ducking", True),
                    master_volume=config["master_volume"],
                    playback_speed=config["playback_speed"],
                    out_w=out_w, out_h=out_h,
                )
            else:
                # Không có hiệu ứng hậu kỳ nào: remux thay vì re-encode.
                # Đo được: hậu kỳ rỗng (null/anull) mất 8.85s/phút video, remux 0.05s.
                # Chỉ đổi tên — khác container không, mọi stream giữ nguyên.
                raw_concat_file.replace(out_file)

        try:
            raw_concat_file.unlink(missing_ok=True)
        except OSError:
            pass

        rel = out_file.resolve().relative_to(project_root).as_posix()
        freed = self._cleanup_after_final_video(project_root, out_file, on_progress)
        return {
            "output_path": rel,
            "render_id": f"render_{stamp}",
            "cleanup": freed,
        }

    def _cleanup_after_final_video(
        self,
        project_root: Path,
        out_file: Path,
        on_progress: ProgressCb | None = None,
    ) -> dict[str, Any]:
        """Video final xong -> xoá segment + audio trung gian, chỉ chừa text.

        Chỉ chạy khi ``out_file`` thật sự tồn tại và có dung lượng, để một lần
        render lỗi không kéo theo mất dữ liệu trung gian.

        ponytail: giữ lại ``draft_frames`` (frame tĩnh blur) vì nó bám theo ảnh
        import chứ không phải sản phẩm render, và tự tạo lại khi mở project.
        """
        try:
            if not out_file.is_file() or out_file.stat().st_size <= 0:
                logger.warning("cleanup_skipped: video final không hợp lệ %s", out_file)
                return {"skipped": True, "reason": "output_missing"}
        except OSError as err:
            logger.warning("cleanup_skipped: không đọc được video final: %s", err)
            return {"skipped": True, "reason": "output_unreadable"}

        if on_progress:
            on_progress(
                "Đang dọn file trung gian...",
                97,
                {"phase": "cleanup", "stage": "remove_intermediates"},
            )

        freed_bytes = 0
        removed_files = 0

        def _rm_file(path: Path) -> None:
            nonlocal freed_bytes, removed_files
            try:
                freed_bytes += path.stat().st_size
            except OSError:
                pass
            try:
                path.unlink(missing_ok=True)
                removed_files += 1
            except OSError as err:
                logger.debug("cleanup: không xoá được %s: %s", path, err)

        def _rm_tree(path: Path) -> None:
            if not path.is_dir():
                return
            for child in path.rglob("*"):
                if child.is_file():
                    _rm_file(child)
            try:
                shutil.rmtree(path, ignore_errors=True)
            except OSError as err:
                logger.debug("cleanup: không xoá được thư mục %s: %s", path, err)

        # 1. Toàn bộ segment + workspace tạm của render.
        _rm_tree(project_root / "render_work")

        # 2. Audio TTS từng frame (+ manifest cạnh nó).
        tts_dir = project_root / "tts"
        if tts_dir.is_dir():
            for audio in tts_dir.glob("frame_*.mp3"):
                _rm_file(audio)
                _rm_file(Path(str(audio) + ".json"))

        # 3. Xoá dấu vết trong project.mk: audio/segment không còn thì sync
        #    phải rỗng, nếu không "chạy tiếp" lần sau sẽ trỏ vào file đã mất.
        try:
            manager = self._ps.manager
            changed = False
            for row_index in range(len(manager.get_project_data())):
                state = manager.get_frame_pipeline_state_by_row(row_index)
                if not (state.get("tts") or state.get("sync")):
                    continue
                manager.update_frame_pipeline_state(
                    row_index,
                    {"tts": None, "sync": None},
                    record_history=False,
                    emit_change=False,
                )
                changed = True
            if changed:
                manager.save_project()
                manager.data_changed.emit()
        except Exception as err:  # noqa: BLE001 - dọn dẹp không được làm fail render
            logger.warning("cleanup: không reset được pipeline_state: %s", err)

        freed_mb = round(freed_bytes / (1024 * 1024), 1)
        logger.info(
            "cleanup_after_final_video: xoá %d file, giải phóng %.1f MB",
            removed_files,
            freed_mb,
        )
        return {"removed_files": removed_files, "freed_mb": freed_mb}



def _generate_srt_content(
    segments: list[Path],
    ffprobe_bin: str,
    fade: float,
    frames: list[dict[str, Any]],
    sorted_indices: list[int],
) -> str:
    """Sinh noi dung tep phu de SRT tu mox thoi gian thuc te cua cac segment."""
    from app_backend.services.ffmpeg_builder import _ffprobe_duration_seconds

    durations = []
    for s in segments:
        try:
            durations.append(_ffprobe_duration_seconds(ffprobe_bin, s))
        except Exception:
            durations.append(3.0)  # fallback

    n = len(segments)
    start_times = [0.0] * n
    end_times = [0.0] * n

    start_times[0] = 0.0
    end_times[0] = durations[0]

    for i in range(1, n):
        start_times[i] = end_times[i - 1] - fade
        end_times[i] = start_times[i] + durations[i]

    srt_lines = []
    for i in range(n):
        idx = sorted_indices[i]
        fr = next((f for f in frames if int(f.get("index", 0)) == idx), None)
        text = (fr.get("text") or "").strip() if fr else ""
        if not text:
            continue

        s_time = start_times[i]
        e_time = end_times[i]

        # Tranh hien thi chong lap trong khoang fade chuyen canh
        if i > 0:
            s_time += fade / 2.0
        if i < n - 1:
            e_time -= fade / 2.0

        if s_time >= e_time:
            s_time = start_times[i]
            e_time = end_times[i]

        start_str = _format_srt_time(s_time)
        end_str = _format_srt_time(e_time)

        srt_lines.append(str(i + 1))
        srt_lines.append(f"{start_str} --> {end_str}")
        srt_lines.append(text)
        srt_lines.append("")

    return "\n".join(srt_lines)


def _format_srt_time(seconds: float) -> str:
    """Dinh dang giay sang dinh dang thoi gian SRT: HH:MM:SS,mmm"""
    millis = int(round((seconds - int(seconds)) * 1000))
    seconds = int(seconds)
    minutes = seconds // 60
    seconds = seconds % 60
    hours = minutes // 60
    minutes = minutes % 60
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"
