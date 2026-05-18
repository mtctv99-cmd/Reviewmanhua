import os
import sys
import types

import numpy as np

import app_backend.services.f5_vivoice_tts as f5_tts_module
from app_backend.services.f5_vivoice_tts import (
    _F5ViVoiceEngine,
    _f5_infer_env,
    _chunk_size_for_ref,
    _get_audio_duration_seconds,
    _load_vocoder_cached,
    _patch_torchaudio_audio_io,
    _resolve_vocos_local_path,
)


def test_get_audio_duration_uses_soundfile(monkeypatch, tmp_path):
    audio = tmp_path / "ref.wav"
    audio.write_bytes(b"fake")

    fake_sf = types.ModuleType("soundfile")
    fake_sf.info = lambda path: types.SimpleNamespace(frames=48_000, samplerate=24_000)
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)

    assert _get_audio_duration_seconds(str(audio)) == 2.0
    assert _chunk_size_for_ref(str(audio)) == 60


def test_load_ref_audio_uses_soundfile_not_torchaudio(monkeypatch, tmp_path):
    audio = tmp_path / "ref.wav"
    audio.write_bytes(b"fake")

    fake_sf = types.ModuleType("soundfile")

    def fake_read(path, dtype, always_2d):
        assert dtype == "float32"
        assert always_2d is True
        return np.array([[0.1, 0.2], [0.3, 0.4]], dtype=np.float32), 24_000

    fake_sf.read = fake_read

    fake_torch = types.ModuleType("torch")
    fake_torch.from_numpy = lambda value: ("tensor", value.shape, value.dtype)

    fake_torchaudio = types.ModuleType("torchaudio")
    fake_torchaudio.load = lambda path: (_ for _ in ()).throw(
        AssertionError("torchaudio must not be used for F5 ref audio")
    )

    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "torchaudio", fake_torchaudio)

    engine = _F5ViVoiceEngine()
    waveform, sample_rate = engine._load_ref_audio(str(audio))

    assert waveform == ("tensor", (2, 2), np.dtype("float32"))
    assert sample_rate == 24_000
    assert engine._load_ref_audio(str(audio)) is engine._ref_cache[str(audio.resolve())]


def test_patch_torchaudio_audio_io_replaces_load(monkeypatch, tmp_path):
    audio = tmp_path / "ref.wav"
    audio.write_bytes(b"fake")

    fake_sf = types.ModuleType("soundfile")

    def fake_read(path, start=0, frames=-1, dtype="float32", always_2d=True):
        assert start == 3
        assert frames == 9
        assert dtype == "float32"
        assert always_2d is True
        return np.array([[0.1], [0.2]], dtype=np.float32), 22_050

    fake_sf.read = fake_read
    fake_sf.info = lambda path: types.SimpleNamespace(
        samplerate=22_050,
        frames=2,
        channels=1,
        subtype_info="PCM_16",
        format="WAV",
    )

    fake_torch = types.ModuleType("torch")
    fake_torch.from_numpy = lambda value: ("tensor", value.shape)

    fake_torchaudio = types.ModuleType("torchaudio")
    fake_torchaudio.load = lambda path: (_ for _ in ()).throw(
        AssertionError("old torchaudio.load should be replaced")
    )
    fake_torchaudio.info = lambda path: None

    monkeypatch.setattr(f5_tts_module, "_TORCHAUDIO_IO_PATCHED", False)
    monkeypatch.setitem(sys.modules, "soundfile", fake_sf)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "torchaudio", fake_torchaudio)

    _patch_torchaudio_audio_io()
    waveform, sample_rate = fake_torchaudio.load(
        str(audio),
        frame_offset=3,
        num_frames=9,
    )
    info = fake_torchaudio.info(str(audio))

    assert waveform == ("tensor", (1, 2))
    assert sample_rate == 22_050
    assert info.sample_rate == 22_050
    assert info.num_frames == 2


def test_f5_infer_env_prepends_project_root(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "existing-path")

    env = _f5_infer_env()

    expected_root = str(f5_tts_module.Path(f5_tts_module.__file__).resolve().parents[2])
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["PYTHONPATH"].split(os.pathsep)[0] == expected_root


def test_resolve_vocos_local_path_uses_hf_snapshot(monkeypatch, tmp_path):
    snapshot = tmp_path / "hub" / "models--charactr--vocos-mel-24khz" / "snapshots" / "abc"
    snapshot.mkdir(parents=True)
    (snapshot / "config.yaml").write_text("config", encoding="utf-8")
    (snapshot / "pytorch_model.bin").write_bytes(b"model")
    monkeypatch.setenv("HF_HOME", str(tmp_path))
    monkeypatch.delenv("MK_STUDIO_VOCOS_LOCAL_PATH", raising=False)

    assert _resolve_vocos_local_path() == snapshot.resolve()


def test_load_vocoder_cached_prefers_local(monkeypatch, tmp_path):
    local = tmp_path / "vocos"
    local.mkdir()
    (local / "config.yaml").write_text("config", encoding="utf-8")
    (local / "pytorch_model.bin").write_bytes(b"model")
    monkeypatch.setenv("MK_STUDIO_VOCOS_LOCAL_PATH", str(local))

    calls = []

    def fake_load_vocoder(**kwargs):
        calls.append(kwargs)
        return "vocoder"

    assert _load_vocoder_cached(fake_load_vocoder) == "vocoder"
    assert calls == [
        {
            "vocoder_name": "vocos",
            "is_local": True,
            "local_path": str(local.resolve()),
        }
    ]
