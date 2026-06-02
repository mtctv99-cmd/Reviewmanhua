import pytest
from app_backend.narration.models import Evidence, Scene
from app_backend.narration.tools.scene_director import SceneDirectorTool
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.router import ChatRouter

@pytest.mark.asyncio
async def test_scene_director_basic():
    # Mock router
    class MockRouter:
        def complete(self, messages, profile):
            class DummyResult:
                text = '{"frame_plans": [{"frame_index": 1, "story_function": "climax", "beat": "Test fight", "must_mention": ["action"], "must_keep_ocr": ["Huhu"], "avoid": ["repeat"], "writer_intent": "fast"}]}'
            return DummyResult()
        def available_backends(self):
            return ["mock"]

    router = MockRouter()
    profile = CallProfile(call_site="scene_plan", backend="mock", model="dummy")
    tool = SceneDirectorTool(router, profile)

    scene = Scene(scene_id="s1", frame_indices=[1], purpose="impact")
    ev = Evidence(frame_index=1, visual_event="Visual event description", ocr_typed=[{"type": "dialogue", "text": "Huhu"}])

    plans = await tool.direct(scene, [ev])
    assert 1 in plans
    assert plans[1].story_function == "climax"
    assert plans[1].must_keep_ocr == ["Huhu"]
