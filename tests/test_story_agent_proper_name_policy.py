from app_backend.services.story_agent._text_utils import _proper_name_translation_policy
from app_backend.services.story_agent._vision import VisionMixin


class _VisionRuntime(VisionMixin):
    def __init__(self):
        self.calls = []

    def _quality_retry_attempts(self):
        return 1

    def _chat_json(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "scene_context": {
                "setting": "trụ sở Griffin",
                "visual_action": "main đối mặt đối thủ",
                "mood": "căng thẳng",
                "characters_visible": ["main", "Griffin"],
            },
            "text_blocks": [
                {
                    "raw": "Griffin",
                    "content": "Griffin",
                    "type": "narration",
                    "importance": "high",
                }
            ],
            "focus_point": "Griffin lộ mặt.",
        }


def test_proper_name_translation_policy_keeps_english_and_prefers_han_viet():
    policy = _proper_name_translation_policy()

    assert "Griffin" in policy["examples"]["keep_english"]
    assert "Gờ-rip-phin" in policy["examples"]["avoid_phonetic_vietnamese"]
    assert "Hán Việt" in policy["summary"]


def test_unified_vision_analyzer_sends_proper_name_policy():
    runtime = _VisionRuntime()

    _page, blocks, _evidence = runtime._run_unified_vision_analyzer(
        image_path="frame.jpg",
        story_name="Test",
        frame_index=0,
        total_frames=1,
        story_context={},
        working_state={},
        registry={"characters": [{"canonical_name": "Griffin"}]},
        session_window=[],
        recent_narrations=[],
        recent_evidence=[],
        retrieved_docs=[],
    )

    call = runtime.calls[-1]
    assert "QUY TẮC DỊCH TÊN RIÊNG" in call["system"]
    assert call["user_payload"]["proper_name_policy"]["examples"]["keep_english"][0] == "Griffin"
    assert blocks[0]["translated_text"] == "Griffin"
