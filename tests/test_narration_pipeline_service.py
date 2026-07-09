from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app_backend.services.narration_pipeline_service import NarrationPipelineService


@pytest.mark.asyncio
async def test_run_agent_persists_frame_text_and_metadata(monkeypatch, tmp_path):
    saved_text = []
    saved_meta = []

    class FakeProjectService:
        manager = SimpleNamespace(file_path=str(tmp_path / "test.mk"))

        def save_generated_frame_text(self, frame_index, text):
            saved_text.append((frame_index, text))

        def save_generated_frame_ocr(self, frame_index, ocr_text):
            pass  # pipeline Trạm 2 gọi trực tiếp, không qua _persist

        def save_generated_frame_metadata(self, frame_index, meta):
            saved_meta.append((frame_index, meta))

    class FakePipeline:
        async def run(self, _frames, **kwargs):
            kwargs["persist_callback"](
                SimpleNamespace(
                    frame_index=0,
                    narration_text="Một câu kể.",
                    ocr_raw_typed=[
                        {"text": "别以为你爸妈死了就可以不用还钱！", "type": "dialogue"},
                        {"text": "父债子偿\n剩下的钱你必须偿还！", "type": "dialogue"},
                    ],
                )
            )
            return [SimpleNamespace(narration_text="Một câu kể.", error="")]

    monkeypatch.setattr(
        "app_backend.services.narration_pipeline_service.build_v3_pipeline",
        lambda **_kwargs: FakePipeline(),
    )

    svc = NarrationPipelineService(FakeProjectService(), MagicMock())

    await svc._run_agent(
        [{"index": 0, "image": "frame.jpg", "text_export": ""}],
        force=False,
        start_frame_index=0,
        cancel_check=None,
        job_id=None,
    )

    # narration_text được lưu qua save_generated_frame_text
    assert saved_text == [(0, "Một câu kể.")]
    # metadata được lưu, ocr_raw_typed nằm trong metadata
    assert len(saved_meta) == 1
    meta = saved_meta[0][1]
    raw_ocr = meta.get("ocr_raw_typed", [])
    assert len(raw_ocr) == 2
    assert raw_ocr[0].get("text", "") == "别以为你爸妈死了就可以不用还钱！"
