"""
Vision Worker Pool for parallel vision analysis processing.

This module implements a worker pool that processes vision analysis for multiple frames
in parallel using ThreadPoolExecutor. Each worker runs vision analysis independently
and writes results to the project JSON file.

Features:
- Parallel processing with configurable pool size (default: 3)
- Round-robin frame distribution across workers
- Retry logic with exponential backoff (max 3 attempts)
- Progress tracking via callbacks
- Graceful cancellation support
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("MKStudio.VisionWorkerPool")


class VisionWorkerPool:
    """
    Worker pool for parallel vision analysis processing.

    Each worker processes frames independently in parallel, with automatic retry
    on failure and progress callbacks for UI updates.
    """

    def __init__(
        self,
        pool_size: int = 3,
        retry_max: int = 3,
        retry_delay_ms: int = 1000,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ):
        """
        Initialize vision worker pool.

        Args:
            pool_size: Number of parallel workers (default: 3)
            retry_max: Maximum retry attempts per frame (default: 3)
            retry_delay_ms: Delay between retries in milliseconds (default: 1000)
            progress_callback: Callback for progress updates
        """
        self.pool_size = pool_size
        self.retry_max = retry_max
        self.retry_delay_ms = retry_delay_ms
        self.progress_callback = progress_callback
        self._cancelled = False

    def process_batch(
        self,
        frame_indices: List[int],
        vision_fn: Callable[[int], Dict[str, Any]],
        save_fn: Callable[[int, Dict[str, Any]], None],
        force: bool = False,
        skip_completed: bool = True,
    ) -> Dict[str, Any]:
        """
        Process a batch of frames with parallel vision analysis.

        Args:
            frame_indices: List of frame indices to process
            vision_fn: Function to run vision analysis for a frame
            save_fn: Function to save vision result to storage
            force: Force reprocess even if vision result exists
            skip_completed: Skip frames that already have vision results

        Returns:
            Summary dict with:
                - total: Total frames processed
                - completed: Successfully completed frames
                - failed: Failed frames after retries
                - skipped: Skipped frames (already had results)
                - retried: Frames that needed retry
                - duration_sec: Total processing time
        """
        start_time = time.time()
        self._cancelled = False

        total = len(frame_indices)
        completed = 0
        failed = 0
        skipped = 0
        retried = 0
        failed_frames = []

        logger.info(f"Starting vision batch: {total} frames with {self.pool_size} workers")

        frames_to_process = frame_indices

        logger.info(f"Vision batch: processing {len(frames_to_process)} frames")

        # Process frames in parallel
        with ThreadPoolExecutor(max_workers=self.pool_size) as executor:
            # Submit all frames to workers
            future_to_frame = {}
            for frame_index in frames_to_process:
                worker_id = frame_index % self.pool_size
                logger.info(f"Submitting frame {frame_index} to worker {worker_id}")
                future = executor.submit(
                    self._process_frame_with_retry,
                    frame_index=frame_index,
                    worker_id=worker_id,
                    vision_fn=vision_fn,
                    save_fn=save_fn,
                )
                future_to_frame[future] = frame_index

            logger.info(f"All {len(future_to_frame)} frames submitted to workers")

            # Collect results as they complete
            for future in as_completed(future_to_frame):
                if self._cancelled:
                    logger.info("Vision batch cancelled by user")
                    break

                frame_index = future_to_frame[future]
                try:
                    result = future.result()

                    if result["status"] == "completed":
                        completed += 1
                        if result.get("retry_count", 0) > 0:
                            retried += 1
                    elif result["status"] == "failed":
                        failed += 1
                        failed_frames.append(frame_index)
                    elif result["status"] == "skipped":
                        skipped += 1

                    # Progress callback
                    if self.progress_callback:
                        self.progress_callback(
                            {
                                "type": "vision.frame_completed",
                                "frame_index": frame_index,
                                "worker_id": result.get("worker_id"),
                                "status": result["status"],
                                "progress": (completed + failed + skipped) / total,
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

        duration_sec = time.time() - start_time

        summary = {
            "total": total,
            "completed": completed,
            "failed": failed,
            "skipped": skipped,
            "retried": retried,
            "failed_frames": sorted(failed_frames),
            "duration_sec": duration_sec,
            "cancelled": self._cancelled,
        }

        logger.info(
            f"Vision batch complete: {completed}/{total} completed, "
            f"{failed} failed, {skipped} skipped in {duration_sec:.1f}s"
        )

        return summary

    def _process_frame_with_retry(
        self,
        frame_index: int,
        worker_id: int,
        vision_fn: Callable[[int], Dict[str, Any]],
        save_fn: Callable[[int, Dict[str, Any]], None],
    ) -> Dict[str, Any]:
        """
        Process a single frame with retry logic.

        Args:
            frame_index: Frame index to process
            worker_id: Worker ID (0, 1, 2)
            vision_fn: Vision analysis function
            save_fn: Save function

        Returns:
            Result dict with status, retry_count, error
        """
        last_error = None

        for attempt in range(1, self.retry_max + 1):
            if self._cancelled:
                return {"status": "cancelled", "frame_index": frame_index, "worker_id": worker_id}

            try:
                logger.info(
                    f"Worker {worker_id}: Processing frame {frame_index} (attempt {attempt}/{self.retry_max})"
                )

                # Run vision analysis
                logger.info(f"Worker {worker_id}: Calling vision_fn for frame {frame_index}")
                vision_result = vision_fn(frame_index)
                logger.info(f"Worker {worker_id}: vision_fn returned for frame {frame_index}")

                # Add metadata
                vision_result["cached_at"] = datetime.utcnow().isoformat() + "Z"
                vision_result["worker_id"] = worker_id
                vision_result["attempt"] = attempt

                # Save to storage
                logger.info(f"Worker {worker_id}: Saving frame {frame_index} to storage")
                save_fn(frame_index, vision_result)
                logger.info(f"Worker {worker_id}: Frame {frame_index} saved successfully")

                logger.info(f"Worker {worker_id}: Frame {frame_index} completed")

                return {
                    "status": "completed",
                    "frame_index": frame_index,
                    "worker_id": worker_id,
                    "retry_count": attempt - 1,
                    "vision_result": vision_result,
                }

            except Exception as e:
                last_error = e
                logger.warning(
                    f"Worker {worker_id}: Frame {frame_index} failed (attempt {attempt}/{self.retry_max}): {e}"
                )

                # Retry with exponential backoff
                if attempt < self.retry_max:
                    delay_sec = (self.retry_delay_ms * (2 ** (attempt - 1))) / 1000
                    time.sleep(delay_sec)

        # All retries failed
        logger.error(
            f"Worker {worker_id}: Frame {frame_index} failed after {self.retry_max} attempts: {last_error}"
        )

        return {
            "status": "failed",
            "frame_index": frame_index,
            "worker_id": worker_id,
            "retry_count": self.retry_max,
            "error": str(last_error),
        }

    def cancel(self):
        """Cancel the current batch processing."""
        logger.info("Cancelling vision batch processing")
        self._cancelled = True
