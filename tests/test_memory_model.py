"""Unit tests cho memory 4-tier model — classification, save, promotion."""

from app_backend.services.story_agent._memory import MemoryMixin


class FakeStoryContext:
    def __init__(self):
        self.deleted = []
        self.added = []
        self.counted_docs = []

    def delete_memory_docs_by_frame(self, *, story_id, frame_id, doc_type):
        self.deleted.append({"story_id": story_id, "frame_id": frame_id, "doc_type": doc_type})

    def add_story_memory_doc(self, *, story_id, doc_type, content_text, metadata, frame_id):
        self.added.append(
            {
                "story_id": story_id,
                "doc_type": doc_type,
                "content_text": content_text,
                "metadata": metadata,
                "frame_id": frame_id,
            }
        )
        return f"doc_{len(self.added)}"

    def upsert_vector_for_doc(self, **kwargs):
        pass

    def count_memory_docs(self, *, story_id, doc_type, content_contains):
        return len(self.counted_docs)


class DummyMemory(MemoryMixin):
    PIPELINE_VERSION = "test"

    def __init__(self):
        self.runtime = {}
        self.embedding_model = None
        self.story_context = FakeStoryContext()
        self.logger = __import__("logging").getLogger("test")

    def _is_fast_preset(self):
        return True


# -- _classify_memory_tier tests --------------------------------------------


def test_classify_hard_when_high_confidence():
    assert MemoryMixin._classify_memory_tier(0.75) == "hard"
    assert MemoryMixin._classify_memory_tier(0.9) == "hard"
    assert MemoryMixin._classify_memory_tier(1.0) == "hard"


def test_classify_uncertain_when_low_confidence():
    assert MemoryMixin._classify_memory_tier(0.5) == "uncertain"
    assert MemoryMixin._classify_memory_tier(0.74) == "uncertain"
    assert MemoryMixin._classify_memory_tier(0.1) == "uncertain"


def test_classify_ephemeral_when_zero_confidence():
    assert MemoryMixin._classify_memory_tier(0.0) == "ephemeral"


# -- _save_and_embed tests --------------------------------------------------


def test_save_and_embed_skips_ephemeral():
    mem = DummyMemory()
    doc_id = mem._save_and_embed(
        story_id="s1",
        frame_id="f1",
        content_text="test",
        memory_tier="ephemeral",
    )
    assert doc_id == ""
    assert len(mem.story_context.added) == 0


def test_save_and_embed_uses_correct_doc_type():
    mem = DummyMemory()
    mem._save_and_embed(
        story_id="s1",
        frame_id="f1",
        content_text="test hard",
        memory_tier="hard",
        source_kind="writer",
    )
    assert mem.story_context.added[-1]["doc_type"] == "story_fact"
    assert mem.story_context.added[-1]["metadata"]["memory_tier"] == "hard"


def test_save_and_embed_uncertain_type():
    mem = DummyMemory()
    mem._save_and_embed(
        story_id="s1",
        frame_id="f2",
        content_text="test uncertain",
        memory_tier="uncertain",
        source_kind="writer",
    )
    assert mem.story_context.added[-1]["doc_type"] == "uncertain_fact"
    assert mem.story_context.added[-1]["metadata"]["memory_tier"] == "uncertain"


# -- _save_episodic_fact tests ----------------------------------------------


def test_save_episodic_fact_hard_by_default():
    mem = DummyMemory()
    mem._save_episodic_fact(
        story_id="s1",
        frame_id="f1",
        fact_text="Đây là fact quan trọng",
        confidence=0.9,
    )
    added = mem.story_context.added[-1]
    assert added["doc_type"] == "story_fact"
    assert added["metadata"]["memory_tier"] == "hard"


def test_save_episodic_fact_uncertain_by_low_confidence():
    mem = DummyMemory()
    mem._save_episodic_fact(
        story_id="s1",
        frame_id="f1",
        fact_text="Có thể đây là sự thật",
        confidence=0.5,
    )
    added = mem.story_context.added[-1]
    assert added["doc_type"] == "uncertain_fact"
    assert added["metadata"]["memory_tier"] == "uncertain"


def test_save_episodic_fact_ephemeral_when_zero_confidence():
    mem = DummyMemory()
    mem._save_episodic_fact(
        story_id="s1",
        frame_id="f1",
        fact_text="Không chắc lắm",
        confidence=0.0,
    )
    assert len(mem.story_context.added) == 0  # không lưu vào RAG


# -- Promotion logic ---------------------------------------------------------


def test_check_uncertain_promotion_returns_false_when_below_threshold():
    mem = DummyMemory()
    mem.story_context.counted_docs = ["d1", "d2"]  # 2 < 3 = no promotion
    assert not mem._check_uncertain_promotion(story_id="s1", content_text="test")


def test_check_uncertain_promotion_returns_true_at_threshold():
    mem = DummyMemory()
    mem.story_context.counted_docs = ["d1", "d2", "d3"]  # 3 >= 3 = promote
    assert mem._check_uncertain_promotion(story_id="s1", content_text="test")


def test_promotion_after_enough_occurrences():
    mem = DummyMemory()
    mem.story_context.counted_docs = ["d1", "d2", "d3"]  # 3 = threshold
    mem._save_episodic_fact(
        story_id="s1",
        frame_id="f1",
        fact_text="Cùng một fact lặp lại",
        confidence=0.5,  # would normally be uncertain
    )
    # After promotion check, should be saved as hard
    added = mem.story_context.added[-1]
    assert added["doc_type"] == "story_fact"  # promoted to hard


# -- _doc_type_for_tier tests ------------------------------------------------


def test_doc_type_mapping():
    assert MemoryMixin._doc_type_for_tier("hard") == "story_fact"
    assert MemoryMixin._doc_type_for_tier("uncertain") == "uncertain_fact"
    assert MemoryMixin._doc_type_for_tier("style") == "manual_note"
    assert MemoryMixin._doc_type_for_tier("ephemeral") == ""
    assert MemoryMixin._doc_type_for_tier("unknown") == "uncertain_fact"
