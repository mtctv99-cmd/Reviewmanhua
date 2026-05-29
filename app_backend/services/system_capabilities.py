from __future__ import annotations

import importlib.util
import logging
import os
import shutil
import sys
from typing import Any

from app_backend.core.settings import Settings
from app_backend.utils.f5_voice_catalog import has_f5_voice_ref
from app_backend.utils.ffmpeg_locate import (
    resolve_ffmpeg_bin,
    resolve_ffprobe_bin,
    video_encoder_args,
)
from app_backend.utils.vivoice_data_dir import default_f5_vivoice_model_dir

logger = logging.getLogger("MKStudio.SystemCapabilities")


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _ok(data: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"available": True}
    if data:
        out.update(data)
    return out


def _fail(reason: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"available": False, "reason": reason}
    if data:
        out.update(data)
    return out


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name) or default).strip())
    except ValueError:
        return default


class SystemCapabilitiesService:
    """Nhận dạng năng lực runtime để app tự chọn fallback theo từng máy."""

    def ffmpeg(self) -> dict[str, Any]:
        try:
            ffmpeg = resolve_ffmpeg_bin()
        except Exception as exc:
            return _fail(str(exc))

        ffprobe = ""
        ffprobe_available = False
        try:
            ffprobe = resolve_ffprobe_bin()
            ffprobe_available = True
        except Exception as exc:
            logger.warning("capability_ffprobe_unavailable: %s", exc)

        try:
            encoder, args = video_encoder_args(ffmpeg)
        except Exception as exc:
            logger.warning("capability_video_encoder_probe_failed: %s", exc)
            encoder, args = "libx264", ["-preset", "medium", "-crf", "20"]

        return _ok(
            {
                "ffmpeg_path": ffmpeg,
                "ffprobe_path": ffprobe,
                "ffprobe_available": ffprobe_available,
                "video_encoder": encoder,
                "video_encoder_args": args,
                "cpu_fallback": "libx264",
            }
        )

    def browser(self) -> dict[str, Any]:
        if not _module_available("playwright"):
            return _fail("Thiếu dependency playwright.")

        browsers = {
            "chrome": bool(shutil.which("chrome") or shutil.which("chrome.exe")),
            "msedge": bool(shutil.which("msedge") or shutil.which("msedge.exe")),
        }
        return _ok({"playwright": True, "system_browsers": browsers})

    def embedding(self) -> dict[str, Any]:
        settings = Settings.load_ai_settings()
        raw = str((settings.get("models") or {}).get("embedding") or "").strip()
        local_requested = not raw or raw.lower() == "local" or raw.lower().startswith("local:")
        if local_requested and not _module_available("fastembed"):
            return _fail("Thiếu fastembed cho embedding local.", {"configured": raw or "local"})
        return _ok({"configured": raw or "local", "local_requested": local_requested})

    def tts_engines(self) -> dict[str, dict[str, Any]]:
        engines: dict[str, dict[str, Any]] = {}

        engines["edge"] = (
            _ok({"network_required": True})
            if _module_available("edge_tts")
            else _fail("Thiếu edge-tts.")
        )
        engines["google"] = (
            _ok({"network_required": True}) if _module_available("gtts") else _fail("Thiếu gTTS.")
        )

        vbee_key = bool((os.getenv("VBEE_API_KEY") or "").strip())
        if not vbee_key:
            try:
                vbee_key = bool((Settings.load_vbee_tts().get("api_key") or "").strip())
            except Exception:
                vbee_key = False
        engines["vbee"] = (
            _ok({"network_required": True})
            if vbee_key
            else _fail("Thiếu API key Vbee.", {"network_required": True})
        )

        model_dir = default_f5_vivoice_model_dir()
        f5_deps = {
            "f5_tts": _module_available("f5_tts"),
            "torch": _module_available("torch"),
            "torchaudio": _module_available("torchaudio"),
            "soundfile": _module_available("soundfile"),
        }
        missing = [name for name, available in f5_deps.items() if not available]
        if not model_dir:
            engines["f5_vivoice"] = _fail(
                "Thiếu model F5 ViVoice (vocab.txt + model_last.pt).",
                {"model_dir": "", "deps": f5_deps, "ref_ready": has_f5_voice_ref()},
            )
        elif missing:
            engines["f5_vivoice"] = _fail(
                "Thiếu dependency F5: " + ", ".join(missing),
                {"model_dir": model_dir, "deps": f5_deps, "ref_ready": has_f5_voice_ref()},
            )
        elif not has_f5_voice_ref():
            engines["f5_vivoice"] = _fail(
                "Thiếu ref audio/text cho giọng F5.",
                {"model_dir": model_dir, "deps": f5_deps, "ref_ready": False},
            )
        else:
            engines["f5_vivoice"] = _ok(
                {"model_dir": model_dir, "deps": f5_deps, "ref_ready": True}
            )

        omni_deps = {
            "omnivoice": _module_available("omnivoice"),
            "torch": _module_available("torch"),
            "torchaudio": _module_available("torchaudio"),
            "transformers": _module_available("transformers"),
            "soundfile": _module_available("soundfile"),
        }
        omni_device = ""
        try:
            from app_backend.services.omnivoice_tts import (
                device_label,
                omnivoice_package_available,
            )

            omni_deps["omnivoice"] = omnivoice_package_available()
            omni_device = device_label()
        except Exception as exc:  # pragma: no cover - import guard
            logger.warning("omnivoice_capability_probe_failed: %s", exc)

        omni_missing = [name for name, ok in omni_deps.items() if not ok]
        omni_ref_ready = has_f5_voice_ref()
        if omni_missing:
            engines["omnivoice"] = _fail(
                "Thiếu dependency OmniVoice: " + ", ".join(omni_missing),
                {"deps": omni_deps, "ref_ready": omni_ref_ready},
            )
        elif not omni_ref_ready:
            engines["omnivoice"] = _fail(
                "Thiếu ref audio/text cho giọng (data/vbee/f5_voice_refs/ngoc_huyen).",
                {"deps": omni_deps, "ref_ready": False},
            )
        else:
            engines["omnivoice"] = _ok(
                {"deps": omni_deps, "ref_ready": True, "device": omni_device}
            )

        return engines

    def runtime(self) -> dict[str, Any]:
        return {
            "platform": sys.platform,
            "python": sys.version.split()[0],
            "python_utf8": sys.flags.utf8_mode,
            "vbee_timeout_seconds": _env_int("VBEE_TIMEOUT_SECONDS", 300),
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "runtime": self.runtime(),
            "ffmpeg": self.ffmpeg(),
            "browser": self.browser(),
            "embedding": self.embedding(),
            "tts": self.tts_engines(),
        }
