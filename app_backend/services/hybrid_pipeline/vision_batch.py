from __future__ import annotations

import asyncio
import base64
import logging
import time
from pathlib import Path
from typing import Any

from app_backend.core.ports.ai_models import EvidencePacket
from app_backend.services.hybrid_pipeline.utils import compute_image_hash, split_into_batches

_logger = logging.getLogger("MKStudio.HybridPipeline.VisionBatch")


class VisionBatchProcessor:
    """Stage 1: Batch vision processing with caching and parallel execution."""

    _MAX_IMAGE_BYTES = 20 * 1024 * 1024
    _MEDIA_EXTENSIONS = {".avif", ".bmp", ".gif", ".jpeg", ".jpg", ".png", ".webp"}

    def __init__(self, vision_adapter: Any, batch_size: int = 8, parallel_batches: int = 3):
        self.vision_adapter = vision_adapter
        self.batch_size = batch_size
        self.parallel_batches = parallel_batches
        self._cache: dict[str, EvidencePacket] = {}

    async def process_frames(
        self,
        frames: list[dict[str, Any]],
        story_context: dict[str, Any],
    ) -> list[EvidencePacket]:
        """Process all frames in batches with parallel execution.

        Args:
            frames: List of frame dicts with frame_index, media_path, image_hash
            story_context: Story context for vision processing

        Returns:
            List of EvidencePacket objects in original order
        """
        start_time = time.time()
        _logger.info(f"Starting vision batch processing for {len(frames)} frames")

        # Check cache first
        results: dict[int, EvidencePacket] = {}
        frames_to_process = []

        for frame in frames:
            frame_idx = frame["frame_index"]
            image_hash = frame.get("image_hash") or compute_image_hash(frame["media_path"])

            if image_hash and image_hash in self._cache:
                results[frame_idx] = self._cache[image_hash]
                _logger.debug(f"Cache hit for frame {frame_idx}")
            else:
                frames_to_process.append({**frame, "image_hash": image_hash})

        # Process uncached frames in batches
        if frames_to_process:
            batches = split_into_batches(frames_to_process, self.batch_size)
            _logger.info(f"Processing {len(frames_to_process)} frames in {len(batches)} batches")

            # Process batches in parallel
            batch_results = await self._process_batches_parallel(batches, story_context)

            # Merge results and update cache
            image_hashes = {
                int(frame["frame_index"]): frame.get("image_hash") for frame in frames_to_process
            }
            for frame_index, evidence in batch_results.items():
                results[frame_index] = evidence
                image_hash = image_hashes.get(frame_index)
                if image_hash:
                    self._cache[image_hash] = evidence

        # Return results in original order
        ordered_results = [results[frame["frame_index"]] for frame in frames]

        elapsed = (time.time() - start_time) * 1000
        _logger.info(f"Vision batch processing completed in {elapsed:.0f}ms")

        return ordered_results

    async def _process_batches_parallel(
        self,
        batches: list[list[dict[str, Any]]],
        story_context: dict[str, Any],
    ) -> dict[int, EvidencePacket]:
        """Process multiple batches in parallel."""
        results: dict[int, EvidencePacket] = {}
        semaphore = asyncio.Semaphore(self.parallel_batches)

        async def process_one_batch(batch: list[dict[str, Any]]) -> dict[int, EvidencePacket]:
            async with semaphore:
                return await self._process_single_batch(batch, story_context)

        batch_results = await asyncio.gather(*(process_one_batch(batch) for batch in batches))
        for item in batch_results:
            results.update(item)

        return results

    async def _process_single_batch(
        self,
        batch: list[dict[str, Any]],
        story_context: dict[str, Any],
    ) -> dict[int, EvidencePacket]:
        """Process a single batch of frames."""
        results: dict[int, EvidencePacket] = {}

        for frame in batch:
            frame_index = int(frame["frame_index"])
            try:
                evidence = await self._process_single_frame(frame, story_context)
                results[frame_index] = evidence
            except Exception as e:
                _logger.error("Error processing frame %s: %s", frame_index, e)
                results[frame_index] = EvidencePacket(
                    panel_id=f"frame_{frame_index}",
                    image_source=str(frame.get("media_path") or ""),
                    metadata={"frame_index": frame_index, "error": str(e)},
                )

        return results

    async def _process_single_frame(
        self,
        frame: dict[str, Any],
        story_context: dict[str, Any],
    ) -> EvidencePacket:
        """Process a single frame through vision adapter."""
        from app_backend.core.ports.ai_models import VisionInput

        media_path = str(frame.get("media_path") or "")
        if not media_path:
            raise ValueError("Vision input missing media path")

        image_path = Path(media_path)
        if image_path.suffix.lower() not in self._MEDIA_EXTENSIONS:
            raise ValueError("Vision input media path is not an allowed image type")
        if not image_path.is_file():
            raise ValueError("Vision input image file not found")
        image_size = image_path.stat().st_size
        if image_size <= 0:
            raise ValueError("Vision input image file is empty")
        if image_size > self._MAX_IMAGE_BYTES:
            raise ValueError("Vision input image file is too large")
        image_b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")

        vision_input = VisionInput(
            image_b64=image_b64 or None,
            hint_text=str(story_context or {}),
        )

        if hasattr(self.vision_adapter, "extract_evidence"):
            call = self.vision_adapter.extract_evidence
            if asyncio.iscoroutinefunction(call):
                evidence, _meta = await call(vision_input)
            else:
                loop = asyncio.get_event_loop()
                evidence, _meta = await loop.run_in_executor(None, lambda: call(vision_input))
        elif hasattr(self.vision_adapter, "analyze_frame"):
            call = self.vision_adapter.analyze_frame
            if asyncio.iscoroutinefunction(call):
                evidence = await call(vision_input)
            else:
                loop = asyncio.get_event_loop()
                evidence = await loop.run_in_executor(None, lambda: call(vision_input))
        else:
            raise ValueError("Vision adapter does not support extract_evidence or analyze_frame")

        if isinstance(evidence, dict):
            metadata = dict(evidence.get("metadata") or {})
            metadata.setdefault("frame_index", int(frame["frame_index"]))
            evidence = EvidencePacket(
                panel_id=str(evidence.get("panel_id") or f"frame_{frame['frame_index']}"),
                image_source=media_path,
                visual_facts=dict(evidence.get("visual_facts") or {}),
                text_blocks=list(evidence.get("text_blocks") or []),
                metadata=metadata,
            )

        return evidence

    def clear_cache(self) -> None:
        """Clear the evidence cache."""
        self._cache.clear()
        _logger.info("Vision cache cleared")
