from app_backend.services.story_agent._memory import MemoryMixin


class _FakeStoryContext:
    def __init__(self):
        self.deleted = []
        self.added = []

    def delete_memory_docs_by_frame(self, **kwargs):
        self.deleted.append(kwargs)

    def add_story_memory_doc(self, **kwargs):
        self.added.append(kwargs)
        return 123


class _Runtime(MemoryMixin):
    PIPELINE_VERSION = "test"

    def __init__(self):
        self.runtime = {}
        self.embedding_model = None
        self.story_context = _FakeStoryContext()

    def _is_fast_preset(self):
        return False


def test_save_episodic_fact_does_not_require_runtime_cleanup_method():
    runtime = _Runtime()

    runtime._save_episodic_fact(
        story_id="story",
        frame_id="frame-1",
        fact_text=" Main nhà ta đứng dậy ",
    )

    assert runtime.story_context.deleted[-1]["frame_id"] == "frame-1"
    assert runtime.story_context.added[-1]["content_text"] == "Main nhà ta đứng dậy."
