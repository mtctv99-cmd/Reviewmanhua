"""TTS (Vbee, TTS tool defaults) settings routes."""

from __future__ import annotations

import logging

from fastapi import APIRouter

from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.settings import (
    SaveRenderToolDefaultsRequest,
    SaveTtsToolDefaultsRequest,
    SaveVbeeTtsRequest,
)
from app_backend.core.settings import Settings

router = APIRouter()
logger = logging.getLogger("MKStudio.SettingsAPI")


@router.get("/vbee-tts", response_model=ApiResponse)
def get_vbee_tts_settings() -> ApiResponse:
    from app_backend.services.vbee_service import get_effective_vbee_tts_url
    cur = Settings.load_vbee_tts()
    return ApiResponse(data={
        "url": get_effective_vbee_tts_url() or cur.get("url") or "",
        "api_key_set": bool((cur.get("api_key") or "").strip()),
        "voices": cur.get("voices") or [],
    })


@router.post("/vbee-tts", response_model=ApiResponse)
def save_vbee_tts_settings(payload: SaveVbeeTtsRequest) -> ApiResponse:
    from app_backend.services.vbee_service import fetch_vbee_voices_from_server, get_effective_vbee_tts_url
    cur = Settings.load_vbee_tts()
    new_url = payload.url or cur.get("url") or ""
    new_api_key = payload.api_key if payload.api_key is not None else (cur.get("api_key") or "")
    voices = []
    if new_url:
        try:
            voices = fetch_vbee_voices_from_server(new_url, new_api_key)
        except Exception as exc:
            raise ValueError(f"Lỗi kết nối đến máy chủ Cloud TTS hoặc API key sai: {exc}")
    Settings.save_vbee_tts(payload.url, payload.api_key, voices=voices, keep_key_if_empty=True)
    cur = Settings.load_vbee_tts()
    return ApiResponse(data={
        "url": get_effective_vbee_tts_url() or cur.get("url") or "",
        "api_key_set": bool((cur.get("api_key") or "").strip()),
        "voices": cur.get("voices") or [],
    })


@router.get("/tts-tool-defaults", response_model=ApiResponse)
def get_tts_tool_defaults() -> ApiResponse:
    return ApiResponse(data=Settings.load_tts_tool_defaults())


@router.post("/tts-tool-defaults", response_model=ApiResponse)
def save_tts_tool_defaults(payload: SaveTtsToolDefaultsRequest) -> ApiResponse:
    current = Settings.load_tts_tool_defaults()
    saved = Settings.save_tts_tool_defaults(
        engine=payload.engine,
        voice_id=payload.voice_id,
        mode=payload.mode,
        ref_audio_path=payload.ref_audio_path if payload.ref_audio_path is not None else str(current.get("ref_audio_path") or ""),
        ref_text=payload.ref_text if payload.ref_text is not None else str(current.get("ref_text") or ""),
        omnivoice_num_step=payload.omnivoice_num_step,
        omnivoice_guidance_scale=payload.omnivoice_guidance_scale,
    )
    return ApiResponse(data=saved)


@router.get("/render-tool-defaults", response_model=ApiResponse)
def get_render_tool_defaults() -> ApiResponse:
    return ApiResponse(data=Settings.load_render_tool_defaults())


@router.post("/render-tool-defaults", response_model=ApiResponse)
def save_render_tool_defaults(payload: SaveRenderToolDefaultsRequest) -> ApiResponse:
    saved = Settings.save_render_tool_defaults(
        logo_enabled=payload.logo_enabled,
        logo_file_path=payload.logo_file_path,
        logo_position=payload.logo_position,
        logo_margin_px=payload.logo_margin_px,
        logo_max_width_pct=payload.logo_max_width_pct,
        frame_silence_seconds=payload.frame_silence_seconds,
        auto_zoom_enabled=payload.auto_zoom_enabled,
    )
    return ApiResponse(data=saved)
