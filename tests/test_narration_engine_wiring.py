"""Stage 6 tests: engine_builder router assembly + service agent flow."""

import asyncio

from app_backend.narration.ai.chat_port import ChatResult
from app_backend.narration.engine_builder import build_chat_router, _registry_from_story


class _FakeProviderAdapter:
    name = "provider"

    @property
    def supports_images(self):
        return True

    @property
    def max_images_per_call(self):
        return 16

    def complete(self, messages, *, profile):
        return ChatResult(text="ok", provider="provider")


# --------------------------- router assembly ---------------------------

def test_build_router_with_injected_provider():
    router = build_chat_router(
        runtime={"base_url": "x", "api_key": ""},
        provider_adapter=_FakeProviderAdapter(),
        copilot_adapter=None,
    )
    assert "provider" in router.available_backends()
    assert "copilot" not in router.available_backends()


def test_build_router_no_backends_when_empty():
    router = build_chat_router(
        runtime={"base_url": "", "api_key": ""},
        provider_adapter=None,
        copilot_adapter=None,
    )
    assert router.available_backends() == []


def test_registry_pre_reveal_character_is_describe_only(monkeypatch):
    from app_backend.story_brain import loader

    class _StoryManager:
        project_settings = {"story": {"chapter_index": 1}}

        def get_story_context(self):
            return {"story_id": "s1"}

    class _Project:
        manager = _StoryManager()

        def get_pipeline_settings(self):
            return {}

    class _Char:
        character_id = "kh"
        canonical_name = "Khương Thái Hằng"
        aliases = []
        role = "main"
        appearance = "thanh niên tóc đen"
        speech_style = ""
        status_notes = ""
        confidence = 1.0
        revealed_at_chapter = 3

    class _Seed:
        characters = (_Char(),)

    monkeypatch.setattr(loader, "load_seed", lambda story_id, service: _Seed())

    registry, story_id = _registry_from_story(_Project())
    assert story_id == "s1"
    assert registry["kh"]["usage_rule"] == "describe_only"
    assert registry["kh"]["character_reference_lock"] == ""
    assert registry["kh"]["revealed_at_chapter"] == 3


def test_registry_revealed_character_can_name(monkeypatch):
    from app_backend.story_brain import loader

    class _StoryManager:
        project_settings = {"story": {"chapter_index": 3}}

        def get_story_context(self):
            return {"story_id": "s1"}

    class _Project:
        manager = _StoryManager()

        def get_pipeline_settings(self):
            return {}

    class _Char:
        character_id = "kh"
        canonical_name = "Khương Thái Hằng"
        aliases = []
        role = "main"
        appearance = "thanh niên tóc đen"
        speech_style = ""
        status_notes = ""
        confidence = 1.0
        revealed_at_chapter = 3

    class _Seed:
        characters = (_Char(),)

    monkeypatch.setattr(loader, "load_seed", lambda story_id, service: _Seed())

    registry, story_id = _registry_from_story(_Project())
    assert story_id == "s1"
    assert registry["kh"]["usage_rule"] == "can_name"
    assert registry["kh"]["character_reference_lock"] == "Khương Thái Hằng"


# --------------------------- service agent branch ---------------------------

class _FakeManager:
    file_path = None

    def get_story_context(self):
        return None


class _FakeProjectService:
    def __init__(self):
        self.manager = _FakeManager()
        self.saved = {}

    def list_frames(self):
        return [{"index": 0, "image": ""}, {"index": 1, "image": ""}]

    def save_generated_frame_text(self, index, text):
        self.saved[index] = text

    def clear_generated_frame_texts(self, _from):
        self.saved.clear()


class _FakeHub:
    def __init__(self):
        self.events = []

    async def publish(self, event, payload):
        self.events.append((event, payload))


def test_dry_run_never_builds_agent(monkeypatch, tmp_path):
    # dry_run must short-circuit before any engine selection / LLM call.
    from app_backend.services.narration_pipeline_service import NarrationPipelineService

    svc = NarrationPipelineService(_FakeProjectService(), _FakeHub())
    monkeypatch.setattr(svc, "_get_project_dir", lambda: tmp_path)
    result = asyncio.run(svc.run_batch(dry_run=True))
    assert result["status"] == "dry_run"
    assert result["narrations"] == []


def test_agent_branch_runs_and_persists(monkeypatch, tmp_path):
    # When run_batch executes, NarrationPipelineService routes through the
    # agent (built with a stubbed router) and persists one line per frame.
    from app_backend.services import narration_pipeline_service as svc_mod

    project = _FakeProjectService()
    hub = _FakeHub()
    svc = svc_mod.NarrationPipelineService(project, hub)
    monkeypatch.setattr(svc, "_get_project_dir", lambda: tmp_path)

    # Stub build_agent so no real network/Copilot is needed.
    from app_backend.narration.agent import NarrationAgent
    from app_backend.narration.models import FrameResult

    class _StubAgent:
        async def run(self, frames, *, on_frame=None, cancel_check=None, job_id=None):
            out = []
            for f in frames:
                r = FrameResult(frame_index=f.index, narration_text=f"line {f.index}")
                out.append(r)
                if on_frame:
                    res = on_frame(r)
                    if res is not None:
                        await res
            return out

    monkeypatch.setattr(
        "app_backend.services.narration_pipeline_service.build_agent",
        lambda **kw: _StubAgent(),
    )

    result = asyncio.run(svc.run_batch(force=True))
    assert result["status"] == "completed"
    assert result["narrations"] == ["line 0", "line 1"]
    assert project.saved == {0: "line 0", 1: "line 1"}
