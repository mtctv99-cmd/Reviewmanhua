from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from app_backend.bootstrap import CONFIG
from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.core.settings import Settings
from app_backend.services.project_service import ProjectService
from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin
from app_backend.utils.media_path_resolver import resolve_media_path

ReviewTtsSynthesizer = Callable[
    [dict[str, Any], Path], Awaitable[dict[str, Any] | None] | dict[str, Any] | None
]
ReviewRenderExecutor = Callable[
    [dict[str, Any], Path], Awaitable[dict[str, Any] | None] | dict[str, Any] | None
]

if TYPE_CHECKING:
    from app_backend.services.tts_service import TtsService


class ReviewAgentPublisher:
    def __init__(
        self, db_adapter: StoryContextSQLiteAdapter, project_service: ProjectService
    ) -> None:
        self._db = db_adapter
        self._project_service = project_service

    def _resolve_media_path(self, frame: dict[str, Any]) -> Path | None:
        raw_path = str(frame.get("image") or frame.get("video_reup") or "").strip()
        if not raw_path:
            return None
        return resolve_media_path(
            raw_path,
            project_file=self._project_service.manager.file_path,
            workspace_root=CONFIG.workspace_root,
        )

    def preflight(self, run_id: str) -> dict[str, Any]:
        rows = self._db.list_review_script_segments(run_id)
        issues: list[dict[str, Any]] = []
        if not rows:
            issues.append({"code": "no_script_segments", "message": "Run chưa có script segment."})

        frames = self._project_service.list_frames()
        frame_by_number = {int(frame.get("index", 0)) + 1: frame for frame in frames}
        frame_numbers: set[int] = set()
        segments: list[dict[str, Any]] = []

        for row in rows:
            segment_id = str(row["id"])
            text_tts = str(row["text_tts"] or "").strip()
            status = str(row["status"] or "")
            if status != "approved":
                issues.append(
                    {
                        "code": "segment_not_approved",
                        "segment_id": segment_id,
                        "status": status,
                        "message": "Script segment cần được duyệt trước khi xuất video.",
                    }
                )
            if not text_tts:
                issues.append(
                    {
                        "code": "empty_text_tts",
                        "segment_id": segment_id,
                        "message": "Script segment thiếu text_tts.",
                    }
                )

            segment_frames = list(range(int(row["frame_start"]), int(row["frame_end"]) + 1))
            frame_numbers.update(segment_frames)
            segments.append(
                {
                    "segment_id": segment_id,
                    "scene_id": row["scene_id"],
                    "segment_index": row["segment_index"],
                    "frame_start": row["frame_start"],
                    "frame_end": row["frame_end"],
                    "frames": segment_frames,
                    "text_tts": text_tts,
                    "target_duration_sec": row["target_duration_sec"],
                    "status": status,
                }
            )

        media_frames: list[dict[str, Any]] = []
        for frame_number in sorted(frame_numbers):
            frame = frame_by_number.get(frame_number)
            if frame is None:
                issues.append(
                    {
                        "code": "frame_missing",
                        "frame": frame_number,
                        "message": "Frame trong script không tồn tại trong project.",
                    }
                )
                continue
            media_path = self._resolve_media_path(frame)
            if media_path is None or not media_path.is_file():
                issues.append(
                    {
                        "code": "media_missing",
                        "frame": frame_number,
                        "message": "Frame thiếu file ảnh/video hợp lệ.",
                    }
                )
                continue
            media_frames.append(
                {
                    "frame": frame_number,
                    "media_path": str(media_path),
                    "project_index": int(frame.get("index", frame_number - 1)),
                }
            )

        ffmpeg_bin = ""
        try:
            ffmpeg_bin = resolve_ffmpeg_bin()
        except Exception as exc:
            issues.append(
                {
                    "code": "ffmpeg_missing",
                    "message": f"Không tìm thấy ffmpeg: {exc}",
                }
            )

        return {
            "ok": not issues,
            "run_id": run_id,
            "segment_count": len(segments),
            "frame_count": len(media_frames),
            "segments": segments,
            "frames": media_frames,
            "ffmpeg_bin": ffmpeg_bin,
            "issues": issues,
        }

    def build_tts_plan(
        self,
        run_id: str,
        *,
        tts_defaults: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        result = self.preflight(run_id)
        defaults = tts_defaults if tts_defaults is not None else Settings.load_tts_tool_defaults()
        engine = str(defaults.get("engine") or "").strip().lower()
        voice_id = str(defaults.get("voice_id") or "").strip()
        issues = list(result["issues"])
        audio_jobs: list[dict[str, Any]] = []

        if not voice_id:
            issues.append(
                {
                    "code": "tts_voice_missing",
                    "message": "Thiếu voice_id cho TTS Review Agent.",
                }
            )

        if not issues:
            for segment in result["segments"]:
                text_tts = segment["text_tts"]
                cache_key = hashlib.sha256(
                    f"{text_tts}|{voice_id}|{engine}|review_agent_image_prompt".encode("utf-8")
                ).hexdigest()[:16]
                audio_jobs.append(
                    {
                        "segment_id": segment["segment_id"],
                        "segment_index": segment["segment_index"],
                        "scene_id": segment["scene_id"],
                        "frames": segment["frames"],
                        "text_tts": text_tts,
                        "target_duration_sec": segment["target_duration_sec"],
                        "engine": engine,
                        "voice_id": voice_id,
                        "audio_path": f"review_agent_tts/{run_id}/{cache_key}.mp3",
                    }
                )

        return {
            **result,
            "ok": not issues,
            "issues": issues,
            "tts": {
                "engine": engine,
                "voice_id": voice_id,
                "audio_count": len(audio_jobs),
                "audio_jobs": audio_jobs,
            },
        }

    def _project_root(self) -> Path:
        project_file = str(self._project_service.manager.file_path or "").strip()
        if not project_file:
            raise ValueError("Chưa mở project.")
        return Path(project_file).resolve().parent

    async def generate_tts_audio(
        self,
        run_id: str,
        *,
        tts_defaults: dict[str, Any] | None = None,
        synthesize: ReviewTtsSynthesizer | None = None,
        tts_service: "TtsService | None" = None,
    ) -> dict[str, Any]:
        result = self.build_tts_plan(run_id, tts_defaults=tts_defaults)
        audio_files: list[dict[str, Any]] = []
        issues = list(result["issues"])
        generated = 0
        reused_existing = 0

        if result["ok"]:
            root = self._project_root()
            for job in result["tts"]["audio_jobs"]:
                out_file = root / job["audio_path"]
                if out_file.is_file():
                    reused_existing += 1
                    audio_files.append(
                        {
                            **job,
                            "audio_path": job["audio_path"],
                            "reused_existing": True,
                        }
                    )
                    continue

                if synthesize is None and tts_service is None:
                    issues.append(
                        {
                            "code": "tts_synthesizer_missing",
                            "segment_id": job["segment_id"],
                            "message": "Chưa có synthesizer cho TTS Review Agent.",
                        }
                    )
                    break

                out_file.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if synthesize is not None:
                        synth_result = synthesize(job, out_file)
                        if asyncio.iscoroutine(synth_result):
                            synth_result = await synth_result
                    else:
                        synth_result = await tts_service.synthesize_segment_to_file(
                            job["text_tts"],
                            out_file,
                            engine=job["engine"],
                            voice_id=job["voice_id"],
                            segment_id=job["segment_id"],
                        )
                except Exception as exc:
                    issues.append(
                        {
                            "code": "tts_generation_failed",
                            "segment_id": job["segment_id"],
                            "message": f"Tạo audio TTS thất bại: {exc}",
                        }
                    )
                    break

                if not out_file.is_file():
                    issues.append(
                        {
                            "code": "tts_audio_missing",
                            "segment_id": job["segment_id"],
                            "message": "Synthesizer không tạo file audio.",
                        }
                    )
                    break

                generated += 1
                audio_files.append(
                    {
                        **job,
                        **(synth_result or {}),
                        "audio_path": job["audio_path"],
                        "reused_existing": False,
                    }
                )

        return {
            **result,
            "ok": not issues,
            "issues": issues,
            "tts": {
                **result["tts"],
                "audio_files": [] if issues else audio_files,
                "generated": 0 if issues else generated,
                "reused_existing": 0 if issues else reused_existing,
            },
        }

    def build_render_plan(
        self,
        run_id: str,
        *,
        audio_files: list[dict[str, Any]],
    ) -> dict[str, Any]:
        result = self.preflight(run_id)
        issues = list(result["issues"])
        root = self._project_root()
        audio_by_segment = {str(item.get("segment_id") or ""): item for item in audio_files}
        frame_by_number = {frame["frame"]: frame for frame in result["frames"]}
        clips: list[dict[str, Any]] = []

        if result["ok"]:
            for segment in result["segments"]:
                segment_id = segment["segment_id"]
                audio = audio_by_segment.get(segment_id)
                audio_path = str((audio or {}).get("audio_path") or "").strip()
                if not audio_path or not (root / audio_path).is_file():
                    issues.append(
                        {
                            "code": "render_audio_missing",
                            "segment_id": segment_id,
                            "message": "Render plan thiếu audio file cho script segment.",
                        }
                    )
                    continue
                clips.append(
                    {
                        "segment_id": segment_id,
                        "scene_id": segment["scene_id"],
                        "segment_index": segment["segment_index"],
                        "frames": segment["frames"],
                        "text_tts": segment["text_tts"],
                        "target_duration_sec": segment["target_duration_sec"],
                        "audio_path": audio_path,
                        "audio_duration_sec": audio.get("duration_sec"),
                        "media_frames": [
                            frame_by_number[frame_number]
                            for frame_number in segment["frames"]
                            if frame_number in frame_by_number
                        ],
                    }
                )

        output_key = hashlib.sha256(run_id.encode("utf-8")).hexdigest()[:16]
        return {
            **result,
            "ok": not issues,
            "issues": issues,
            "render": {
                "clip_count": 0 if issues else len(clips),
                "clips": [] if issues else clips,
                "output_path": f"review_agent_render/{run_id}/{output_key}.mp4",
                "ffmpeg_bin": result["ffmpeg_bin"],
            },
        }

    async def execute_render_plan(
        self,
        run_id: str,
        *,
        audio_files: list[dict[str, Any]],
        render: ReviewRenderExecutor | None = None,
    ) -> dict[str, Any]:
        result = self.build_render_plan(run_id, audio_files=audio_files)
        issues = list(result["issues"])
        reused_existing = False
        root = self._project_root()
        output_file = root / result["render"]["output_path"]
        render_meta: dict[str, Any] = {}

        if result["ok"]:
            if output_file.is_file():
                reused_existing = True
            elif render is None:
                issues.append(
                    {
                        "code": "render_executor_missing",
                        "message": "Chưa có renderer cho Review Agent.",
                    }
                )
            else:
                output_file.parent.mkdir(parents=True, exist_ok=True)
                try:
                    maybe_meta = render(result["render"], output_file)
                    if asyncio.iscoroutine(maybe_meta):
                        maybe_meta = await maybe_meta
                    render_meta = maybe_meta or {}
                except Exception as exc:
                    issues.append(
                        {
                            "code": "render_failed",
                            "message": f"Dựng video Review Agent thất bại: {exc}",
                        }
                    )
                if not issues and not output_file.is_file():
                    issues.append(
                        {
                            "code": "render_output_missing",
                            "message": "Renderer không tạo file video output.",
                        }
                    )

        return {
            **result,
            "ok": not issues,
            "issues": issues,
            "render": {
                **result["render"],
                **({} if issues else render_meta),
                "output_exists": False if issues else output_file.is_file(),
                "reused_existing": False if issues else reused_existing,
            },
        }
