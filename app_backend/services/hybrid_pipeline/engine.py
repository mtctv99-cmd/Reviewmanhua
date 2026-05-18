from __future__ import annotations
import asyncio
import logging
import time
from typing import Any, Callable
from app_backend.services.hybrid_pipeline.models import (
    HybridPipelineConfig,
    PipelineResult,
    FrameOutput,
)
from app_backend.services.hybrid_pipeline.vision_batch import VisionBatchProcessor
from app_backend.services.hybrid_pipeline.context_aggregator import ContextAggregator
from app_backend.services.hybrid_pipeline.writer_batch import WriterBatchProcessor
from app_backend.services.hybrid_pipeline.post_processor import PostProcessor
from app_backend.services.hybrid_pipeline.validator import Validator
from app_backend.services.hybrid_pipeline.repairer import Repairer
from app_backend.services.hybrid_pipeline.utils import split_into_batches

_logger = logging.getLogger("MKStudio.HybridPipeline.Engine")


class HybridPipelineEngine:
    def __init__(
        self, vision_adapter: Any, ai_client: Any, config: HybridPipelineConfig | None = None
    ):
        if vision_adapter is None:
            raise ValueError("Hybrid Pipeline vision adapter is not configured")
        if ai_client is None:
            raise ValueError("Hybrid Pipeline writer client is not configured")
        self.config = config or HybridPipelineConfig()
        self.vision_processor = VisionBatchProcessor(
            vision_adapter,
            self.config.vision_batch_size,
            self.config.parallel_vision_batches,
        )
        self.context_aggregator = ContextAggregator()
        self.writer = WriterBatchProcessor(ai_client, self.config.model, self.config.temperature)
        self.post_processor = PostProcessor()
        self.validator = Validator()
        self.repairer = Repairer(ai_client, self.config.model, self.config.temperature)

    async def process_frames(
        self,
        frames: list[dict],
        story_context: dict,
        on_progress: Callable[[str, int, dict], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> PipelineResult:
        start_time = time.time()
        stage_times = {}
        all_frame_outputs = []

        _logger.info(f"Starting hybrid pipeline for {len(frames)} frames")

        try:
            batches = split_into_batches(frames, self.config.batch_size)
            total_batches = len(batches)
            previous_texts = []

            for batch_idx, batch_frames in enumerate(batches):
                if cancel_check and cancel_check():
                    _logger.info("Pipeline cancelled by user")
                    break

                batch_start = batch_frames[0]["frame_index"]
                _logger.info(
                    f"Processing batch {batch_idx + 1}/{total_batches} (frames {batch_start}+)"
                )

                batch_outputs = await self._process_single_batch(
                    batch_frames,
                    story_context,
                    previous_texts,
                    stage_times,
                    on_progress=on_progress,
                    progress_base=len(all_frame_outputs),
                    total_frames=len(frames),
                    batch_number=batch_idx + 1,
                    total_batches=total_batches,
                )
                all_frame_outputs.extend(batch_outputs)
                previous_texts.extend([fo.narration for fo in batch_outputs])
                if on_progress:
                    completed = len(all_frame_outputs)
                    on_progress(
                        "processing",
                        completed,
                        {
                            "stage": "frame_results",
                            "phase": "hybrid_frame_results",
                            "batch": batch_idx + 1,
                            "total_batches": total_batches,
                            "completed": completed,
                            "total_frames": len(frames),
                            "frame_outputs": batch_outputs,
                            "frames": [frame_output.to_dict() for frame_output in batch_outputs],
                        },
                    )

            total_time = (time.time() - start_time) * 1000
            passed = sum(1 for fo in all_frame_outputs if fo.validation_passed)
            failed = len(all_frame_outputs) - passed
            repaired = sum(1 for fo in all_frame_outputs if fo.repair_count > 0)

            result = PipelineResult(
                success=True,
                frames=all_frame_outputs,
                total_frames=len(all_frame_outputs),
                passed_frames=passed,
                failed_frames=failed,
                repaired_frames=repaired,
                total_time_ms=total_time,
                stage_times=stage_times,
            )

            _logger.info(
                f"Pipeline completed: {passed}/{len(all_frame_outputs)} passed, {repaired} repaired, {total_time:.0f}ms"
            )
            return result

        except Exception as e:
            _logger.error(f"Pipeline failed: {e}", exc_info=True)
            return PipelineResult(
                success=False,
                frames=all_frame_outputs,
                total_frames=len(frames),
                passed_frames=0,
                failed_frames=len(frames),
                repaired_frames=0,
                total_time_ms=(time.time() - start_time) * 1000,
                stage_times=stage_times,
                error_message=str(e),
            )

    async def _process_single_batch(
        self,
        batch_frames: list[dict],
        story_context: dict,
        previous_texts: list[str],
        stage_times: dict,
        on_progress: Callable[[str, int, dict], None] | None = None,
        progress_base: int = 0,
        total_frames: int = 0,
        batch_number: int = 1,
        total_batches: int = 1,
    ) -> list[FrameOutput]:
        batch_start = batch_frames[0]["frame_index"]
        batch_size = len(batch_frames)

        if on_progress:
            on_progress(
                "processing",
                progress_base,
                {
                    "stage": "vision",
                    "phase": "vision",
                    "message": "Đang đọc hình ảnh",
                    "batch": batch_number,
                    "total_batches": total_batches,
                    "completed": progress_base,
                    "total_frames": total_frames,
                    "batch_frame_count": batch_size,
                },
            )

        # Stage 1: Vision Batch Processing
        stage_start = time.time()
        evidence_packets = await self.vision_processor.process_frames(batch_frames, story_context)
        stage_times["vision"] = stage_times.get("vision", 0) + (time.time() - stage_start) * 1000

        missing_evidence_outputs = []
        valid_evidence_packets = []
        valid_batch_frames = []
        for frame, evidence in zip(batch_frames, evidence_packets, strict=False):
            metadata = getattr(evidence, "metadata", {}) or {}
            has_visual_facts = bool(getattr(evidence, "visual_facts", {}) or {})
            has_text_blocks = bool(getattr(evidence, "text_blocks", []) or [])
            has_characters = bool(getattr(evidence, "characters_visible", []) or [])
            if metadata.get("error") and not (
                has_visual_facts or has_text_blocks or has_characters
            ):
                missing_evidence_outputs.append(
                    FrameOutput(
                        frame_index=int(frame["frame_index"]),
                        narration="",
                        validation_passed=False,
                        validation_issues=[f"Vision evidence unavailable: {metadata.get('error')}"],
                        metadata={"vision_error": metadata.get("error")},
                    )
                )
                continue
            valid_evidence_packets.append(evidence)
            valid_batch_frames.append(frame)

        if not valid_evidence_packets:
            return missing_evidence_outputs

        valid_batch_start = valid_batch_frames[0]["frame_index"]

        # Stage 2: Context Aggregation
        stage_start = time.time()
        batch_context, frame_contexts = self.context_aggregator.aggregate_batch(
            valid_evidence_packets, valid_batch_start, story_context, previous_texts
        )
        stage_times["context"] = stage_times.get("context", 0) + (time.time() - stage_start) * 1000

        if on_progress:
            on_progress(
                "processing",
                progress_base,
                {
                    "stage": "writer",
                    "phase": "writer",
                    "message": "Đang viết lời kể",
                    "batch": batch_number,
                    "total_batches": total_batches,
                    "completed": progress_base,
                    "total_frames": total_frames,
                    "batch_frame_count": len(valid_batch_frames),
                },
            )

        # Stage 3: Writer Batch
        stage_start = time.time()
        if self.config.enable_batch_writer:
            raw_texts = await self.writer.generate_batch(batch_context, frame_contexts)
        else:
            raw_texts = await self.writer._generate_sequential(batch_context, frame_contexts)
        stage_times["writer"] = stage_times.get("writer", 0) + (time.time() - stage_start) * 1000

        # Stage 4: Post-Processing
        stage_start = time.time()
        if self.config.enable_post_processing:
            # Extract character mapping from batch context
            character_mapping = batch_context.story_context.get("character_mapping", {})
            clean_texts = self.post_processor.process_batch(
                raw_texts, frame_contexts, character_mapping
            )
        else:
            clean_texts = raw_texts
        stage_times["post_process"] = (
            stage_times.get("post_process", 0) + (time.time() - stage_start) * 1000
        )

        # Create frame outputs
        frame_outputs = []
        for i, text in enumerate(clean_texts):
            frame_ctx = frame_contexts[i]
            frame_output = FrameOutput(
                frame_index=frame_ctx.frame_index,
                narration=text,
                ocr_quotes=frame_ctx.must_include,
                metadata={"role": frame_ctx.frame_role, "tempo": frame_ctx.tempo},
            )
            frame_outputs.append(frame_output)

        # Stage 5: Validation
        stage_start = time.time()
        if self.config.enable_validation:
            frame_outputs = self.validator.validate_batch(frame_outputs)
        stage_times["validation"] = (
            stage_times.get("validation", 0) + (time.time() - stage_start) * 1000
        )

        # Stage 6: Selective Repair
        stage_start = time.time()
        failed_frames = [fo for fo in frame_outputs if not fo.validation_passed]
        if failed_frames and self.config.max_repair_attempts > 0:
            repaired_frames = await self.repairer.repair_failed_frames(
                failed_frames, batch_context, frame_contexts, self.config.max_repair_attempts
            )
            # Re-validate repaired frames
            if self.config.enable_validation:
                repaired_frames = self.validator.validate_batch(repaired_frames)
            # Update frame_outputs with repaired frames
            repaired_map = {fo.frame_index: fo for fo in repaired_frames}
            frame_outputs = [repaired_map.get(fo.frame_index, fo) for fo in frame_outputs]
        stage_times["repair"] = stage_times.get("repair", 0) + (time.time() - stage_start) * 1000

        return sorted(
            [*missing_evidence_outputs, *frame_outputs],
            key=lambda frame_output: frame_output.frame_index,
        )
