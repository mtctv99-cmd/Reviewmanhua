from __future__ import annotations

import asyncio

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatResult
from app_backend.narration.logic_agent import LogicAgent
from app_backend.narration.models import Evidence, LogicOutput, VisionOutput, WriterGuidance
from app_backend.narration.vision_stream import VisionAnalyzer
from app_backend.narration.writer_agent import WriterAgent


class DummyRouter:
    def __init__(self, text: str):
        self.text = text
        self.messages = None

    def complete(self, messages, *, profile):
        self.messages = messages
        return ChatResult(text=self.text)


def test_logic_ocr_policy_keeps_long_narration_out_of_must_include():
    router = DummyRouter("""{
          "ocr_translations": [
            {
              "raw_ocr": "long caption",
              "corrected_ocr": "long caption",
              "translated_vi": "Một đoạn dẫn truyện rất dài giải thích quá khứ của nhân vật.",
              "must_include": false,
              "type": "narration",
              "speaker": "unknown"
            }
          ],
          "character_resolutions": [],
          "event_summary": "Thanh niên phát hiện bí mật.",
          "writer_guidance": {
            "focus": "Tóm ý caption và nối sang diễn biến.",
            "must_include_lines": [],
            "ocr_plan": [
              {
                "type": "narration",
                "text": "Một đoạn dẫn truyện rất dài giải thích quá khứ của nhân vật.",
                "action": "summarize",
                "reason": "caption dài"
              }
            ],
            "avoid": ["Không đọc lại nguyên văn chữ dẫn truyện/caption dài"],
            "tone": "bí ẩn"
          }
        }""")
    agent = LogicAgent(router, CallProfile(call_site="logic"), character_bible=None)
    out = asyncio.run(
        agent.analyze(
            Evidence(
                frame_index=3,
                visual_event="Thanh niên nhìn tờ giấy.",
                ocr_typed=[{"type": "narration", "text": "long caption"}],
            ),
            "",
        )
    )

    assert out.ocr_translations[0].type == "narration"
    assert out.ocr_translations[0].must_include is False
    assert out.writer_guidance.must_include_lines == []
    assert out.writer_guidance.ocr_plan[0]["action"] == "summarize"


def test_logic_demotes_non_dialogue_even_if_model_marks_must_include():
    router = DummyRouter("""{
          "ocr_translations": [
            {
              "raw_ocr": "short sign",
              "corrected_ocr": "short sign",
              "translated_vi": "Khu cấm",
              "must_include": true,
              "type": "sign",
              "speaker": "char_001"
            }
          ],
          "character_resolutions": [],
          "event_summary": "Thanh niên dừng trước biển cấm.",
          "writer_guidance": {
            "focus": "Dùng biển cấm làm cầu nối.",
            "must_include_lines": [{"speaker": "char_001", "text": "Khu cấm", "type": "sign"}],
            "tone": "căng thẳng"
          }
        }""")
    agent = LogicAgent(router, CallProfile(call_site="logic"), character_bible=None)
    out = asyncio.run(
        agent.analyze(
            Evidence(
                frame_index=5,
                visual_event="Thanh niên đứng trước cánh cửa khóa.",
                ocr_typed=[{"type": "system", "text": "short sign"}],
            ),
            "",
        )
    )

    assert out.ocr_translations[0].type == "system"
    assert out.ocr_translations[0].must_include is False
    assert out.ocr_translations[0].speaker == "system"
    assert out.writer_guidance.must_include_lines == []
    assert out.writer_guidance.ocr_plan == [
        {
            "type": "system",
            "speaker": "system",
            "text": "Khu cấm",
            "action": "bridge",
            "reason": "không phải thoại",
        }
    ]


def test_writer_prompt_separates_dialogue_from_non_dialogue_ocr_plan():
    router = DummyRouter('{"tts_script":"Thanh niên lặng người trước bí mật. "Không thể nào!""}')
    agent = WriterAgent(router, CallProfile(call_site="writer"), character_bible=None)

    asyncio.run(
        agent.write(
            Evidence(frame_index=4, visual_event="Thanh niên sửng sốt."),
            LogicOutput(
                writer_guidance=WriterGuidance(
                    focus="Tóm ý caption rồi giữ thoại.",
                    must_include_lines=[
                        {"speaker": "char_001", "text": "Không thể nào!", "type": "dialogue"}
                    ],
                    ocr_plan=[
                        {
                            "type": "narration",
                            "text": "Bí mật kéo dài suốt mười năm.",
                            "action": "summarize",
                            "reason": "caption dài",
                        }
                    ],
                )
            ),
        )
    )

    user_text = router.messages[1].text
    assert "Must Include OCR (dialogue/thought only):" in user_text
    assert '[dialogue][char_001]: "Không thể nào!"' in user_text
    assert "OCR Plan (non-dialogue text handling):" in user_text
    assert "[narration][] action=summarize" in user_text


def test_logic_keeps_vision_speaker_for_dialogue_and_pseudo_speakers_by_role():
    router = DummyRouter("""{
          "ocr_translations": [
            {"raw_ocr": "dialogue", "corrected_ocr": "dialogue", "translated_vi": "Tôi sẽ đi.", "must_include": true, "type": "dialogue", "speaker": "wrong_id"},
            {"raw_ocr": "caption", "corrected_ocr": "caption", "translated_vi": "Ba năm trước.", "must_include": true, "type": "narration", "speaker": "wrong_id"},
            {"raw_ocr": "sfx", "corrected_ocr": "sfx", "translated_vi": "Rầm!", "must_include": true, "type": "sfx", "speaker": "wrong_id"}
          ],
          "character_resolutions": [],
          "event_summary": "Cánh cửa bị phá tung.",
          "writer_guidance": {"must_include_lines": [{"speaker": "wrong_id", "text": "Tôi sẽ đi.", "type": "dialogue"}]}
        }""")
    agent = LogicAgent(router, CallProfile(call_site="logic"), character_bible=None)
    out = asyncio.run(
        agent.analyze(
            Evidence(
                frame_index=6,
                visual_event="Cô gái phá cửa.",
                ocr_typed=[
                    {"type": "dialogue", "text": "dialogue", "speaker_id": "char_001"},
                    {"type": "narration", "text": "caption", "speaker_id": "narrator"},
                    {"type": "sound_effect", "text": "sfx", "speaker_id": "sound_effect"},
                ],
            ),
            "",
        )
    )

    assert [item.speaker for item in out.ocr_translations] == [
        "char_001",
        "narrator",
        "sound_effect",
    ]
    assert out.writer_guidance.must_include_lines == [
        {"speaker": "char_001", "text": "Tôi sẽ đi.", "type": "dialogue"}
    ]
    assert [(item["speaker"], item["action"]) for item in out.writer_guidance.ocr_plan] == [
        ("narrator", "bridge"),
        ("sound_effect", "skip"),
    ]


def test_logic_prompt_includes_speaker_hints_for_every_ocr_role():
    router = DummyRouter(
        '{"ocr_translations": [], "character_resolutions": [], "writer_guidance": {}}'
    )
    agent = LogicAgent(router, CallProfile(call_site="logic"), character_bible=None)

    asyncio.run(
        agent.analyze(
            Evidence(
                frame_index=7,
                visual_event="Cô gái đọc bảng trạng thái.",
                ocr_typed=[
                    {
                        "type": "dialogue",
                        "text": "Lùi lại!",
                        "speaker_id": "unknown_speaker",
                        "speaker_ref": "cô gái tóc đen",
                    },
                    {"type": "narration", "text": "Đêm mưa năm ấy", "speaker_id": "narrator"},
                    {"type": "system", "text": "Cấp độ 99", "speaker_id": "system"},
                ],
            ),
            "",
        )
    )

    prompt = router.messages[1].text
    assert '[dialogue speaker=unknown_speaker speaker_ref=cô gái tóc đen] "Lùi lại!"' in prompt
    assert '[narration speaker=narrator] "Đêm mưa năm ấy"' in prompt
    assert '[system speaker=system] "Cấp độ 99"' in prompt


def test_writer_prompt_explains_pseudo_speaker_roles():
    assert (
        "`narrator` là caption/lời dẫn"
        in __import__(
            "app_backend.narration.writer_agent", fromlist=["_WRITER_AGENT_SYSTEM_PROMPT"]
        )._WRITER_AGENT_SYSTEM_PROMPT
    )
    assert (
        "BẮT BUỘC tôn trọng Speaker Mapping"
        in __import__(
            "app_backend.narration.writer_agent", fromlist=["_WRITER_AGENT_SYSTEM_PROMPT"]
        )._WRITER_AGENT_SYSTEM_PROMPT
    )


def test_vision_normalizes_pseudo_speakers_for_every_output_path():
    analyzer = VisionAnalyzer(
        router=None, profile=CallProfile(call_site="vision"), character_bible=None
    )
    evidence = analyzer.to_evidence(
        VisionOutput(
            frame_index=8,
            visual_event="Bảng trạng thái hiện lên.",
            text_elements=[
                {"type": "narration", "text": "Ba năm trước", "speaker_id": "wrong"},
                {"type": "system", "text": "Cấp độ 99", "speaker_id": "wrong"},
                {"type": "sound_effect", "text": "Rầm", "speaker_id": "wrong"},
                {"type": "irrelevant", "text": "watermark", "speaker_id": "wrong"},
                {
                    "type": "dialogue",
                    "text": "Lùi lại",
                    "speaker_id": "char_001",
                    "speaker_ref": "cô gái",
                },
            ],
        )
    )

    assert [item["speaker_id"] for item in evidence.ocr_typed] == [
        "narrator",
        "system",
        "sound_effect",
        "irrelevant",
        "char_001",
    ]
    assert [item["speaker_ref"] for item in evidence.ocr_typed] == ["", "", "", "", "cô gái"]
