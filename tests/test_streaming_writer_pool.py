import asyncio

from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.models import (
    EnrichedBatch,
    EnrichedEvidence,
    Evidence,
    NarrationContext,
    PermanentContext,
)
import pytest

from app_backend.streaming_pipeline.pools.base import PoolCallError, PoolPausedError
from app_backend.streaming_pipeline.pools.writer import WriterPoolWorker


class CapturingEventHub(EventHub):
    def __init__(self):
        super().__init__()
        self.events = []

    async def publish(self, event: str, data: dict) -> None:
        self.events.append((event, data))


class FailingWriterPoolWorker(WriterPoolWorker):
    async def _process_frame(
        self,
        frame_enriched,
        permanent_ctx,
        narration_ctx,
        ctx_packet=None,
        batch_local_ctx=None,
    ):
        raise PoolCallError("writer", "boom")


class PausedWriterPoolWorker(WriterPoolWorker):
    async def _process_frame(
        self,
        frame_enriched,
        permanent_ctx,
        narration_ctx,
        ctx_packet=None,
        batch_local_ctx=None,
    ):
        raise PoolPausedError("writer", "all accounts limited")


def _make_single_frame_batch():
    evidence = Evidence(
        frame_index=7,
        visual_event="Thanh niên bước vào đại sảnh.",
        ocr_blocks=[],
        characters_visible=[],
        scene="Đại sảnh",
    )
    return EnrichedBatch(
        batch_index=0,
        enriched_evidence=[
            EnrichedEvidence(
                evidence=evidence,
                ocr_classification=[],
                tempo="medium",
            )
        ],
        updated_permanent_ctx=PermanentContext.empty(),
        tempo_plan=["medium"],
    )


def test_writer_fallback_publishes_frame_completed_and_updates_context():
    event_hub = CapturingEventHub()
    worker = FailingWriterPoolWorker(None, event_hub)
    batch = _make_single_frame_batch()
    narration_ctx = NarrationContext.empty()

    async def run():
        return await worker.process_batch(
            enriched_batch=batch,
            permanent_ctx=PermanentContext.empty(),
            narration_ctx=narration_ctx,
            event_hub=event_hub,
            batch_index=0,
        )

    updated_ctx, narrations = asyncio.run(run())

    assert narrations == ["Khung này Thanh niên bước vào đại sảnh."]
    assert updated_ctx.recent_narrations[0] == "Khung này Thanh niên bước vào đại sảnh."
    assert event_hub.events
    event, payload = event_hub.events[0]
    assert event == "streaming_pipeline.frame.completed"
    assert payload["frame_index"] == 7
    assert payload["narration_text"] == "Khung này Thanh niên bước vào đại sảnh."


def test_writer_pause_does_not_fallback_or_publish_frame_completed():
    event_hub = CapturingEventHub()
    worker = PausedWriterPoolWorker(None, event_hub)
    narration_ctx = NarrationContext.empty()

    async def run():
        return await worker.process_batch(
            enriched_batch=_make_single_frame_batch(),
            permanent_ctx=PermanentContext.empty(),
            narration_ctx=narration_ctx,
            event_hub=event_hub,
            batch_index=0,
        )

    with pytest.raises(PoolPausedError):
        asyncio.run(run())

    assert narration_ctx.recent_narrations == []
    assert event_hub.events == []
