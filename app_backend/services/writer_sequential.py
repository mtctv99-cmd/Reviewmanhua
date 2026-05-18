"""
Writer Sequential Processor for batch text generation.

This module implements sequential writer processing that:
- Processes frames in order (0→N)
- Reads vision results from JSON[4]
- Reads previous frame text from JSON[2]
- Maintains continuity state between frames
- Writes generated text to JSON[2]

Features:
- Sequential processing (each frame waits for previous)
- Continuity state threading
- Progress tracking via callbacks
- Graceful cancellation support
- Resume capability from any frame
"""

import logging
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("MKStudio.WriterSequential")


class WriterSequentialProcessor:
    """
    Sequential processor for writer batch processing.

    Processes frames one by one in order, maintaining continuity state
    between frames for story coherence.
    """

    def __init__(
        self,
        runtime: Any,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        """
        Initialize writer sequential processor.

        Args:
            runtime: Runtime/service instance used by the caller
            progress_callback: Callback for progress updates
        """
        self.runtime = runtime
        self.progress_callback = progress_callback
        self._cancelled = False

    def process_batch(
        self,
        start_frame_index: int = 0,
        force: bool = False,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> Dict[str, Any]:
        """
        Process frames sequentially from start_frame_index to end.

        Args:
            start_frame_index: Starting frame index (default: 0)
            force: Force reprocess even if text exists
            cancel_check: Function to check if processing should be cancelled

        Returns:
            Summary dict with:
                - total: Total frames processed
                - completed: Successfully completed frames
                - failed: Failed frames
                - skipped: Skipped frames (already had text)
                - duration_sec: Total processing time
        """
        start_time = time.time()
        self._cancelled = False

        # Get project data
        rows = self.runtime.project_manager.get_project_data()
        total_frames = len(rows)

        if start_frame_index >= total_frames:
            return {
                "total": 0,
                "completed": 0,
                "failed": 0,
                "skipped": 0,
                "duration_sec": 0.0,
                "cancelled": False,
            }

        # Determine frames to process
        frame_indices = list(range(start_frame_index, total_frames))

        # Filter out frames that already have text if not force
        if not force:
            frames_to_process = []
            for idx in frame_indices:
                existing_text = rows[idx][2] if len(rows[idx]) > 2 else ""
                if not existing_text or existing_text.strip() == "":
                    frames_to_process.append(idx)
            frame_indices = frames_to_process

        if not frame_indices:
            return {
                "total": 0,
                "completed": 0,
                "failed": 0,
                "skipped": total_frames - start_frame_index,
                "duration_sec": 0.0,
                "cancelled": False,
            }

        total = len(frame_indices)
        completed = 0
        failed = 0
        skipped = 0
        failed_frames = []

        logger.info(f"Starting writer batch: {total} frames (sequential)")

        # Load initial continuity state from previous frame
        continuity_state = self._load_continuity_state(start_frame_index)

        # Process frames sequentially
        for i, frame_index in enumerate(frame_indices):
            # Check cancellation
            if self._cancelled or (cancel_check and cancel_check()):
                logger.info("Writer batch cancelled by user")
                self._cancelled = True
                break

            try:
                # Process single frame
                result = self._process_frame(
                    frame_index=frame_index,
                    continuity_state=continuity_state,
                    force=force,
                )

                if result["status"] == "completed":
                    completed += 1
                    # Update continuity state for next frame
                    continuity_state = result.get("continuity_state", continuity_state)
                elif result["status"] == "failed":
                    failed += 1
                    failed_frames.append(frame_index)
                elif result["status"] == "skipped":
                    skipped += 1

                # Progress callback
                if self.progress_callback:
                    self.progress_callback(
                        {
                            "type": "writer.frame_completed",
                            "frame_index": frame_index,
                            "status": result["status"],
                            "progress": (i + 1) / total,
                            "completed": completed,
                            "failed": failed,
                            "skipped": skipped,
                            "total": total,
                        }
                    )

            except Exception as e:
                logger.error(f"Unexpected error processing frame {frame_index}: {e}")
                failed += 1
                failed_frames.append(frame_index)

                # Progress callback for error
                if self.progress_callback:
                    self.progress_callback(
                        {
                            "type": "writer.frame_completed",
                            "frame_index": frame_index,
                            "status": "failed",
                            "progress": (i + 1) / total,
                            "completed": completed,
                            "failed": failed,
                            "skipped": skipped,
                            "total": total,
                            "error": str(e),
                        }
                    )

        duration_sec = time.time() - start_time

        summary = {
            "total": total,
            "completed": completed,
            "failed": failed,
            "skipped": skipped,
            "failed_frames": failed_frames,
            "duration_sec": duration_sec,
            "cancelled": self._cancelled,
        }

        logger.info(
            f"Writer batch complete: {completed}/{total} completed, "
            f"{failed} failed, {skipped} skipped in {duration_sec:.1f}s"
        )

        return summary

    def _load_continuity_state(self, start_frame_index: int) -> Dict[str, Any]:
        """
        Load continuity state from previous frame.

        Args:
            start_frame_index: Starting frame index

        Returns:
            Continuity state dict or empty dict if no previous frame
        """
        if start_frame_index == 0:
            return {}

        # Look backwards for the most recent frame with continuity state
        rows = self.runtime.project_manager.get_project_data()
        for frame_index in range(start_frame_index - 1, -1, -1):
            if len(rows[frame_index]) > 3 and isinstance(rows[frame_index][3], dict):
                pipeline_state = rows[frame_index][3]
                if "continuity_state" in pipeline_state:
                    logger.info(f"Loaded continuity state from frame {frame_index}")
                    return pipeline_state["continuity_state"]

        return {}

    def _process_frame(
        self,
        frame_index: int,
        continuity_state: Dict[str, Any],
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        Process a single frame.

        Args:
            frame_index: Frame index to process
            continuity_state: Continuity state from previous frame
            force: Force reprocess even if text exists

        Returns:
            Result dict with status, continuity_state, error
        """
        rows = self.runtime.project_manager.get_project_data()

        # Check if frame already has text
        if not force:
            existing_text = rows[frame_index][2] if len(rows[frame_index]) > 2 else ""
            if existing_text and existing_text.strip() != "":
                return {
                    "status": "skipped",
                    "frame_index": frame_index,
                    "continuity_state": continuity_state,
                }

        # Load vision result from JSON[4]
        vision_result = self._load_vision_result(frame_index)
        if not vision_result:
            logger.warning(f"Frame {frame_index} has no vision result, skipping")
            return {
                "status": "failed",
                "frame_index": frame_index,
                "error": "No vision result",
                "continuity_state": continuity_state,
            }

        # Load previous frame texts for context
        previous_texts = self._load_previous_texts(frame_index, window_size=3)

        try:
            # Run writer processing through runtime
            result = self.runtime._run_writer_for_frame(
                frame_index=frame_index,
                vision_result=vision_result,
                previous_texts=previous_texts,
                continuity_state=continuity_state,
            )

            # Save text to JSON[2]
            generated_text = result.get("text", "")
            self.runtime.project_manager.update_frame_text(
                frame_index,
                generated_text,
                record_history=False,
                emit_change=False,
            )

            # Save continuity state to pipeline_state
            new_continuity_state = result.get("continuity_state", continuity_state)
            self.runtime.project_manager.update_frame_pipeline_state_inline(
                frame_index,
                {
                    "writer_status": "completed",
                    "continuity_state": new_continuity_state,
                },
                record_history=False,
                emit_change=False,
            )

            return {
                "status": "completed",
                "frame_index": frame_index,
                "continuity_state": new_continuity_state,
            }

        except Exception as e:
            logger.error(f"Writer processing failed for frame {frame_index}: {e}")
            return {
                "status": "failed",
                "frame_index": frame_index,
                "error": str(e),
                "continuity_state": continuity_state,
            }

    def _load_vision_result(self, frame_index: int) -> Optional[Dict[str, Any]]:
        """
        Load vision result from JSON[4].

        Args:
            frame_index: Frame index

        Returns:
            Vision result dict or None if not found
        """
        return self.runtime.project_manager.get_frame_vision(frame_index)

    def _load_previous_texts(self, frame_index: int, window_size: int = 3) -> List[str]:
        """
        Load previous frame texts for context.

        Args:
            frame_index: Current frame index
            window_size: Number of previous frames to load

        Returns:
            List of previous texts (most recent first)
        """
        rows = self.runtime.project_manager.get_project_data()
        previous_texts = []

        for i in range(frame_index - 1, max(-1, frame_index - window_size - 1), -1):
            if i >= 0 and len(rows[i]) > 2:
                text = rows[i][2]
                if text and text.strip():
                    previous_texts.append(text)

        return previous_texts

    def cancel(self) -> None:
        """Cancel the current batch processing."""
        self._cancelled = True
        logger.info("Writer batch cancellation requested")
