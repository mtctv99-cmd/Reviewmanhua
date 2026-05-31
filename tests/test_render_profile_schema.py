"""Schema RenderProfile: defaults, clamp, forward-compat."""

import pytest
from pydantic import ValidationError

from app_backend.api.schemas.render_profile import (
    RenderProfile,
    RenderProfileAudioBlock,
    RenderProfileLogoBlock,
    RenderProfileOutputBlock,
    RenderProfileTtsBlock,
)


def test_render_profile_defaults_round_trip():
    profile = RenderProfile()
    dumped = profile.model_dump()
    assert dumped["tts"]["engine"] == "omnivoice"
    assert dumped["tts"]["voice_id"] == ""
    assert dumped["audio"]["frame_silence_seconds"] == 0.35
    assert dumped["audio"]["master_volume"] == 1.0
    assert dumped["animation"]["auto_zoom_enabled"] is True
    assert dumped["background"]["mode"] == "blur"
    assert dumped["transition"]["type"] == "fade"
    assert dumped["logo"]["enabled"] is False
    assert dumped["output"]["resolution"] == "720p"
    assert dumped["aspect"]["ratio"] == "16:9"


def test_render_profile_extra_field_kept_for_forward_compat():
    profile = RenderProfile.model_validate({"output": {"resolution": "720p", "future_field": 42}})
    assert profile.output.model_dump()["future_field"] == 42


def test_render_profile_audio_clamps_silence():
    block = RenderProfileAudioBlock.model_validate({"frame_silence_seconds": 99.0})
    assert block.frame_silence_seconds == 3.0
    block_low = RenderProfileAudioBlock.model_validate({"frame_silence_seconds": -0.5})
    assert block_low.frame_silence_seconds == 0.0


def test_render_profile_audio_clamps_master_volume():
    block = RenderProfileAudioBlock.model_validate({"master_volume": 9.0})
    assert block.master_volume == 1.5
    block_low = RenderProfileAudioBlock.model_validate({"master_volume": -1.0})
    assert block_low.master_volume == 0.0


def test_render_profile_logo_clamps_pct_and_margin():
    block = RenderProfileLogoBlock.model_validate(
        {"enabled": True, "file_path": "x.png", "max_width_pct": 99.0, "margin_px": 9999}
    )
    assert block.max_width_pct == 45.0
    assert block.margin_px == 200


def test_render_profile_output_rejects_unknown_resolution():
    with pytest.raises(ValidationError):
        RenderProfileOutputBlock.model_validate({"resolution": "4k"})


def test_render_profile_tts_engine_rejects_unknown():
    with pytest.raises(ValidationError):
        RenderProfileTtsBlock.model_validate({"engine": "garbage"})
