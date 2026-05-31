# Render Redesign — Plan A: Backend Render Profile + API + Service Refactor

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire một `RenderProfile` thống nhất (TTS + render) lên backend: schema pydantic mới, endpoint `/render/profile` (GET + POST), `RenderVideoService.run(profile=...)` resolve profile một lần, jobs `/pipeline/render-video` và `/pipeline/render-full` nhận `profile` ephemeral trong body. Giữ alias đọc/ghi `/settings/render-tool-defaults` + `/settings/tts-tool-defaults` (legacy) để frontend chưa đổi không gãy.

**Architecture:**
- `Settings.load_render_profile()` đọc key mới `render_profile`; nếu thiếu, migrate mềm từ `render_tool_defaults` + `tts_tool_defaults` (KHÔNG xóa key cũ — giữ song song để alias còn hoạt động).
- `RenderVideoService.run(profile=None)` ưu tiên profile body, fallback global; truyền profile xuống `_ffmpeg_stages` thay vì gọi `Settings.load_*` rời rạc.
- Job manager nhận profile (optional) qua payload, route truyền xuống.

**Tech Stack:** FastAPI · pydantic v2 · pytest. Không thêm dependency.

**Spec nguồn:** `docs/superpowers/specs/2026-05-30-render-redesign-design.md` mục "Backend: schema, API, service refactor" + "Phân kỳ phase" (Phase 1 only — filter mới phase 2/3 KHÔNG nằm trong plan này).

**Phạm vi không làm trong plan này:**
- Frontend modal mới, dọn TtsModal, đổi nút "ngoài" — thuộc Plan B.
- Filter ffmpeg mới (aspect 9:16/1:1, subtitle drawtext, transition wipe/slide, bg solid/image, intro/outro/BGM/midroll) — kế hoạch riêng phase 2/3.
- Xóa `tts_tool_defaults` / `render_tool_defaults` legacy — giữ song song như alias.

---

## File Structure

### Tạo mới
- `app_backend/api/schemas/render_profile.py` — `RenderProfile` + sub-schemas (TTS, audio, animation, background, transition, logo, output, subtitle, aspect, intro_outro, bgm, midroll). Tất cả `extra="allow"` cho forward-compat.
- `app_backend/api/routes/render.py` — router `prefix="/render"`, endpoint `GET /profile` và `POST /profile`.
- `tests/test_render_profile_schema.py` — validate clamp/default sub-schema.
- `tests/test_render_profile_settings.py` — load/save + migration mềm từ key cũ.
- `tests/test_render_profile_route.py` — GET/POST `/render/profile`.
- `tests/test_render_video_service_profile.py` — `run(profile=...)` resolve đúng đường, ephemeral không ghi đĩa.
- `tests/test_pipeline_render_routes_profile.py` — body `profile` cho `/pipeline/render-video` và `/pipeline/render-full`.

### Sửa
- `app_backend/core/settings.py` — thêm `_default_render_profile()`, `load_render_profile()`, `save_render_profile()`, `_migrate_render_profile_from_legacy()`.
- `app_backend/services/render_video_service.py` — `run(profile=...)`, `_ffmpeg_stages(..., profile)`, đọc field từ profile thay vì gọi `Settings.load_*`.
- `app_backend/jobs/manager.py` — `enqueue_render_video(profile=None)`, `enqueue_render_full(force_text, start_frame_index, profile=None)`, runners truyền xuống service.
- `app_backend/api/routes/pipeline.py` — `render-video` thêm body optional, `render-full` payload thêm `profile`.
- `app_backend/api/schemas/projects.py` — `PipelineRenderFullRequest` thêm `profile: RenderProfile | None`; thêm `PipelineRenderVideoRequest` mới.
- `app_backend/main.py` (hoặc nơi đăng ký router) — include router `render`.

### Không sửa trong plan này
- `app_backend/api/routes/settings.py` — alias `tts-tool-defaults` + `render-tool-defaults` giữ nguyên để frontend cũ chưa cần đổi vẫn hoạt động.

---

## Tham chiếu mã hiện tại (để tasks bám đúng)

- `app_backend/services/render_video_service.py:521-879` — class `RenderVideoService`. `_ffmpeg_stages` line 555 gọi `Settings.load_render_tool_defaults()` ở 569. `run()` line 742 gọi `Settings.load_tts_tool_defaults()` ở 786.
- `app_backend/core/settings.py:640-813` — `_default_tts_tool_defaults`, `load/save_tts_tool_defaults`, `_default_render_tool_defaults`, `load/save_render_tool_defaults`. Dùng làm khuôn cho `_default_render_profile`/load/save mới.
- `app_backend/api/routes/pipeline.py:110-127` — `render-video` (no body) và `render-full` (`PipelineRenderFullRequest`).
- `app_backend/api/schemas/projects.py:78-80` — `PipelineRenderFullRequest`.
- `app_backend/api/schemas/settings.py:102-124` — `SaveTtsToolDefaultsRequest`, `SaveRenderToolDefaultsRequest` (giữ nguyên — alias dùng).
- `app_backend/jobs/manager.py:169-193, 476-503` — `enqueue_render_video()`, `enqueue_render_full()`, `_run_render_video`, `_run_render_full`.
- `tests/test_settings_module.py:36-61` — pattern test roundtrip + isolated `_json_file`.
- `tests/test_render_video_service.py` — pattern unit test cho helper thuần (`_xfade_offsets`, `_contain_fit_dimensions`, …).

---

## Task 1: RenderProfile pydantic schema

**Files:**
- Create: `app_backend/api/schemas/render_profile.py`
- Test: `tests/test_render_profile_schema.py`

- [ ] **Step 1: Viết test default + clamp cho sub-schemas**

`tests/test_render_profile_schema.py`:
```python
"""Schema RenderProfile: defaults, clamp, forward-compat."""

import pytest
from pydantic import ValidationError

from app_backend.api.schemas.render_profile import (
    RenderProfile,
    RenderProfileTtsBlock,
    RenderProfileAudioBlock,
    RenderProfileLogoBlock,
    RenderProfileOutputBlock,
)


def test_render_profile_defaults_round_trip():
    profile = RenderProfile()
    dumped = profile.model_dump()
    assert dumped["tts"]["engine"] == "edge"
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
    profile = RenderProfile.model_validate(
        {"output": {"resolution": "720p", "future_field": 42}}
    )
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
```

- [ ] **Step 2: Chạy test xác nhận FAIL**

Run: `python -m pytest tests/test_render_profile_schema.py -v`
Expected: ImportError vì module chưa có.

- [ ] **Step 3: Viết schema tối thiểu để test pass**

`app_backend/api/schemas/render_profile.py`:
```python
"""RenderProfile: nested schema mô tả toàn bộ cách dựng video.

Phase 1 sáng đèn: tts, audio, animation, background(blur), transition(fade),
logo, output(720p). Các block phase 2/3 (subtitle, aspect, intro_outro, bgm,
midroll) khai báo sẵn để frontend post được, nhưng backend chưa đọc.
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _clamp_float(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _clamp_int(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(value)))


TtsEngineId = Literal["edge", "google", "vbee", "f5_vivoice", "omnivoice"]
BackgroundMode = Literal["blur", "solid", "image"]
TransitionType = Literal["none", "fade", "wipe", "slide", "dissolve"]
LogoPosition = Literal["br", "bl", "tr", "tl"]
ResolutionId = Literal["720p", "1080p"]
AspectRatio = Literal["16:9", "9:16", "1:1"]
QualityPreset = Literal["fast", "balanced", "high"]
FpsValue = Literal[30, 60]


class RenderProfileTtsBlock(BaseModel):
    """TTS settings (gộp từ TtsModal cũ; bỏ field ``mode`` — render luôn per_frame)."""

    model_config = ConfigDict(extra="allow")

    engine: TtsEngineId = "edge"
    voice_id: str = ""
    f5_model_dir: str = ""
    f5_ref_audio_path: str = ""
    f5_ref_text: str = ""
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
    def _clamp_master(cls, v):
        try:
            return _clamp_float(v, 0.0, 1.5)
        except (TypeError, ValueError):
            return 1.0


class RenderProfileAnimationBlock(BaseModel):
    model_config = ConfigDict(extra="allow")

    auto_zoom_enabled: bool = True
    zoom_delta_max: float = 0.18
    zoom_speed: float = 0.015

    @field_validator("zoom_delta_max", mode="before")
    @classmethod
    def _clamp_delta(cls, v):
        try:
            return _clamp_float(v, 0.0, 0.30)
        except (TypeError, ValueError):
            return 0.18

    @field_validator("zoom_speed", mode="before")
    @classmethod
    def _clamp_speed(cls, v):
        try:
            return _clamp_float(v, 0.0, 0.10)
        except (TypeError, ValueError):
            return 0.015


class RenderProfileBackgroundBlock(BaseModel):
    """Phase 1: chỉ ``blur`` được implement. ``solid`` + ``image`` để phase 2."""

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
    """Phase 1: chỉ ``fade`` được implement. ``wipe/slide/dissolve`` để phase 2."""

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
    """Phase 1: ``720p``. ``1080p`` để phase 2."""

    model_config = ConfigDict(extra="allow")

    resolution: ResolutionId = "720p"
    fps: FpsValue = 30
    quality_preset: QualityPreset = "balanced"


class RenderProfileSubtitleBlock(BaseModel):
    """Phase 2 — backend chưa đọc."""

    model_config = ConfigDict(extra="allow")

    enabled: bool = False
    font: str = ""
    size: int = 36
    color: str = "#FFFFFF"
    stroke: bool = True
    position: str = "bottom"


class RenderProfileAspectBlock(BaseModel):
    """Phase 2 — backend chưa đọc, mặc định ``16:9``."""

    model_config = ConfigDict(extra="allow")

    ratio: AspectRatio = "16:9"


class RenderProfileIntroOutroBlock(BaseModel):
    """Phase 3 — backend chưa đọc."""

    model_config = ConfigDict(extra="allow")

    intro_path: str = ""
    outro_path: str = ""


class RenderProfileBgmBlock(BaseModel):
    """Phase 3 — backend chưa đọc."""

    model_config = ConfigDict(extra="allow")

    file_path: str = ""
    volume: float = 0.3
    ducking: bool = True


class RenderProfileMidrollItem(BaseModel):
    """Phase 3 — backend chưa đọc."""

    model_config = ConfigDict(extra="allow")

    after_frame: int = 0
    type: str = "logo_bumper"
    file_path: str = ""
    duration: float = 3.0


class RenderProfile(BaseModel):
    """Toàn bộ cấu hình render. Phase 1 đọc tts/audio/animation/background.blur/
    transition.fade/logo/output.720p; phần còn lại để forward-compat."""

    model_config = ConfigDict(extra="allow")

    tts: RenderProfileTtsBlock = Field(default_factory=RenderProfileTtsBlock)
    audio: RenderProfileAudioBlock = Field(default_factory=RenderProfileAudioBlock)
    animation: RenderProfileAnimationBlock = Field(
        default_factory=RenderProfileAnimationBlock
    )
    background: RenderProfileBackgroundBlock = Field(
        default_factory=RenderProfileBackgroundBlock
    )
    transition: RenderProfileTransitionBlock = Field(
        default_factory=RenderProfileTransitionBlock
    )
    logo: RenderProfileLogoBlock = Field(default_factory=RenderProfileLogoBlock)
    output: RenderProfileOutputBlock = Field(default_factory=RenderProfileOutputBlock)
    subtitle: RenderProfileSubtitleBlock = Field(
        default_factory=RenderProfileSubtitleBlock
    )
    aspect: RenderProfileAspectBlock = Field(default_factory=RenderProfileAspectBlock)
    intro_outro: RenderProfileIntroOutroBlock = Field(
        default_factory=RenderProfileIntroOutroBlock
    )
    bgm: RenderProfileBgmBlock = Field(default_factory=RenderProfileBgmBlock)
    midroll: List[RenderProfileMidrollItem] = Field(default_factory=list)
```

- [ ] **Step 4: Chạy test xác nhận PASS**

Run: `python -m pytest tests/test_render_profile_schema.py -v`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add app_backend/api/schemas/render_profile.py tests/test_render_profile_schema.py
git commit -m "feat(render): RenderProfile pydantic schema (phase 1 fields + forward-compat blocks)"
```

---

## Task 2: Settings.load_render_profile / save_render_profile + migration mềm

**Files:**
- Modify: `app_backend/core/settings.py` (thêm method, không xóa method cũ)
- Test: `tests/test_render_profile_settings.py`

- [ ] **Step 1: Viết test load/save + migration**

`tests/test_render_profile_settings.py`:
```python
"""load_render_profile / save_render_profile + migration mềm từ key cũ."""

import pytest

from app_backend.core.settings import Settings


@pytest.fixture(autouse=True)
def isolated_settings_file(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(Settings, "_json_file", str(settings_path))
    yield
    monkeypatch.setattr(Settings, "_json_file", None)


def test_render_profile_default_when_missing():
    profile = Settings.load_render_profile()
    assert profile["tts"]["engine"] == "edge"
    assert profile["audio"]["frame_silence_seconds"] == 0.35
    assert profile["logo"]["enabled"] is False
    assert profile["background"]["mode"] == "blur"
    assert profile["output"]["resolution"] == "720p"


def test_render_profile_save_round_trip():
    saved = Settings.save_render_profile(
        {
            "tts": {"engine": "vbee", "voice_id": "ngoc-huyen-id"},
            "audio": {"frame_silence_seconds": 0.6, "master_volume": 1.2},
            "logo": {"enabled": True, "file_path": "x.png"},
        }
    )
    assert saved["tts"]["engine"] == "vbee"
    assert saved["audio"]["frame_silence_seconds"] == 0.6
    assert saved["logo"]["enabled"] is True

    reloaded = Settings.load_render_profile()
    assert reloaded["tts"]["voice_id"] == "ngoc-huyen-id"
    assert reloaded["logo"]["file_path"] == "x.png"


def test_render_profile_save_clamps_invalid_values():
    saved = Settings.save_render_profile(
        {
            "audio": {"frame_silence_seconds": 99.0, "master_volume": -3.0},
            "logo": {"max_width_pct": 99.0, "margin_px": 9999},
        }
    )
    assert saved["audio"]["frame_silence_seconds"] == 3.0
    assert saved["audio"]["master_volume"] == 0.0
    assert saved["logo"]["max_width_pct"] == 45.0
    assert saved["logo"]["margin_px"] == 200


def test_render_profile_migrates_from_legacy_keys_when_profile_absent():
    # Seed legacy keys nhưng KHÔNG có render_profile.
    Settings.save_tts_tool_defaults(engine="vbee", voice_id="legacy-vbee", mode="per_frame")
    Settings.save_render_tool_defaults(
        logo_enabled=True,
        logo_file_path="legacy_logo.png",
        logo_position="tl",
        logo_margin_px=24,
        logo_max_width_pct=20.0,
        frame_silence_seconds=0.7,
        auto_zoom_enabled=False,
    )

    profile = Settings.load_render_profile()
    assert profile["tts"]["engine"] == "vbee"
    assert profile["tts"]["voice_id"] == "legacy-vbee"
    assert profile["audio"]["frame_silence_seconds"] == 0.7
    assert profile["animation"]["auto_zoom_enabled"] is False
    assert profile["logo"]["enabled"] is True
    assert profile["logo"]["file_path"] == "legacy_logo.png"
    assert profile["logo"]["position"] == "tl"
    assert profile["logo"]["margin_px"] == 24
    assert profile["logo"]["max_width_pct"] == 20.0


def test_render_profile_does_not_overwrite_existing_profile_with_legacy():
    Settings.save_render_profile({"tts": {"engine": "google", "voice_id": "g-vi"}})
    # Legacy ghi sau, profile đã có → không bị migrate đè.
    Settings.save_tts_tool_defaults(engine="vbee", voice_id="legacy", mode="per_frame")

    profile = Settings.load_render_profile()
    assert profile["tts"]["engine"] == "google"
    assert profile["tts"]["voice_id"] == "g-vi"
```

- [ ] **Step 2: Chạy test xác nhận FAIL**

Run: `python -m pytest tests/test_render_profile_settings.py -v`
Expected: AttributeError `load_render_profile` không tồn tại.

- [ ] **Step 3: Implement load/save/migrate trong `app_backend/core/settings.py`**

Thêm vào class `Settings` (sau khối `save_render_tool_defaults` ở line ~813):

```python
    @staticmethod
    def _default_render_profile() -> dict:
        from app_backend.api.schemas.render_profile import RenderProfile

        return RenderProfile().model_dump()

    @staticmethod
    def _migrate_render_profile_from_legacy() -> dict:
        """Map render_tool_defaults + tts_tool_defaults cũ vào RenderProfile mới.

        Chỉ chạy khi key ``render_profile`` trống. KHÔNG xóa key cũ vì
        ``/settings/render-tool-defaults`` và ``/settings/tts-tool-defaults`` vẫn
        là alias đọc/ghi tương thích cho frontend chưa đổi sang ``/render/profile``.
        """
        legacy_tts = Settings.load_tts_tool_defaults()
        legacy_render = Settings.load_render_tool_defaults()
        return {
            "tts": {
                "engine": legacy_tts.get("engine", "edge"),
                "voice_id": legacy_tts.get("voice_id", ""),
                "f5_model_dir": legacy_tts.get("f5_model_dir", ""),
                "f5_ref_audio_path": legacy_tts.get("f5_ref_audio_path", ""),
                "f5_ref_text": legacy_tts.get("f5_ref_text", ""),
                "omnivoice_num_step": legacy_tts.get("omnivoice_num_step"),
                "omnivoice_guidance_scale": legacy_tts.get("omnivoice_guidance_scale"),
            },
            "audio": {
                "frame_silence_seconds": float(
                    legacy_render.get("frame_silence_seconds", 0.35)
                ),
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

    @staticmethod
    def load_render_profile() -> dict:
        from app_backend.api.schemas.render_profile import RenderProfile

        raw = Settings._read_json_blob("render_profile", None)
        if not isinstance(raw, dict) or not raw:
            raw = Settings._migrate_render_profile_from_legacy()
        # Validate + clamp + fill defaults qua schema (mọi field thiếu được điền).
        validated = RenderProfile.model_validate(raw)
        return validated.model_dump()

    @staticmethod
    def save_render_profile(payload: dict) -> dict:
        """Save profile (đã validate). Trả về profile đã clamp/normalize."""
        from app_backend.api.schemas.render_profile import RenderProfile

        validated = RenderProfile.model_validate(payload or {})
        out = validated.model_dump()
        Settings._write_json_blob("render_profile", out)
        return out
```

- [ ] **Step 4: Chạy test xác nhận PASS**

Run: `python -m pytest tests/test_render_profile_settings.py -v`
Expected: 5 passed.

- [ ] **Step 5: Chạy lại test settings cũ kiểm tra không vỡ**

Run: `python -m pytest tests/test_settings_module.py -v`
Expected: tất cả test cũ vẫn pass (không sửa logic legacy).

- [ ] **Step 6: Commit**

```bash
git add app_backend/core/settings.py tests/test_render_profile_settings.py
git commit -m "feat(render): Settings.load_render_profile + soft migration from legacy keys"
```

---

## Task 3: Route GET/POST /render/profile

**Files:**
- Create: `app_backend/api/routes/render.py`
- Modify: nơi đăng ký router (xem Step 4 để tìm).
- Test: `tests/test_render_profile_route.py`

- [ ] **Step 1: Viết test endpoint**

`tests/test_render_profile_route.py`:
```python
"""GET /render/profile + POST /render/profile."""

import pytest
from fastapi.testclient import TestClient

from app_backend.core.settings import Settings
from app_backend.main import app


@pytest.fixture(autouse=True)
def isolated_settings_file(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(Settings, "_json_file", str(settings_path))
    yield
    monkeypatch.setattr(Settings, "_json_file", None)


@pytest.fixture
def client():
    return TestClient(app)


def test_get_render_profile_returns_defaults(client):
    response = client.get("/render/profile")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    profile = body["data"]["profile"]
    assert profile["tts"]["engine"] == "edge"
    assert profile["output"]["resolution"] == "720p"
    # Options phải có (voices, fonts) — phase 1 ít nhất voices từ /tts/options.
    assert "voices_by_engine" in body["data"]["options"]


def test_post_render_profile_persists(client):
    response = client.post(
        "/render/profile",
        json={
            "tts": {"engine": "google", "voice_id": "vi-VN-Wavenet-A"},
            "logo": {"enabled": True, "file_path": "x.png"},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["data"]["tts"]["engine"] == "google"
    assert body["data"]["logo"]["enabled"] is True

    follow = client.get("/render/profile")
    assert follow.json()["data"]["profile"]["tts"]["engine"] == "google"


def test_post_render_profile_clamps_invalid(client):
    response = client.post(
        "/render/profile",
        json={"audio": {"frame_silence_seconds": 99.0}},
    )
    assert response.status_code == 200
    assert response.json()["data"]["audio"]["frame_silence_seconds"] == 3.0
```

- [ ] **Step 2: Chạy test xác nhận FAIL**

Run: `python -m pytest tests/test_render_profile_route.py -v`
Expected: 404 Not Found cho `/render/profile`.

- [ ] **Step 3: Tạo route**

`app_backend/api/routes/render.py`:
```python
"""Endpoint cho RenderProfile thống nhất.

GET trả profile global (đã migrate nếu thiếu) + danh sách option để UI dựng dropdown.
POST lưu profile global mới (validate + clamp qua schema).
"""

from fastapi import APIRouter

from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.render_profile import RenderProfile
from app_backend.core.settings import Settings
from app_backend.services.tts_service import TtsService

router = APIRouter(prefix="/render", tags=["render"])


def _load_render_options() -> dict:
    """Tập hợp option để UI dựng dropdown.

    Phase 1 lấy danh sách giọng TTS từ TtsService — cùng nguồn với
    ``/tts/options`` để frontend không phải gọi 2 lần.
    """
    tts_options = TtsService.list_voice_options()
    return {
        "engines": tts_options.get("engines", []),
        "voices_by_engine": tts_options.get("voices_by_engine", {}),
    }


@router.get("/profile", response_model=ApiResponse)
def get_render_profile() -> ApiResponse:
    profile = Settings.load_render_profile()
    return ApiResponse(data={"profile": profile, "options": _load_render_options()})


@router.post("/profile", response_model=ApiResponse)
def save_render_profile(payload: RenderProfile) -> ApiResponse:
    saved = Settings.save_render_profile(payload.model_dump())
    return ApiResponse(data=saved)
```

> **Lưu ý cho dev:** Verify `TtsService.list_voice_options()` thực sự là entry point dùng cho `/tts/options`. Nếu không tồn tại, dùng cùng lời gọi mà route `/tts/options` đang dùng (`grep -n "tts/options" app_backend/api/routes/tts.py` rồi tái dùng helper). Nếu không có helper static, import trực tiếp dữ liệu seed của route đó.

- [ ] **Step 4: Đăng ký router trong app**

Tìm nơi include router cũ:

Run: `grep -n "include_router" app_backend/main.py`
Expected: list các `include_router(...)`.

Thêm dòng tương ứng (đặt cùng nhóm với `pipeline`/`settings`):
```python
from app_backend.api.routes.render import router as render_router
...
app.include_router(render_router)
```

- [ ] **Step 5: Chạy test xác nhận PASS**

Run: `python -m pytest tests/test_render_profile_route.py -v`
Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
git add app_backend/api/routes/render.py app_backend/main.py tests/test_render_profile_route.py
git commit -m "feat(render): GET/POST /render/profile (global default + options)"
```

---

## Task 4: PipelineRenderVideoRequest + RenderFull body chấp nhận profile

**Files:**
- Modify: `app_backend/api/schemas/projects.py`
- Test: `tests/test_pipeline_render_routes_profile.py` (chỉ phần schema validation; full integration ở Task 6)

- [ ] **Step 1: Viết test schema**

`tests/test_pipeline_render_routes_profile.py`:
```python
"""Schema body cho /pipeline/render-video và /pipeline/render-full chấp nhận profile."""

from app_backend.api.schemas.projects import (
    PipelineRenderFullRequest,
    PipelineRenderVideoRequest,
)


def test_render_video_request_accepts_empty_body():
    req = PipelineRenderVideoRequest()
    assert req.profile is None


def test_render_video_request_accepts_profile():
    req = PipelineRenderVideoRequest.model_validate(
        {"profile": {"tts": {"engine": "google", "voice_id": "v"}}}
    )
    assert req.profile is not None
    assert req.profile.tts.engine == "google"


def test_render_full_request_accepts_profile_and_legacy_fields():
    req = PipelineRenderFullRequest.model_validate(
        {
            "force_text": True,
            "start_frame_index": 5,
            "profile": {"output": {"resolution": "720p"}},
        }
    )
    assert req.force_text is True
    assert req.start_frame_index == 5
    assert req.profile is not None
    assert req.profile.output.resolution == "720p"


def test_render_full_request_profile_optional():
    req = PipelineRenderFullRequest.model_validate(
        {"force_text": False, "start_frame_index": 0}
    )
    assert req.profile is None
```

- [ ] **Step 2: Chạy test xác nhận FAIL**

Run: `python -m pytest tests/test_pipeline_render_routes_profile.py::test_render_video_request_accepts_empty_body -v`
Expected: ImportError `PipelineRenderVideoRequest`.

- [ ] **Step 3: Sửa schema**

`app_backend/api/schemas/projects.py` — sửa `PipelineRenderFullRequest`, thêm `PipelineRenderVideoRequest`. Sửa import:

```python
from typing import Any

from pydantic import BaseModel, Field

from app_backend.api.schemas.render_profile import RenderProfile
```

Thêm class mới + field `profile`:
```python
class PipelineRenderVideoRequest(BaseModel):
    profile: RenderProfile | None = None


class PipelineRenderFullRequest(BaseModel):
    force_text: bool = False
    start_frame_index: int | None = None
    profile: RenderProfile | None = None
```

(Class `PipelineRenderFullRequest` cũ thay bằng phiên bản trên — chỉ thêm field `profile`, các field khác giữ nguyên.)

- [ ] **Step 4: Chạy test xác nhận PASS**

Run: `python -m pytest tests/test_pipeline_render_routes_profile.py -v`
Expected: 4 passed.

- [ ] **Step 5: Chạy regression test cũ**

Run: `python -m pytest tests/test_render_full_job.py -v`
Expected: tất cả pass (chưa đổi logic, chỉ thêm field optional).

- [ ] **Step 6: Commit**

```bash
git add app_backend/api/schemas/projects.py tests/test_pipeline_render_routes_profile.py
git commit -m "feat(render): pipeline render-video/full request schemas accept optional profile"
```

---

## Task 5: RenderVideoService.run(profile=None) — resolve profile một lần

**Files:**
- Modify: `app_backend/services/render_video_service.py`
- Test: `tests/test_render_video_service_profile.py`

- [ ] **Step 1: Viết test resolve profile**

`tests/test_render_video_service_profile.py`:
```python
"""RenderVideoService.run(profile=...) — resolve đúng nguồn, không ghi đĩa."""

from unittest.mock import patch

import pytest

from app_backend.core.settings import Settings
from app_backend.services.render_video_service import RenderVideoService


@pytest.fixture(autouse=True)
def isolated_settings_file(tmp_path, monkeypatch):
    settings_path = tmp_path / "settings.json"
    monkeypatch.setattr(Settings, "_json_file", str(settings_path))
    yield
    monkeypatch.setattr(Settings, "_json_file", None)


def test_resolve_profile_prefers_body_then_global():
    """Body profile thắng global default."""
    Settings.save_render_profile({"tts": {"engine": "edge", "voice_id": "global-v"}})

    body_profile = {"tts": {"engine": "google", "voice_id": "body-v"}}
    resolved = RenderVideoService._resolve_profile(body_profile)
    assert resolved["tts"]["engine"] == "google"
    assert resolved["tts"]["voice_id"] == "body-v"


def test_resolve_profile_falls_back_to_global_when_body_none():
    Settings.save_render_profile({"tts": {"engine": "vbee", "voice_id": "g"}})
    resolved = RenderVideoService._resolve_profile(None)
    assert resolved["tts"]["engine"] == "vbee"


def test_resolve_profile_ephemeral_does_not_persist():
    """Body profile không được ghi xuống settings.json."""
    Settings.save_render_profile({"tts": {"engine": "edge", "voice_id": "global-v"}})
    body_profile = {"tts": {"engine": "google", "voice_id": "ephemeral-v"}}

    RenderVideoService._resolve_profile(body_profile)

    on_disk = Settings.load_render_profile()
    assert on_disk["tts"]["engine"] == "edge"
    assert on_disk["tts"]["voice_id"] == "global-v"


def test_resolve_profile_clamps_through_schema():
    """Body profile vẫn được validate qua schema (clamp values)."""
    body_profile = {"audio": {"frame_silence_seconds": 99.0}}
    resolved = RenderVideoService._resolve_profile(body_profile)
    assert resolved["audio"]["frame_silence_seconds"] == 3.0
```

- [ ] **Step 2: Chạy test xác nhận FAIL**

Run: `python -m pytest tests/test_render_video_service_profile.py -v`
Expected: AttributeError `_resolve_profile`.

- [ ] **Step 3: Thêm `_resolve_profile` static method + đổi `run()` chấp nhận profile**

Trong `app_backend/services/render_video_service.py`, thêm method static cạnh class (sau `__init__`):

```python
    @staticmethod
    def _resolve_profile(profile: dict | None) -> dict:
        """Body profile (ephemeral) thắng; ngược lại đọc global đã migrate.

        Validate qua RenderProfile để clamp giá trị bất thường (negative,
        out-of-range) trước khi xuống ffmpeg. Ephemeral KHÔNG ghi đĩa.
        """
        from app_backend.api.schemas.render_profile import RenderProfile

        if profile is not None:
            return RenderProfile.model_validate(profile).model_dump()
        return Settings.load_render_profile()
```

Sửa `run()` (line ~742) để nhận `profile`:

```python
    async def run(
        self,
        on_progress: ProgressCb | None = None,
        cancel_check=None,
        profile: dict | None = None,
    ) -> dict[str, Any]:
        from app_backend.core.project_state_manager import ProjectStateManager

        # Initialize state manager
        project_root = self._project_root()
        state_manager = ProjectStateManager(project_root)

        resolved_profile = self._resolve_profile(profile)
        ...
```

Thay block đọc TTS defaults (line ~786-792):

```python
            tts_block = resolved_profile.get("tts") or {}
            engine = str(tts_block.get("engine") or "edge")
            voice_id = str(tts_block.get("voice_id") or "").strip()
            if engine == "vbee":
                voice_id = voice_id or DEFAULT_VBEE_VOICE_CODE
            elif not voice_id:
                raise ValueError("Chưa có giọng mặc định TTS. Mở Render → tab TTS → Lưu mặc định.")
```

Truyền `resolved_profile` xuống `_ffmpeg_stages` qua `asyncio.to_thread`:

```python
            result = await asyncio.to_thread(
                self._ffmpeg_stages,
                stamp,
                engine,
                on_progress,
                cancel_check,
                resolved_profile,
            )
```

Sửa signature `_ffmpeg_stages` (line ~555) thêm `profile`:

```python
    def _ffmpeg_stages(
        self,
        stamp: str,
        engine: str,
        on_progress: ProgressCb | None = None,
        cancel_check=None,
        profile: dict | None = None,
    ) -> dict[str, Any]:
        ...
```

Trong `_ffmpeg_stages`, thay block (line ~569-573):

```python
        rt_profile = profile if profile is not None else Settings.load_render_profile()
        audio_block = rt_profile.get("audio") or {}
        animation_block = rt_profile.get("animation") or {}
        logo_block = rt_profile.get("logo") or {}
        frame_silence_seconds = float(
            audio_block.get("frame_silence_seconds") or DEFAULT_FRAME_SILENCE_SECONDS
        )
        auto_zoom_enabled = bool(animation_block.get("auto_zoom_enabled", True))
```

Thay khối logo (line ~677-708) đọc từ `logo_block`:

```python
        logo_applied = False
        if bool(logo_block.get("enabled")):
            lp = str(logo_block.get("file_path") or "").strip()
            if lp:
                p = Path(lp)
                if p.is_file():
                    prog(
                        "Đang gắn logo…",
                        93,
                        {
                            "phase": "render_logo",
                            "stage": "logo_overlay",
                            "message": "Đang gắn logo…",
                        },
                    )
                    tmp_logo = out_file.with_suffix(".tmp_logo.mp4")
                    try:
                        _apply_logo_overlay(
                            ffmpeg,
                            out_file,
                            p,
                            tmp_logo,
                            str(logo_block.get("position") or "br"),
                            int(logo_block.get("margin_px") or 16),
                            float(logo_block.get("max_width_pct") or 12.0),
                        )
                        out_file.unlink(missing_ok=True)
                        tmp_logo.rename(out_file)
                        logo_applied = True
                    except Exception as exc:
                        tmp_logo.unlink(missing_ok=True)
                        logger.warning("logo_overlay_failed: %s", exc)
```

- [ ] **Step 4: Chạy test mới xác nhận PASS**

Run: `python -m pytest tests/test_render_video_service_profile.py -v`
Expected: 4 passed.

- [ ] **Step 5: Chạy regression test render service**

Run: `python -m pytest tests/test_render_video_service.py -v`
Expected: tất cả test cũ vẫn pass (helper thuần không đổi).

- [ ] **Step 6: Commit**

```bash
git add app_backend/services/render_video_service.py tests/test_render_video_service_profile.py
git commit -m "refactor(render): RenderVideoService.run accepts optional profile, resolves once"
```

---

## Task 6: Job manager + pipeline routes truyền profile

**Files:**
- Modify: `app_backend/jobs/manager.py`
- Modify: `app_backend/api/routes/pipeline.py`
- Test: bổ sung `tests/test_pipeline_render_routes_profile.py` (Task 4) phần integration.

- [ ] **Step 1: Viết test integration cho route**

Bổ sung vào `tests/test_pipeline_render_routes_profile.py`:

```python
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app_backend.main import app


def _patch_enqueue_render_video():
    return patch(
        "app_backend.services.service_container.ServiceContainer.job_manager",
        new=property(lambda self: _StubJobManager.shared()),
    )


class _StubJobManager:
    _instance = None

    @classmethod
    def shared(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self.last_render_video_profile = "<unset>"
        self.last_render_full_profile = "<unset>"

    async def enqueue_render_video(self, profile=None):
        self.last_render_video_profile = profile
        return _StubJob(id="job_render_video_1")

    async def enqueue_render_full(self, force_text, start_frame_index=None, profile=None):
        self.last_render_full_profile = profile
        return _StubJob(id="job_render_full_1")


class _StubJob:
    def __init__(self, id):
        self.id = id

    def to_dict(self):
        return {"id": self.id, "type": "render", "status": "queued", "progress": 0}


def test_render_video_route_accepts_profile_in_body():
    stub = _StubJobManager.shared()
    with _patch_enqueue_render_video():
        client = TestClient(app)
        response = client.post(
            "/pipeline/render-video",
            json={"profile": {"tts": {"engine": "google", "voice_id": "vi"}}},
        )
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert stub.last_render_video_profile is not None
    assert stub.last_render_video_profile["tts"]["engine"] == "google"


def test_render_video_route_no_body_keeps_profile_none():
    stub = _StubJobManager.shared()
    stub.last_render_video_profile = "<unset>"
    with _patch_enqueue_render_video():
        client = TestClient(app)
        response = client.post("/pipeline/render-video", json={})
    assert response.status_code == 200
    assert stub.last_render_video_profile is None


def test_render_full_route_accepts_profile_in_body():
    stub = _StubJobManager.shared()
    with _patch_enqueue_render_video():
        client = TestClient(app)
        response = client.post(
            "/pipeline/render-full",
            json={
                "force_text": True,
                "start_frame_index": 0,
                "profile": {"output": {"resolution": "720p"}},
            },
        )
    assert response.status_code == 200
    assert stub.last_render_full_profile is not None
    assert stub.last_render_full_profile["output"]["resolution"] == "720p"
```

> **Lưu ý cho dev:** Test stub trên giả định `ServiceContainer.job_manager` được expose như `@property`. Nếu thực tế là attribute thường, đổi pattern `monkeypatch.setattr(container_instance, "job_manager", _StubJobManager.shared())` qua dependency override của FastAPI thay vì patch property. Verify bằng `grep -n "job_manager" app_backend/services/service_container.py`. Nếu không patch được clean, viết test integration nhẹ hơn: chỉ assert route không 422 với body có `profile`, không assert tận tay enqueue.

- [ ] **Step 2: Chạy test xác nhận FAIL**

Run: `python -m pytest tests/test_pipeline_render_routes_profile.py -v -k integration`
Expected: route trả 422 vì chưa nhận body, hoặc stub không nhận `profile=`.

- [ ] **Step 3: Sửa job manager**

`app_backend/jobs/manager.py` — sửa `enqueue_render_video` (line 169) và `enqueue_render_full` (line 175):

```python
    async def enqueue_render_video(self, profile: dict | None = None) -> Job:
        return await self._enqueue(
            Job(type="render.video", payload={"profile": profile} if profile else {}),
            self._run_render_video,
        )

    async def enqueue_render_full(
        self,
        force_text: bool,
        start_frame_index: int | None = None,
        profile: dict | None = None,
    ) -> Job:
        active = self._find_active_job(self._PIPELINE_JOB_TYPES | {"render.video", "render.full"})
        if active is not None:
            self._logger.info(
                "job_enqueue_reused_active requested=render.full active_id=%s active_type=%s",
                active.id,
                active.type,
            )
            return active
        payload: dict = {
            "force_text": bool(force_text),
            "start_frame_index": 0 if start_frame_index is None else int(start_frame_index),
        }
        if profile:
            payload["profile"] = profile
        return await self._enqueue(
            Job(type="render.full", payload=payload),
            self._run_render_full,
        )
```

Sửa `_run_render_video` (line 476) để truyền profile xuống service:

```python
    async def _run_render_video(self, job: Job) -> None:
        try:
            self._logger.info("job_render_video:start id=%s", job.id)
            await self._mark_running(job, "Render video…")
            job.progress = 0
            await self._publish(job)
            result = await self._render_video_service.run(
                on_progress=self._make_progress_callback(job),
                cancel_check=lambda: self._is_job_cancelled(job.id),
                profile=job.payload.get("profile"),
            )
            ...
```

Sửa `_run_render_full` (line 552) — block `render_video_service.run(...)` cũng truyền profile:

```python
            render_result = await self._render_video_service.run(
                on_progress=self._make_progress_callback(job),
                cancel_check=lambda: self._is_job_cancelled(job.id),
                profile=job.payload.get("profile"),
            )
```

Trong `retry()` (line 195), nếu `kind == "render.video"`:

```python
        if kind == "render.video":
            return await self.enqueue_render_video(profile=payload.get("profile"))
```

- [ ] **Step 4: Sửa pipeline routes**

`app_backend/api/routes/pipeline.py`:

Đổi import:
```python
from app_backend.api.schemas.projects import (
    PipelineRenderFullRequest,
    PipelineRenderVideoRequest,
    PipelineRunBatchRequest,
    PipelineRunFrameRequest,
)
```

Sửa `render_video` (line 110):
```python
@router.post("/render-video", response_model=ApiResponse)
async def render_video(
    payload: PipelineRenderVideoRequest = PipelineRenderVideoRequest(),
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    profile_dict = payload.profile.model_dump() if payload.profile is not None else None
    job = await container.job_manager.enqueue_render_video(profile=profile_dict)
    return ApiResponse(data=job.to_dict())
```

Sửa `render_full` (line 118):
```python
@router.post("/render-full", response_model=ApiResponse)
async def render_full(
    payload: PipelineRenderFullRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    profile_dict = payload.profile.model_dump() if payload.profile is not None else None
    job = await container.job_manager.enqueue_render_full(
        force_text=bool(payload.force_text),
        start_frame_index=payload.start_frame_index,
        profile=profile_dict,
    )
    return ApiResponse(data=job.to_dict())
```

- [ ] **Step 5: Chạy test xác nhận PASS**

Run: `python -m pytest tests/test_pipeline_render_routes_profile.py -v`
Expected: 7 passed (4 schema + 3 integration).

- [ ] **Step 6: Chạy regression test render full job**

Run: `python -m pytest tests/test_render_full_job.py -v`
Expected: tất cả pass (chưa đổi logic legacy, chỉ thêm tham số optional).

- [ ] **Step 7: Commit**

```bash
git add app_backend/jobs/manager.py app_backend/api/routes/pipeline.py tests/test_pipeline_render_routes_profile.py
git commit -m "feat(render): pipeline render-video/full pass optional profile through job manager"
```

---

## Task 7: Smoke verify backend khởi động + endpoints sống

**Files:** none (verification step).

- [ ] **Step 1: Chạy full test suite backend**

Run: `python -m pytest tests -q`
Expected: tất cả test cũ vẫn pass + ~16 test mới pass; không skip nào liên quan đến render mới.

- [ ] **Step 2: Khởi động backend local + curl smoke**

```bash
python app_backend/server_entry.py
```

Trong terminal khác:
```bash
curl -s http://127.0.0.1:8765/render/profile | python -m json.tool
```
Expected: response `{"ok": true, "data": {"profile": {...}, "options": {...}}}`.

```bash
curl -s -X POST http://127.0.0.1:8765/render/profile \
  -H "Content-Type: application/json" \
  -d '{"tts":{"engine":"google","voice_id":"vi-VN-Wavenet-A"}}' \
  | python -m json.tool
```
Expected: response chứa `tts.engine = "google"`.

```bash
curl -s http://127.0.0.1:8765/settings/render-tool-defaults | python -m json.tool
curl -s http://127.0.0.1:8765/settings/tts-tool-defaults | python -m json.tool
```
Expected: alias cũ vẫn trả 200 (Plan B sẽ tận dụng giai đoạn migrate).

- [ ] **Step 3: Tắt backend, không commit (đây là smoke test)**

`Ctrl+C` ở terminal backend.

- [ ] **Step 4: Cập nhật README/CLAUDE.md (optional, chỉ khi muốn ghi chú)**

Không bắt buộc. Plan A không phá vỡ contract cũ; Plan B sẽ là nơi ghi chú thay đổi UX cho user.

---

## Self-Review

**Spec coverage** (đối chiếu spec mục "Backend: schema, API, service refactor"):
- ✅ `RenderProfile` pydantic + `extra="allow"` → Task 1.
- ✅ `Settings.load/save_render_profile()` + migration mềm từ key cũ → Task 2.
- ✅ `GET /render/profile` + `POST /render/profile` → Task 3.
- ✅ `POST /pipeline/render-video` nhận optional `profile` body → Task 4 (schema) + Task 6 (route).
- ✅ `POST /pipeline/render-full` nhận optional `profile` body → Task 4 + Task 6.
- ✅ `RenderVideoService.run(profile=...)` resolve một lần → Task 5.
- ✅ Giữ `/settings/render-tool-defaults` + `/settings/tts-tool-defaults` làm alias → KHÔNG sửa (Task 0/skip).
- ⏸️ Builder filter mới (`_resolve_canvas_size`, `_build_background_layer`, …) — KHÔNG nằm trong Plan A (phase 2/3).

**Placeholder scan:** không có "TBD/TODO/implement later" trong tasks. Mỗi step có code cụ thể hoặc command + expected output.

**Type consistency:** `RenderProfile` định nghĩa ở Task 1, dùng ở Task 2 (settings.py import qua `from app_backend.api.schemas.render_profile import RenderProfile`), Task 3 (route param), Task 4 (`PipelineRender*Request.profile: RenderProfile | None`), Task 5 (`_resolve_profile` validate). `enqueue_render_video(profile=None)` xuất hiện thống nhất ở Task 6.

**Lưu ý cho người triển khai:**
- Task 3 Step 3 có note verify `TtsService.list_voice_options()` — nếu không tồn tại, copy logic từ `app_backend/api/routes/tts.py` (`grep -n "voices_by_engine" app_backend/`).
- Task 6 Step 1 có note về dependency injection FastAPI — dùng `app.dependency_overrides[get_container]` thay cho monkeypatch property nếu cleaner.
- Plan B sẽ phụ thuộc Task 3 (`/render/profile` endpoint) đã sống.

---

## Execution Handoff

Plan A complete and saved to `docs/superpowers/plans/2026-05-31-render-redesign-a-backend-profile.md`. Hai lựa chọn thực thi:

**1. Subagent-Driven (recommended)** — dispatch fresh subagent per task, review giữa các task, iterate nhanh.

**2. Inline Execution** — execute trong session này dùng executing-plans, batch với checkpoint review.

Bạn chọn cách nào?
