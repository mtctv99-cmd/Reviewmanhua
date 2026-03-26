from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from .ai_models import (
    EvidencePacket,
    JudgePacket,
    SummaryInput,
    SummaryOutput,
    VisionInput,
    VisionOutput,
)


class AIAdapterError(Exception):
    def __init__(self, message: str, *, error_code: str = "adapter_error", retryable: bool = False):
        super().__init__(message)
        self.error_code = error_code
        self.retryable = retryable


class AIProviderError(AIAdapterError):
    pass


@dataclass(slots=True)
class AIUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(slots=True)
class AIResultMeta:
    provider: str
    model: str
    raw_response: dict[str, Any] | None = None
    usage: AIUsage | None = None


class VisionModelPort(Protocol):
    def extract_facts(self, payload: VisionInput) -> tuple[VisionOutput, AIResultMeta]:
        ...


class EvidenceExtractorPort(Protocol):
    def extract_evidence(
        self, payload: VisionInput
    ) -> tuple[EvidencePacket, AIResultMeta]:
        ...


class SummaryModelPort(Protocol):
    def summarize(self, payload: SummaryInput) -> tuple[SummaryOutput, AIResultMeta]:
        ...


class CaptionJudgePort(Protocol):
    def judge_caption(self, payload: SummaryInput) -> tuple[JudgePacket, AIResultMeta]:
        ...


class EmbeddingModelPort(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        ...
