"""RagTool — per-scene story-context retrieval for the narration engine.

This is the wiring the old streaming pipeline never had: instead of seeding
the story bible once at run start, the agent calls RagTool per scene to
hybrid-retrieve (BM25 + vector) the lore/facts/registry notes most relevant
to the frames it is about to narrate.

Fail-soft by design: no story bound, no embedder, or any backend error
yields an empty context block rather than breaking the run.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("MKStudio.Narration.RagTool")

# Doc types worth retrieving for narration writing.
_DEFAULT_DOC_TYPES = ("manual_note", "story_fact")


@dataclass(slots=True)
class RagContext:
    """Result of one retrieval, ready for prompt injection."""

    docs: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not self.docs

    def to_prompt_block(self, *, max_chars: int = 1200) -> str:
        if not self.docs:
            return ""
        lines = ["=== STORY CONTEXT (RAG) ==="]
        total = 0
        for d in self.docs:
            d = (d or "").strip()
            if not d:
                continue
            if total + len(d) > max_chars and len(lines) > 1:
                break
            lines.append(f"- {d}")
            total += len(d)
        return "\n".join(lines) if len(lines) > 1 else ""


class RagTool:
    def __init__(
        self,
        *,
        story_context_service: Any | None = None,
        embedder: Any | None = None,
        top_k: int = 6,
        enabled: bool = True,
    ) -> None:
        self._svc = story_context_service
        self._embedder = embedder
        self._top_k = max(1, int(top_k))
        self._enabled = enabled

    def set_top_k(self, value: int) -> None:
        self._top_k = max(1, int(value))

    def _embed_query(self, query_text: str) -> list[float] | None:
        if self._embedder is None or not query_text.strip():
            return None
        try:
            vectors = self._embedder.embed_texts([query_text])
            if vectors and isinstance(vectors[0], list):
                return [float(x) for x in vectors[0]]
        except Exception as exc:
            logger.debug("rag_tool.embed_failed %s", exc)
        return None

    def retrieve(
        self,
        *,
        story_id: str,
        query_text: str,
        char_ids: list[str] | None = None,
        frame_index: int | None = None,
        stage: str = "writer",
    ) -> RagContext:
        """Hybrid-retrieve story context relevant to the current scene/frame.

        Returns an empty RagContext on any missing dependency or error.
        """
        if not self._enabled or self._svc is None or not str(story_id or "").strip():
            return RagContext()
        try:
            query_embedding = self._embed_query(query_text)
            docs = self._svc.retrieve_story_context(
                story_id=story_id,
                query_text=query_text,
                query_embedding=query_embedding,
                stage=stage,
                frame_index=frame_index,
                active_char_ids=char_ids or [],
                top_k=self._top_k,
                allowed_doc_types=_DEFAULT_DOC_TYPES,
            )
        except Exception as exc:
            logger.debug("rag_tool.retrieve_failed story=%s %s", story_id, exc)
            return RagContext()
        texts = [
            str(getattr(d, "content_text", "") or "").strip()
            for d in (docs or [])
            if str(getattr(d, "content_text", "") or "").strip()
        ]
        return RagContext(docs=texts)
