"""Truy hồi memory: FTS token + cosine trên vector_chunks."""

import array
import os
import tempfile
from types import SimpleNamespace

import pytest

from app_backend.core.adapters.story_db import (
    StoryContextSQLiteAdapter,
    _cosine_similarity,
    _embedding_blob_to_vector,
    _memory_query_tokens,
)
from app_backend.core.story_context_service import StoryContextService


def test_cosine_and_blob_roundtrip():
    a = [1.0, 0.0, 0.0]
    b = [1.0, 0.0, 0.0]
    assert abs(_cosine_similarity(a, b) - 1.0) < 1e-6
    blob = array.array("f", [0.5, 0.5, 0.0]).tobytes()
    v = _embedding_blob_to_vector(blob)
    assert len(v) == 3
    assert abs(v[0] - 0.5) < 1e-6


def test_memory_query_tokens():
    assert "nhân" in " ".join(_memory_query_tokens("anh nhân vật chạy nhanh"))
    assert len(_memory_query_tokens("a")) == 0


@pytest.fixture()
def tmp_adapter():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        yield StoryContextSQLiteAdapter(path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def test_fts_multi_token(tmp_adapter: StoryContextSQLiteAdapter):
    sid = "story-1"
    tmp_adapter.add_memory_doc(
        story_id=sid,
        doc_type="story_fact",
        content_text="Gã kiếm sĩ rút kiếm trong bão lửa.",
        metadata={},
        frame_id="f1",
    )
    tmp_adapter.add_memory_doc(
        story_id=sid,
        doc_type="story_fact",
        content_text="Không liên quan hoàn toàn xyz.",
        metadata={},
        frame_id="f2",
    )
    hits = tmp_adapter.query_fts(sid, "kiếm sĩ bão", top_k=4)
    assert len(hits) >= 1
    assert "kiếm" in hits[0].content_text


def test_vector_retrieval_dedup_by_doc(tmp_adapter: StoryContextSQLiteAdapter):
    sid = "story-2"
    doc_id = tmp_adapter.add_memory_doc(
        story_id=sid,
        doc_type="story_fact",
        content_text="Sự kiện A",
        metadata={},
        frame_id="f1",
    )
    emb = [1.0, 0.0, 0.0]
    tmp_adapter.upsert_vector_chunk(
        story_id=sid,
        doc_id=doc_id,
        chunk_text="chunk",
        embedding=emb,
        chunk_meta={"source": "test"},
    )
    tmp_adapter.upsert_vector_chunk(
        story_id=sid,
        doc_id=doc_id,
        chunk_text="chunk2",
        embedding=[0.9, 0.1, 0.0],
        chunk_meta={"source": "test"},
    )
    hits = tmp_adapter.query_vector_chunks(sid, [1.0, 0.0, 0.0], top_k=3)
    assert len(hits) == 1
    assert hits[0].doc_id == doc_id
    assert hits[0].vector_score is not None


def test_vector_skips_dimension_mismatch(tmp_adapter: StoryContextSQLiteAdapter):
    sid = "story-3"
    doc_id = tmp_adapter.add_memory_doc(
        story_id=sid,
        doc_type="story_fact",
        content_text="x",
        metadata={},
        frame_id="f1",
    )
    tmp_adapter.upsert_vector_chunk(
        story_id=sid,
        doc_id=doc_id,
        chunk_text="c",
        embedding=[1.0, 0.0],
        chunk_meta={},
    )
    hits = tmp_adapter.query_vector_chunks(sid, [1.0, 0.0, 0.0], top_k=3)
    assert hits == []


def test_hybrid_retrieve_skips_vector_query_when_embedding_missing():
    class _Adapter:
        def query_fts(self, **_kwargs):
            return []

        def query_vector(self, **_kwargs):
            raise AssertionError("query_vector should not be called")

        def query_vector_chunks(self, **_kwargs):
            raise AssertionError("query_vector_chunks should not be called")

    svc = StoryContextService(_Adapter())

    assert svc.hybrid_retrieve(story_id="story-1", query_text="hero", query_embedding=None) == []


def test_hybrid_retrieve_merges_fts_and_vector_chunk_hits():
    fts_hit = SimpleNamespace(
        doc_id=1,
        story_id="story-1",
        doc_type="story_fact",
        content_text="Nhân vật A là kiếm sĩ",
        metadata={"source": "fts"},
        fts_score=0.2,
        vector_score=None,
    )
    vector_hit = SimpleNamespace(
        doc_id=2,
        story_id="story-1",
        doc_type="frame_caption",
        content_text="A rút kiếm trong đêm",
        metadata={"source": "vec"},
        fts_score=None,
        vector_score=0.95,
    )

    class _Adapter:
        def query_fts(self, **_kwargs):
            return [fts_hit]

        def query_vector(self, **_kwargs):
            raise AssertionError("previous query_vector API should not be used")

        def query_vector_chunks(self, **_kwargs):
            return [vector_hit]

    svc = StoryContextService(_Adapter())
    docs = svc.hybrid_retrieve(
        story_id="story-1",
        query_text="A kiếm sĩ",
        query_embedding=[1.0, 0.0, 0.0],
        top_k_final=4,
    )

    assert [doc.doc_id for doc in docs] == [2, 1]
    assert docs[0].doc_type == "frame_caption"
    assert docs[1].doc_type == "story_fact"
    assert docs[0].vector_norm > 0.0
    assert docs[1].bm25_norm > 0.0
    assert all(doc.final_score >= 0.0 for doc in docs)
