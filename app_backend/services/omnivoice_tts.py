"""OmniVoice TTS adapter.

Optional local backend for zero-shot voice cloning. The heavy OmniVoice runtime is
vendored under ``_vendor/OmniVoice-Studio`` on developer machines and is not a
required dependency for tests or for users who choose another TTS backend.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
import tempfile
from pathlib import Path
from typing import Any

from app_backend.services.f5_vivoice_tts import wav_to_mp3

logger = logging.getLogger("MKStudio.OmniVoice")

OMNIVOICE_DEFAULT_LANGUAGE = "vi"
_OMNIVOICE_VENDOR_DIR = Path(__file__).resolve().parents[2] / "_vendor" / "OmniVoice-Studio"


class OmniVoiceUnavailable(RuntimeError):
    """Raised when the optional OmniVoice runtime is not installed."""


def _ensure_vendor_on_path() -> None:
    if _OMNIVOICE_VENDOR_DIR.exists():
        value = str(_OMNIVOICE_VENDOR_DIR)
        if value not in sys.path:
            sys.path.insert(0, value)


def omnivoice_package_available() -> bool:
    """Return True when an OmniVoice runtime can be imported.

    Capability probe used by ``SystemCapabilitiesService``. We accept either
    the PyPI ``omnivoice`` package or the vendored project under
    ``_vendor/OmniVoice-Studio`` (which exposes ``omnivoice``/``omnivoice.infer``
    /``demo`` modules depending on the upstream layout).
    """
    _ensure_vendor_on_path()
    candidates = ("omnivoice", "omnivoice.infer", "omnivoice.inference", "demo")
    for name in candidates:
        try:
            if importlib.util.find_spec(name) is not None:
                return True
        except (ImportError, ValueError):
            continue
    return False


def device_label() -> str:
    """Best-effort string describing where OmniVoice will run (cuda/mps/cpu).

    Pure capability probe: never raises, returns "" when torch is missing.
    """
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            try:
                return f"cuda:{torch.cuda.get_device_name(0)}"
            except Exception:
                return "cuda"
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and bool(getattr(mps, "is_available", lambda: False)()):
            return "mps"
        return "cpu"
    except Exception:
        return ""


def _load_omnivoice_entrypoint() -> Any:
    """Load the vendored OmniVoice synthesis entrypoint lazily.

    OmniVoice projects change their public API often, so this function probes a
    small set of common module/function names and fails with a clear message if
    none is available.
    """
    _ensure_vendor_on_path()
    candidates = [
        ("omnivoice", "synthesize"),
        ("omnivoice.infer", "synthesize"),
        ("omnivoice.inference", "synthesize"),
        ("demo", "synthesize"),
    ]
    errors: list[str] = []
    for module_name, attr in candidates:
        try:
            module = __import__(module_name, fromlist=[attr])
            fn = getattr(module, attr)
            if callable(fn):
                return fn
        except Exception as exc:  # optional dependency, report all probes
            errors.append(f"{module_name}.{attr}: {type(exc).__name__}: {exc}")
    raise OmniVoiceUnavailable(
        "OmniVoice runtime is not available. Install/vendor OmniVoice under "
        f"{_OMNIVOICE_VENDOR_DIR}. Probes: " + "; ".join(errors[:4])
    )


def synthesize_omnivoice_to_wav(
    *,
    text: str,
    out_path: str | Path,
    ref_audio: str | Path,
    ref_text: str = "",
    language: str = OMNIVOICE_DEFAULT_LANGUAGE,
    num_step: int = 32,
    guidance_scale: float = 2.0,
    **kwargs: Any,
) -> Path:
    """Synthesize text to a WAV file using the optional OmniVoice runtime."""
    fn = _load_omnivoice_entrypoint()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = fn(
            text=text,
            out_path=str(out),
            ref_audio=str(ref_audio),
            ref_text=ref_text,
            language=language,
            num_step=num_step,
            guidance_scale=guidance_scale,
            **kwargs,
        )
    except TypeError:
        # Fallback for simpler community APIs.
        result = fn(text, str(ref_audio), ref_text, str(out))
    if result:
        result_path = Path(result)
        if result_path.exists() and result_path != out:
            out.write_bytes(result_path.read_bytes())
    if not out.exists():
        raise OmniVoiceUnavailable("OmniVoice did not produce a WAV file.")
    return out


def synthesize_omnivoice_to_mp3(
    *,
    text: str,
    out_path: str | Path,
    ref_audio: str | Path,
    ref_text: str = "",
    language: str = OMNIVOICE_DEFAULT_LANGUAGE,
    num_step: int = 32,
    guidance_scale: float = 2.0,
    **kwargs: Any,
) -> Path:
    """Synthesize text to MP3 via OmniVoice WAV output + existing ffmpeg path."""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mk_omnivoice_") as tmp:
        wav_path = Path(tmp) / "omnivoice.wav"
        synthesize_omnivoice_to_wav(
            text=text,
            out_path=wav_path,
            ref_audio=ref_audio,
            ref_text=ref_text,
            language=language,
            num_step=num_step,
            guidance_scale=guidance_scale,
            **kwargs,
        )
        wav_to_mp3(wav_path, out)
    return out
