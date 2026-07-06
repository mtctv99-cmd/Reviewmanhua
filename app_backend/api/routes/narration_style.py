"""Narration style / genre settings routes."""

from __future__ import annotations

from fastapi import APIRouter

from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.settings import SaveNarrationStyleRequest
from app_backend.core.settings import Settings

router = APIRouter()

_ALLOWED_NARRATOR_STYLES = (
    "", "cinematic_dark", "dramatic_recap", "cold_observer", "epic_battle",
)
_ALLOWED_GENRES = (
    "", "action", "drama", "comedy", "horror", "slice_of_life", "battle", "psychological",
)
_ALLOWED_NARRATION_MODES = ("scene_beat", "per_frame")


def _read_full_settings_dict() -> dict:
    return dict(Settings._load_json_settings() or {})


def _write_full_settings_dict(data: dict) -> None:
    Settings._save_json_settings(data)


def _read_narration_engine_block() -> dict:
    block = _read_full_settings_dict().get("narration_engine")
    return block if isinstance(block, dict) else {}


@router.get("/narration-style", response_model=ApiResponse)
def get_narration_style() -> ApiResponse:
    block = _read_narration_engine_block()
    return ApiResponse(data={
        "narrator_style": str(block.get("narrator_style") or ""),
        "genre": str(block.get("genre") or ""),
        "narration_mode": str(block.get("narration_mode") or "scene_beat"),
        "critic_enabled": bool(block.get("critic_enabled", True)),
        "allowed_narrator_styles": list(_ALLOWED_NARRATOR_STYLES),
        "allowed_genres": list(_ALLOWED_GENRES),
        "allowed_narration_modes": list(_ALLOWED_NARRATION_MODES),
    })


@router.post("/narration-style", response_model=ApiResponse)
def save_narration_style(payload: SaveNarrationStyleRequest) -> ApiResponse:
    style = (payload.narrator_style or "").strip()
    genre = (payload.genre or "").strip()
    mode = (payload.narration_mode or "scene_beat").strip() or "scene_beat"
    if style not in _ALLOWED_NARRATOR_STYLES:
        raise ValueError(f"narrator_style không hợp lệ: {style!r}. Phải thuộc {_ALLOWED_NARRATOR_STYLES}.")
    if genre not in _ALLOWED_GENRES:
        raise ValueError(f"genre không hợp lệ: {genre!r}. Phải thuộc {_ALLOWED_GENRES}.")
    if mode not in _ALLOWED_NARRATION_MODES:
        raise ValueError(f"narration_mode không hợp lệ: {mode!r}. Phải thuộc {_ALLOWED_NARRATION_MODES}.")
    full = _read_full_settings_dict()
    block = full.get("narration_engine")
    if not isinstance(block, dict):
        block = {}
    block["narrator_style"] = style
    block["genre"] = genre
    block["narration_mode"] = mode
    block["critic_enabled"] = bool(payload.critic_enabled)
    full["narration_engine"] = block
    _write_full_settings_dict(full)
    return ApiResponse(data={
        "narrator_style": style,
        "genre": genre,
        "narration_mode": mode,
        "critic_enabled": bool(payload.critic_enabled),
    })
