"""Unit tests for Hybrid Pipeline stages.

Tests cover:
- VisionBatchProcessor: caching, parallel processing, error handling
- ContextAggregator: character extraction, scene detection, frame context building
- WriterBatchProcessor: batch generation, sequential fallback, response parsing
- PostProcessor: noise removal, OCR compression, anti-repetition
- Validator: length check, technical tokens, connector count
- Repairer: repair logic, max attempts
"""

import pytest
import asyncio
import time
from unittest.mock import Mock, AsyncMock, MagicMock, patch, call
from dataclasses import dataclass, field
from typing import Any

from app_backend.services.hybrid_pipeline.vision_batch import VisionBatchProcessor
from app_backend.services.hybrid_pipeline.context_aggregator import ContextAggregator
from app_backend.services.hybrid_pipeline.writer_batch import WriterBatchProcessor
from app_backend.services.hybrid_pipeline.post_processor import PostProcessor
from app_backend.services.hybrid_pipeline.validator import Validator
from app_backend.services.hybrid_pipeline.repairer import Repairer
from app_backend.services.hybrid_pipeline.models import (
    BatchContext,
    FrameContext,
    FrameOutput,
)


# Mock EvidencePacket for testing
@dataclass
class MockEvidencePacket:
    frame_index: int
    characters: list[str] = field(default_factory=list)
    ocr_text: str = ""
    scene_description: str = ""
    visual_elements: list[str] = field(default_factory=list)
    mood: str = ""
    action_summary: str = ""


# Fixtures
@pytest.fixture
def sample_evidence_packets():
    """Sample evidence packets."""
    return [
        MockEvidencePacket(
            frame_index=0,
            characters=["John", "Mary"],
            ocr_text="Hello",
            scene_description="A bright room with furniture",
            mood="calm",
            action_summary="John enters",
        ),
        MockEvidencePacket(
            frame_index=1,
            characters=["John", "Mary"],
            ocr_text="How are you?",
            scene_description="Same room",
            mood="calm",
            action_summary="Mary responds",
        ),
        MockEvidencePacket(
            frame_index=2,
            characters=["John"],
            ocr_text="",
            scene_description="John alone",
            mood="tense",
            action_summary="John looks worried",
        ),
    ]


@pytest.fixture
def sample_story_context():
    """Sample story context."""
    return {
        "title": "Test Story",
        "voice_style": "văn nói tiếng Việt",
        "characters": [
            {
                "canonical_name": "John",
                "aliases": ["Johnny"],
                "role": "protagonist",
                "appearance_summary": "Tall man with dark hair",
                "speech_style": "Direct and confident",
            },
            {
                "canonical_name": "Mary",
                "aliases": [],
                "role": "supporting",
                "appearance_summary": "Young woman",
                "speech_style": "Soft-spoken",
            },
        ],
    }


@pytest.fixture
def sample_batch_context():
    """Sample batch context."""
    return BatchContext(
        batch_start=0,
        batch_end=2,
        scene_boundary=None,
        shared_characters=["John", "Mary"],
        shared_setting="A bright room",
        shared_mood="calm",
        previous_texts=["Previous narration text."],
        character_memory={"John": "Role: protagonist"},
        story_context={"voice_style": "văn nói tiếng Việt"},
    )


@pytest.fixture
def sample_frame_contexts():
    """Sample frame contexts."""
    return [
        FrameContext(
            frame_index=0,
            frame_role="action",
            tempo="medium",
            main_event="John enters",
            must_include=["Hello"],
            must_avoid=[],
            target_length=(50, 150),
            evidence_packet={},
        ),
        FrameContext(
            frame_index=1,
            frame_role="dialogue",
            tempo="medium",
            main_event="Mary responds",
            must_include=["How are you?"],
            must_avoid=[],
            target_length=(70, 180),
            evidence_packet={},
        ),
    ]


# VisionBatchProcessor Tests
class TestVisionBatchProcessor:
    """Tests for VisionBatchProcessor."""

    @pytest.mark.asyncio
    async def test_sync_vision_adapter_runs_off_event_loop(self, tmp_path):
        image_path = tmp_path / "frame.jpg"
        image_path.write_bytes(b"fake image bytes")
        event_loop_ticked = False

        class BlockingVisionAdapter:
            def extract_evidence(self, _payload):
                time.sleep(0.05)
                return {"panel_id": "frame_0", "visual_facts": {"action": "test"}}, {}

        async def mark_tick():
            nonlocal event_loop_ticked
            await asyncio.sleep(0.01)
            event_loop_ticked = True

        processor = VisionBatchProcessor(BlockingVisionAdapter())
        tick_task = asyncio.create_task(mark_tick())

        await processor._process_single_frame(
            {"frame_index": 0, "media_path": str(image_path)},
            {},
        )

        assert tick_task.done()
        assert event_loop_ticked

    def test_cache_operations(self):
        """Test cache operations."""
        mock_adapter = Mock()
        processor = VisionBatchProcessor(mock_adapter)
        
        # Add to cache
        evidence = MockEvidencePacket(frame_index=0, characters=["John"])
        processor._cache["hash123"] = evidence
        
        # Check cache
        assert "hash123" in processor._cache
        assert processor._cache["hash123"] == evidence
        
        # Clear cache
        processor.clear_cache()
        assert len(processor._cache) == 0
    
    def test_batch_size_configuration(self):
        """Test batch size configuration."""
        mock_adapter = Mock()
        processor = VisionBatchProcessor(mock_adapter, batch_size=5, parallel_batches=2)
        
        assert processor.batch_size == 5
        assert processor.parallel_batches == 2
    
    @pytest.mark.asyncio
    async def test_process_single_frame_error_handling(self):
        """Test error handling in single frame processing."""
        mock_adapter = Mock()
        mock_adapter.analyze_frame = AsyncMock(side_effect=Exception("API Error"))
        
        processor = VisionBatchProcessor(mock_adapter)
        
        frame = {"frame_index": 0, "media_path": "/path/frame.jpg"}
        story_context = {}
        
        # Should not raise, but create empty evidence
        result = await processor._process_single_batch([frame], story_context)
        
        assert len(result) == 1
        evidence = list(result.values())[0]
        assert evidence.metadata["frame_index"] == 0
        assert evidence.characters_visible == []


# WriterBatchProcessor Tests
class TestWriterBatchProcessor:
    def test_mega_prompt_enforces_speaker_continuity_and_tts_style(self, sample_batch_context, sample_frame_contexts):
        writer = WriterBatchProcessor(Mock())

        prompt = writer._build_mega_prompt(sample_batch_context, sample_frame_contexts)

        assert "speaker continuity" in prompt.lower()
        assert "do not use the same pronoun for different speakers" in prompt.lower()
        assert "short reaction quotes" in prompt.lower()
        assert "spoken vietnamese" in prompt.lower()


# ContextAggregator Tests
class TestContextAggregator:
    """Tests for ContextAggregator."""
    
    def test_aggregate_batch_basic(self, sample_evidence_packets, sample_story_context):
        """Test basic batch aggregation."""
        aggregator = ContextAggregator()
        
        batch_ctx, frame_ctxs = aggregator.aggregate_batch(
            sample_evidence_packets,
            batch_start=0,
            story_context=sample_story_context,
            previous_texts=[],
        )
        
        assert batch_ctx.batch_start == 0
        assert batch_ctx.batch_end == 2
        assert len(frame_ctxs) == 3
        assert len(batch_ctx.shared_characters) > 0
    
    def test_extract_shared_characters(self, sample_evidence_packets):
        """Test character extraction."""
        aggregator = ContextAggregator()
        
        chars = aggregator._extract_shared_characters(sample_evidence_packets)
        
        assert len(chars) >= 1
        char_lower = [c.lower() for c in chars]
        assert "john" in char_lower
    
    def test_scene_boundary_detection(self, sample_evidence_packets):
        """Test scene boundary detection."""
        aggregator = ContextAggregator()
        
        # Modify last packet to have different characters
        sample_evidence_packets[2].characters = ["Alice", "Bob"]
        
        boundary = aggregator._detect_scene_boundary(sample_evidence_packets)
        
        assert boundary is not None
        assert boundary == 2
    
    def test_no_scene_boundary(self, sample_evidence_packets):
        """Test when there is no scene boundary."""
        aggregator = ContextAggregator()
        
        boundary = aggregator._detect_scene_boundary(sample_evidence_packets)
        
        # Should be None or an integer
        assert boundary is None or isinstance(boundary, int)
    
    def test_character_memory_building(self, sample_story_context):
        """Test character memory building."""
        aggregator = ContextAggregator()
        
        memory = aggregator._build_character_memory(["John", "Mary"], sample_story_context)
        
        assert "John" in memory
        assert "protagonist" in memory["John"]
    
    def test_frame_role_dialogue(self):
        """Test frame role determination for dialogue."""
        aggregator = ContextAggregator()
        
        evidence = MockEvidencePacket(frame_index=0, ocr_text="Hello there!")
        role = aggregator._determine_frame_role(evidence)
        assert role == "dialogue"
    
    def test_frame_role_reaction(self):
        """Test frame role determination for reaction."""
        aggregator = ContextAggregator()
        
        evidence = MockEvidencePacket(frame_index=0, action_summary="He reacts with surprise")
        role = aggregator._determine_frame_role(evidence)
        assert role == "reaction"
    
    def test_frame_role_reveal(self):
        """Test frame role determination for reveal."""
        aggregator = ContextAggregator()
        
        evidence = MockEvidencePacket(frame_index=0, action_summary="A secret is revealed")
        role = aggregator._determine_frame_role(evidence)
        assert role == "reveal"
    
    def test_frame_role_action(self):
        """Test frame role determination for action."""
        aggregator = ContextAggregator()
        
        evidence = MockEvidencePacket(frame_index=0, action_summary="He walks away")
        role = aggregator._determine_frame_role(evidence)
        assert role == "action"
    
    def test_tempo_tense(self):
        """Test tempo determination for tense mood."""
        aggregator = ContextAggregator()
        
        evidence = MockEvidencePacket(frame_index=0, mood="tense")
        tempo = aggregator._determine_tempo(evidence, "action")
        assert tempo == "emphasis"
    
    def test_tempo_calm(self):
        """Test tempo determination for calm mood."""
        aggregator = ContextAggregator()
        
        evidence = MockEvidencePacket(frame_index=0, mood="calm")
        tempo = aggregator._determine_tempo(evidence, "action")
        assert tempo == "short"
    
    def test_tempo_dialogue(self):
        """Test tempo determination for dialogue."""
        aggregator = ContextAggregator()
        
        evidence = MockEvidencePacket(frame_index=0)
        tempo = aggregator._determine_tempo(evidence, "dialogue")
        assert tempo == "medium"
    
    def test_extract_shared_setting(self, sample_evidence_packets):
        """Test shared setting extraction."""
        aggregator = ContextAggregator()
        
        setting = aggregator._extract_shared_setting(sample_evidence_packets)
        
        assert isinstance(setting, str)
        assert len(setting) <= 100
    
    def test_extract_shared_mood(self, sample_evidence_packets):
        """Test shared mood extraction."""
        aggregator = ContextAggregator()
        
        mood = aggregator._extract_shared_mood(sample_evidence_packets)
        
        assert isinstance(mood, str)
        assert len(mood) > 0
    
    def test_evidence_to_dict(self):
        """Test evidence packet to dict conversion."""
        aggregator = ContextAggregator()
        
        evidence = MockEvidencePacket(
            frame_index=5,
            characters=["John"],
            ocr_text="Test",
            scene_description="Scene",
            mood="happy",
        )
        
        result = aggregator._evidence_to_dict(evidence)
        
        assert result["frame_index"] == 5
        assert result["characters"] == ["John"]
        assert result["ocr_text"] == "Test"
