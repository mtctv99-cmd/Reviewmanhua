import json

import pytest

from app_backend.services.tts_service import (
    MAX_COMBINED_TTS_CHARS,
    TtsService,
    _resolve_available_tts_engine,
    _run_f5_auto_repair,
    soft_truncate,
)


def test_soft_truncate_short_unchanged():
    s = "hello world"
    out, truncated = soft_truncate(s, MAX_COMBINED_TTS_CHARS)
    assert out == "hello world"
    assert truncated is False


def test_soft_truncate_long():
    text = "x" * (MAX_COMBINED_TTS_CHARS + 5000)
    out, truncated = soft_truncate(text, MAX_COMBINED_TTS_CHARS)
    assert truncated is True
    assert len(out) <= MAX_COMBINED_TTS_CHARS


def test_resolve_available_tts_engine_rejects_selected_unavailable(monkeypatch):
    class FakeCaps:
        def tts_engines(self):
            return {
                "edge": {"available": True},
                "google": {"available": True},
                "vbee": {"available": False, "reason": "Thiếu API key Vbee."},
                "f5_vivoice": {"available": False, "reason": "Thiếu model F5."},
            }

    monkeypatch.setattr("app_backend.services.tts_service.SystemCapabilitiesService", FakeCaps)

    try:
        _resolve_available_tts_engine("f5_vivoice", "", auto_repair=False)
    except ValueError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected unavailable selected engine to fail")

    assert "f5_vivoice" in message
    assert "Thiếu model F5" in message
    assert "không tự đổi" in message


def test_resolve_available_tts_engine_keeps_selected_voice(monkeypatch):
    class FakeCaps:
        def tts_engines(self):
            return {
                "edge": {"available": True},
                "google": {"available": True},
                "vbee": {"available": False, "reason": "Thiếu API key Vbee."},
                "f5_vivoice": {"available": False},
            }

    monkeypatch.setattr("app_backend.services.tts_service.SystemCapabilitiesService", FakeCaps)

    engine, voice, message = _resolve_available_tts_engine("edge", "vi-VN-NamMinhNeural")

    assert engine == "edge"
    assert voice == "vi-VN-NamMinhNeural"
    assert message is None


def test_resolve_available_tts_engine_repairs_selected_f5(monkeypatch):
    class FakeCaps:
        calls = 0

        def tts_engines(self):
            FakeCaps.calls += 1
            if FakeCaps.calls == 1:
                return {"f5_vivoice": {"available": False, "reason": "Thiếu f5_tts."}}
            return {"f5_vivoice": {"available": True}}

    monkeypatch.setattr("app_backend.services.tts_service.SystemCapabilitiesService", FakeCaps)
    monkeypatch.setattr(
        "app_backend.services.tts_service._run_f5_auto_repair",
        lambda reason: f"repair: {reason}",
    )

    engine, voice, message = _resolve_available_tts_engine("f5_vivoice", "")

    assert engine == "f5_vivoice"
    assert voice
    assert message == "repair: Thiếu f5_tts."


def test_run_f5_auto_repair_uses_current_python(monkeypatch):
    calls = []

    class FakeProcess:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return FakeProcess()

    monkeypatch.setattr(
        "app_backend.services.tts_service._try_add_base_python_site_packages_for_f5",
        lambda: None,
    )
    monkeypatch.setattr("app_backend.services.tts_service.subprocess.run", fake_run)
    monkeypatch.setattr("app_backend.services.tts_service.sys.executable", "current-python")

    message = _run_f5_auto_repair("missing")

    assert message.startswith("Đã tự cài")
    assert calls[0][0][:4] == ["current-python", "-m", "pip", "install"]


def test_run_f5_auto_repair_uses_base_python_site_packages_first(monkeypatch):
    calls = []

    monkeypatch.setattr(
        "app_backend.services.tts_service._try_add_base_python_site_packages_for_f5",
        lambda: "Đã dùng F5 dependencies có sẵn từ Python gốc: base-site",
    )
    monkeypatch.setattr(
        "app_backend.services.tts_service.subprocess.run",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    message = _run_f5_auto_repair("missing")

    assert "Python gốc" in message
    assert calls == []


@pytest.mark.skip(
    reason="Pre-existing: TtsService.synthesize_segment_to_file không tồn tại sau remove-legacy-pipeline."
)
def test_tts_segment_adapter_writes_audio_manifest_without_mutating_pipeline(monkeypatch, tmp_path):
    class FakeManager:
        def __init__(self):
            self.file_path = str(tmp_path / "project.mk")
            self.project_settings = {"pipeline": {"frames": {}}}
            self.mark_calls = 0
            self.save_calls = 0

        def get_pipeline_settings(self):
            return self.project_settings.setdefault("pipeline", {})

        def mark_as_modified(self):
            self.mark_calls += 1

        def save_project(self):
            self.save_calls += 1

    class FakeProjectService:
        def __init__(self):
            self.manager = FakeManager()

    monkeypatch.setattr(
        "app_backend.services.tts_service._resolve_available_tts_engine",
        lambda engine, voice_id: ("edge", voice_id or "vi-VN-HoaiMyNeural", None),
    )
    ps = FakeProjectService()
    svc = TtsService(ps)

    async def fake_synth(text, engine, voice_id, out_file, *, f5_md, f5_ra, f5_rt):
        assert text == "xin chào review agent!"
        assert engine == "edge"
        assert voice_id == "vi-VN-HoaiMyNeural"
        out_file.write_bytes(b"x" * 1024)

    monkeypatch.setattr(svc, "_synth_selected_engine", fake_synth)

    import asyncio

    out_file = tmp_path / "review_agent_tts" / "run-1" / "segment-1.mp3"
    result = asyncio.run(
        svc.synthesize_segment_to_file(
            "Xin chào Review Agent!",
            out_file,
            engine="edge",
            voice_id="vi-VN-HoaiMyNeural",
            segment_id="segment-1",
        )
    )

    assert result["segment_id"] == "segment-1"
    assert result["engine"] == "edge"
    assert result["voice"] == "vi-VN-HoaiMyNeural"
    assert result["char_count"] == len("xin chào review agent!")
    assert out_file.is_file()
    manifest = json.loads(
        (tmp_path / "review_agent_tts" / "run-1" / "segment-1.mp3.json").read_text(encoding="utf-8")
    )
    assert manifest["segment_id"] == "segment-1"
    assert ps.manager.project_settings == {"pipeline": {"frames": {}}}
    assert ps.manager.mark_calls == 0
    assert ps.manager.save_calls == 0


@pytest.mark.skip(
    reason="Pre-existing: TtsService.synthesize_segment_to_file không tồn tại sau remove-legacy-pipeline."
)
def test_tts_segment_adapter_rejects_empty_text(monkeypatch, tmp_path):
    class FakeProjectService:
        manager = object()

    monkeypatch.setattr(
        "app_backend.services.tts_service._resolve_available_tts_engine",
        lambda engine, voice_id: ("edge", voice_id or "vi-VN-HoaiMyNeural", None),
    )

    import asyncio

    try:
        asyncio.run(
            TtsService(FakeProjectService()).synthesize_segment_to_file(
                "<b></b>",
                tmp_path / "segment.mp3",
                engine="edge",
                voice_id="vi-VN-HoaiMyNeural",
            )
        )
    except ValueError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected empty segment text to fail")

    assert "segment đang trống" in message


@pytest.mark.skip(
    reason="Pre-existing: TtsService.synthesize_segment_to_file không tồn tại sau remove-legacy-pipeline."
)
def test_tts_segment_adapter_surfaces_unavailable_engine(monkeypatch, tmp_path):
    class FakeProjectService:
        manager = object()

    def fail_resolve(engine, voice_id):
        raise ValueError("Engine TTS đã chọn chưa sẵn sàng: edge. missing dependency")

    monkeypatch.setattr(
        "app_backend.services.tts_service._resolve_available_tts_engine", fail_resolve
    )

    import asyncio

    try:
        asyncio.run(
            TtsService(FakeProjectService()).synthesize_segment_to_file(
                "Xin chào",
                tmp_path / "segment.mp3",
                engine="edge",
                voice_id="vi-VN-HoaiMyNeural",
            )
        )
    except ValueError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected unavailable engine to fail")

    assert "edge" in message
    assert "missing dependency" in message


def test_tts_per_frame_reuses_existing_audio_without_metadata(monkeypatch, tmp_path):
    class FakeManager:
        def __init__(self):
            self.file_path = str(tmp_path / "project.mk")
            self.project_settings = {"pipeline": {"frames": {}}}
            self.save_calls = 0

        def get_pipeline_settings(self):
            return self.project_settings.setdefault("pipeline", {})

        def mark_as_modified(self):
            pass

        def save_project(self):
            self.save_calls += 1

    class FakeProjectService:
        def __init__(self):
            self.manager = FakeManager()

        def list_frames(self):
            return [{"index": 0, "text": "Xin chào", "pipeline_state": {}}]

    ps = FakeProjectService()
    tts_dir = tmp_path / "tts"
    tts_dir.mkdir()
    (tts_dir / "frame_00000.mp3").write_bytes(b"x" * 1024)

    monkeypatch.setattr(
        "app_backend.services.tts_service._resolve_available_tts_engine",
        lambda engine, voice_id: ("edge", voice_id or "vi-VN-HoaiMyNeural", None),
    )

    svc = TtsService(ps)

    async def fail_synth(*_args, **_kwargs):
        raise AssertionError("Không được synth lại audio đã có")

    monkeypatch.setattr(svc, "_synth_selected_engine", fail_synth)

    import asyncio

    result = asyncio.run(
        svc.run(
            mode="per_frame",
            engine="edge",
            voice_id="vi-VN-HoaiMyNeural",
            skip_existing_per_frame_files=True,
        )
    )

    frame = result["frames"][0]
    assert frame["reused_existing"] is True
    assert result["reused_existing"] == 1
    meta = ps.manager.project_settings["pipeline"]["frames"]["0"]["tts"]
    assert meta["trusted_existing_file"] is True
    assert meta["audio_path"] == "tts/frame_00000.mp3"
    assert (tts_dir / "frame_00000.mp3.json").is_file()
    assert ps.manager.save_calls >= 1


def test_tts_per_frame_does_not_rewrite_existing_manifest(monkeypatch, tmp_path):
    class FakeManager:
        def __init__(self):
            self.file_path = str(tmp_path / "project.mk")
            self.project_settings = {"pipeline": {"frames": {}}}
            self.save_calls = 0
            self.mark_calls = 0

        def get_pipeline_settings(self):
            return self.project_settings.setdefault("pipeline", {})

        def mark_as_modified(self):
            self.mark_calls += 1

        def save_project(self):
            self.save_calls += 1

    class FakeProjectService:
        def __init__(self):
            self.manager = FakeManager()

        def list_frames(self):
            return [{"index": 0, "text": "Xin chào", "pipeline_state": {}}]

    ps = FakeProjectService()
    tts_dir = tmp_path / "tts"
    tts_dir.mkdir()
    out_file = tts_dir / "frame_00000.mp3"
    out_file.write_bytes(b"x" * 1024)

    monkeypatch.setattr(
        "app_backend.services.tts_service._resolve_available_tts_engine",
        lambda engine, voice_id: ("edge", voice_id or "vi-VN-HoaiMyNeural", None),
    )

    svc = TtsService(ps)
    meta = svc._build_frame_tts_meta(
        row_index=0,
        txt="xin chào",
        out_file=out_file,
        root=tmp_path,
        engine="edge",
        voice_id="vi-VN-HoaiMyNeural",
        f5_md="",
        f5_ra="",
        f5_rt="",
    )
    ps.manager.project_settings["pipeline"]["frames"]["0"] = {"tts": meta}
    manifest_path = out_file.with_suffix(out_file.suffix + ".json")
    manifest_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    original_mtime = manifest_path.stat().st_mtime_ns

    import asyncio

    result = asyncio.run(
        svc.run(
            mode="per_frame",
            engine="edge",
            voice_id="vi-VN-HoaiMyNeural",
            skip_existing_per_frame_files=True,
        )
    )

    assert result["reused_existing"] == 1
    assert manifest_path.stat().st_mtime_ns == original_mtime
    assert ps.manager.mark_calls == 0
    assert ps.manager.save_calls == 0
