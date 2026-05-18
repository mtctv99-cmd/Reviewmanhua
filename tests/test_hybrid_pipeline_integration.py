"""Integration tests end-to-end cho Hybrid Pipeline."""
import pytest
from unittest.mock import Mock
from app_backend.services.hybrid_pipeline.engine import HybridPipelineEngine
from app_backend.services.hybrid_pipeline.models import HybridPipelineConfig
from app_backend.core.ports.ai_models import CharacterEvidence, EvidencePacket, TextBlock


class MockVisionBatchProcessor:
    """Mock vision batch processor."""
    def __init__(self, fail_rate=0.0):
        self.fail_rate = fail_rate
        self.call_count = 0
        self.batch_size = 8
        self.parallel_batches = 3
        self._cache = {}
    
    async def process_frames(self, frames, story_context):
        import random
        results = []
        for frame in frames:
            self.call_count += 1
            if random.random() < self.fail_rate:
                raise Exception("Vision API error")
            evidence = EvidencePacket(
                panel_id=str(frame["frame_index"]),
                image_source=frame["media_path"],
                visual_facts={
                    "scene": "Phong khach",
                    "objects": ["Ban", "Ghe"],
                    "mood": "Cang thang",
                    "action": "Hanh dong",
                },
                characters_visible=[
                    CharacterEvidence(local_ref="Nhan vat A"),
                    CharacterEvidence(local_ref="Nhan vat B"),
                ],
                text_blocks=[
                    TextBlock(
                        block_id=f"text-{frame['frame_index']}",
                        block_type="dialogue",
                        raw_text=frame.get("ocr_text", ""),
                    )
                ],
            )
            results.append(evidence)
        return results


class MockOpenAIClient:
    """Mock OpenAI client."""
    def __init__(self, fail_rate=0.0, repetitive=False):
        self.fail_rate = fail_rate
        self.repetitive = repetitive
        self.call_count = 0
        self.chat = self
        self.completions = self
    
    async def create(self, model, messages, temperature=0.7, **kwargs):
        import random
        self.call_count += 1
        if random.random() < self.fail_rate:
            raise Exception("OpenAI API error")
        frame_idx = self.call_count
        if self.repetitive:
            text = "Trong khi do, nhan vat tiep tuc hanh dong."
        else:
            texts = [
                f"Nhan vat A buoc vao phong. Frame {frame_idx}.",
                f"Khong khi cang thang. Frame {frame_idx}.",
                f"Nhan vat B quay nguoi lai. Frame {frame_idx}.",
            ]
            text = texts[frame_idx % len(texts)]
        response = Mock()
        response.choices = [Mock()]
        response.choices[0].message = Mock()
        response.choices[0].message.content = text
        return response


def create_mock_frames(count):
    frames = []
    for i in range(count):
        frames.append({
            "frame_index": i,
            "media_path": f"frame_{i:04d}.jpg",
            "ocr_text": f"Dialogue {i}" if i % 5 == 0 else "",
            "timestamp": i * 0.5,
        })
    return frames


def create_story_context():
    return {
        "title": "Test Story",
        "genre": "Drama",
        "characters": [{"name": "A"}, {"name": "B"}],
    }


@pytest.mark.asyncio
async def test_full_pipeline_100_frames():
    """Test full pipeline with 100 frames."""
    vision_processor = MockVisionBatchProcessor()
    ai_client = MockOpenAIClient()
    config = HybridPipelineConfig(
        batch_size=8,
        enable_batch_writer=True,
        enable_validation=True,
        max_repair_attempts=1,
    )
    engine = HybridPipelineEngine(None, ai_client, config)
    engine.vision_processor = vision_processor
    
    frames = create_mock_frames(100)
    result = await engine.process_frames(frames, create_story_context())
    
    assert result.success is True
    assert result.total_frames == 100
    assert len(result.frames) == 100
    assert result.passed_frames > 0
    pass_rate = result.passed_frames / result.total_frames
    assert pass_rate >= 0.7
    print(f"\nPassed: {result.passed_frames}/{result.total_frames}")


@pytest.mark.asyncio
async def test_batch_processing_flow():
    """Test batch processing."""
    vision_processor = MockVisionBatchProcessor()
    ai_client = MockOpenAIClient()
    config = HybridPipelineConfig(batch_size=10)
    engine = HybridPipelineEngine(None, ai_client, config)
    engine.vision_processor = vision_processor
    
    frames = create_mock_frames(35)
    result = await engine.process_frames(frames, create_story_context())
    
    assert result.success is True
    assert len(result.frames) == 35


@pytest.mark.asyncio
async def test_progress_callbacks_emit_vision_and_writer_phases():
    """Test progress callbacks."""
    vision_processor = MockVisionBatchProcessor()
    ai_client = MockOpenAIClient()
    config = HybridPipelineConfig(writer_batch_size=5)
    engine = HybridPipelineEngine(vision_processor, ai_client, config)
    engine.vision_processor = vision_processor

    progress_calls = []

    def on_progress(stage, current, metadata):
        progress_calls.append({"stage": stage, "current": current, "metadata": metadata})

    frames = create_mock_frames(10)
    result = await engine.process_frames(frames, create_story_context(), on_progress=on_progress)

    assert result.success is True
    phases = [call["metadata"].get("phase") for call in progress_calls]
    assert phases == [
        "vision",
        "writer",
        "hybrid_frame_results",
        "vision",
        "writer",
        "hybrid_frame_results",
    ]
    assert progress_calls[0]["metadata"]["message"] == "Đang đọc hình ảnh"
    assert progress_calls[1]["metadata"]["message"] == "Đang viết lời kể"
    assert progress_calls[2]["current"] == 5
    assert progress_calls[5]["current"] == 10


@pytest.mark.asyncio
async def test_cancellation():
    """Test cancellation."""
    vision_processor = MockVisionBatchProcessor()
    ai_client = MockOpenAIClient()
    config = HybridPipelineConfig(batch_size=10)
    engine = HybridPipelineEngine(None, ai_client, config)
    engine.vision_processor = vision_processor
    
    batch_count = 0
    def cancel_check():
        nonlocal batch_count
        batch_count += 1
        return batch_count > 2
    
    frames = create_mock_frames(50)
    result = await engine.process_frames(frames, create_story_context(), cancel_check=cancel_check)
    
    assert result.success is True
    assert len(result.frames) < 50


@pytest.mark.asyncio
async def test_error_handling_vision_failure():
    """Test vision error handling."""
    vision_processor = MockVisionBatchProcessor(fail_rate=1.0)
    ai_client = MockOpenAIClient()
    config = HybridPipelineConfig(batch_size=5)
    engine = HybridPipelineEngine(None, ai_client, config)
    engine.vision_processor = vision_processor
    
    frames = create_mock_frames(10)
    result = await engine.process_frames(frames, create_story_context())
    
    assert result.success is False


@pytest.mark.asyncio
async def test_error_handling_writer_failure():
    """Test writer error handling."""
    vision_processor = MockVisionBatchProcessor()
    ai_client = MockOpenAIClient(fail_rate=1.0)
    config = HybridPipelineConfig(batch_size=5)
    engine = HybridPipelineEngine(None, ai_client, config)
    engine.vision_processor = vision_processor
    
    frames = create_mock_frames(10)
    result = await engine.process_frames(frames, create_story_context())
    
    assert result.success is False


@pytest.mark.asyncio
async def test_metrics_accuracy():
    """Test metrics accuracy."""
    vision_processor = MockVisionBatchProcessor()
    ai_client = MockOpenAIClient()
    config = HybridPipelineConfig(batch_size=8, enable_validation=True)
    engine = HybridPipelineEngine(None, ai_client, config)
    engine.vision_processor = vision_processor
    
    frames = create_mock_frames(50)
    result = await engine.process_frames(frames, create_story_context())
    
    assert result.success is True
    assert result.total_frames == 50
    assert result.passed_frames + result.failed_frames == result.total_frames


@pytest.mark.asyncio
async def test_empty_frames():
    """Test empty frames."""
    vision_processor = MockVisionBatchProcessor()
    ai_client = MockOpenAIClient()
    config = HybridPipelineConfig()
    engine = HybridPipelineEngine(None, ai_client, config)
    engine.vision_processor = vision_processor
    
    result = await engine.process_frames([], create_story_context())
    
    assert result.success is True
    assert result.total_frames == 0
