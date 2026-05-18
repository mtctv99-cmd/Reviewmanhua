
import pytest
from unittest.mock import Mock, AsyncMock, patch
from app_backend.services.hybrid_pipeline.models import (
    HybridPipelineConfig,
    BatchContext,
    FrameContext,
    FrameOutput,
    PipelineResult,
)
from app_backend.services.hybrid_pipeline.utils import (
    split_into_batches,
    detect_repetition,
    merge_character_names,
)
from app_backend.services.hybrid_pipeline.validator import Validator
from app_backend.services.hybrid_pipeline.post_processor import PostProcessor


class TestUtils:
    def test_split_into_batches(self):
        items = list(range(10))
        batches = split_into_batches(items, 3)
        assert len(batches) == 4
        assert batches[0] == [0, 1, 2]
        assert batches[-1] == [9]
    
    def test_detect_repetition(self):
        previous = ["Trong khi đó, anh ta đi vào phòng."]
        text = "Trong khi đó, cô ấy ngồi xuống."
        assert detect_repetition(text, previous, threshold=0.3) == True
    
    def test_merge_character_names(self):
        names = ["John", "john", "John Smith", "Mary"]
        merged = merge_character_names(names)
        assert len(merged) <= 3


class TestValidator:
    def test_validate_length(self):
        validator = Validator()
        frame = FrameOutput(frame_index=0, narration="Too short")
        result = validator.validate_batch([frame])
        assert result[0].validation_passed == False
        assert "Word count" in result[0].validation_issues[0]
    
    def test_validate_technical_tokens(self):
        validator = Validator()
        frame = FrameOutput(frame_index=0, narration="This has ```json code block in it.")
        result = validator.validate_batch([frame])
        assert result[0].validation_passed == False
        assert "technical tokens" in result[0].validation_issues[0]
    
    def test_validate_connectors(self):
        validator = Validator()
        text = "Trong khi đó, lúc này, ngay lập tức, anh ta đi."
        frame = FrameOutput(frame_index=0, narration=text)
        result = validator.validate_batch([frame])
        # Connectors are soft rule, so validation passes but has issues
        assert "Too many connectors" in str(result[0].validation_issues)


class TestPostProcessor:
    def test_lowercases_mid_sentence_capital_after_comma_in_dialogue(self):
        processor = PostProcessor()
        text = 'Hắn hỏi: "Hiền đệ, Việc Triệu tiêu xảy ra vấn đề, Vậy thật sự không sao chứ?"'

        result = processor._normalize_punctuation(text)

        assert 'Hiền đệ, việc Triệu tiêu xảy ra vấn đề, vậy thật sự không sao chứ?' in result

    def test_keeps_sentence_start_capital_after_terminal_punctuation(self):
        processor = PostProcessor()
        text = 'Hắn im lặng. Vậy chuyện này phải xử lý ra sao?'

        result = processor._normalize_punctuation(text)

        assert 'Hắn im lặng. Vậy chuyện này phải xử lý ra sao?' == result

    def test_remove_noise(self):
        processor = PostProcessor()
        text = "This is [sound effect] a test (direction)."
        result = processor._remove_noise(text)
        assert "[sound effect]" not in result
        assert "(direction)" not in result
    
    def test_normalize_punctuation(self):
        processor = PostProcessor()
        text = "Hello   world  ."
        result = processor._clean_whitespace(processor._normalize_punctuation(text))
        assert "  " not in result
        assert result.endswith(".")
    
    def test_anti_repetition(self):
        processor = PostProcessor()
        texts = ["Trong khi đó, anh ta đi.", "Trong khi đó, cô ấy ngồi."]
        result = processor._apply_anti_repetition(texts)
        assert result[0] != result[1] or not result[1].startswith("Trong khi đó")


class TestModels:
    def test_frame_output_to_dict(self):
        frame = FrameOutput(
            frame_index=0,
            narration="Test narration",
            validation_passed=True,
        )
        data = frame.to_dict()
        assert data["frame_index"] == 0
        assert data["narration"] == "Test narration"
        assert data["validation_passed"] == True
    
    def test_pipeline_result_to_dict(self):
        result = PipelineResult(
            success=True,
            frames=[],
            total_frames=10,
            passed_frames=8,
            failed_frames=2,
            repaired_frames=1,
            total_time_ms=1000.0,
        )
        data = result.to_dict()
        assert data["success"] == True
        assert data["total_frames"] == 10
        assert data["passed_frames"] == 8


