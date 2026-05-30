"""Stage 2 tests: RagTool per-scene retrieval, fail-soft behavior."""

from types import SimpleNamespace

from app_backend.narration.tools.rag_tool import RagTool, RagContext


class _FakeSvc:
    def __init__(self, docs=None, raise_exc=None):
        self._docs = docs or []
        self.raise_exc = raise_exc
        self.last_kwargs = None

    def retrieve_story_context(self, **kwargs):
        self.last_kwargs = kwargs
        if self.raise_exc:
            raise self.raise_exc
        return self._docs


class _FakeEmbedder:
    def embed_texts(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]


def _doc(text):
    return SimpleNamespace(content_text=text)


def test_no_story_returns_empty():
    tool = RagTool(story_context_service=_FakeSvc([_doc("x")]))
    assert tool.retrieve(story_id="", query_text="q").is_empty()


def test_disabled_returns_empty():
    svc = _FakeSvc([_doc("x")])
    tool = RagTool(story_context_service=svc, enabled=False)
    assert tool.retrieve(story_id="s1", query_text="q").is_empty()
    assert svc.last_kwargs is None  # never called


def test_retrieve_passes_through_docs():
    svc = _FakeSvc([_doc("Khương Thái Hằng là main"), _doc("Tổng bộ Griffin")])
    tool = RagTool(story_context_service=svc, embedder=_FakeEmbedder(), top_k=5)
    ctx = tool.retrieve(story_id="s1", query_text="ai đang đánh nhau",
                        char_ids=["c1"], frame_index=10, stage="writer")
    assert not ctx.is_empty()
    assert "Khương Thái Hằng là main" in ctx.docs
    # embedding was computed and passed
    assert svc.last_kwargs["query_embedding"] == [0.1, 0.2, 0.3]
    assert svc.last_kwargs["frame_index"] == 10
    assert svc.last_kwargs["active_char_ids"] == ["c1"]
    assert svc.last_kwargs["top_k"] == 5


def test_retrieve_failsoft_on_error():
    svc = _FakeSvc(raise_exc=RuntimeError("db down"))
    tool = RagTool(story_context_service=svc, embedder=_FakeEmbedder())
    assert tool.retrieve(story_id="s1", query_text="q").is_empty()


def test_no_embedder_passes_none_embedding():
    svc = _FakeSvc([_doc("d")])
    tool = RagTool(story_context_service=svc, embedder=None)
    tool.retrieve(story_id="s1", query_text="q")
    assert svc.last_kwargs["query_embedding"] is None


def test_prompt_block_format_and_cap():
    ctx = RagContext(docs=["alpha", "beta"])
    block = ctx.to_prompt_block()
    assert "STORY CONTEXT" in block
    assert "- alpha" in block and "- beta" in block
    assert RagContext(docs=[]).to_prompt_block() == ""
