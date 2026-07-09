from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app_backend.services.narration_pipeline_service import NarrationPipelineService


@pytest.mark.asyncio
async def test_run_agent_persists_ocr_raw_typed_text(monkeypatch, tmp_path):
    saved_ocr = []

    class FakeProjectService:
        manager = SimpleNamespace(file_path=str(tmp_path / "test.mk"))

        def save_generated_frame_text(self, _frame_index, _text):
            pass

        def save_generated_frame_ocr(self, frame_index, ocr_text):
            saved_ocr.append((frame_index, ocr_text))

        def save_generated_frame_metadata(self, _frame_index, _meta):
            pass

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

    assert saved_ocr == [
        (0, "别以为你爸妈死了就可以不用还钱！\n父债子偿\n剩下的钱你必须偿还！")
    ]
