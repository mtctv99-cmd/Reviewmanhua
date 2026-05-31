from app_backend.services.system_capabilities import SystemCapabilitiesService


def test_voice_ref_prefers_packaged_data_root(tmp_path, monkeypatch):
    root = tmp_path / "voice-refs"
    voice = root / "f5_voice_refs" / "ngoc_huyen"
    voice.mkdir(parents=True)
    (voice / "ref.txt").write_text("xin chao", encoding="utf-8")
    (voice / "ref.wav").write_bytes(b"fake")

    monkeypatch.setenv("MK_STUDIO_VOICE_REF_ROOT", str(root))

    from app_backend.utils.voice_ref_catalog import resolve_voice_ref

    audio, text = resolve_voice_ref("ngoc_huyen")

    assert audio == str((voice / "ref.wav").resolve())
    assert text == "xin chao"


def test_tts_capabilities_mark_missing_omnivoice_without_crashing(monkeypatch):
    monkeypatch.setattr(
        "app_backend.services.system_capabilities._module_available",
        lambda name: name in {"edge_tts", "gtts"},
    )
    monkeypatch.setattr(
        "app_backend.services.system_capabilities.has_voice_ref",
        lambda: False,
    )
    monkeypatch.delenv("VBEE_API_KEY", raising=False)
    monkeypatch.setattr(
        "app_backend.services.system_capabilities.Settings.load_vbee_tts",
        lambda: {"api_key": ""},
    )

    caps = SystemCapabilitiesService().tts_engines()

    assert caps["edge"]["available"] is True
    assert caps["google"]["available"] is True
    assert caps["vbee"]["available"] is False
    assert caps["omnivoice"]["available"] is False
    assert "f5_vivoice" not in caps


def test_ffmpeg_capability_degrades_when_ffmpeg_missing(monkeypatch):
    monkeypatch.setattr(
        "app_backend.services.system_capabilities.resolve_ffmpeg_bin",
        lambda: (_ for _ in ()).throw(RuntimeError("missing ffmpeg")),
    )

    cap = SystemCapabilitiesService().ffmpeg()

    assert cap["available"] is False
    assert cap["reason"] == "missing ffmpeg"


def test_snapshot_keeps_all_capability_groups(monkeypatch):
    svc = SystemCapabilitiesService()
    monkeypatch.setattr(svc, "ffmpeg", lambda: {"available": True})
    monkeypatch.setattr(svc, "browser", lambda: {"available": False})
    monkeypatch.setattr(svc, "embedding", lambda: {"available": True})
    monkeypatch.setattr(svc, "tts_engines", lambda: {"edge": {"available": True}})

    snap = svc.snapshot()

    assert set(snap) == {"runtime", "ffmpeg", "browser", "embedding", "tts"}
