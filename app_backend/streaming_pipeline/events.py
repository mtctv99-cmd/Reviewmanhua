"""Centralized SSE event definitions for the streaming 3-pool narration pipeline.

All SSE events published by the streaming pipeline are defined here as constants
and payload builder functions. Events are published through the existing EventHub
at app_backend/events/hub.py and streamed to clients via the /events/stream endpoint.

Event Types
-----------
FRAME_COMPLETED : streaming_pipeline.frame.completed
    Published after Pool_W completes narration for a single frame.
    Payload: frame_index, narration_text, batch_index, batch_progress

BATCH_STAGE_CHANGED : streaming_pipeline.batch.stage_changed
    Published when a batch transitions between pipeline stages (V→S, S→W).
    Payload: batch_index, stage (vision/summary/writer), status (started/completed)

PIPELINE_COMPLETED : streaming_pipeline.completed
    Published when the entire pipeline finishes processing all batches.
    Payload: total_frames_processed, total_batches, total_duration_seconds, failed_frames

POOL_PAUSED : streaming_pipeline.pool.paused
    Published when a pool encounters a rate-limit and pauses.
    Payload: pool_name (vision/summary/writer), reason, estimated_resume_seconds

PIPELINE_CANCELLED : streaming_pipeline.cancelled
    Published when the pipeline is cancelled by the user.
    Payload: last_completed_frame_index, last_completed_batch_index

PIPELINE_RESUMED : streaming_pipeline.resumed
    Published when the pipeline resumes from a previous checkpoint.
    Payload: batch_index (the batch index being resumed from)

Usage
-----
    from app_backend.streaming_pipeline.events import (
        FRAME_COMPLETED,
        frame_completed_payload,
    )

    await event_hub.publish(FRAME_COMPLETED, frame_completed_payload(
        frame_index=0,
        narration_text="Narration text here",
        batch_index=0,
        batch_progress="1/15",
    ))
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Event type constants
# ---------------------------------------------------------------------------

FRAME_COMPLETED: str = "streaming_pipeline.frame.completed"
"""Published after Pool_W completes narration for a single frame."""

BATCH_STAGE_CHANGED: str = "streaming_pipeline.batch.stage_changed"
"""Published when a batch transitions between pipeline stages."""

PIPELINE_COMPLETED: str = "streaming_pipeline.completed"
"""Published when the entire pipeline finishes all batches."""

POOL_PAUSED: str = "streaming_pipeline.pool.paused"
"""Published when a pool encounters a rate-limit and pauses."""

PIPELINE_CANCELLED: str = "streaming_pipeline.cancelled"
"""Published when the pipeline is cancelled by the user."""

PIPELINE_RESUMED: str = "streaming_pipeline.resumed"
"""Published when the pipeline resumes from a previous checkpoint."""

PIPELINE_FAILED: str = "streaming_pipeline.failed"
"""Published when the pipeline aborts because a pool worker raised."""


# ---------------------------------------------------------------------------
# Payload builder functions
# ---------------------------------------------------------------------------


def frame_completed_payload(
    *,
    frame_index: int,
    narration_text: str,
    batch_index: int,
    batch_progress: str,
) -> dict:
    """Build payload for streaming_pipeline.frame.completed event.

    Args:
        frame_index: The global frame index that was completed.
        narration_text: The narration text produced by Pool_W.
        batch_index: The batch this frame belongs to.
        batch_progress: Progress string like "3/15" (frames done / batch size).

    Returns:
        Dict payload ready for EventHub.publish().
    """
    return {
        "frame_index": frame_index,
        "narration_text": narration_text,
        "batch_index": batch_index,
        "batch_progress": batch_progress,
    }


def batch_stage_changed_payload(
    *,
    batch_index: int,
    stage: str,
    status: str,
) -> dict:
    """Build payload for streaming_pipeline.batch.stage_changed event.

    Args:
        batch_index: The batch index transitioning.
        stage: The pipeline stage — one of "vision", "summary", "writer".
        status: The transition status — one of "started", "completed".

    Returns:
        Dict payload ready for EventHub.publish().
    """
    return {
        "batch_index": batch_index,
        "stage": stage,
        "status": status,
    }


def pipeline_completed_payload(
    *,
    total_frames_processed: int,
    total_batches: int,
    total_duration_seconds: float,
    failed_frames: list[int],
) -> dict:
    """Build payload for streaming_pipeline.completed event.

    Args:
        total_frames_processed: Number of frames that produced narration.
        total_batches: Total number of batches processed.
        total_duration_seconds: Wall-clock duration of the pipeline run.
        failed_frames: List of frame indices that failed narration generation.

    Returns:
        Dict payload ready for EventHub.publish().
    """
    return {
        "total_frames_processed": total_frames_processed,
        "total_batches": total_batches,
        "total_duration_seconds": total_duration_seconds,
        "failed_frames": failed_frames,
    }


def pool_paused_payload(
    *,
    pool_name: str,
    reason: str,
    estimated_resume_seconds: float,
) -> dict:
    """Build payload for streaming_pipeline.pool.paused event.

    Args:
        pool_name: The pool that was paused — one of "vision", "summary", "writer".
        reason: The reason for pausing (e.g., "rate_limit").
        estimated_resume_seconds: Estimated seconds until the pool resumes.

    Returns:
        Dict payload ready for EventHub.publish().
    """
    return {
        "pool_name": pool_name,
        "reason": reason,
        "estimated_resume_seconds": estimated_resume_seconds,
    }


def pipeline_cancelled_payload(
    *,
    last_completed_frame_index: int,
    last_completed_batch_index: int,
) -> dict:
    """Build payload for streaming_pipeline.cancelled event.

    Args:
        last_completed_frame_index: Index of the last frame that completed narration.
        last_completed_batch_index: Index of the last batch that fully completed W.

    Returns:
        Dict payload ready for EventHub.publish().
    """
    return {
        "last_completed_frame_index": last_completed_frame_index,
        "last_completed_batch_index": last_completed_batch_index,
    }


def pipeline_resumed_payload(
    *,
    batch_index: int,
) -> dict:
    """Build payload for streaming_pipeline.resumed event.

    Args:
        batch_index: The batch index being resumed from.

    Returns:
        Dict payload ready for EventHub.publish().
    """
    return {
        "batch_index": batch_index,
    }


def pipeline_failed_payload(
    *,
    error: str,
    last_completed_batch_index: int,
    total_batches: int,
) -> dict:
    """Build payload for streaming_pipeline.failed event.

    Args:
        error: Short error message describing why the pipeline aborted.
        last_completed_batch_index: Last batch index that completed W before the error.
        total_batches: Total number of batches in the run.

    Returns:
        Dict payload ready for EventHub.publish().
    """
    return {
        "error": error,
        "last_completed_batch_index": last_completed_batch_index,
        "total_batches": total_batches,
    }
