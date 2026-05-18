"""
Unit tests for VisionWorkerPool.
"""

import time
from unittest.mock import Mock

import pytest

from app_backend.services.vision_worker_pool import VisionWorkerPool


class TestVisionWorkerPool:
    """Test VisionWorkerPool class."""

    def test_init_default_params(self):
        """Test initialization with default parameters."""
        pool = VisionWorkerPool()

        assert pool.pool_size == 3
        assert pool.retry_max == 3
        assert pool.retry_delay_ms == 1000
        assert pool.progress_callback is None
        assert pool._cancelled is False

    def test_init_custom_params(self):
        """Test initialization with custom parameters."""
        callback = Mock()
        pool = VisionWorkerPool(
            pool_size=5,
            retry_max=2,
            retry_delay_ms=500,
            progress_callback=callback,
        )

        assert pool.pool_size == 5
        assert pool.retry_max == 2
        assert pool.retry_delay_ms == 500
        assert pool.progress_callback == callback

    def test_process_batch_success(self):
        """Test successful batch processing."""
        pool = VisionWorkerPool(pool_size=3)

        # Mock vision function
        def vision_fn(frame_index):
            return {
                "visual_summary": f"Frame {frame_index}",
                "focus_character": "test",
                "ocr_blocks": [],
                "text_routes": [],
            }

        # Mock save function
        saved_results = {}

        def save_fn(frame_index, vision_result):
            saved_results[frame_index] = vision_result

        # Process 10 frames
        frame_indices = list(range(10))
        summary = pool.process_batch(
            frame_indices=frame_indices,
            vision_fn=vision_fn,
            save_fn=save_fn,
            force=True,
        )

        # Verify summary
        assert summary["total"] == 10
        assert summary["completed"] == 10
        assert summary["failed"] == 0
        assert summary["skipped"] == 0
        assert summary["retried"] == 0
        assert summary["cancelled"] is False
        assert summary["duration_sec"] > 0

        # Verify all frames saved
        assert len(saved_results) == 10
        for i in range(10):
            assert i in saved_results
            assert saved_results[i]["visual_summary"] == f"Frame {i}"
            assert "cached_at" in saved_results[i]
            assert "worker_id" in saved_results[i]

    def test_process_batch_with_progress_callback(self):
        """Test batch processing with progress callback."""
        progress_events = []

        def progress_callback(event):
            progress_events.append(event)

        pool = VisionWorkerPool(pool_size=2, progress_callback=progress_callback)

        def vision_fn(frame_index):
            return {"visual_summary": f"Frame {frame_index}"}

        def save_fn(frame_index, vision_result):
            pass

        frame_indices = list(range(5))
        pool.process_batch(
            frame_indices=frame_indices,
            vision_fn=vision_fn,
            save_fn=save_fn,
        )

        # Verify progress events
        assert len(progress_events) == 5
        for event in progress_events:
            assert event["type"] == "vision.frame_completed"
            assert "frame_index" in event
            assert "worker_id" in event
            assert "status" in event
            assert "progress" in event
            assert 0 <= event["progress"] <= 1

    def test_process_batch_with_retry(self):
        """Test batch processing with retry on failure."""
        pool = VisionWorkerPool(pool_size=2, retry_max=3, retry_delay_ms=100)

        # Mock vision function that fails first 2 attempts
        attempt_counts = {}

        def vision_fn(frame_index):
            if frame_index not in attempt_counts:
                attempt_counts[frame_index] = 0
            attempt_counts[frame_index] += 1

            if attempt_counts[frame_index] < 3:
                raise Exception(f"Simulated failure {attempt_counts[frame_index]}")

            return {"visual_summary": f"Frame {frame_index}"}

        saved_results = {}

        def save_fn(frame_index, vision_result):
            saved_results[frame_index] = vision_result

        frame_indices = [0, 1]
        summary = pool.process_batch(
            frame_indices=frame_indices,
            vision_fn=vision_fn,
            save_fn=save_fn,
        )

        # Verify summary
        assert summary["completed"] == 2
        assert summary["failed"] == 0
        assert summary["retried"] == 2  # Both frames needed retry

        # Verify all frames eventually succeeded
        assert len(saved_results) == 2

    def test_process_batch_with_permanent_failure(self):
        """Test batch processing with permanent failure."""
        pool = VisionWorkerPool(pool_size=2, retry_max=3, retry_delay_ms=100)

        # Mock vision function that always fails
        def vision_fn(frame_index):
            raise Exception("Permanent failure")

        def save_fn(frame_index, vision_result):
            pass

        frame_indices = [0, 1]
        summary = pool.process_batch(
            frame_indices=frame_indices,
            vision_fn=vision_fn,
            save_fn=save_fn,
        )

        # Verify summary
        assert summary["completed"] == 0
        assert summary["failed"] == 2
        assert summary["failed_frames"] == [0, 1]

    def test_process_batch_cancellation(self):
        """Test batch processing cancellation."""
        pool = VisionWorkerPool(pool_size=2)

        # Mock vision function with delay
        def vision_fn(frame_index):
            time.sleep(0.1)
            return {"visual_summary": f"Frame {frame_index}"}

        def save_fn(frame_index, vision_result):
            pass

        # Cancel after first frame
        processed_count = [0]

        def progress_callback(event):
            processed_count[0] += 1
            if processed_count[0] == 1:
                pool.cancel()

        pool.progress_callback = progress_callback

        frame_indices = list(range(10))
        summary = pool.process_batch(
            frame_indices=frame_indices,
            vision_fn=vision_fn,
            save_fn=save_fn,
        )

        # Verify cancellation
        assert summary["cancelled"] is True
        assert summary["completed"] + summary["failed"] + summary["skipped"] < 10

    def test_worker_id_round_robin(self):
        """Test that frames are distributed round-robin across workers."""
        pool = VisionWorkerPool(pool_size=3)

        worker_assignments = {}

        def vision_fn(frame_index):
            return {"visual_summary": f"Frame {frame_index}"}

        def save_fn(frame_index, vision_result):
            worker_assignments[frame_index] = vision_result["worker_id"]

        frame_indices = list(range(9))
        pool.process_batch(
            frame_indices=frame_indices,
            vision_fn=vision_fn,
            save_fn=save_fn,
        )

        # Verify round-robin distribution
        assert worker_assignments[0] == 0
        assert worker_assignments[1] == 1
        assert worker_assignments[2] == 2
        assert worker_assignments[3] == 0
        assert worker_assignments[4] == 1
        assert worker_assignments[5] == 2
        assert worker_assignments[6] == 0
        assert worker_assignments[7] == 1
        assert worker_assignments[8] == 2

    def test_exponential_backoff_retry(self):
        """Test exponential backoff between retries."""
        pool = VisionWorkerPool(pool_size=1, retry_max=3, retry_delay_ms=100)

        attempt_times = []

        def vision_fn(frame_index):
            attempt_times.append(time.time())
            if len(attempt_times) < 3:
                raise Exception("Retry")
            return {"visual_summary": "success"}

        def save_fn(frame_index, vision_result):
            pass

        pool.process_batch(
            frame_indices=[0],
            vision_fn=vision_fn,
            save_fn=save_fn,
        )

        # Verify exponential backoff
        assert len(attempt_times) == 3

        # First retry: ~100ms delay
        delay1 = (attempt_times[1] - attempt_times[0]) * 1000
        assert 80 < delay1 < 200

        # Second retry: ~200ms delay (exponential)
        delay2 = (attempt_times[2] - attempt_times[1]) * 1000
        assert 180 < delay2 < 300

    def test_process_frame_with_retry_success_first_attempt(self):
        """Test _process_frame_with_retry succeeds on first attempt."""
        pool = VisionWorkerPool()

        def vision_fn(frame_index):
            return {"visual_summary": "test"}

        def save_fn(frame_index, vision_result):
            pass

        result = pool._process_frame_with_retry(
            frame_index=0,
            worker_id=0,
            vision_fn=vision_fn,
            save_fn=save_fn,
        )

        assert result["status"] == "completed"
        assert result["frame_index"] == 0
        assert result["worker_id"] == 0
        assert result["retry_count"] == 0

    def test_process_frame_with_retry_cancelled(self):
        """Test _process_frame_with_retry handles cancellation."""
        pool = VisionWorkerPool()
        pool._cancelled = True

        def vision_fn(frame_index):
            return {"visual_summary": "test"}

        def save_fn(frame_index, vision_result):
            pass

        result = pool._process_frame_with_retry(
            frame_index=0,
            worker_id=0,
            vision_fn=vision_fn,
            save_fn=save_fn,
        )

        assert result["status"] == "cancelled"

    def test_cancel_method(self):
        """Test cancel() method sets flag."""
        pool = VisionWorkerPool()
        assert pool._cancelled is False

        pool.cancel()
        assert pool._cancelled is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
