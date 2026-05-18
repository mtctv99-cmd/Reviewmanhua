from app_backend.core.domain.ai_pipeline_models import (
    NarrationPostProcessResult,
    SummaryPayload,
    WriterOutputPayload,
)
from app_backend.services.story_agent._summary import build_summary_payload


def test_summary_payload_defaults_to_action_when_speech_type_missing():
    payload = SummaryPayload(core_message_vi="Nam nhân rút kiếm.")

    assert payload.speaker == ""
    assert payload.speech_type == "action"
    assert payload.emotion == ""
    assert payload.continuity_line == ""
    assert payload.core_message_vi == "Nam nhân rút kiếm."
    assert payload.tone_hint == ""
    assert payload.character_refs == []
    assert payload.source_ocr_quotes == []
    assert payload.confidence == 0.0
    assert payload.flags == []


def test_summary_payload_rejects_unknown_speech_type_to_action():
    payload = SummaryPayload(speech_type="unknown", core_message_vi="Một luồng sáng lóe lên.")

    assert payload.speech_type == "action"


def test_summary_payload_normalizes_speech_type_case():
    payload = SummaryPayload(speech_type=" Quote ", core_message_vi="Một câu thoại vang lên.")

    assert payload.speech_type == "quote"


def test_summary_payload_keeps_quote_fields():
    payload = SummaryPayload(
        speaker="Dương Trần",
        speech_type="quote",
        emotion="sốt ruột",
        continuity_line="Sau khi bị ép vào đường cùng",
        core_message_vi="Sư thúc tổ, bây giờ ta nên làm gì?",
        tone_hint="lo lắng, gấp gáp",
        character_refs=["char_duong_tran"],
        source_ocr_quotes=["Sư thúc tổ, bây giờ ta nên làm gì?"],
        confidence=0.87,
    )

    assert payload.speaker == "Dương Trần"
    assert payload.speech_type == "quote"
    assert payload.tone_hint == "lo lắng, gấp gáp"
    assert payload.character_refs == ["char_duong_tran"]
    assert payload.confidence == 0.87
    assert payload.source_ocr_quotes == ["Sư thúc tổ, bây giờ ta nên làm gì?"]


def test_build_summary_payload_prefers_high_importance_dialogue():
    payload = build_summary_payload(
        {
            "visual_event": "Dương Trần bị ép sát vào tường.",
            "ocr_blocks": [
                {
                    "raw_text": "Đừng qua đây!",
                    "translated_text": "Đừng qua đây!",
                    "type": "dialogue",
                    "speaker_visual_id": "Dương Trần",
                    "tone": "hoảng hốt",
                    "importance": "high",
                    "confidence": 0.91,
                },
                {
                    "raw_text": "Ầm!",
                    "translated_text": "Ầm!",
                    "type": "sfx",
                    "importance": "high",
                    "confidence": 0.99,
                },
            ],
            "characters_visible": [
                {
                    "visual_id": "c1",
                    "display_hint": "Dương Trần",
                    "matched_character_id": "char_duong_tran",
                }
            ],
        }
    )

    assert payload["speaker"] == "Dương Trần"
    assert payload["speech_type"] == "quote"
    assert payload["core_message_vi"] == "Đừng qua đây!"
    assert payload["source_ocr_quotes"] == ["Đừng qua đây!"]
    assert payload["confidence"] == 0.91
    assert payload["character_refs"] == ["char_duong_tran"]


def test_build_summary_payload_uses_action_when_no_ocr():
    payload = build_summary_payload(
        {
            "visual_event": "Nam nhân áo đen rút kiếm chắn trước cổng.",
            "key_event": "Cổng thành bị chặn.",
            "ocr_blocks": [],
        }
    )

    assert payload["speaker"] == ""
    assert payload["speech_type"] == "action"
    assert payload["core_message_vi"] == "Nam nhân áo đen rút kiếm chắn trước cổng."
    assert payload["source_ocr_quotes"] == []
    assert payload["confidence"] > 0


def test_build_summary_payload_marks_low_confidence_ocr():
    payload = build_summary_payload(
        {
            "visual_event": "Khung chữ mờ, nhân vật quay lưng bỏ đi.",
            "ocr_blocks": [
                {
                    "raw_text": "Không đọc rõ chữ trong frame này.",
                    "translated_text": "Không đọc rõ chữ trong frame này.",
                    "type": "dialogue",
                    "speaker_visual_id": "",
                    "importance": "high",
                    "confidence": 0.2,
                }
            ],
            "flags": ["OCR_LOW_CONF"],
        }
    )

    assert payload["speech_type"] == "action"
    assert payload["core_message_vi"] == "Khung chữ mờ, nhân vật quay lưng bỏ đi."
    assert payload["source_ocr_quotes"] == []
    assert payload["confidence"] == 0.2
    assert "OCR_LOW_CONF" in payload["flags"]


def test_writer_output_payload_defaults():
    payload = WriterOutputPayload()

    assert payload.text_tts == ""
    assert payload.used_character_refs == []
    assert payload.composition_mode == ""
    assert payload.writer_confidence == 0.0
    assert payload.reasoning_short == ""
    assert payload.flags == []


def test_narration_post_process_result_defaults():
    payload = NarrationPostProcessResult()

    assert payload.text_tts == ""
    assert payload.changed is False
    assert payload.fixes == []
    assert payload.flags == []
