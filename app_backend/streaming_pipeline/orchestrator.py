"""Batch orchestrator — coordinates V→S→W pipelining across 3 pools.

Manages concurrency via asyncio.Semaphore (1 per pool type) and asyncio.Queue
for inter-pipeline communication. Runs all 3 pipeline coroutines concurrently
via asyncio.gather, enabling V(N+1) to overlap with S(N) and W(N-1).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Callable

from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.context import ContextManager
from app_backend.streaming_pipeline.events import (
    BATCH_STAGE_CHANGED,
    batch_stage_changed_payload,
)
from app_backend.streaming_pipeline.models import (
    BatchLocalContext,
    EnrichedBatch,
    PermanentContext,
    PipelineProgress,
    StreamingPipelineSettings,
)
from app_backend.streaming_pipeline.pools.summary import SummaryPoolWorker
from app_backend.streaming_pipeline.pools.vision import VisionPoolWorker
from app_backend.streaming_pipeline.pools.writer import WriterPoolWorker
from app_backend.streaming_pipeline.state_machine import BatchState, BatchStateMachine

logger = logging.getLogger(__name__)


class BatchOrchestrator:
    """Manages the pipelining of batches across 3 pools (V→S→W).

    Runs as an async task, coordinating dependencies between pools using
    queues and enforcing pool exclusivity with semaphores.

    Pipelining rules:
    - V(N+1) starts immediately when V(N) finishes (no wait for S/W of N)
    - S(N) starts when V(N) finishes (depends on V output)
    - W(N) starts when S(N) finishes (depends on S output)
    - At most 1 instance of each pool type active at any time
    """

    def __init__(
        self,
        context_manager: ContextManager,
        vision_worker: VisionPoolWorker,
        summary_worker: SummaryPoolWorker,
        writer_worker: WriterPoolWorker,
        event_hub: EventHub,
        settings: StreamingPipelineSettings,
    ) -> None:
        self._context_manager = context_manager
        self._vision_worker = vision_worker
        self._summary_worker = summary_worker
        self._writer_worker = writer_worker
        self._event_hub = event_hub
        self._settings = settings
        self._state_machine = BatchStateMachine()

    async def run_all_batches(
        self,
        frames: list[dict],
        on_progress: Callable[[int, int, str], Any] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        resume_from_batch: int = 0,
        update_progress: bool = True,
        job_id: str | None = None,
    ) -> list[str]:
        """Coordinate the full V→S→W pipeline across all batches.

        Args:
            frames: List of all frame dicts (each with "path" and "index").
            on_progress: Callback(batch_index, total_batches, status) for progress.
            cancel_check: Callable returning True if pipeline should be cancelled.
            resume_from_batch: Batch index to resume from (for crash recovery).
            update_progress: When False, do not write to pipeline_progress.json.
                Used by single-frame runs that share the project context but
                must not corrupt the batch checkpoint.

        Returns:
            List of all narration texts produced across all batches.
        """
        batches = self._split_into_batches(frames)
        total_batches = len(batches)
        batches_to_process = total_batches - resume_from_batch

        if batches_to_process <= 0:
            return []

        # Semaphores: at most 1 of each pool type active at a time
        v_sem = asyncio.Semaphore(1)
        s_sem = asyncio.Semaphore(1)
        w_sem = asyncio.Semaphore(1)

        # Queues for inter-pipeline communication
        # V puts (batch_index, batch_local_ctx) on s_queue when done
        s_queue: asyncio.Queue[tuple[int, BatchLocalContext] | None] = asyncio.Queue()
        # S puts (batch_index, enriched_batch, updated_permanent_ctx) on w_queue when done
        w_queue: asyncio.Queue[tuple[int, EnrichedBatch, PermanentContext] | None] = asyncio.Queue()

        # Collect all narrations across batches
        all_narrations: list[str] = []
        # Track errors for reporting
        pipeline_error: Exception | None = None

        async def v_pipeline() -> None:
            """Process batches through Pool_V sequentially, feeding s_queue."""
            nonlocal pipeline_error
            try:
                for i in range(resume_from_batch, total_batches):
                    if cancel_check and cancel_check():
                        logger.info("orchestrator.v_pipeline.cancelled at batch %d", i)
                        break

                    async with v_sem:
                        # Transition state: PENDING_V -> V_RUNNING
                        self._state_machine.transition(i, BatchState.V_RUNNING)
                        await self._emit_stage_changed(i, "vision", "started")

                        # Reset batch local context for this batch
                        batch_local_ctx = BatchLocalContext.empty()

                        # Read current permanent context (may lag by 1 batch — accepted)
                        permanent_ctx = self._context_manager.read_permanent()

                        # Process the batch through Pool_V
                        batch_local_ctx = await self._vision_worker.process_batch(
                            frames=batches[i],
                            permanent_ctx=permanent_ctx,
                            batch_local_ctx=batch_local_ctx,
                            cancel_check=cancel_check,
                        )

                        # Persist batch local context
                        self._context_manager.write_batch_local(batch_local_ctx)

                        # Transition: V_RUNNING -> V_DONE_PENDING_S
                        self._state_machine.transition(i, BatchState.V_DONE_PENDING_S)
                        await self._emit_stage_changed(i, "vision", "completed")

                        # Put result on s_queue for Pool_S to consume
                        await s_queue.put((i, batch_local_ctx))

            except Exception as exc:
                logger.error("orchestrator.v_pipeline.error: %s", str(exc))
                pipeline_error = exc
            finally:
                # Signal completion to s_pipeline
                await s_queue.put(None)

        async def s_pipeline() -> None:
            """Consume from s_queue, process through Pool_S, feed w_queue."""
            nonlocal pipeline_error
            try:
                while True:
                    item = await s_queue.get()
                    if item is None:
                        # V pipeline is done
                        break

                    batch_idx, batch_local_ctx = item

                    if cancel_check and cancel_check():
                        logger.info("orchestrator.s_pipeline.cancelled at batch %d", batch_idx)
                        break

                    async with s_sem:
                        # Transition: V_DONE_PENDING_S -> S_RUNNING
                        self._state_machine.transition(batch_idx, BatchState.S_RUNNING)
                        await self._emit_stage_changed(batch_idx, "summary", "started")

                        # Read current permanent context
                        permanent_ctx = self._context_manager.read_permanent()

                        # Process through Pool_S
                        updated_permanent_ctx, enriched_batch = (
                            await self._summary_worker.process_batch(
                                evidence_list=batch_local_ctx.evidence_buffer,
                                unmatched_chars=batch_local_ctx.unmatched_chars_buffer,
                                permanent_ctx=permanent_ctx,
                            )
                        )

                        # Set the batch_index on the enriched batch
                        enriched_batch.batch_index = batch_idx

                        # Persist updated permanent context
                        self._context_manager.write_permanent(updated_permanent_ctx)

                        # Transition: S_RUNNING -> S_DONE_PENDING_W
                        self._state_machine.transition(batch_idx, BatchState.S_DONE_PENDING_W)
                        await self._emit_stage_changed(batch_idx, "summary", "completed")

                        # Put result on w_queue for Pool_W to consume
                        await w_queue.put((batch_idx, enriched_batch, updated_permanent_ctx))

            except Exception as exc:
                logger.error("orchestrator.s_pipeline.error: %s", str(exc))
                pipeline_error = exc
            finally:
                # Signal completion to w_pipeline
                await w_queue.put(None)

        async def w_pipeline() -> None:
            """Consume from w_queue, process through Pool_W, collect narrations."""
            nonlocal pipeline_error
            try:
                while True:
                    item = await w_queue.get()
                    if item is None:
                        # S pipeline is done
                        break

                    batch_idx, enriched_batch, updated_permanent_ctx = item

                    if cancel_check and cancel_check():
                        logger.info("orchestrator.w_pipeline.cancelled at batch %d", batch_idx)
                        break

                    async with w_sem:
                        # Transition: S_DONE_PENDING_W -> W_RUNNING
                        self._state_machine.transition(batch_idx, BatchState.W_RUNNING)
                        await self._emit_stage_changed(batch_idx, "writer", "started")

                        # Read current narration context
                        narration_ctx = self._context_manager.read_narration()

                        # Process through Pool_W
                        updated_narration_ctx, narrations = (
                            await self._writer_worker.process_batch(
                                enriched_batch=enriched_batch,
                                permanent_ctx=updated_permanent_ctx,
                                narration_ctx=narration_ctx,
                                event_hub=self._event_hub,
                                batch_index=batch_idx,
                                cancel_check=cancel_check,
                                job_id=job_id,
                            )
                        )

                        expected_narrations = len(enriched_batch.enriched_evidence)
                        if len(narrations) != expected_narrations:
                            raise RuntimeError(
                                f"Writer returned {len(narrations)}/{expected_narrations} narrations for batch {batch_idx}"
                            )

                        # Persist updated narration context
                        self._context_manager.write_narration(updated_narration_ctx)

                        # Collect narrations
                        all_narrations.extend(narrations)

                        # Transition: W_RUNNING -> COMPLETED
                        self._state_machine.transition(batch_idx, BatchState.COMPLETED)
                        await self._emit_stage_changed(batch_idx, "writer", "completed")

                        # Update progress
                        if update_progress:
                            self._update_progress(batch_idx, total_batches, len(frames))

                        # Notify progress callback
                        if on_progress:
                            completed_batches = batch_idx + 1
                            completed_frames = min(completed_batches * self._settings.batch_size, len(frames))
                            progress_pct = int((completed_batches / total_batches) * 100)
                            current_frame = min(completed_frames, len(frames))
                            on_progress(
                                f"Đang xử lý khung {current_frame}/{len(frames)}…",
                                progress_pct,
                                {
                                    "phase": "completed",
                                    "completed": completed_frames,
                                    "current_frame": current_frame,
                                    "total_frames": len(frames),
                                    "batch_index": batch_idx,
                                    "total_batches": total_batches,
                                },
                            )

            except Exception as exc:
                logger.error("orchestrator.w_pipeline.error: %s", str(exc))
                pipeline_error = exc

        # Run all 3 pipelines concurrently
        await asyncio.gather(v_pipeline(), s_pipeline(), w_pipeline())

        # If any pipeline raised, propagate to the service so it can mark the
        # run as failed instead of silently reporting completed.
        if pipeline_error is not None:
            logger.error(
                "orchestrator.run_all_batches.pipeline_error: %s",
                str(pipeline_error),
            )
            raise pipeline_error

        return all_narrations

    def _split_into_batches(self, frames: list[dict]) -> list[list[dict]]:
        """Split frames into batches of settings.batch_size."""
        batch_size = self._settings.batch_size
        return [
            frames[i : i + batch_size]
            for i in range(0, len(frames), batch_size)
        ]

    async def _emit_stage_changed(
        self, batch_index: int, stage: str, status: str
    ) -> None:
        """Emit SSE event for batch stage transition."""
        await self._event_hub.publish(
            BATCH_STAGE_CHANGED,
            batch_stage_changed_payload(
                batch_index=batch_index,
                stage=stage,
                status=status,
            ),
        )

    def _update_progress(
        self, batch_index: int, total_batches: int, total_frames: int
    ) -> None:
        """Persist pipeline progress after a batch completes W."""
        progress = PipelineProgress(
            last_completed_batch_index=batch_index,
            total_batches=total_batches,
            total_frames=total_frames,
            status="running",
            last_updated=datetime.now(timezone.utc).isoformat(),
        )
        self._context_manager.write_progress(progress)
