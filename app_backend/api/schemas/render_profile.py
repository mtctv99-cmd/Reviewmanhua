"""RenderProfile: nested schema mo ta toan bo cach dung video.

Phase 1 sang den: tts, audio, animation, background(blur), transition(fade),
logo, output(720p). Cac block phase 2/3 (subtitle, aspect, intro_outro, bgm,
midroll) khai bao san de frontend post duoc, nhung backend chua doc.
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _clamp_float(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _clamp_int(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(value)))


TtsEngineId = Literal["edge", "google", "vbee", "omnivoice"]
BackgroundMode = Literal["blur", "solid", "image"]
TransitionType = Literal["none", "fade", "wipe", "slide", "dissolve"]
LogoPosition = Literal["br", "bl", "tr", "tl"]
ResolutionId = Literal["720p", "1080p"]
AspectRatio = Literal["16:9", "9:16", "1:1"]
QualityPreset = Literal["fast", "balanced", "high"]
FpsValue = Literal[24, 25, 30, 60]


class RenderProfileTtsBlock(BaseModel):
    """TTS settings (gop tu TtsModal cu; bo field ``mode`` -- render luon per_frame)."""

    model_config = ConfigDict(extra="allow")

    engine: TtsEngineId = "omnivoice"
    voice_id: str = ""
    ref_audio_path: str = ""
    ref_text: str = ""
    omnivoice_num_step: Optional[int] = None
    omnivoice_guidance_scale: Optional[float] = None


class RenderProfileAudioBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    frame_silence_seconds: float = 0.35
    master_volume: float = 1.0

    @field_validator("frame_silence_seconds", mode="before")
    @classmethod
    def _clamp_silence(cls, v):
        try:
            return _clamp_float(v, 0.0, 3.0)
        except (TypeError, ValueError):
            return 0.35

    @field_validator("master_volume", mode="before")
    @classmethod
    def _clamp_volume(cls, v):
        try:
            return _clamp_float(v, 0.0, 1.5)
        except (TypeError, ValueError):
            return 1.0


class RenderProfileAnimationBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    auto_zoom_enabled: bool = True
    zoom_delta_max: float = 0.2
    zoom_speed: float = 1.0

    @field_validator("zoom_delta_max", mode="before")
    @classmethod
    def _clamp_delta(cls, v):
        try:
            return _clamp_float(v, 0.0, 0.5)
        except (TypeError, ValueError):
            return 0.08

    @field_validator("zoom_speed", mode="before")
    @classmethod
    def _clamp_speed(cls, v):
        try:
            return _clamp_float(v, 0.5, 2.0)
        except (TypeError, ValueError):
            return 1.0


class RenderProfileBackgroundBlock(BaseModel):
    """Phase 1: chi ``blur`` duoc su dung; ``solid``/``image`` de phase 2."""

    model_config = ConfigDict(extra="allow")

    mode: BackgroundMode = "blur"
    blur_luma: int = 20
    blur_chroma: int = 4
    color: str = "#000000"
    image_path: str = ""

    @field_validator("blur_luma", mode="before")
    @classmethod
    def _clamp_luma(cls, v):
        try:
            return _clamp_int(v, 0, 60)
        except (TypeError, ValueError):
            return 20

    @field_validator("blur_chroma", mode="before")
    @classmethod
    def _clamp_chroma(cls, v):
        try:
            return _clamp_int(v, 0, 20)
        except (TypeError, ValueError):
            return 4


class RenderProfileTransitionBlock(BaseModel):
    """Phase 1: chi ``fade`` duoc implement. ``wipe/slide/dissolve`` de phase 2."""

    model_config = ConfigDict(extra="allow")

    type: TransitionType = "fade"
    duration: float = 0.45

    @field_validator("duration", mode="before")
    @classmethod
    def _clamp_dur(cls, v):
        try:
            return _clamp_float(v, 0.0, 1.0)
        except (TypeError, ValueError):
            return 0.45


class RenderProfileLogoBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool = False
    file_path: str = ""
    position: LogoPosition = "br"
    margin_px: int = 16
    max_width_pct: float = 12.0

    @field_validator("margin_px", mode="before")
    @classmethod
    def _clamp_margin(cls, v):
        try:
            return _clamp_int(v, 0, 200)
        except (TypeError, ValueError):
            return 16

    @field_validator("max_width_pct", mode="before")
    @classmethod
    def _clamp_pct(cls, v):
        try:
            return _clamp_float(v, 5.0, 45.0)
        except (TypeError, ValueError):
            return 12.0


class RenderProfileOutputBlock(BaseModel):
    """Phase 1: ``720p``. ``1080p`` de phase 2."""

    model_config = ConfigDict(extra="allow")

    resolution: ResolutionId = "720p"
    fps: FpsValue = 30
    quality_preset: QualityPreset = "balanced"


class RenderProfileSubtitleBlock(BaseModel):
    """Phase 2 -- backend chua doc."""

    model_config = ConfigDict(extra="allow")

    enabled: bool = False
    font: str = ""
    size: int = 36
    color: str = "#FFFFFF"
    stroke: bool = True
    position: Literal["top", "bottom"] = "bottom"


class RenderProfileAspectBlock(BaseModel):
    """Phase 2 -- backend chua doc, mac dinh ``16:9``."""

    model_config = ConfigDict(extra="allow")

    ratio: AspectRatio = "16:9"


class RenderProfileIntroOutroBlock(BaseModel):
    """Phase 3 -- backend chua doc."""

    model_config = ConfigDict(extra="allow")

    intro_path: str = ""
    outro_path: str = ""


class RenderProfileBgmBlock(BaseModel):
    """Phase 3 -- backend chua doc."""

    model_config = ConfigDict(extra="allow")

    file_path: str = ""
    volume: float = 0.3
    ducking: bool = True


class RenderProfileMidrollItem(BaseModel):
    """Phase 3 -- backend chua doc."""

    model_config = ConfigDict(extra="allow")

    after_frame: int = 0
    type: str = "logo_bumper"
    file_path: str = ""
    duration: float = 3.0


class RenderProfilePlaybackBlock(BaseModel):
    """Toc do phat video final."""

    model_config = ConfigDict(extra="allow")

    speed: float = 1.0

    @field_validator("speed", mode="before")
    @classmethod
    def _clamp_speed(cls, v):
        try:
            return _clamp_float(v, 0.5, 2.0)
        except (TypeError, ValueError):
            return 1.0


class RenderProfile(BaseModel):
    """Toan bo cau hinh render. Phase 1 doc tts/audio/animation/background.blur/
    transition.fade/logo/output.720p; phan con lai de forward-compat."""

    model_config = ConfigDict(extra="allow")

    tts: RenderProfileTtsBlock = Field(default_factory=RenderProfileTtsBlock)
    audio: RenderProfileAudioBlock = Field(default_factory=RenderProfileAudioBlock)
    animation: RenderProfileAnimationBlock = Field(default_factory=RenderProfileAnimationBlock)
    background: RenderProfileBackgroundBlock = Field(default_factory=RenderProfileBackgroundBlock)
    transition: RenderProfileTransitionBlock = Field(default_factory=RenderProfileTransitionBlock)
    logo: RenderProfileLogoBlock = Field(default_factory=RenderProfileLogoBlock)
    output: RenderProfileOutputBlock = Field(default_factory=RenderProfileOutputBlock)
    subtitle: RenderProfileSubtitleBlock = Field(default_factory=RenderProfileSubtitleBlock)
    aspect: RenderProfileAspectBlock = Field(default_factory=RenderProfileAspectBlock)
    intro_outro: RenderProfileIntroOutroBlock = Field(default_factory=RenderProfileIntroOutroBlock)
    bgm: RenderProfileBgmBlock = Field(default_factory=RenderProfileBgmBlock)
    midroll: List[RenderProfileMidrollItem] = Field(default_factory=list)
    playback: RenderProfilePlaybackBlock = Field(default_factory=RenderProfilePlaybackBlock)
    draft_mode: bool = False
