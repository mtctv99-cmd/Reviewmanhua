"""GPU Probe for OpenGL & HW Encoders."""

import logging
from enum import IntEnum
from typing import NamedTuple, Optional

from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin, video_encoder_args

logger = logging.getLogger(__name__)


class GPUTier(IntEnum):
    TIER_1 = 1  # OpenGL + HW Encoder
    TIER_2 = 2  # OpenGL + CPU Encoder
    TIER_3 = 3  # FFmpeg HW Encoder
    TIER_4 = 4  # FFmpeg CPU Encoder


class GPUCapabilities(NamedTuple):
    tier: GPUTier
    has_opengl: bool
    hw_encoder: Optional[str]
    encoder_args: list[str]


def _probe_opengl() -> bool:
    """Probe modernGL / OpenGL context safely without crashing."""
    try:
        import moderngl  # type: ignore

        ctx = moderngl.create_standalone_context()
        ctx.release()
        return True
    except Exception as err:
        logger.warning(f"OpenGL context creation failed: {err}")
        return False


def probe_gpu_capabilities() -> GPUCapabilities:
    """Probe OpenGL and HW Encoders, return GPUCapabilities with Tier."""
    has_gl = _probe_opengl()

    hw_enc = None
    enc_args: list[str] = []

    try:
        ff_bin = resolve_ffmpeg_bin()
        hw_enc, enc_args = video_encoder_args(ff_bin)
    except Exception as err:
        logger.warning(f"FFmpeg encoder probe failed: {err}")

    is_hw = hw_enc is not None and hw_enc != "libx264"

    if has_gl and is_hw:
        tier = GPUTier.TIER_1
    elif has_gl:
        tier = GPUTier.TIER_2
    elif is_hw:
        tier = GPUTier.TIER_3
    else:
        tier = GPUTier.TIER_4

    return GPUCapabilities(
        tier=tier,
        has_opengl=has_gl,
        hw_encoder=hw_enc,
        encoder_args=enc_args,
    )
