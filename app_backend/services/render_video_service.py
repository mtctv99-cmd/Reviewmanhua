from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, AsyncGenerator

from app_backend.bootstrap import CONFIG
from app_backend.core.settings import Settings
from app_backend.services.ffmpeg_builder import (
    DEFAULT_FRAME_SILENCE_SECONDS,
    FPS,
    MAX_XFADE_SEGMENTS,
    OUT_H,
    OUT_W,
    XFADE_SEC,
    _apply_logo_overlay,
    _apply_speed,
    _build_segment_blur_contain,
    _concat_simple,
    _concat_xfade_acrossfade,
    _extract_video_frame,
    _infer_auto_zoom_center,
    _manual_zoom_center,
    _rel,
)
from app_backend.services.frame_sync import compute_frame_sync, render_settings_hash
from app_backend.services.project_service import ProjectService
from app_backend.services.tts_service import TtsService
from app_backend.services.vbee_tts_client import DEFAULT_VBEE_VOICE_CODE
from app_backend.utils.ffmpeg_locate import (
    resolve_ffmpeg_bin,
    resolve_ffprobe_bin,
    video_encoder_args,
)
from app_backend.utils.media_path_resolver import resolve_media_path

logger = logging.getLogger("MKStudio.RenderVideo")

ProgressCb = Callable[[str, int, dict[str, Any] | None], None]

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

    async def run(
        self,
        on_progress: ProgressCb | None = None,
        cancel_check=None,
        profile: dict | None = None,
        force_tts: bool = False,
    ) -> dict[str, Any]:
        from app_backend.core.project_state_manager import ProjectStateManager

        project_root = self._project_root()
        state_manager = ProjectStateManager(project_root)

        resolved_profile = self._resolve_profile(profile)
        frames = self._ps.list_frames()
        total_frames = len(frames)
        state = state_manager.load_state()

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
                raise ValueError("Chưa có giọng mặc định TTS.")

            def prog(msg: str, pct: int, detail: dict[str, Any] | None = None) -> None:
                if on_progress:
                    on_progress(msg, pct, detail)

            ffmpeg = resolve_ffmpeg_bin()
            ffprobe = resolve_ffprobe_bin()
            enc_name, _ = video_encoder_args(ffmpeg)
            audio_block = resolved_profile.get("audio") or {}
            animation_block = resolved_profile.get("animation") or {}
            logo_block = resolved_profile.get("logo") or {}
            playback_block = resolved_profile.get("playback") or {}
            playback_speed = float(playback_block.get("speed") or 1.0)
            frame_silence_seconds = float(
                audio_block.get("frame_silence_seconds") or DEFAULT_FRAME_SILENCE_SECONDS
            )
            auto_zoom_enabled = bool(animation_block.get("auto_zoom_enabled", True))
            transition_block = resolved_profile.get("transition") or {}
            transition_type = str(transition_block.get("type") or "none").strip()
            transition_dur = float(transition_block.get("duration") or 0.0)
            
            work_root = project_root / "render_work"
            work_root.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            batch_dir = work_root / f"batch_{stamp}"
            batch_dir.mkdir(parents=True, exist_ok=True)

            background_block = resolved_profile.get("background") or {}
            blur_luma = int(background_block.get("blur_luma") or 20)
            blur_chroma = int(background_block.get("blur_chroma") or 4)

            output_block = resolved_profile.get("output") or {}
            fps = int(output_block.get("fps") or 30)

            zoom_delta_max = float(animation_block.get("zoom_delta_max") or 0.18)
            zoom_speed = float(animation_block.get("zoom_speed") or 1.0)

            render_hash = render_settings_hash(
                frame_silence_seconds=frame_silence_seconds,
                auto_zoom_enabled=auto_zoom_enabled,
                fps=fps,
                blur_luma=blur_luma,
                blur_chroma=blur_chroma,
                zoom_delta_max=zoom_delta_max,
                zoom_speed=zoom_speed,
            )
            
            segment_map: dict[int, Path] = {}
            skipped: list[dict[str, Any]] = []
            sync_updates: list[tuple[int, dict[str, Any]]] = []

            reused_segment_count = 0
            completed_builds = 0
            manual_zoom_count = 0
            auto_zoom_count = 0

            semaphore = asyncio.Semaphore(3)

            async def render_worker(task_info: dict[str, Any]):
                nonlocal completed_builds
                async with semaphore:
                    if cancel_check and cancel_check():
                        return
                        
                    idx = task_info["idx"]
                    seg_path = work_root / f"seg_{idx:05d}.mp4"

                    await asyncio.to_thread(
                        _build_segment_blur_contain,
                        ffmpeg,
                        task_info["img_path"],
                        task_info["audio_path"],
                        seg_path,
                        task_info["zoom_center"],
                        task_info["frame_silence_seconds"],
                        task_info.get("fps", 30),
                        task_info.get("blur_luma", 20),
                        task_info.get("blur_chroma", 4),
                        task_info.get("zoom_delta_max", 0.18),
                        task_info.get("zoom_speed", 1.0),
                    )
                    
                    segment_map[idx] = seg_path
                    completed_builds += 1
                    
                    current = reused_segment_count + completed_builds
                    pct = 35 + min(50, int((current / max(1, total_frames)) * 50))
                    prog(
                        f"Ghép khung {current}/{total_frames}…",
                        pct,
                        {
                            "phase": "render_segments",
                            "stage": "ffmpeg_segment",
                            "current": current,
                            "total_frames": total_frames,
                            "message": f"Ghép khung {current}/{total_frames}…",
                        },
                    )

                    sync_updates.append(
                        (
                            idx,
                            compute_frame_sync(
                                text=task_info["text"],
                                image_path=task_info["fr"].get("image"),
                                video_reup_path=task_info["fr"].get("video_reup"),
                                pipeline_state=task_info["pst"],
                                segment_path=_rel(seg_path, project_root),
                                segment_exists=True,
                                render_hash=render_hash,
                            )
                            | {"segment_valid": True, "video_stale": False, "image_stale": False},
                        )
                    )

            render_tasks = []
            tts_reused = 0
            tts_generated = 0
            tts_skipped = 0

            async for tts_res in self._tts.run_stream(
                mode="per_frame",
                engine=engine,
                voice_id=voice_id,
                skip_existing_per_frame_files=not force_tts,
                cancel_check=cancel_check,
            ):
                if cancel_check and cancel_check():
                    break
                    
                if "mode" in tts_res and "frames" in tts_res:
                    continue
                    
                idx = tts_res["frame_index"]
                fr = next((f for f in frames if int(f.get("index", 0)) == idx), None)
                if not fr:
                    continue

                if tts_res.get("skipped"):
                    tts_skipped += 1
                    skipped.append({"frame_index": idx, "reason": "tts_skipped"})
                    continue

                if tts_res.get("reused_existing"):
                    tts_reused += 1
                else:
                    tts_generated += 1

                audio_rel = tts_res.get("audio_path")
                if not audio_rel:
                    skipped.append({"frame_index": idx, "reason": "no_audio_path"})
                    continue

                audio_path = project_root / audio_rel
                text = (fr.get("text") or "").strip()
                pst = fr.get("pipeline_state") or {}

                # Sync check for reuse
                sync_state = compute_frame_sync(
                    text=text,
                    image_path=fr.get("image"),
                    video_reup_path=fr.get("video_reup"),
                    pipeline_state=pst,
                    render_hash=render_hash,
                    segment_exists=bool(
                        (pst.get("sync") or {}).get("segment_path")
                        and (project_root / str((pst.get("sync") or {}).get("segment_path"))).is_file()
                    )
                    if isinstance(pst, dict)
                    else False,
                )
                
                old_segment_rel = str(sync_state.get("segment_path") or "")
                old_segment_path = project_root / old_segment_rel if old_segment_rel else None
                if bool(sync_state.get("segment_valid")) and old_segment_path and old_segment_path.is_file():
                    segment_map[idx] = old_segment_path
                    reused_segment_count += 1
                    continue

                img_path = self._resolve_frame_image_path(fr, batch_dir)
                if img_path is None:
                    skipped.append({"frame_index": idx, "reason": "no_media"})
                    continue
                
                zoom_center = _manual_zoom_center(pst) if isinstance(pst, dict) else None
                if zoom_center is not None:
                    manual_zoom_count += 1
                elif auto_zoom_enabled:
                    zoom_center = _infer_auto_zoom_center(img_path)
                    auto_zoom_count += 1

                task_data = {
                    "img_path": img_path,
                    "audio_path": audio_path,
                    "zoom_center": zoom_center,
                    "frame_silence_seconds": frame_silence_seconds,
                    "idx": idx,
                    "text": text,
                    "fr": fr,
                    "pst": pst,
                    "fps": fps,
                    "blur_luma": blur_luma,
                    "blur_chroma": blur_chroma,
                    "zoom_delta_max": zoom_delta_max,
                    "zoom_speed": zoom_speed,
                }
                
                render_tasks.append(asyncio.create_task(render_worker(task_data)))

            if render_tasks:
                await asyncio.gather(*render_tasks)

            if cancel_check and cancel_check():
                return {"status": "cancelled", "message": "Đã dừng render video."}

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
                raise ValueError(
                    "Không có khung hợp lệ: cần ảnh (hoặc video), chữ, và file TTS. "
                    f"Đã bỏ qua: {len(skipped)} khung."
                )

            out_dir = project_root / "render"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_file = out_dir / f"render_{stamp}.mp4"

            prog("Đang ghép video + chuyển cảnh…", 88, {"phase": "render_concat", "stage": "ffmpeg_concat"})
            
            try:
                if transition_type == "none" or transition_dur <= 0.05:
                    await asyncio.to_thread(_concat_simple, ffmpeg, segments, out_file)
                else:
                    await asyncio.to_thread(_concat_xfade_acrossfade, ffmpeg, ffprobe, segments, out_file, transition_dur, transition_type)
            except Exception:
                await asyncio.to_thread(_concat_simple, ffmpeg, segments, out_file)

            if bool(logo_block.get("enabled")):
                lp = str(logo_block.get("file_path") or "").strip()
                if lp and Path(lp).is_file():
                    tmp_logo = out_file.with_suffix(".tmp_logo.mp4")
                    await asyncio.to_thread(_apply_logo_overlay, ffmpeg, out_file, Path(lp), tmp_logo, str(logo_block.get("position") or "br"), int(logo_block.get("margin_px") or 16), float(logo_block.get("max_width_pct") or 12.0))
                    out_file.unlink()
                    tmp_logo.rename(out_file)

            if abs(playback_speed - 1.0) >= 0.01:
                prog("Đang điều chỉnh tốc độ video…", 95, {"phase": "render_speed", "stage": "ffmpeg_speed"})
                tmp_speed = out_file.with_suffix(".tmp_speed.mp4")
                await asyncio.to_thread(_apply_speed, ffmpeg, out_file, tmp_speed, playback_speed)
                out_file.unlink()
                tmp_speed.rename(out_file)

            rel = out_file.resolve().relative_to(project_root).as_posix()
            state_manager.complete_render(render_id, rel, out_file.stat().st_size, 0.0)
            return {"output_path": rel, "render_id": render_id}

        except Exception as exc:
            state_manager.fail_render(render_id, str(exc))
            raise
