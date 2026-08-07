from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, cast


def short_hash(value: str) -> str:
    return hashlib.md5(value.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def text_hash(text: str) -> str:
    clean = (text or "").strip()
    return short_hash(clean) if clean else ""


def media_hash(path: str | Path | None) -> str:
    raw = str(path or "").strip()
    if not raw:
        return ""
    resolved = Path(raw).expanduser()
    try:
        stat = resolved.stat()
        payload = f"{resolved.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
    except OSError:
        payload = raw
    return short_hash(payload)


def zoom_center_hash(zoom_center: tuple[float, float] | None) -> str:
    if zoom_center is None:
        return ""
    cx, cy = zoom_center
    return short_hash(f"zc={cx:.4f},{cy:.4f}")


def render_settings_hash(
    *,
    frame_silence_seconds: float,
    auto_zoom_enabled: bool,
    fps: int = 30,
    blur_luma: int = 20,
    blur_chroma: int = 4,
    zoom_delta_max: float = 0.18,
    zoom_speed: float = 1.0,
    aspect_ratio: str = "16:9",
    draft_mode: bool = False,
    logo_info: str = "none",
) -> str:
    version = "v_zoom_full_duration_v7"
    return short_hash(
        f"version={version}|frame_silence_seconds={frame_silence_seconds:.6f}|auto_zoom={int(auto_zoom_enabled)}|fps={fps}|luma={blur_luma}|chroma={blur_chroma}|zoom_delta={zoom_delta_max:.6f}|zoom_speed={zoom_speed:.6f}|aspect={aspect_ratio}|draft={int(draft_mode)}|logo={logo_info}"
    )


def compute_frame_sync(
    *,
    text: str,
    image_path: str | Path | None,
    video_reup_path: str | Path | None,
    pipeline_state: dict[str, Any] | None,
    segment_path: str | None = None,
    segment_exists: bool | None = None,
    render_hash: str = "",
    zoom_center_hash: str = "",
) -> dict[str, Any]:
    state: dict[str, Any] = pipeline_state if isinstance(pipeline_state, dict) else {}
    tts_meta = (
        cast(dict[str, Any], state.get("tts"))
        if isinstance(state.get("tts"), dict)
        else cast(dict[str, Any], {})
    )
    old_sync = (
        cast(dict[str, Any], state.get("sync"))
        if isinstance(state.get("sync"), dict)
        else cast(dict[str, Any], {})
    )

    current_text_hash = text_hash(text)
    audio_path = str(tts_meta.get("audio_path") or "").strip()
    current_audio_hash = str(tts_meta.get("source_hash") or old_sync.get("audio_hash") or "")
    if not current_audio_hash and audio_path and bool(text):
        # Fallback: nếu file audio đã tồn tại sẵn mà chưa ghi source_hash, dùng current_text_hash
        # để tránh đánh dấu nhầm audio_stale = True làm tốn công gọi TTS lại khi resume.
        current_audio_hash = current_text_hash
    current_image_hash = media_hash(video_reup_path or image_path)
    previous_image_hash = str(old_sync.get("image_hash") or "")
    previous_render_hash = str(old_sync.get("render_hash") or "")
    previous_zc_hash = str(old_sync.get("zoom_center_hash") or "")
    effective_segment_path = str(segment_path or old_sync.get("segment_path") or "")
    previous_segment_valid = bool(old_sync.get("segment_valid"))
    if segment_exists is None:
        segment_file_exists = bool(effective_segment_path)
    else:
        segment_file_exists = bool(segment_exists)

    has_text = bool(current_text_hash)
    has_audio = bool(audio_path)
    has_media = bool(current_image_hash)
    audio_stale = has_text and has_audio and current_audio_hash != current_text_hash
    audio_missing = has_text and not has_audio
    image_changed = bool(previous_image_hash and previous_image_hash != current_image_hash)
    render_changed = bool(
        render_hash and previous_render_hash and previous_render_hash != render_hash
    )
    zc_changed = bool(
        zoom_center_hash and previous_zc_hash and previous_zc_hash != zoom_center_hash
    )
    video_stale = bool(audio_stale or image_changed or render_changed or zc_changed)
    segment_valid = bool(
        previous_segment_valid
        and effective_segment_path
        and segment_file_exists
        and not video_stale
        and has_text
        and has_audio
        and has_media
    )

    return {
        "text_hash": current_text_hash,
        "audio_hash": current_audio_hash,
        "audio_path": audio_path,
        "audio_stale": audio_stale,
        "audio_missing": audio_missing,
        "image_hash": current_image_hash,
        "image_stale": image_changed,
        "video_stale": video_stale,
        "segment_path": effective_segment_path,
        "segment_valid": segment_valid,
        "render_hash": render_hash or previous_render_hash,
        "zoom_center_hash": zoom_center_hash or previous_zc_hash,
        "has_text": has_text,
        "has_audio": has_audio,
        "has_media": has_media,
        "ready_to_render": has_text and has_audio and has_media and not audio_stale,
    }
