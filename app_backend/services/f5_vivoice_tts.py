"""Tổng hợp giọng qua F5-TTS ViVoice (local).

Yêu cầu: cài `f5_tts` trong cùng môi trường Python với backend
(pip install -e . từ repo F5-TTS-Vietnamese).

Tham khảo: https://huggingface.co/hynt/F5-TTS-Vietnamese-ViVoice
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin

logger = logging.getLogger("MKStudio.F5ViVoice")

# Tốc độ đọc đầu ra F5 ViVoice
F5_VIVOICE_OUTPUT_SPEED = 1.0

# Giới hạn ký tự mỗi chunk — fallback khi không đo được ref audio duration.
# F5-TTS tính max_chars động dựa trên ref audio length: ~8 chars/giây.
# Với ref audio ~12s → ~96 chars; ~15s → ~120 chars.
F5_MAX_CHARS_PER_CALL = 95

# Hệ số chars/giây để tính chunk size từ ref audio duration.
# F5-TTS nội bộ dùng ~8 chars/giây (conservative để tránh padding mismatch).
_F5_CHARS_PER_SECOND = 8.0
_F5_CHUNK_SIZE_MIN = 60
_F5_CHUNK_SIZE_MAX = 180
_VOCOS_REPO_CACHE_DIR = "models--charactr--vocos-mel-24khz"

_WIN32 = sys.platform == "win32"
_TORCHAUDIO_IO_PATCHED = False


# ──────────────────────────────────────────────────────────────
# Helpers dùng chung
# ──────────────────────────────────────────────────────────────


def _no_window_kwargs() -> dict:
    if _WIN32:
        return {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
    return {}


def _f5_infer_env() -> dict[str, str]:
    """Ổn định UTF-8 + tắt wandb/tqdm gây lỗi cp1252 khi chạy CLI con."""
    env = os.environ.copy()
    project_root = str(Path(__file__).resolve().parents[2])
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("WANDB_MODE", "disabled")
    env.setdefault("WANDB_DISABLED", "true")
    env.setdefault("PYTHONWARNINGS", "ignore")
    env.setdefault("CI", "true")
    existing_pythonpath = env.get("PYTHONPATH", "")
    if project_root not in existing_pythonpath.split(os.pathsep):
        env["PYTHONPATH"] = (
            project_root
            if not existing_pythonpath
            else project_root + os.pathsep + existing_pythonpath
        )
    return env


def _sanitize_f5_cli_log(blob: str, max_len: int = 1200) -> str:
    """Bỏ FutureWarning/google noise; giữ phần traceback cuối."""
    lines = []
    for line in (blob or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if "FutureWarning" in s or "google.api_core" in s:
            continue
        if s.startswith("warnings.warn("):
            continue
        if "%|" in s and "it/s]" in s:
            continue
        lines.append(line)
    out = "\n".join(lines).strip()
    if len(out) > max_len:
        out = "…\n" + out[-max_len:]
    return out or "(không có stderr)"


def _looks_like_hardware_runtime_error(exc: Exception) -> bool:
    text = str(exc).lower()
    markers = (
        "cuda",
        "cudnn",
        "out of memory",
        "not enough memory",
        "mps",
        "directml",
        "device-side assert",
        "no kernel image",
    )
    return any(marker in text for marker in markers)


def _split_text_for_f5(text: str, max_chars: int = F5_MAX_CHARS_PER_CALL) -> list[str]:
    """Chia text thành các chunk <= max_chars.

    Mỗi chunk được xử lý độc lập (1 batch item) để tránh tensor padding mismatch.
    Ưu tiên tách tại dấu câu, fallback tại khoảng trắng.
    """
    text = text.strip()
    if len(text) <= max_chars:
        return [text]

    raw_parts = re.split(r"(?<=[.!?,;…。！？，；])\s+", text)
    chunks: list[str] = []
    current = ""
    for part in raw_parts:
        if not part.strip():
            continue
        if current and len(current) + 1 + len(part) > max_chars:
            chunks.append(current.strip())
            current = part
        else:
            current = (current + " " + part).strip() if current else part
    if current.strip():
        chunks.append(current.strip())

    # Câu không có dấu ngắt → tách tại khoảng trắng
    final: list[str] = []
    for chunk in chunks:
        if len(chunk) <= max_chars:
            final.append(chunk)
        else:
            words = chunk.split()
            cur = ""
            for w in words:
                if cur and len(cur) + 1 + len(w) > max_chars:
                    final.append(cur.strip())
                    cur = w
                else:
                    cur = (cur + " " + w).strip() if cur else w
            if cur.strip():
                final.append(cur.strip())

    return [c for c in final if c.strip()]


def _patch_torchaudio_audio_io() -> None:
    """Ép torchaudio đọc audio bằng soundfile để tránh TorchCodec/FFmpeg DLL trên Windows.

    F5-TTS 1.1.x gọi trực tiếp `torchaudio.load()` trong một số nhánh nội bộ/CLI.
    Với torchaudio mới, lệnh đó kéo `torchcodec`, vốn cần FFmpeg full-shared DLL.
    App chỉ cần đọc WAV ref audio, nên soundfile là đường ổn định hơn.
    """
    global _TORCHAUDIO_IO_PATCHED
    if _TORCHAUDIO_IO_PATCHED:
        return

    try:
        import soundfile as sf
        import torch
        import torchaudio
    except Exception as exc:
        logger.debug("f5_vivoice_torchaudio_patch_skipped: %s", exc)
        return

    def _load_with_soundfile(path: Any, *args: Any, **kwargs: Any) -> tuple[Any, int]:
        frame_offset = int(kwargs.get("frame_offset", 0) or 0)
        num_frames = int(kwargs.get("num_frames", -1) or -1)
        normalize = bool(kwargs.get("normalize", True))
        channels_first = bool(kwargs.get("channels_first", True))
        dtype = "float32" if normalize else "int16"
        data, sr = sf.read(
            str(path),
            start=frame_offset,
            frames=num_frames,
            dtype=dtype,
            always_2d=True,
        )
        tensor = torch.from_numpy(data.T.copy() if channels_first else data.copy())
        return tensor, int(sr)

    def _info_with_soundfile(path: Any, *args: Any, **kwargs: Any) -> Any:
        info = sf.info(str(path))
        return type(
            "AudioMetaData",
            (),
            {
                "sample_rate": int(info.samplerate),
                "num_frames": int(info.frames),
                "num_channels": int(info.channels),
                "bits_per_sample": (
                    int(getattr(info, "subtype_info", 0) or 0)
                    if isinstance(getattr(info, "subtype_info", 0), int)
                    else 0
                ),
                "encoding": str(getattr(info, "format", "") or ""),
            },
        )()

    torchaudio.load = _load_with_soundfile
    torchaudio.info = _info_with_soundfile
    _TORCHAUDIO_IO_PATCHED = True


def _resolve_vocos_local_path() -> Optional[Path]:
    """Tìm snapshot Vocos đã có sẵn trong local cache/app data."""
    env_path = os.environ.get("MK_STUDIO_VOCOS_LOCAL_PATH", "").strip()
    candidates: list[Path] = []
    if env_path:
        candidates.append(Path(env_path))

    project_root = Path(__file__).resolve().parents[2]
    f5_data_root = os.environ.get("MK_STUDIO_F5_DATA_ROOT", "").strip()
    if f5_data_root:
        root = Path(f5_data_root)
        candidates.extend(
            [
                root / "vocos-mel-24khz",
                root / "vocos",
            ]
        )

    resources_root = os.environ.get("MK_STUDIO_RESOURCES_PATH", "").strip()
    if resources_root:
        root = Path(resources_root) / "f5-vivoice"
        candidates.extend(
            [
                root / "vocos-mel-24khz",
                root / "vocos",
            ]
        )

    candidates.extend(
        [
            project_root / "data" / "vbee" / "vocos-mel-24khz",
            project_root / "data" / "vocos-mel-24khz",
        ]
    )

    hf_home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    hub_root = hf_home / "hub" / _VOCOS_REPO_CACHE_DIR
    candidates.append(hub_root)
    snapshots = hub_root / "snapshots"
    if snapshots.is_dir():
        candidates.extend(
            sorted(
                (p for p in snapshots.iterdir() if p.is_dir()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        )

    for candidate in candidates:
        try:
            resolved = candidate.expanduser().resolve()
        except Exception:
            continue
        if (resolved / "config.yaml").is_file() and (resolved / "pytorch_model.bin").is_file():
            return resolved
    return None


def _load_vocoder_cached(load_vocoder: Any, *, device: Optional[str] = None) -> Any:
    local_path = _resolve_vocos_local_path()
    kwargs: dict[str, Any] = {"vocoder_name": "vocos"}
    if device:
        kwargs["device"] = device
    if local_path:
        logger.info("f5_vivoice_vocos_local: %s", local_path)
        return load_vocoder(is_local=True, local_path=str(local_path), **kwargs)
    logger.info("f5_vivoice_vocos_hf_cache")
    return load_vocoder(**kwargs)


def _patch_f5_vocoder_loader() -> None:
    """Dùng Vocos local cache trong F5 CLI wrapper, tránh gọi HF khi đã có."""
    try:
        from f5_tts.infer import utils_infer
    except Exception as exc:
        logger.debug("f5_vivoice_vocoder_patch_skipped: %s", exc)
        return

    original = utils_infer.load_vocoder

    def _cached_load_vocoder(
        vocoder_name: str = "vocos",
        is_local: bool = False,
        local_path: str = "",
        device: Any = None,
        hf_cache_dir: Any = None,
    ) -> Any:
        if vocoder_name == "vocos":
            local = _resolve_vocos_local_path()
            if local:
                return original(
                    vocoder_name=vocoder_name,
                    is_local=True,
                    local_path=str(local),
                    device=device,
                    hf_cache_dir=hf_cache_dir,
                )
        return original(
            vocoder_name=vocoder_name,
            is_local=is_local,
            local_path=local_path,
            device=device,
            hf_cache_dir=hf_cache_dir,
        )

    utils_infer.load_vocoder = _cached_load_vocoder


# ──────────────────────────────────────────────────────────────
# Model path helpers
# ──────────────────────────────────────────────────────────────


def _get_audio_duration_seconds(audio_path: str) -> float:
    """Đo duration (giây) của file audio bằng soundfile, tránh torchcodec/FFmpeg DLL."""
    try:
        import soundfile as sf

        info = sf.info(audio_path)
        if info.samplerate:
            return float(info.frames) / float(info.samplerate)
    except Exception as exc:
        logger.debug("f5_vivoice_ref_duration_probe_failed: %s", exc)
        return 12.0  # fallback an toàn
    return 12.0


def _chunk_size_for_ref(ref_audio_path: str) -> int:
    """Tính chunk size tối ưu dựa trên duration của ref audio."""
    dur = _get_audio_duration_seconds(ref_audio_path)
    size = int(dur * _F5_CHARS_PER_SECOND)
    return max(_F5_CHUNK_SIZE_MIN, min(_F5_CHUNK_SIZE_MAX, size))


def _resolve_model_dir(model_dir: str) -> Path:
    d = Path(model_dir.strip()).expanduser().resolve()
    if not d.is_dir():
        raise ValueError(f"Thư mục model ViVoice không tồn tại: {d}")
    return d


def resolve_vivoice_checkpoint_paths(model_dir: str) -> tuple[Path, Path]:
    """Trả về (vocab.txt, model_last.pt) trong thư mục model."""
    d = _resolve_model_dir(model_dir)
    vocab = d / "vocab.txt"
    ckpt = d / "model_last.pt"
    if not vocab.is_file():
        raise ValueError(
            f"Thiếu vocab.txt trong {d}. "
            "Theo HuggingFace ViVoice: đổi tên file config.json thành vocab.txt."
        )
    if not ckpt.is_file():
        raise ValueError(f"Thiếu model_last.pt trong {d}.")
    return vocab, ckpt


def resolve_f5_infer_cli() -> str:
    """Đường dẫn tới `f5-tts_infer-cli` (CLI fallback)."""
    p = os.environ.get("MK_STUDIO_F5_TTS_CLI", "").strip()
    if p and Path(p).is_file():
        return p
    scripts_dir = Path(sys.executable).resolve().parent
    local_cli = scripts_dir / ("f5-tts_infer-cli.exe" if _WIN32 else "f5-tts_infer-cli")
    if local_cli.is_file():
        return str(local_cli)
    w = shutil.which("f5-tts_infer-cli")
    if w:
        return w
    raise RuntimeError(
        "Không tìm thấy f5-tts_infer-cli. Cài repo F5-TTS-Vietnamese (pip install -e .) "
        "trong cùng môi trường Python với backend, hoặc đặt MK_STUDIO_F5_TTS_CLI."
    )


def _f5_cli_python_executable() -> str:
    """Ưu tiên Python của venv dự án cho CLI fallback, tránh lạc sang Python global."""
    env_python = os.environ.get("MK_STUDIO_F5_TTS_PYTHON", "").strip()
    candidates = []
    if env_python:
        candidates.append(Path(env_python))
    project_root = Path(__file__).resolve().parents[2]
    if _WIN32:
        candidates.extend(
            [
                project_root / "venv" / "Scripts" / "python.exe",
                project_root / ".venv" / "Scripts" / "python.exe",
            ]
        )
    else:
        candidates.extend(
            [
                project_root / "venv" / "bin" / "python",
                project_root / ".venv" / "bin" / "python",
            ]
        )
    candidates.append(Path(sys.executable))

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _write_f5_cli_wrapper(tmp_dir: Path) -> Path:
    wrapper = tmp_dir / "_mk_f5_cli_wrapper.py"
    wrapper.write_text(
        "\n".join(
            [
                "from app_backend.services import f5_vivoice_tts as mk_f5",
                "mk_f5._patch_torchaudio_audio_io()",
                "mk_f5._patch_f5_vocoder_loader()",
                "from f5_tts.infer.infer_cli import main",
                "main()",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return wrapper


# ──────────────────────────────────────────────────────────────
# Audio helpers
# ──────────────────────────────────────────────────────────────


def wav_to_mp3(wav_path: Path, mp3_path: Path) -> None:
    ffmpeg = resolve_ffmpeg_bin()
    mp3_path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(wav_path),
            "-codec:a",
            "libmp3lame",
            "-qscale:a",
            "2",
            str(mp3_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        check=False,
        **_no_window_kwargs(),
    )
    if r.returncode != 0 or not mp3_path.is_file():
        err = (r.stderr or r.stdout or "").strip()
        raise RuntimeError(f"ffmpeg chuyển sang MP3 thất bại: {err or r.returncode}")


def _concat_wavs(wav_files: list[Path], out_wav: Path) -> None:
    """Ghép nhiều file WAV thành một bằng ffmpeg concat demuxer."""
    ffmpeg = resolve_ffmpeg_bin()
    list_file = out_wav.parent / "_concat_list.txt"
    list_file.write_text(
        "\n".join(f"file '{str(p)}'" for p in wav_files),
        encoding="utf-8",
    )
    try:
        r = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c",
                "copy",
                str(out_wav),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            check=False,
            **_no_window_kwargs(),
        )
        if r.returncode != 0 or not out_wav.is_file():
            err = (r.stderr or r.stdout or "").strip()
            raise RuntimeError(f"ffmpeg concat WAV thất bại: {err or r.returncode}")
    finally:
        list_file.unlink(missing_ok=True)


# ──────────────────────────────────────────────────────────────
# In-process engine (load model once, reuse across all frames)
# ──────────────────────────────────────────────────────────────

# F5TTS_Base architecture config (khớp với configs/F5TTS_Base.yaml)
_F5_MODEL_CFG = {
    "dim": 1024,
    "depth": 22,
    "heads": 16,
    "ff_mult": 2,
    "text_dim": 512,
    "text_mask_padding": False,
    "conv_layers": 4,
    "pe_attn_head": 1,
    "attn_backend": "torch",
    "attn_mask_enabled": False,
    "checkpoint_activations": False,
}


class _F5ViVoiceEngine:
    """Singleton in-process engine: load model + vocoder một lần, giữ trên GPU.

    Tối ưu:
    - Model + vocoder load 1 lần, reuse toàn bộ session
    - Ref audio tensor cache theo đường dẫn — tránh disk I/O lặp lại mỗi frame
    - Chunk size tính động từ ref audio duration
    """

    _instance: Optional[_F5ViVoiceEngine] = None
    _class_lock = threading.Lock()

    def __init__(self) -> None:
        self._model: Any = None
        self._vocoder: Any = None
        self._loaded_model_dir: str = ""
        # Cache ref audio tensor: key = đường dẫn tuyệt đối
        self._ref_cache: dict[str, Any] = {}
        # Serialize cả load lẫn inference (GPU không thread-safe)
        self._lock = threading.Lock()

    @classmethod
    def instance(cls) -> _F5ViVoiceEngine:
        if cls._instance is None:
            with cls._class_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def _load(self, model_dir: str, vocab_path: str) -> None:
        """Load model + vocoder nếu chưa load hoặc model_dir thay đổi."""
        if self._model is not None and self._loaded_model_dir == model_dir:
            return
        _patch_torchaudio_audio_io()
        from f5_tts.infer.utils_infer import load_model, load_vocoder
        from f5_tts.model import DiT

        logger.info("f5_vivoice_engine_load: %s", model_dir)
        ckpt_path = str(Path(model_dir) / "model_last.pt")
        self._model = load_model(
            DiT,
            _F5_MODEL_CFG,
            ckpt_path,
            vocab_file=vocab_path,
        )
        self._vocoder = _load_vocoder_cached(load_vocoder)
        self._loaded_model_dir = model_dir
        # Xóa ref cache khi đổi model (tránh stale tensor trên device khác)
        self._ref_cache.clear()
        logger.info("f5_vivoice_engine_ready")

    def _load_ref_audio(self, ref_audio_path: str) -> Any:
        """Load ref audio tensor, cache theo đường dẫn để tránh disk I/O lặp lại."""
        import soundfile as sf
        import torch

        key = str(Path(ref_audio_path).resolve())
        if key not in self._ref_cache:
            logger.debug("f5_vivoice_ref_cache_miss: %s", key)
            data, sr = sf.read(ref_audio_path, dtype="float32", always_2d=True)
            waveform = torch.from_numpy(data.T.copy())
            self._ref_cache[key] = (waveform, sr)
        return self._ref_cache[key]

    def synthesize(
        self,
        gen_text: str,
        ref_audio_path: str,
        ref_text: str,
        model_dir: str,
        vocab_path: str,
        out_mp3: Path,
        speed: float = F5_VIVOICE_OUTPUT_SPEED,
    ) -> None:
        import numpy as np
        import soundfile as sf
        from f5_tts.infer.utils_infer import infer_batch_process

        # Tính chunk size tối ưu từ ref audio duration (ngoài lock — I/O nhẹ)
        chunk_size = _chunk_size_for_ref(ref_audio_path)

        with self._lock:
            self._load(model_dir, vocab_path)

            # Lấy ref audio từ cache (không đọc disk lại nếu đã có)
            audio, sr = self._load_ref_audio(ref_audio_path)

            chunks = _split_text_for_f5(gen_text, max_chars=chunk_size)
            audio_parts: list[Any] = []
            out_sr: int = 24000

            for i, chunk in enumerate(chunks):
                logger.info(
                    "f5_vivoice_inprocess chunk %d/%d (%d chars, max=%d)",
                    i + 1,
                    len(chunks),
                    len(chunk),
                    chunk_size,
                )
                result = next(
                    infer_batch_process(
                        (audio, sr),
                        ref_text,
                        [chunk],
                        self._model,
                        self._vocoder,
                        speed=speed,
                        progress=None,
                    )
                )
                wave, out_sr, _ = result
                if wave is not None:
                    audio_parts.append(wave)

        if not audio_parts:
            raise RuntimeError("F5-TTS in-process: không tạo được audio.")

        combined = np.concatenate(audio_parts) if len(audio_parts) > 1 else audio_parts[0]

        out_mp3.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="mk_f5ip_") as tmp:
            wav_path = Path(tmp) / "out.wav"
            sf.write(str(wav_path), combined, out_sr)
            wav_to_mp3(wav_path, out_mp3)


# ──────────────────────────────────────────────────────────────
# Public API
# ──────────────────────────────────────────────────────────────


def synthesize_f5_vivoice_to_mp3(
    *,
    gen_text: str,
    ref_audio_path: str,
    ref_text: str,
    model_dir: str,
    out_mp3: Path,
    timeout_sec: int = 3600,
) -> None:
    """Chạy inference F5-TTS ViVoice và ghi MP3.

    Sử dụng in-process Python API (f5_tts) để load model một lần và reuse
    cho tất cả frame → loại bỏ overhead spawn subprocess mỗi frame.
    Fallback sang CLI subprocess nếu import f5_tts thất bại.
    """
    text = gen_text.strip()
    if not text:
        raise ValueError("Không có dòng chữ để đọc.")
    ref_audio = Path(ref_audio_path.strip()).expanduser().resolve()
    if not ref_audio.is_file():
        raise ValueError(f"File âm tham chiếu không tồn tại: {ref_audio}")
    rt = (ref_text or "").strip()
    if not rt:
        raise ValueError(
            "Cần văn bản khớp với âm tham chiếu (ref_text) — xem tài liệu F5-TTS ViVoice."
        )

    vocab, _ckpt = resolve_vivoice_checkpoint_paths(model_dir)

    # Thử in-process trước
    try:
        import f5_tts  # noqa: F401 — kiểm tra import được không

        _F5ViVoiceEngine.instance().synthesize(
            gen_text=text,
            ref_audio_path=str(ref_audio),
            ref_text=rt,
            model_dir=model_dir,
            vocab_path=str(vocab),
            out_mp3=out_mp3,
        )
        return
    except ImportError:
        logger.warning("f5_tts không import được, fallback sang CLI subprocess")
    except Exception as exc:
        if _looks_like_hardware_runtime_error(exc):
            raise RuntimeError(
                "F5-TTS lỗi phần cứng/runtime (GPU/VRAM/torch). "
                "Hãy chuyển sang Edge/Google/Vbee hoặc dùng máy có cấu hình phù hợp. "
                f"Chi tiết: {exc}"
            ) from exc
        logger.warning("f5_vivoice_inprocess_failed: %s — fallback sang CLI", exc)

    # ── Fallback: CLI subprocess ──
    timeout_sec = max(60, min(3600, int(timeout_sec or 3600)))
    chunk_size = _chunk_size_for_ref(str(ref_audio))
    chunks = _split_text_for_f5(text, max_chars=chunk_size)
    out_mp3.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="mk_f5cli_") as tmp:
        tmp_dir = Path(tmp)
        cli_python = _f5_cli_python_executable()
        cli_wrapper = _write_f5_cli_wrapper(tmp_dir)
        chunk_wavs: list[Path] = []

        for i, chunk in enumerate(chunks):
            wav_name = f"mk_out_{i:04d}.wav"
            gen_file = tmp_dir / f"mk_gen_text_{i:04d}.txt"
            gen_file.write_text(chunk, encoding="utf-8")
            cmd = [
                cli_python,
                str(cli_wrapper),
                "-m",
                "F5TTS_Base",
                "-r",
                str(ref_audio),
                "-s",
                rt,
                "-f",
                str(gen_file),
                "-v",
                str(vocab),
                "-p",
                str(_ckpt),
                "--vocoder_name",
                "vocos",
                "--speed",
                str(F5_VIVOICE_OUTPUT_SPEED),
                "-o",
                str(tmp_dir),
                "-w",
                wav_name,
            ]
            logger.info(
                "f5_vivoice_cli chunk %d/%d python=%s",
                i + 1,
                len(chunks),
                cli_python,
            )
            try:
                r = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                    check=False,
                    env=_f5_infer_env(),
                    **_no_window_kwargs(),
                )
            except subprocess.TimeoutExpired as exc:
                logger.warning(
                    "f5_vivoice_cli_timeout chunk=%s/%s timeout=%ss",
                    i + 1,
                    len(chunks),
                    timeout_sec,
                )
                raise RuntimeError(
                    f"f5-tts_infer-cli quá thời gian {timeout_sec}s ở chunk {i + 1}/{len(chunks)}."
                ) from exc
            if r.returncode != 0:
                raw = ((r.stderr or "") + "\n" + (r.stdout or "")).strip()
                err = _sanitize_f5_cli_log(raw)
                logger.warning("f5_vivoice_cli_failed: %s", raw[:2000])
                raise RuntimeError(
                    f"f5-tts_infer-cli lỗi (exit {r.returncode}). "
                    f"Kiểm tra GPU/RAM, model ViVoice, và ref âm/văn. Chi tiết: {err}"
                )
            wav_path = tmp_dir / wav_name
            if not wav_path.is_file():
                raise RuntimeError(f"Không thấy file đầu ra {wav_path} sau inference (chunk {i}).")
            chunk_wavs.append(wav_path)

        if len(chunk_wavs) == 1:
            final_wav = chunk_wavs[0]
        else:
            final_wav = tmp_dir / "mk_out_final.wav"
            _concat_wavs(chunk_wavs, final_wav)

        wav_to_mp3(final_wav, out_mp3)
