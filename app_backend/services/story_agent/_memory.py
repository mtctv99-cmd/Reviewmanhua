"""
_memory.py — Story Memory: retrieve episodic context, save story facts.

Chứa các methods liên quan đến memory/RAG từ StoryAgentRuntime:
  - _retrieve_memory
  - _save_episodic_fact
"""

from __future__ import annotations

from typing import Any

from app_backend.services.story_agent._text_utils import (
    _cleanup_final_vietnamese,
    _safe_text,
)


class MemoryMixin:
    """Mixin chứa toàn bộ logic memory retrieval và episodic fact storage cho StoryAgentRuntime."""

    def _retrieve_memory(
        self,
        *,
        story_id: str,
        query_text: str,
        stage: str = "",
        frame_index: int | None = None,
        active_char_ids: list[str] | None = None,
        include_frame_vision: bool = False,
    ) -> list[dict[str, Any]]:
        clean_query = _safe_text(query_text)
        memory_rag = (
            self.runtime.get("memory_rag")
            if isinstance(self.runtime.get("memory_rag"), dict)
            else {}
        )
        if not memory_rag:
            memory_rag = {
                "enabled": True,
                "mode": "story",
                "top_k": 5,
                "prefer_recent_frames": True,
            }
        if (
            not memory_rag.get("enabled", True)
            or str(memory_rag.get("mode") or "story").lower() == "off"
        ):
            return []

        # Allow empty query for recent context retrieval
        # When query is empty, we rely on prefer_recent_frames heuristic
        if self.embedding_model is None or self._is_fast_preset():
            return []

        try:
            # Embed query if provided, otherwise use None for recency-based retrieval
            query_embedding = None
            if clean_query:
                vectors = self.embedding_model.embed_texts([clean_query])
                if vectors:
                    query_embedding = vectors[0]

            top_k = int(memory_rag.get("top_k") or 5)
            mode = str(memory_rag.get("mode") or "story").strip().lower()
            allowed_doc_types: tuple[str, ...] | None = None
            if mode == "strict":
                allowed_doc_types = ("manual_note", "character_registry", "story_fact")
            elif include_frame_vision:
                # Include frame_vision docs when requested
                allowed_doc_types = ("manual_note", "character_registry", "story_fact", "frame_vision")
            docs = self.story_context.retrieve_story_context(
                story_id=story_id,
                query_text=clean_query or "",  # Pass empty string for recency-based retrieval
                query_embedding=query_embedding,
                stage=stage,
                frame_index=frame_index,
                active_char_ids=active_char_ids or [],
                top_k=top_k,
                prefer_recent_frames=bool(memory_rag.get("prefer_recent_frames", True)),
                allowed_doc_types=allowed_doc_types,
            )
        except Exception as exc:
            self.logger.warning(
                "story_memory_retrieve_failed query=%s error=%s", clean_query[:100], exc
            )
            return []
        formatted: list[dict[str, Any]] = []
        for doc in docs:
            formatted.append(
                {
                    "doc_type": doc.doc_type,
                    "content_text": doc.content_text,
                    "metadata": doc.metadata,
                    "score": doc.final_score,
                    "bm25_norm": doc.bm25_norm,
                    "vector_norm": doc.vector_norm,
                }
            )
        return formatted

    def _save_episodic_fact(
        self,
        *,
        story_id: str,
        frame_id: str,
        fact_text: str,
        metadata: dict[str, Any] | None = None,
    ):
        clean_fact = _cleanup_final_vietnamese(fact_text)
        if not clean_fact:
            return
        self.story_context.delete_memory_docs_by_frame(
            story_id=story_id, frame_id=frame_id, doc_type="story_fact"
        )
        meta = {"source": self.PIPELINE_VERSION}
        if isinstance(metadata, dict):
            meta.update(metadata)
        doc_id = self.story_context.add_story_memory_doc(
            story_id=story_id,
            doc_type="story_fact",
            content_text=clean_fact,
            metadata=meta,
            frame_id=frame_id,
        )
        if self.embedding_model is None or self._is_fast_preset():
            return
        try:
            vectors = self.embedding_model.embed_texts([clean_fact])
            if vectors:
                self.story_context.upsert_vector_for_doc(
                    story_id=story_id,
                    doc_id=doc_id,
                    chunk_text=clean_fact,
                    embedding=vectors[0],
                    chunk_meta=meta,
                )
        except Exception as exc:
            self.logger.warning("episodic_embedding_failed frame_id=%s error=%s", frame_id, exc)

    def _save_vision_to_rag(
        self,
        *,
        story_id: str,
        frame_index: int,
        vision_data: dict,
    ) -> None:
        """
        Save single vision result to RAG database.

        Args:
            story_id: Story ID
            frame_index: Frame index
            vision_data: Vision result dict with page_visual_reading, classified_text_blocks, evidence_packet
        """
        page_visual = vision_data.get('page_visual_reading', {})
        if not isinstance(page_visual, dict):
            return

        # Build content text from vision data
        visual_summary = _safe_text(page_visual.get('visual_summary', ''))
        setting = _safe_text(page_visual.get('setting', ''))
        mood = _safe_text(page_visual.get('mood', ''))
        characters_visible = page_visual.get('characters_visible', [])
        focus_point = _safe_text(page_visual.get('focus_point', ''))

        content_parts = []
        if visual_summary:
            content_parts.append(f"Cảnh: {visual_summary}")
        if setting:
            content_parts.append(f"Bối cảnh: {setting}")
        if mood:
            content_parts.append(f"Không khí: {mood}")
        if characters_visible:
            chars_text = ", ".join([_safe_text(c) for c in characters_visible if _safe_text(c)])
            if chars_text:
                content_parts.append(f"Nhân vật: {chars_text}")
        if focus_point:
            content_parts.append(f"Điểm nhấn: {focus_point}")

        content_text = ". ".join(content_parts)
        if not content_text:
            return

        content_text = _cleanup_final_vietnamese(content_text)

        frame_id = f"frame_{frame_index}"

        # Delete old frame_vision docs for this frame
        self.story_context.delete_memory_docs_by_frame(
            story_id=story_id, frame_id=frame_id, doc_type="frame_vision"
        )

        # Save new doc
        metadata = {
            "source": self.PIPELINE_VERSION,
            "frame_index": frame_index,
            "setting": setting,
            "mood": mood,
        }

        doc_id = self.story_context.add_story_memory_doc(
            story_id=story_id,
            doc_type="frame_vision",
            content_text=content_text,
            metadata=metadata,
            frame_id=frame_id,
        )

        # Embed and save vector
        if self.embedding_model is None or self._is_fast_preset():
            return

        try:
            vectors = self.embedding_model.embed_texts([content_text])
            if vectors:
                self.story_context.upsert_vector_for_doc(
                    story_id=story_id,
                    doc_id=doc_id,
                    chunk_text=content_text,
                    embedding=vectors[0],
                    chunk_meta=metadata,
                )
        except Exception as exc:
            self.logger.warning(
                f"vision_embedding_failed frame={frame_index} error={exc}"
            )

    async def _save_all_vision_to_rag(
        self,
        *,
        story_id: str,
        vision_results: list[dict],
        progress_callback=None,
    ) -> None:
        """
        Save all vision results to RAG database.

        Args:
            story_id: Story ID
            vision_results: List of vision results
            progress_callback: Progress callback function
        """
        total = len(vision_results)
        if total == 0:
            return

        self.logger.info(f"rag_save:start total={total}")

        for i, vision_data in enumerate(vision_results):
            frame_index = vision_data.get('frame_index', i)

            try:
                self._save_vision_to_rag(
                    story_id=story_id,
                    frame_index=frame_index,
                    vision_data=vision_data,
                )
            except Exception as exc:
                self.logger.warning(
                    f"rag_save:frame_failed frame={frame_index} error={exc}"
                )

            # Progress callback
            if progress_callback and (i + 1) % 10 == 0:
                progress_callback(
                    f"Đã lưu {i + 1}/{total} frames vào RAG",
                    int(((i + 1) / total) * 100),
                    {
                        "phase": "rag_save",
                        "current": i + 1,
                        "total": total,
                    },
                )

        self.logger.info(f"rag_save:complete total={total}")
