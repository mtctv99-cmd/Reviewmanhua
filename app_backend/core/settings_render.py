from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app_backend.core.settings import Settings


def _default_render_tool_defaults() -> dict:
    return {
        "logo_enabled": False,
        "logo_file_path": "",
        "logo_position": "br",
        "logo_margin_px": 16,
        "logo_max_width_pct": 12.0,
        "frame_silence_seconds": 0.35,
        "auto_zoom_enabled": True,
    }


def load_render_tool_defaults(S: type[Settings]) -> dict:
    raw = S._read_json_blob("render_tool_defaults", {})
    base = _default_render_tool_defaults()
    enabled = bool(raw.get("logo_enabled", base["logo_enabled"]))
    path = str(raw.get("logo_file_path") or base["logo_file_path"]).strip()
    pos = str(raw.get("logo_position") or base["logo_position"]).strip().lower()
    if pos not in ("br", "bl", "tr", "tl"):
        pos = base["logo_position"]
    try:
        margin = int(raw.get("logo_margin_px", base["logo_margin_px"]))
    except (TypeError, ValueError):
        margin = int(base["logo_margin_px"])
    margin = max(0, min(200, margin))
    try:
        pct = float(raw.get("logo_max_width_pct", base["logo_max_width_pct"]))
    except (TypeError, ValueError):
        pct = float(base["logo_max_width_pct"])
    pct = max(5.0, min(45.0, pct))
    try:
        silence = float(raw.get("frame_silence_seconds", base["frame_silence_seconds"]))
    except (TypeError, ValueError):
        silence = float(base["frame_silence_seconds"])
    silence = max(0.0, min(3.0, silence))
    return {
        "logo_enabled": enabled,
        "logo_file_path": path,
        "logo_position": pos,
        "logo_margin_px": margin,
        "logo_max_width_pct": pct,
        "frame_silence_seconds": silence,
        "auto_zoom_enabled": bool(raw.get("auto_zoom_enabled", base["auto_zoom_enabled"])),
    }


def save_render_tool_defaults(
    S: type[Settings],
    *,
    logo_enabled: bool,
    logo_file_path: str,
    logo_position: str,
    logo_margin_px: int,
    logo_max_width_pct: float,
    frame_silence_seconds: float = 0.35,
    auto_zoom_enabled: bool = True,
) -> dict:
    base = _default_render_tool_defaults()
    pos = str(logo_position or base["logo_position"]).strip().lower()
    if pos not in ("br", "bl", "tr", "tl"):
        pos = base["logo_position"]
    try:
        margin = int(logo_margin_px)
    except (TypeError, ValueError):
        margin = int(base["logo_margin_px"])
    margin = max(0, min(200, margin))
    try:
        pct = float(logo_max_width_pct)
    except (TypeError, ValueError):
        pct = float(base["logo_max_width_pct"])
    pct = max(5.0, min(45.0, pct))
    try:
        silence = float(frame_silence_seconds)
    except (TypeError, ValueError):
        silence = float(base["frame_silence_seconds"])
    silence = max(0.0, min(3.0, silence))
    out = {
        "logo_enabled": bool(logo_enabled),
        "logo_file_path": str(logo_file_path or "").strip(),
        "logo_position": pos,
        "logo_margin_px": margin,
        "logo_max_width_pct": pct,
        "frame_silence_seconds": silence,
        "auto_zoom_enabled": bool(auto_zoom_enabled),
    }
    S._write_json_blob("render_tool_defaults", out)
    return load_render_tool_defaults(S)


def _default_render_profile(S: type[Settings]) -> dict:
    from app_backend.api.schemas.render_profile import RenderProfile

    return RenderProfile().model_dump()


def _migrate_render_profile_from_legacy(S: type[Settings]) -> dict:
    from app_backend.core.settings_tts import load_tts_tool_defaults

    raw_tts = S._read_value("tts_tool_defaults", None)
    raw_render = S._read_value("render_tool_defaults", None)
    if not isinstance(raw_tts, dict) and not isinstance(raw_render, dict):
        return {}
    legacy_tts = load_tts_tool_defaults(S)
    legacy_render = load_render_tool_defaults(S)
    return {
        "tts": {
            "engine": legacy_tts.get("engine", "omnivoice"),
            "voice_id": legacy_tts.get("voice_id", ""),
            "ref_audio_path": legacy_tts.get("ref_audio_path", ""),
            "ref_text": legacy_tts.get("ref_text", ""),
            "omnivoice_num_step": legacy_tts.get("omnivoice_num_step"),
            "omnivoice_guidance_scale": legacy_tts.get("omnivoice_guidance_scale"),
        },
        "audio": {
            "frame_silence_seconds": float(legacy_render.get("frame_silence_seconds", 0.35)),
            "master_volume": 1.0,
        },
        "animation": {
            "auto_zoom_enabled": bool(legacy_render.get("auto_zoom_enabled", True)),
        },
        "logo": {
            "enabled": bool(legacy_render.get("logo_enabled", False)),
            "file_path": legacy_render.get("logo_file_path", ""),
            "position": legacy_render.get("logo_position", "br"),
            "margin_px": int(legacy_render.get("logo_margin_px", 16)),
            "max_width_pct": float(legacy_render.get("logo_max_width_pct", 12.0)),
        },
    }


def load_render_profile(S: type[Settings]) -> dict:
    from app_backend.api.schemas.render_profile import RenderProfile

    raw = S._read_json_blob("render_profile", None)
    if not isinstance(raw, dict) or not raw:
        raw = _migrate_render_profile_from_legacy(S)
    validated = RenderProfile.model_validate(raw)
    return validated.model_dump()


def save_render_profile(S: type[Settings], payload: dict) -> dict:
    from app_backend.api.schemas.render_profile import RenderProfile

    validated = RenderProfile.model_validate(payload or {})
    out = validated.model_dump()
    S._write_json_blob("render_profile", out)
    return out
