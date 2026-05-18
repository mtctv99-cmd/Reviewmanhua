from __future__ import annotations
import logging
import re
from typing import Any
from difflib import SequenceMatcher

_logger = logging.getLogger("MKStudio.HybridPipeline.PostProcessor")


class PostProcessor:
    def __init__(self):
        self.noise_patterns = [r"\[.*?\]", r"\(.*?\)", r"<.*?>", r"\*.*?\*"]
        self.speech_verbs = [
            "nói",
            "hỏi",
            "trả lời",
            "thì thầm",
            "hét",
            "kêu",
            "gọi",
            "thốt",
            "lên tiếng",
            "đáp",
            "phản bác",
        ]

    def process_batch(self, texts, frame_contexts, character_mapping=None):
        _logger.info(f"Post-processing {len(texts)} texts")
        processed = []
        for i, text in enumerate(texts):
            frame_ctx = frame_contexts[i] if i < len(frame_contexts) else None
            cleaned = self._process_single(text, frame_ctx)
            processed.append(cleaned)
        processed = self._apply_anti_repetition(processed)
        if character_mapping:
            processed = self.normalize_character_names(processed, character_mapping)
        return processed

    def _process_single(self, text, frame_context=None):
        text = self._remove_noise(text)
        if frame_context and hasattr(frame_context, "must_include") and frame_context.must_include:
            text = self._compress_ocr(text, frame_context.must_include)
        text = self._infer_speech_verbs(text)
        text = self._normalize_punctuation(text)
        text = self._clean_whitespace(text)
        return text

    def _remove_noise(self, text):
        for pattern in self.noise_patterns:
            text = re.sub(pattern, "", text)
        return text

    def _compress_ocr(self, text, ocr_quotes):
        return text

    def _infer_speech_verbs(self, text):
        if chr(34) not in text:
            return text
        text_lower = text.lower()
        has_verb = any(verb in text_lower for verb in self.speech_verbs)
        return text

    def _normalize_punctuation(self, text):
        text = text.replace("。", ".")
        text = re.sub(r"…+\.*", "…", text)
        text = re.sub(r"([.!?])\1+", r"\1", text)
        text = re.sub(r"\s+([.,!?;:])", r"\1", text)
        text = self._lowercase_mid_sentence_words(text)
        text = re.sub(r'([.!?])(["”])\.', r"\1\2", text)
        text = re.sub(r'(["”])\.', r"\1", text)
        if text and text[-1] not in '.!?"”':
            text += "."
        return text

    def _lowercase_mid_sentence_words(self, text):
        lowercase_words = {
            "Anh",
            "Cô",
            "Gã",
            "Hắn",
            "Kẻ",
            "Lão",
            "Mà",
            "Nàng",
            "Nhưng",
            "Thì",
            "Việc",
            "Vậy",
            "Y",
        }

        def replace(match):
            word = match.group(1)
            if word in lowercase_words:
                return f", {word[:1].lower()}{word[1:]}"
            return match.group(0)

        return re.sub(r",\s+([A-ZÀ-Ỵ][\wÀ-ỹ]*)", replace, text)

    def _clean_whitespace(self, text):
        text = re.sub(r" +", " ", text)
        return text.strip()

    def _apply_anti_repetition(self, texts):
        if len(texts) < 2:
            return texts
        processed = [texts[0]]
        for i in range(1, len(texts)):
            current = texts[i]
            previous = processed[-1]
            current_opener = self._extract_opener(current)
            previous_opener = self._extract_opener(previous)
            if current_opener and current_opener == previous_opener:
                current = self._rephrase_opener(current)
            processed.append(current)
        return processed

    def _extract_opener(self, text):
        match = re.match(r"^([^,.!?]{3,30})[,.]?", text)
        if match:
            return match.group(1).strip().lower()
        return ""

    def _rephrase_opener(self, text):
        common_openers = [
            r"^Trong khi đó,?\s*",
            r"^Lúc này,?\s*",
            r"^Ngay lập tức,?\s*",
            r"^Đột nhiên,?\s*",
        ]
        for pattern in common_openers:
            text = re.sub(pattern, "", text, flags=re.IGNORECASE)
        if text:
            text = text[0].upper() + text[1:]
        return text

    def normalize_character_names(self, texts, character_mapping):
        if not character_mapping:
            return texts
        normalized = []
        for text in texts:
            for variant, canonical in character_mapping.items():
                pattern = re.compile(re.escape(variant), re.IGNORECASE)
                text = pattern.sub(canonical, text)
            normalized.append(text)
        return normalized
