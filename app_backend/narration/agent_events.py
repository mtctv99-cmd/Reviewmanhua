from __future__ import annotations
import logging
from typing import Any

from app_backend.narration.events import (
    BATCH_STAGE_CHANGED,
    FRAME_COMPLETED,
    batch_stage_changed_payload,
    frame_completed_payload,
)
from app_backend.narration.models import FrameResult

logger = logging.getLogger("MKStudio.Narration.Agent.Events")


async def publish_event(event_hub: Any, event: str, payload: dict) -> None:
    if event_hub is None:
        return
    try:
        await event_hub.publish(event, payload)
    except Exception:  # SSE must never break a run
        logger.exception("agent.publish_failed event=%s", event)


async def emit_stage(event_hub: Any, scene_index: int, stage: str, status: str) -> None:
    await publish_event(
        event_hub,
        BATCH_STAGE_CHANGED,
        batch_stage_changed_payload(batch_index=scene_index, stage=stage, status=status),
    )


async def emit_frame(
    event_hub: Any,
    result: FrameResult,
    scene_index: int,
    completed: int,
    total: int,
    job_id: str | None,
) -> None:
    await publish_event(
        event_hub,
        FRAME_COMPLETED,
        frame_completed_payload(
            frame_index=result.frame_index,
            narration_text=result.narration_text,
            batch_index=scene_index,
            batch_progress=f"{completed}/{total}",
            job_id=job_id,
            critic_score=result.critic_score,
            needs_review=result.needs_review,
        ),
    )
