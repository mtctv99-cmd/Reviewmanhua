import asyncio
import json

import pytest

from app_backend.services.tts_service import (
    MAX_COMBINED_TTS_CHARS,
    TtsService,
    _resolve_available_tts_engine,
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
                "omnivoice": {"available": False, "reason": "Thiếu OmniVoice runtime."},
            }

    monkeypatch.setattr("app_backend.services.tts_service.SystemCapabilitiesService", FakeCaps)

    try:
        _resolve_available_tts_engine("omnivoice", "")
    except ValueError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected unavailable selected engine to fail")

    assert "omnivoice" in message
    assert "Thiếu OmniVoice" in message
    assert "không tự đổi" in message


def test_resolve_available_tts_engine_keeps_selected_voice(monkeypatch):
    class FakeCaps:
        def tts_engines(self):
            return {
                "edge": {"available": True},
                "google": {"available": True},
                "vbee": {"available": False, "reason": "Thiếu API key Vbee."},
                "omnivoice": {"available": False},
            }

    monkeypatch.setattr("app_backend.services.tts_service.SystemCapabilitiesService", FakeCaps)

    engine, voice, message = _resolve_available_tts_engine("edge", "vi-VN-NamMinhNeural")

    assert engine == "edge"
    assert voice == "vi-VN-NamMinhNeural"
    assert message is None


def test_vbee_synth_uses_unique_temp_file_per_attempt(monkeypatch, tmp_path):
    class FakeProjectService:
        manager = object()

    svc = TtsService(FakeProjectService())
    calls = []

    async def fake_synth_vbee(text, out_path, voice_id):
        calls.append(out_path.name)
        out_path.write_bytes(b"ID3 audio")

    monkeypatch.setattr(svc, "_synth_vbee", fake_synth_vbee)

    asyncio.run(
        svc._synth_selected_engine(
            "xin chào",
            "vbee",
            "1",
            tmp_path / "frame_00001.mp3",
            ref_audio="",
            ref_text="",
            attempt=2,
        )
    )

    assert calls == ["frame_00001.attempt2.tmp.mp3"]
    assert (tmp_path / "frame_00001.mp3").read_bytes() == b"ID3 audio"
    assert not (tmp_path / "frame_00001.tmp.mp3").exists()


def test_vbee_synth_calls_are_serialized(monkeypatch, tmp_path):
    class FakeProjectService:
        manager = object()

    svc = TtsService(FakeProjectService())
    active = 0
    max_active = 0

    async def fake_synth_vbee(text, out_path, voice_id):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        out_path.write_bytes(b"ID3 audio")
        active -= 1

    monkeypatch.setattr(svc, "_synth_vbee", fake_synth_vbee)

    async def run_two():
        await asyncio.gather(
            svc._synth_selected_engine("a", "vbee", "1", tmp_path / "a.mp3", ref_audio="", ref_text=""),
            svc._synth_selected_engine("b", "vbee", "1", tmp_path / "b.mp3", ref_audio="", ref_text=""),
        )

    asyncio.run(run_two())

    assert max_active == 1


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

    async def fake_synth(text, engine, voice_id, out_file, *, ref_audio, ref_text):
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

    async def collect():
        results = []
        async for item in svc.run(
            mode="per_frame",
            engine="edge",
            voice_id="vi-VN-HoaiMyNeural",
            skip_existing_per_frame_files=True,
        ):
            results.append(item)
        return results

    results = asyncio.run(collect())

    frame = results[0]
    assert frame["reused_existing"] is True
    assert sum(1 for r in results if r.get("reused_existing")) >= 1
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
        ref_audio="",
        ref_text="",
    )
    ps.manager.project_settings["pipeline"]["frames"]["0"] = {"tts": meta}
    manifest_path = out_file.with_suffix(out_file.suffix + ".json")
    manifest_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    original_mtime = manifest_path.stat().st_mtime_ns

    import asyncio

    async def collect():
        results = []
        async for item in svc.run(
            mode="per_frame",
            engine="edge",
            voice_id="vi-VN-HoaiMyNeural",
            skip_existing_per_frame_files=True,
        ):
            results.append(item)
        return results

    results = asyncio.run(collect())

    assert sum(1 for r in results if r.get("reused_existing")) >= 1
    assert manifest_path.stat().st_mtime_ns == original_mtime
    assert ps.manager.mark_calls == 0
    assert ps.manager.save_calls == 0


def test_vbee_voices_load_and_save():
    from app_backend.core.settings import Settings

    # Save test vbee settings
    test_voices = [
        {"id": "v1", "name": "Giọng 1", "locale": "Bắc"},
        {"id": "v2", "name": "Giọng 2", "locale": "Nam"},
    ]
    Settings.save_vbee_tts(
        url="https://api.vbee.vn/v1/tts/synthesize", api_key="my-api-key", voices=test_voices
    )

    loaded = Settings.load_vbee_tts()
    assert loaded["url"] == "https://api.vbee.vn/v1/tts/synthesize"
    assert loaded["api_key"] == "my-api-key"
    assert loaded["voices"] == test_voices


def test_vbee_voices_fetch_mocked(monkeypatch):
    import requests

    from app_backend.services.vbee_tts_client import fetch_vbee_voices_from_server

    class MockResponse:
        status_code = 200

        def json(self):
            return {
                "ok": True,
                "data": [
                    {"voice_code": "hn_female_ngochuyen", "name": "Ngọc Huyền", "region": "North"},
                    {"voice_code": "sg_male_namminh", "name": "Nam Minh", "region": "South"},
                ],
            }

        def raise_for_status(self):
            pass

    def mock_get(url, headers=None, timeout=None):
        assert "v1/tts/voices" in url
        assert headers["Authorization"] == "Bearer test-key"
        return MockResponse()

    monkeypatch.setattr(requests, "get", mock_get)

    voices = fetch_vbee_voices_from_server("https://api.vbee.vn/v1/tts/synthesize", "test-key")
    assert len(voices) == 2
    assert voices[0]["id"] == "hn_female_ngochuyen"
    assert voices[0]["name"] == "Ngọc Huyền"
    assert voices[0]["locale"] == "North"
    assert voices[1]["id"] == "sg_male_namminh"


def test_tts_service_options_includes_saved_vbee_voices(monkeypatch):
    from app_backend.core.settings import Settings
    from app_backend.services.tts_service import TtsService

    class FakeProjectService:
        manager = object()

    test_voices = [{"id": "custom_voice_1", "name": "Giọng Tùy Biến 1", "locale": "Bắc"}]
    Settings.save_vbee_tts(
        url="https://api.vbee.vn/v1/tts/synthesize", api_key="test-key", voices=test_voices
    )

    async def mock_list_edge_voices():
        return [{"id": "edge_v1", "name": "Edge 1", "locale": "vi-VN"}]

    monkeypatch.setattr("app_backend.services.tts_service._list_edge_voices", mock_list_edge_voices)

    svc = TtsService(FakeProjectService())
    import asyncio

    opts = asyncio.run(svc.get_options())
    assert opts["voices_by_engine"]["vbee"] == test_voices
