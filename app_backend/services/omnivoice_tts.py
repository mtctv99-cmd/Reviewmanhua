"""OmniVoice TTS adapter.

Optional local backend for zero-shot voice cloning. The heavy OmniVoice runtime is
vendored under ``_vendor/OmniVoice-Studio`` on developer machines and is not a
required dependency for tests or for users who choose another TTS backend.

Performance note: ``OmniVoice`` weights take 4–6 s to load and ~2 GB of RAM on
CPU. We cache one model instance per process via :func:`get_omnivoice_model`
so a TTS batch over many frames pays the cold-start cost exactly once.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import numpy as np
# import soundfile as sf (lazy)

from app_backend.utils.audio_codec import wav_to_mp3

logger = logging.getLogger("MKStudio.OmniVoice")

OMNIVOICE_DEFAULT_LANGUAGE = "vi"
_OMNIVOICE_VENDOR_DIR = Path(__file__).resolve().parents[2] / "_vendor" / "OmniVoice-Studio"

# Module-level singleton: load OmniVoice once per process. Guarded by a Lock
# so concurrent first-frame TTS requests don't double-load the weights.
_MODEL_LOCK = threading.Lock()
_MODEL_INSTANCE: Any = None
_DEFAULT_MODEL_REPO = "k2-fsa/OmniVoice"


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


def _pick_torch_device() -> str:
    """Best-effort device pick mirroring ``device_label`` shape (cuda > mps > cpu)."""
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            return "cuda"
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and bool(getattr(mps, "is_available", lambda: False)()):
            return "mps"
    except Exception:
        pass
    return "cpu"


def _load_omnivoice_class() -> Any:
    """Locate and import the OmniVoice model class from vendor or PyPI.

    Tries the canonical ``omnivoice.models.omnivoice.OmniVoice`` location first
    (matches both PyPI and vendor layouts under ``_vendor/OmniVoice-Studio``)
    and falls back through a small set of probe paths so adapter survives
    upstream renames.
    """
    _ensure_vendor_on_path()
    candidates = (
        ("omnivoice.models.omnivoice", "OmniVoice"),
        ("omnivoice", "OmniVoice"),
        ("omnivoice.model", "OmniVoice"),
    )
    errors: list[str] = []
    for module_name, attr in candidates:
        try:
            module = importlib.import_module(module_name)
            cls = getattr(module, attr, None)
            if cls is not None:
                return cls
        except Exception as exc:
            errors.append(f"{module_name}.{attr}: {type(exc).__name__}: {exc}")
    raise OmniVoiceUnavailable(
        "OmniVoice runtime is not available. Install/vendor OmniVoice under "
        f"{_OMNIVOICE_VENDOR_DIR}. Probes: " + "; ".join(errors[:4])
    )


def get_omnivoice_model(*, model_repo: str | None = None) -> Any:
    """Return a cached OmniVoice model instance, loading on first call.

    The caller usually doesn't need to pass ``model_repo`` — the upstream
    package decides where to fetch weights from based on its own env vars.
    The argument exists so a future Settings UI can override the repo per
    project without breaking compatibility.
    """
    global _MODEL_INSTANCE
    if _MODEL_INSTANCE is not None:
        return _MODEL_INSTANCE
    with _MODEL_LOCK:
        if _MODEL_INSTANCE is not None:
            return _MODEL_INSTANCE
        cls = _load_omnivoice_class()
        device = _pick_torch_device()
        repo = model_repo or _DEFAULT_MODEL_REPO
        logger.info("omnivoice_load_start repo=%s device=%s", repo, device)

        # OmniVoice is published on the HF Hub and inherits from
        # transformers.PreTrainedModel — the canonical entry point is
        # from_pretrained(repo). Older / community forks may still expose a
        # plain ``OmniVoice(config)`` constructor instead, so we fall back to
        # building it manually only when from_pretrained is missing.
        instance = None
        if hasattr(cls, "from_pretrained"):
            try:
                instance = cls.from_pretrained(repo)
            except Exception as exc:
                raise OmniVoiceUnavailable(
                    f"OmniVoice.from_pretrained({repo!r}) failed: "
                    f"{type(exc).__name__}: {exc}"
                ) from exc
        else:
            try:
                from omnivoice.models.omnivoice import OmniVoiceConfig  # type: ignore
            except Exception as exc:
                raise OmniVoiceUnavailable(
                    "OmniVoice has no from_pretrained and OmniVoiceConfig is "
                    f"not importable: {exc}"
                ) from exc
            instance = cls(OmniVoiceConfig())

        # Move weights onto the picked device (cuda/mps/cpu). Failures are
        # non-fatal — the model still runs on whatever device transformers
        # placed it on.
        try:
            instance = instance.to(device)
        except Exception as exc:  # pragma: no cover - device-specific
            logger.warning("omnivoice_to_device_failed device=%s err=%s", device, exc)

        try:
            instance.eval()
        except Exception:
            pass

        # CUDA fast path: torch.compile the LLM trunk to amortize attention
        # kernel launches across frames. Mirrors vendor model_manager.py
        # (reduce-overhead mode). Skipped on CPU / MPS where torch.compile is
        # either a no-op or unstable. Non-fatal — falls back to eager mode.
        if device.startswith("cuda"):
            try:
                import torch  # type: ignore

                llm = getattr(instance, "llm", None)
                if llm is not None and hasattr(torch, "compile"):
                    instance.llm = torch.compile(llm, mode="reduce-overhead")
                    logger.info("omnivoice_torch_compile_applied device=%s", device)
            except Exception as exc:  # pragma: no cover - hardware-specific
                logger.info("omnivoice_torch_compile_skipped: %s", exc)

        _MODEL_INSTANCE = instance
        logger.info("omnivoice_load_done repo=%s device=%s", repo, device)
        return instance


def unload_omnivoice_model() -> None:
    """Drop the cached OmniVoice instance and release accelerator memory.

    Idempotent and best-effort. Called from app shutdown / Settings flows
    that swap the model. Failures during ``empty_cache()`` are non-fatal —
    we still null the singleton so the next ``get_omnivoice_model()`` call
    triggers a clean reload.
    """
    global _MODEL_INSTANCE
    with _MODEL_LOCK:
        if _MODEL_INSTANCE is None:
            return
        _MODEL_INSTANCE = None
    try:
        import torch  # type: ignore

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        mps = getattr(torch.backends, "mps", None)
        if mps is not None and bool(getattr(mps, "is_available", lambda: False)()):
            empty_cache = getattr(getattr(torch, "mps", None), "empty_cache", None)
            if callable(empty_cache):
                empty_cache()
    except Exception as exc:  # pragma: no cover - device-specific
        logger.info("omnivoice_unload_empty_cache_failed: %s", exc)
    logger.info("omnivoice_unload_done")


def reset_omnivoice_model() -> None:
    """Drop the cached OmniVoice instance so the next call reloads.

    Backwards-compatible alias for :func:`unload_omnivoice_model`. Used by
    tests and by Settings flows that swap the model repo.
    """
    unload_omnivoice_model()


def _model_generate(
    model: Any,
    *,
    text: str,
    ref_audio: str | Path,
    ref_text: str,
    language: str,
    num_step: int,
    guidance_scale: float,
) -> Any:
    """Call ``OmniVoice.generate`` with the kwarg shape upstream uses.

    OmniVoice exposes inference knobs via :class:`OmniVoiceGenerationConfig`
    rather than as flat kwargs, so we build one here. Returns whatever the
    model returns (typically a list of torch tensors at
    ``model.sampling_rate``). Caller is responsible for writing audio to disk
    via ``_audio_to_wav``.
    """
    from omnivoice.models.omnivoice import OmniVoiceGenerationConfig  # type: ignore

    gen_config = OmniVoiceGenerationConfig(
        num_step=int(num_step),
        guidance_scale=float(guidance_scale),
    )
    return model.generate(
        text=text,
        language=language if language and language.lower() != "auto" else None,
        ref_audio=str(ref_audio) if ref_audio else None,
        ref_text=ref_text or None,
        generation_config=gen_config,
    )


def _audio_to_wav(audio: Any, out_path: Path, *, sample_rate: int) -> None:
    """Write an audio tensor / numpy array / list to ``out_path`` as 16-bit WAV."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(audio, list) and audio:
        audio = audio[0]
    try:
        import torch  # type: ignore

        if isinstance(audio, torch.Tensor):
            audio = audio.detach().to("cpu").float().numpy()
    except Exception:
        pass
    array = np.asarray(audio, dtype=np.float32)
    if array.ndim > 1:
        array = np.squeeze(array)
    if array.ndim != 1:
        raise OmniVoiceUnavailable(
            f"OmniVoice produced unexpected audio shape: {array.shape!r}"
        )
    import soundfile as sf
    sf.write(str(out_path), array, sample_rate, subtype="PCM_16")


def synthesize_omnivoice_to_wav(
    *,
    text: str,
    out_path: str | Path,
    ref_audio: str | Path,
    ref_text: str = "",
    language: str = OMNIVOICE_DEFAULT_LANGUAGE,
    num_step: int = 32,
    guidance_scale: float = 2.0,
    model_repo: str | None = None,
    **_: Any,
) -> Path:
    """Synthesize text to a WAV file using a cached OmniVoice model.

    This function intentionally does not import a one-shot ``synthesize``
    helper. It reuses the same in-process model instance for every frame in a
    TTS run, avoiding repeated checkpoint loads.
    """
    out = Path(out_path)
    model = get_omnivoice_model(model_repo=model_repo)
    audio = _model_generate(
        model,
        text=text,
        ref_audio=ref_audio,
        ref_text=ref_text,
        language=language,
        num_step=num_step,
        guidance_scale=guidance_scale,
    )
    sample_rate = int(getattr(model, "sampling_rate", 24000) or 24000)
    _audio_to_wav(audio, out, sample_rate=sample_rate)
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
