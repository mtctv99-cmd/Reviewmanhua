"""Vision failure path: fallback FrameResult should carry error, persist and fire progress."""

import pytest

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.models import Evidence, FrameRef
from app_backend.narration.pipeline import NarrationPipeline


class _FakeVision:
    extraction_failed = True

    def __init__(self, **kwargs):
        pass

    async def analyze_batch(self, frames, *, vision_history=None):
        return [Evidence(frame_index=f.index, extraction_failed=True) for f in frames]


class _FakeLogic:
    def __init__(self, **kwargs):
        pass

    async def analyze(self, **kwargs):
        from app_backend.narration.models import LogicOutput

        return LogicOutput(event_summary="", ocr_translations=[])


class _FakeWriter:
    def __init__(self, **kwargs):
        pass

    async def write(self, **kwargs):
        from app_backend.narration.models import WriterOutput

        return WriterOutput(tts_script="")


class _FakeQC:
    def __init__(self, **kwargs):
        pass

    async def review_batch(self, batch):
        return type("QCReport", (), {"status": "pass", "issues": []})()


@pytest.mark.asyncio
async def test_vision_failure_persists_error_and_frame_result_progress(monkeypatch):
    """Vision extraction_failed → FrameResult with error persists and fires progress with frame_result."""
    monkeypatch.setattr("app_backend.narration.pipeline.VisionAnalyzer", _FakeVision)
    monkeypatch.setattr("app_backend.narration.pipeline.LogicAgent", _FakeLogic)
    monkeypatch.setattr("app_backend.narration.pipeline.WriterAgent", _FakeWriter)
    monkeypatch.setattr("app_backend.narration.pipeline.QCRepairAgent", _FakeQC)

    router = object()
    profiles = {
        k: CallProfile(call_site="test") for k in ("vision", "logic", "writer", "critic", "repair")
    }
    pipe = NarrationPipeline(router, profiles, None)

    persisted, progress = [], []
    result = await pipe.run(
        [FrameRef(index=0, image_path="dummy.png")],
        persist_callback=persisted.append,
        on_progress=lambda message, pct, detail: progress.append(detail),
    )

    assert len(result) == 1
    assert result[0].error == "Vision analysis failed"
    assert result[0].frame_index == 0

    assert len(persisted) == 1
    assert persisted[0].error == "Vision analysis failed"

    assert len(progress) >= 1
    last_detail = progress[-1]
    assert last_detail["frame_result"] is not None
    assert last_detail["frame_result"]["error"] == "Vision analysis failed"
