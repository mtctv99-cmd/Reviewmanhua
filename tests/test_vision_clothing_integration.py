import pytest
from app_backend.narration.agent import _registry_block
from app_backend.narration.tools.vision_tool import VisionTool
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import FrameRef, Scene

def test_registry_block_has_clothing_warning():
    registry = {
        "char_main": {
            "display_name": "Lâm Động",
            "role": "main",
            "usage_rule": "can_name",
            "visual_descriptors": ["áo xám", "tóc đen"]
        }
    }
    block = _registry_block(registry)
    assert "Trang phục/màu áo" in block
    assert "đừng xem là khóa cứng" in block
    assert "stable traits" in block

@pytest.mark.asyncio
async def test_vision_prompt_has_clothing_mutability_rules():
    # Mock router to inspect messages sent to LLM
    class MockRouter:
        def __init__(self):
            self.last_messages = []
        def complete(self, messages, profile):
            self.last_messages = messages
            class DummyResult:
                text = '{"frames": [{"frame_index": 1, "visual_event": "Lâm Động", "confidence": 1.0}]}'
            return DummyResult()
        def available_backends(self):
            return ["mock"]

    router = MockRouter()
    profile = CallProfile(call_site="vision", backend="mock", model="dummy")
    tool = VisionTool(router, profile)

    scene = Scene(scene_id="s1", frame_indices=[1], purpose="setup")
    frame = FrameRef(index=1, image_path="tests/dummy.png")

    await tool.analyze(
        scene,
        [frame],
        registry_block="Lâm Động | áo xám | tóc đen",
        last_visual_event="Lâm Động chạy trốn",
        recent_characters=["char_main"],
        recent_emotions=["rage"],
        recent_narrations=[
            "Lâm Động vừa tung đòn phá vỡ bức tường.",
            "Cậu ta lảo đảo đứng dậy giữa khói bụi.",
        ],
    )

    sys_msg = router.last_messages[0].text
    user_msg = router.last_messages[1].text
    assert "CLOTHING & OUT-OF-CHARACTER MUTABILITY" in sys_msg
    assert "NARRATION CONTEXT LOCK" in sys_msg
    assert "thay đổi trang phục" in sys_msg
    assert "TÓC" in sys_msg or "tóc" in sys_msg
    assert "NARRATION CONTEXT" in user_msg
    assert "Lâm Động vừa tung đòn" in user_msg
    assert "Chỉ dùng thông tin trên để nhận diện ID nhân vật" in user_msg
