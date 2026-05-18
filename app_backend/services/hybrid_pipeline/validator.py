from __future__ import annotations
import logging
import re
import unicodedata
from app_backend.services.hybrid_pipeline.models import FrameOutput

_logger = logging.getLogger("MKStudio.HybridPipeline.Validator")


class Validator:
    """Stage 5: Validation with hard and soft rules."""

    def __init__(self):
        # Hard rules - must pass
        self.technical_tokens = [
            "```",
            "[INST]",
            "</s>",
            "<|",
            "|>",
            "<think>",
            "</think>",
            "[/INST]",
        ]
        self.meta_phrases = [
            "trong khung hình",
            "ocr cho thấy",
            "văn bản hiển thị",
            "chữ viết",
            "hình ảnh cho thấy",
        ]
        self.markdown_patterns = [r"\*\*.*?\*\*", r"__.*?__", r"```.*?```"]
        self.min_words = 8
        self.max_words = 32
        self.min_length = 20
        self.max_length = 300

        # Soft rules - should pass but not blocking
        self.common_connectors = [
            "trong khi đó",
            "lúc này",
            "ngay lập tức",
            "đột nhiên",
            "sau đó",
            "tiếp theo",
        ]

    def validate_batch(self, frame_outputs: list[FrameOutput]) -> list[FrameOutput]:
        """Validate all frames in batch."""
        _logger.info(f"Validating {len(frame_outputs)} frames")

        for frame_output in frame_outputs:
            hard_failures = []
            soft_failures = []
            text = frame_output.narration

            # Hard rules
            if not text or not text.strip():
                hard_failures.append("Empty narration")

            if self._has_meta_text(text):
                hard_failures.append("Contains meta text")

            if self._has_markdown(text):
                hard_failures.append("Contains markdown")

            if self._has_technical_tokens(text):
                hard_failures.append("Contains technical tokens")

            missing_ocr = self._missing_ocr_coverage(text, frame_output.ocr_quotes)
            if missing_ocr:
                hard_failures.append(f"Missing OCR coverage: {missing_ocr}")

            word_count = len(text.split())
            max_words = self._max_words_for_frame(frame_output.ocr_quotes)
            if word_count < self.min_words or word_count > max_words:
                hard_failures.append(
                    f"Word count {word_count} outside range {self.min_words}-{max_words}"
                )

            # Soft rules
            if not self._check_length(text):
                soft_failures.append(
                    f"Length {len(text)} outside range {self.min_length}-{self.max_length}"
                )

            connector_count = self._count_connectors(text)
            if connector_count > 2:
                soft_failures.append(f"Too many connectors: {connector_count}")

            if self._has_repeated_words(text):
                soft_failures.append("Contains repeated words")

            # Set validation result
            frame_output.validation_passed = len(hard_failures) == 0
            frame_output.validation_issues = hard_failures + soft_failures

            if hard_failures:
                _logger.debug(f"Frame {frame_output.frame_index} failed: {hard_failures}")

        passed = sum(1 for f in frame_outputs if f.validation_passed)
        _logger.info(f"Validation: {passed}/{len(frame_outputs)} passed")

        return frame_outputs

    def _has_meta_text(self, text: str) -> bool:
        """Check for meta text that describes the image rather than narrating."""
        text_lower = text.lower()
        for phrase in self.meta_phrases:
            if phrase in text_lower:
                return True
        return False

    def _has_markdown(self, text: str) -> bool:
        """Check for markdown formatting."""
        for pattern in self.markdown_patterns:
            if re.search(pattern, text):
                return True
        return False

    def _has_technical_tokens(self, text: str) -> bool:
        """Check for technical tokens from AI models."""
        for token in self.technical_tokens:
            if token in text:
                return True
        return False

    def _normalize_for_coverage(self, text: str) -> str:
        normalized = unicodedata.normalize("NFD", text.lower())
        ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
        return re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()

    def _missing_ocr_coverage(self, text: str, ocr_quotes: list[str]) -> str:
        text_words = self._normalize_for_coverage(text).split()
        text_word_set = set(text_words)
        for quote in ocr_quotes:
            quote_words = self._normalize_for_coverage(quote).split()
            important_words = [word for word in quote_words if len(word) >= 4]
            if not important_words:
                continue
            covered = sum(1 for word in important_words if word in text_word_set)
            coverage = covered / len(important_words)
            if len(important_words) >= 8 and coverage < 0.45:
                return quote[:80]
            if len(important_words) < 8 and coverage < 0.6:
                return quote[:80]
        return ""

    def _check_length(self, text: str) -> bool:
        """Check character length (soft rule)."""
        length = len(text)
        return self.min_length <= length <= self.max_length

    def _max_words_for_frame(self, ocr_quotes: list[str]) -> int:
        quote_words = sum(len(quote.split()) for quote in ocr_quotes)
        if quote_words >= 24:
            return 48
        if quote_words >= 14:
            return 40
        return self.max_words

    def _count_connectors(self, text: str) -> int:
        """Count temporal connectors."""
        text_lower = text.lower()
        count = 0
        for connector in self.common_connectors:
            count += text_lower.count(connector)
        return count

    def _has_repeated_words(self, text: str) -> bool:
        """Check for repeated words in sequence."""
        words = text.lower().split()
        for i in range(len(words) - 1):
            if words[i] == words[i + 1] and len(words[i]) > 2:
                return True
        return False
