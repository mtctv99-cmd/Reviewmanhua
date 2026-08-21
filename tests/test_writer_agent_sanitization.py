import asyncio
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatResult
from app_backend.narration.models import Evidence, LogicOutput, WriterGuidance
from app_backend.narration.writer_agent import WriterAgent


class DummyRouter:
    def __init__(self, text: str):
        self.text = text
        self.messages = None

    def complete(self, messages, *, profile):
        self.messages = messages
        return ChatResult(text=self.text)


def test_writer_agent_fallback_cleans_tags_and_raw_speaker():
    agent = WriterAgent(None, CallProfile(call_site="writer"), character_bible=None)
    evidence = Evidence(
        frame_index=10,
        visual_event="Thanh niên vung kiếm.",
        ocr_typed=[{"type": "dialogue", "text": "Chết đi!", "speaker_id": "unknown_speaker"}],
    )
    logic_out = LogicOutput(
        writer_guidance=WriterGuidance(
            must_include_lines=[
                {"speaker": "unknown_speaker", "text": "Chết đi!", "type": "dialogue"}
            ]
        )
    )

    fallback = agent._fallback_text(evidence, logic_out)
    assert 'unknown_speaker' not in fallback
    assert 'nói:' not in fallback
    assert fallback == '"Chết đi!"'


def test_writer_agent_build_messages_sanitizes_system_tags():
    router = DummyRouter('{"tts_script": "Hắn vung kiếm dứt khoát."}')
    agent = WriterAgent(router, CallProfile(call_site="writer"), character_bible=None)
    evidence = Evidence(
        frame_index=12,
        visual_event="Nhân vật biến mất vào làn khói.",
        ocr_typed=[
            {"type": "dialogue", "text": "Ngươi thua rồi!", "speaker_id": "unknown_speaker"},
            {"type": "narration", "text": "Ba ngày sau", "speaker_id": "narrator"},
        ],
    )
    logic_out = LogicOutput(
        writer_guidance=WriterGuidance(
            focus="Dồn dập",
            must_include_lines=[
                {"speaker": "unknown_speaker", "text": "Ngươi thua rồi!", "type": "dialogue"}
            ],
            ocr_plan=[
                {"type": "narration", "text": "Ba ngày sau", "action": "summarize"}
            ],
        )
    )

    messages = agent._build_messages(
        evidence,
        logic_out,
        chapter_context=None,
        prev_narration="Cậu ta thở dốc.",
    )
    user_prompt = messages[1].text

    assert "unknown_speaker" not in user_prompt
    assert "Thoại (chưa rõ người nói)" in user_prompt
    assert 'Thoại : "Ngươi thua rồi!"' in user_prompt or 'Thoại: "Ngươi thua rồi!"' in user_prompt
    assert 'Tóm ý ngắn: "Ba ngày sau"' in user_prompt
