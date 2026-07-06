"""Embedding model adapter."""

from __future__ import annotations

import logging
from typing import Any

from app_backend.core.ports.ai_ports import AIProviderError, EmbeddingModelPort

from .client import OpenAICompatibleClient, _extract_usage

LOGGER = logging.getLogger("MKStudio.EmbeddingAdapter")


class OpenAICompatibleEmbeddingAdapter(EmbeddingModelPort):
    def __init__(self, client: OpenAICompatibleClient, model: str):
        self.client = client
        self.model = model

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        LOGGER.info("embedding_embed:start model=%s count=%s", self.model, len(texts))
        body = {
            "model": self.model,
            "input": texts,
        }
        raw = self.client.post_json("/embeddings", body)
        data = raw.get("data") or []
        LOGGER.info(
            "embedding_embed:success model=%s vectors=%s",
            self.model,
            len(data) if isinstance(data, list) else 0,
        )
        vectors: list[list[float]] = []
        for item in data:
            emb = item.get("embedding") or []
            vectors.append([float(x) for x in emb])
        if len(vectors) != len(texts):
            raise AIProviderError(
                "Embedding size mismatch",
                error_code="embedding_size_mismatch",
                retryable=False,
            )
        return vectors
