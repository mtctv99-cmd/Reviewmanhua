from __future__ import annotations

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from app_backend.core.settings import Settings


def load_vbee_tts(S: type[Settings]) -> dict:
    raw = S._read_json_blob("vbee_tts", {})
    return {
        "url": str(raw.get("url") or "").strip(),
        "api_key": str(raw.get("api_key") or "").strip(),
        "voices": list(raw.get("voices") or []),
    }


def save_vbee_tts(
    S: type[Settings],
    url: Optional[str] = None,
    api_key: str = "",
    voices: Optional[list] = None,
    *,
    keep_key_if_empty: bool = True,
) -> dict:
    current = load_vbee_tts(S)
    if url is None:
        out_url = (current.get("url") or "").strip()
    else:
        out_url = (url or "").strip()
    key = (api_key or "").strip()
    if not key and keep_key_if_empty:
        key = current.get("api_key") or ""
    if voices is None:
        out_voices = current.get("voices") or []
    else:
        out_voices = voices
    merged = {"url": out_url, "api_key": key, "voices": out_voices}
    S._write_json_blob("vbee_tts", merged)
    return merged


def _clamp_omnivoice_num_step(value, default: int = 32) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(8, min(64, n))


def _clamp_omnivoice_guidance(value, default: float = 2.0) -> float:
    try:
        g = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(5.0, round(g, 2)))


def _default_tts_tool_defaults() -> dict:
    return {
        "engine": "omnivoice",
        "voice_id": "ngoc_huyen",
        "mode": "per_frame",
        "ref_audio_path": "",
        "ref_text": "",
        "omnivoice_num_step": 32,
        "omnivoice_guidance_scale": 2.0,
    }


def load_tts_tool_defaults(S: type[Settings]) -> dict:
    raw = S._read_json_blob("tts_tool_defaults", {})
    base = _default_tts_tool_defaults()
    engine = str(raw.get("engine") or base["engine"]).strip().lower()
    if engine not in ("edge", "google", "vbee", "omnivoice"):
        engine = base["engine"]
    mode = str(raw.get("mode") or base["mode"]).strip().lower()
    if mode not in ("all", "per_frame"):
        mode = base["mode"]
    voice_id = str(raw.get("voice_id") or base["voice_id"]).strip() or base["voice_id"]
    ref_audio_path = str(
        raw.get("ref_audio_path") or raw.get("f5_ref_audio_path") or ""
    ).strip()
    ref_text = str(raw.get("ref_text") or raw.get("f5_ref_text") or "").strip()
    omnivoice_num_step = _clamp_omnivoice_num_step(
        raw.get("omnivoice_num_step"), base["omnivoice_num_step"]
    )
    omnivoice_guidance_scale = _clamp_omnivoice_guidance(
        raw.get("omnivoice_guidance_scale"), base["omnivoice_guidance_scale"]
    )
    return {
        "engine": engine,
        "voice_id": voice_id,
        "mode": mode,
        "ref_audio_path": ref_audio_path,
        "ref_text": ref_text,
        "omnivoice_num_step": omnivoice_num_step,
        "omnivoice_guidance_scale": omnivoice_guidance_scale,
    }


def save_tts_tool_defaults(
    S: type[Settings],
    engine: str,
    voice_id: str,
    mode: str,
    *,
    ref_audio_path: str = "",
    ref_text: str = "",
    omnivoice_num_step=None,
    omnivoice_guidance_scale=None,
) -> dict:
    eng = str(engine or "").strip().lower()
    if eng not in ("edge", "google", "vbee", "omnivoice"):
        eng = _default_tts_tool_defaults()["engine"]
    m = str(mode or "").strip().lower()
    if m not in ("all", "per_frame"):
        m = _default_tts_tool_defaults()["mode"]
    vid = str(voice_id or "").strip()
    if not vid:
        vid = _default_tts_tool_defaults()["voice_id"]
    base = _default_tts_tool_defaults()
    current = load_tts_tool_defaults(S)
    step_src = (
        omnivoice_num_step
        if omnivoice_num_step is not None
        else current.get("omnivoice_num_step", base["omnivoice_num_step"])
    )
    guidance_src = (
        omnivoice_guidance_scale
        if omnivoice_guidance_scale is not None
        else current.get("omnivoice_guidance_scale", base["omnivoice_guidance_scale"])
    )
    out = {
        "engine": eng,
        "voice_id": vid,
        "mode": m,
        "ref_audio_path": str(ref_audio_path or "").strip(),
        "ref_text": str(ref_text or "").strip(),
        "omnivoice_num_step": _clamp_omnivoice_num_step(
            step_src, base["omnivoice_num_step"]
        ),
        "omnivoice_guidance_scale": _clamp_omnivoice_guidance(
            guidance_src, base["omnivoice_guidance_scale"]
        ),
    }
    S._write_json_blob("tts_tool_defaults", out)
    return out
