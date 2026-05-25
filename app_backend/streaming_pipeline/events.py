"""Pipeline lifecycle events used by streaming workers and UI."""

POOL_PAUSED = "streaming_pipeline.pool.paused"
BATCH_STAGE_CHANGED = "streaming_pipeline.batch.stage_changed"
FRAME_COMPLETED = "streaming_pipeline.frame.completed"


def pool_paused_payload(pool_name: str, reason: str, remaining: float) -> dict:
    return {
        "pool_name": pool_name,
        "reason": reason,
        "estimated_resume_seconds": remaining,
    }


def batch_stage_changed_payload(batch_index: int, stage: str, status: str) -> dict:
    return {
        "batch_index": batch_index,
        "stage": stage,
        "status": status,
    }


def frame_completed_payload(
    *,
    frame_index: int,
    narration_text: str,
    batch_index: int,
    batch_progress: str,
    **extra: object,
) -> dict:
    payload = {
        "frame_index": frame_index,
        "narration_text": narration_text,
        "batch_index": batch_index,
        "batch_progress": batch_progress,
    }
    payload.update(extra)
    return payload
