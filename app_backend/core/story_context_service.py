from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import _parse_first_json_value
from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.core.domain.story_context_models import (
    ProjectStoryBinding,
    StoryLesson,
    StoryMemoryHit,
    StoryRecord,
)


@dataclass(slots=True)
class RetrievalDoc:
    doc_id: int
    content_text: str
    doc_type: str
    metadata: dict[str, Any]
    bm25_norm: float
    vector_norm: float
    final_score: float


class StoryContextService:
    _instance = None

    @classmethod
    def get_instance(cls) -> "StoryContextService":
        if cls._instance is None:
            # Cho phép override path qua env (test isolation, dev). Nếu không
            # set, dùng data/story_context/story_context.db ở gốc repo.
            env_path = os.environ.get("MK_STUDIO_STORY_DB_PATH", "").strip()
            if env_path:
                db_path = env_path
                os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
            else:
                repo_root = os.path.dirname(
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                )
                db_root = os.path.join(repo_root, "data", "story_context")
                os.makedirs(db_root, exist_ok=True)
                db_path = os.path.join(db_root, "story_context.db")
            cls._instance = cls(StoryContextSQLiteAdapter(db_path))
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Drop the cached singleton (test isolation only)."""
        cls._instance = None

    def __init__(self, adapter: StoryContextSQLiteAdapter):
        self.adapter = adapter

    # story APIs --------------------------------------------------------------
    def list_stories(self) -> list[StoryRecord]:
        return self.adapter.list_stories()

    def get_story(self, story_id: str) -> StoryRecord | None:
        return self.adapter.get_story(story_id)

    def count_project_bindings_for_story(self, story_id: str) -> int:
        return self.adapter.count_project_bindings_for_story(story_id)

    def create_story(
        self, story_name: str, style_profile: dict[str, Any] | None = None
    ) -> StoryRecord:
        return self.adapter.upsert_story(story_name=story_name, style_profile=style_profile)

    def bind_project_to_story(
        self,
        *,
        project_uid: str,
        project_name: str,
        story_id: str,
        project_path: str | None,
    ) -> ProjectStoryBinding:
        return self.adapter.bind_project(
            project_uid=project_uid,
            project_name=project_name,
            story_id=story_id,
            project_path=project_path,
        )

    def delete_story(self, story_id: str) -> bool:
        binding_count = self.count_project_bindings_for_story(story_id)
        if binding_count > 0:
            raise ValueError(
                f"Ngữ cảnh này đang được dùng bởi {binding_count} project, hãy đổi ngữ cảnh trước khi xóa."
            )
        return self.adapter.delete_story(story_id)

    def get_project_story_binding(self, project_uid: str) -> ProjectStoryBinding | None:
        return self.adapter.get_project_binding(project_uid)

    # ``ensure_default_story_for_project`` đã gỡ: theo logic mới, project KHÔNG
    # tự đẻ story "{name} (imported)". User phải CHỌN story có sẵn (dropdown)
    # hoặc TẠO mới (nút) khi tạo project. Dùng ``get_project_story_binding`` để
    # đọc binding hiện tại (trả None nếu chưa gắn).

    # ---- story lessons ----

    def list_lessons(
        self, story_id: str, *, scope: str | None = None, limit: int = 20
    ) -> list[StoryLesson]:
        return self.adapter.list_lessons(story_id, scope=scope, limit=limit)

    def add_lesson(
        self,
        story_id: str,
        *,
        scope: str = "writer",
        trigger: str = "custom",
        rule_text: str,
        confidence: float = 0.8,
        source: str = "system",
    ) -> StoryLesson:
        return self.adapter.add_lesson(
            story_id,
            scope=scope,
            trigger=trigger,
            rule_text=rule_text,
            confidence=confidence,
            source=source,
        )

    def touch_lesson(self, lesson_id: int) -> None:
        self.adapter.touch_lesson(lesson_id)

    def delete_lesson(self, lesson_id: int) -> bool:
        return self.adapter.delete_lesson(lesson_id)

        # chapter/frame APIs ------------------------------------------------------

    def get_chapters(self, story_id: str) -> list[dict]:
        return self.adapter.get_chapters(story_id)

    def ensure_chapter(self, project_uid: str, story_id: str, chapter_index: int) -> str:
        return self.adapter.ensure_chapter(
            project_uid=project_uid, story_id=story_id, chapter_index=chapter_index
        )

    def compute_image_hash(self, image_path: str) -> str:
        h = hashlib.sha256()
        with open(image_path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def get_idempotency_hit(
        self, frame_id: str, image_hash: str, pipeline_version: str
    ) -> dict[str, Any] | None:
        return self.adapter.find_frame_by_idempotency(frame_id, image_hash, pipeline_version)

    def get_frame_result(self, frame_id: str) -> dict[str, Any] | None:
        raw = self.adapter.get_frame(frame_id)
        if raw is None:
            return None
        payload = dict(raw)
        try:
            raw_vj = str(payload.get("vision_json") or "{}")
            parsed = _parse_first_json_value(raw_vj)
            payload["vision_json"] = parsed if isinstance(parsed, dict) else {}
        except Exception:
            payload["vision_json"] = {}
        payload["needs_human_review"] = bool(payload.get("needs_human_review"))
        return payload

    def upsert_frame_result(
        self,
        *,
        frame_id: str,
        chapter_id: str,
        story_id: str,
        frame_index: int,
        image_path: str,
        image_hash: str,
        pipeline_version: str,
        status: str,
        vision_json: dict[str, Any] | None,
        output_text: str | None,
        reasoning_short: str | None,
        needs_human_review: bool,
        error_code: str | None = None,
    ) -> None:
        self.adapter.upsert_frame(
            frame_id=frame_id,
            chapter_id=chapter_id,
            story_id=story_id,
            frame_index=frame_index,
            image_path=image_path,
            image_hash=image_hash,
            pipeline_version=pipeline_version,
            status=status,
            vision_json=vision_json,
            output_text=output_text,
            reasoning_short=reasoning_short,
            needs_human_review=needs_human_review,
            error_code=error_code,
        )

    def update_rolling_summary(self, chapter_id: str, summary: str) -> None:
        self.adapter.update_chapter_rolling_summary(chapter_id, summary)

    def get_rolling_summary(self, chapter_id: str) -> str:
        return self.adapter.get_chapter_rolling_summary(chapter_id)

    # retrieval APIs ----------------------------------------------------------
    def add_story_memory_doc(
        self,
        story_id: str,
        doc_type: str,
        content_text: str,
        metadata: dict[str, Any] | None = None,
        frame_id: str | None = None,
    ) -> int:
        return self.adapter.add_memory_doc(
            story_id=story_id,
            doc_type=doc_type,
            content_text=content_text,
            metadata=metadata,
            frame_id=frame_id,
        )

    def upsert_vector_for_doc(
        self,
        *,
        story_id: str,
        doc_id: int,
        chunk_text: str,
        embedding: list[float],
        chunk_meta: dict[str, Any] | None = None,
    ) -> str:
        return self.adapter.upsert_vector_chunk(
            story_id=story_id,
            doc_id=doc_id,
            chunk_text=chunk_text,
            embedding=embedding,
            chunk_meta=chunk_meta,
        )

    def delete_memory_docs_by_frame(
        self, story_id: str, frame_id: str, doc_type: str = "frame_caption"
    ) -> int:
        return self.adapter.delete_memory_docs_by_frame(
            story_id=story_id, frame_id=frame_id, doc_type=doc_type
        )

    def list_recent_memory_docs(
        self, story_id: str, doc_type: str | None = None, limit: int = 12
    ) -> list[dict[str, Any]]:
        return self.adapter.list_memory_docs(story_id, doc_type, limit)

    def update_story_memory_doc(
        self, story_id: str, doc_id: int, content_text: str, metadata: dict[str, Any] | None = None
    ) -> bool:
        return self.adapter.update_memory_doc(story_id, doc_id, content_text, metadata)

    def delete_story_memory_doc(self, story_id: str, doc_id: int) -> bool:
        return self.adapter.delete_memory_doc(story_id, doc_id)

    def clear_story_memory_docs_by_type(self, story_id: str, doc_type: str) -> int:
        return self.adapter.delete_memory_docs_by_type(story_id, doc_type)

    @staticmethod
    def _norm_bm25(hits: list[StoryMemoryHit]) -> dict[int, float]:
        if not hits:
            return {}
        vals = [h.fts_score for h in hits if h.fts_score is not None]
        if not hits or not vals:
            return {}
        lo, hi = min(vals), max(vals)
        if hi == lo:
            return {h.doc_id: 1.0 for h in hits}
        out: dict[int, float] = {}
        for h in hits:
            v = h.fts_score if h.fts_score is not None else hi
            out[h.doc_id] = max(0.0, min(1.0, 1.0 - ((v - lo) / (hi - lo))))
        return out

    @staticmethod
    def _norm_vector(hits: list[StoryMemoryHit]) -> dict[int, float]:
        if not hits:
            return {}
        vals = [h.vector_score for h in hits if h.vector_score is not None]
        if not hits or not vals:
            return {}
        lo, hi = min(vals), max(vals)
        if hi == lo:
            return {h.doc_id: 1.0 for h in hits}
        out: dict[int, float] = {}
        for h in hits:
            v = h.vector_score if h.vector_score is not None else lo
            out[h.doc_id] = max(0.0, min(1.0, (v - lo) / (hi - lo)))
        return out

    def hybrid_retrieve(
        self,
        *,
        story_id: str,
        query_text: str,
        query_embedding: list[float] | None = None,
        top_k_fts: int = 8,
        top_k_vector: int = 8,
        top_k_final: int = 8,
        allowed_doc_types: tuple[str, ...] | None = None,
    ) -> list[RetrievalDoc]:
        # If no query text and no embedding, use recency-based retrieval
        if not query_text and not query_embedding:
            recent_hits = self.adapter.get_recent_docs(
                story_id=story_id,
                top_k=top_k_final,
                allowed_doc_types=allowed_doc_types,
            )
            docs: list[RetrievalDoc] = []
            for hit in recent_hits:
                docs.append(
                    RetrievalDoc(
                        doc_id=hit.doc_id,
                        content_text=hit.content_text,
                        doc_type=hit.doc_type,
                        metadata=hit.metadata or {},
                        bm25_norm=1.0,
                        vector_norm=0.0,
                        final_score=1.0,  # All equally relevant for recency
                    )
                )
            return docs

        fts_hits = self.adapter.query_fts(
            story_id=story_id,
            query_text=query_text,
            top_k=top_k_fts,
            allowed_doc_types=allowed_doc_types,
        )

        vector_hits = []
        if query_embedding:
            vector_hits = self.adapter.query_vector_chunks(
                story_id=story_id,
                embedding_query=query_embedding,
                top_k=top_k_vector,
                allowed_doc_types=allowed_doc_types,
            )

        if not fts_hits and not vector_hits:
            return []

        bm25_norm = self._norm_bm25(fts_hits)
        vec_norm = self._norm_vector(vector_hits)

        merged: dict[int, StoryMemoryHit] = {}
        for hit in fts_hits + vector_hits:
            merged[hit.doc_id] = hit

        docs: list[RetrievalDoc] = []
        for doc_id, hit in merged.items():
            b = bm25_norm.get(doc_id, 0.0)
            v = vec_norm.get(doc_id, 0.0)
            final_score = 0.45 * b + 0.55 * v
            docs.append(
                RetrievalDoc(
                    doc_id=doc_id,
                    content_text=hit.content_text,
                    doc_type=hit.doc_type,
                    metadata=hit.metadata or {},
                    bm25_norm=b,
                    vector_norm=v,
                    final_score=final_score,
                )
            )
        docs.sort(key=lambda d: d.final_score, reverse=True)
        return docs[: max(1, int(top_k_final))]

    def retrieve_story_context(
        self,
        *,
        story_id: str,
        query_text: str,
        query_embedding: list[float] | None = None,
        stage: str = "",
        frame_index: int | None = None,
        active_char_ids: list[str] | None = None,
        top_k: int = 5,
        prefer_recent_frames: bool = True,
        allowed_doc_types: tuple[str, ...] | None = None,
    ) -> list[RetrievalDoc]:
        """Hybrid retrieval with story-specific rerank for frame-by-frame narration."""
        base_top_k = max(4, min(24, int(top_k) * 3))
        docs = self.hybrid_retrieve(
            story_id=story_id,
            query_text=query_text,
            query_embedding=query_embedding,
            top_k_fts=base_top_k,
            top_k_vector=base_top_k,
            top_k_final=base_top_k,
            allowed_doc_types=allowed_doc_types,
        )
        if not docs:
            return []

        stage_key = str(stage or "").strip().lower()
        active_chars = {str(item).strip() for item in (active_char_ids or []) if str(item).strip()}
        doc_type_weights = {
            "manual_note": 1.18,
            "character_registry": 1.14,
            "story_fact": 1.0,
            "frame_caption": 0.92,
        }
        if stage_key == "character_registry":
            doc_type_weights["character_registry"] = 1.35
            doc_type_weights["manual_note"] = 1.25
        elif stage_key in {"evidence", "frame_evidence_extractor"}:
            doc_type_weights["story_fact"] = 1.15
            doc_type_weights["frame_caption"] = 1.05
        elif stage_key in {"writer", "story_narration_writer"}:
            doc_type_weights["manual_note"] = 1.22
            doc_type_weights["story_fact"] = 1.12

        reranked: list[RetrievalDoc] = []
        for doc in docs:
            meta = doc.metadata or {}
            score = float(doc.final_score)
            score *= doc_type_weights.get(doc.doc_type, 1.0)
            if prefer_recent_frames and frame_index is not None:
                try:
                    doc_frame = int(meta.get("frame_index"))
                except (TypeError, ValueError):
                    doc_frame = -1
                if 0 <= doc_frame < frame_index:
                    distance = max(0, frame_index - doc_frame)
                    score += max(0.0, 0.16 - min(distance, 12) * 0.012)
            doc_chars = {
                str(item).strip()
                for item in (meta.get("char_ids") or meta.get("characters") or [])
                if str(item).strip()
            }
            if active_chars and doc_chars:
                overlap = len(active_chars & doc_chars)
                if overlap:
                    score += min(0.18, 0.08 * overlap)
            reranked.append(
                RetrievalDoc(
                    doc_id=doc.doc_id,
                    content_text=doc.content_text,
                    doc_type=doc.doc_type,
                    metadata=doc.metadata,
                    bm25_norm=doc.bm25_norm,
                    vector_norm=doc.vector_norm,
                    final_score=score,
                )
            )
        reranked.sort(key=lambda d: d.final_score, reverse=True)
        return reranked[: max(1, min(12, int(top_k)))]

    @staticmethod
    def get_project_uid(project_file_path: str | None, project_name: str) -> str:
        if project_file_path:
            stable = os.path.abspath(project_file_path).lower()
        else:
            stable = project_name.strip().lower()
        return hashlib.md5(stable.encode("utf-8"), usedforsecurity=False).hexdigest()
