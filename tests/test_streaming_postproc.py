"""Unit tests for streaming pipeline post-processing helpers."""

from app_backend.streaming_pipeline.postproc.constants import (
    ALLOWED_CONTINUITY_PHRASES,
    MAX_WORDS,
)
from app_backend.streaming_pipeline.postproc.narration_renderer import (
    render_summary_to_narration,
)
from app_backend.streaming_pipeline.postproc.speech_verbs import (
    build_minimal_speech_lead,
    infer_minimal_speech_verb,
)
from app_backend.streaming_pipeline.postproc.text_normalization import (
    classify_ocr_type,
    normalize_ocr_text,
    remove_duplicate_segments,
    similarity_score,
)


def test_normalize_ocr_text_replaces_noise_tokens():
    assert normalize_ocr_text("KHỤ KHỤ một tiếng") == "ho sặc một tiếng"
    assert normalize_ocr_text("  ha ha   tới rồi   ") == "cười lớn tới rồi"


def test_normalize_ocr_text_handles_empty_input():
    assert normalize_ocr_text("") == ""
    assert normalize_ocr_text("   ") == ""


def test_similarity_score_bounds():
    score = similarity_score("Lâm Phong nhếch mép", "Lâm Phong nhếch mép cười khẩy")
    assert score > 0.5
    assert similarity_score("", "abc") == 0.0
    assert similarity_score("abc", "") == 0.0


def test_remove_duplicate_segments_drops_near_dupes():
    text = "Hắn rút kiếm ra. Hắn rút kiếm ra. Cả sân đấu im lặng."
    cleaned = remove_duplicate_segments(text)
    # The third sentence stays distinct.
    assert cleaned.count("rút kiếm ra") == 1
    assert "Cả sân đấu im lặng." in cleaned


def test_classify_ocr_type_dialogue_thought_sound():
    assert classify_ocr_type("Hắn nói gì đó về ánh sáng") == "dialogue"
    assert classify_ocr_type("Cô nghĩ về buổi sáng kia") == "thought"
    assert classify_ocr_type("ẦM tiếng nổ lan ra") == "sound_effect"
    assert classify_ocr_type("") == "silence"
    assert classify_ocr_type("BANG") == "sound_effect"


def test_infer_minimal_speech_verb_emotion_map():
    assert infer_minimal_speech_verb("rage") == "gầm lên"
    assert infer_minimal_speech_verb("calm") == "lặng giọng nói"
    assert infer_minimal_speech_verb("") == "nói"
    assert infer_minimal_speech_verb("unknown", tone_hint="khẽ") == "khẽ nói"


def test_build_minimal_speech_lead_combines_parts():
    lead = build_minimal_speech_lead("Lâm Phong", "gầm lên", "Đúng lúc ấy,")
    assert lead == "Đúng lúc ấy, Lâm Phong gầm lên:"
    assert build_minimal_speech_lead("", "", "") == "nói:"


def test_render_summary_to_narration_quote_with_speaker():
    result = render_summary_to_narration(
        {
            "core_message_vi": "đừng hòng chạy thoát",
            "speaker": "Lâm Phong",
            "speech_type": "quote",
            "emotion": "rage",
            "continuity_line": "Sau lời ấy,",
        }
    )
    assert "Lâm Phong" in result
    assert "đừng hòng chạy thoát" in result
    assert "gầm lên" in result


def test_render_summary_to_narration_silence_skips_verb():
    result = render_summary_to_narration(
        {
            "core_message_vi": "Cả đại sảnh im phăng phắc",
            "speech_type": "silence",
        }
    )
    assert result == "Cả đại sảnh im phăng phắc"


def test_render_summary_to_narration_empty_core_returns_empty():
    assert render_summary_to_narration({"core_message_vi": ""}) == ""


def test_constants_export_expected_values():
    assert MAX_WORDS == 32
    assert "Đúng lúc ấy," in ALLOWED_CONTINUITY_PHRASES
    assert len(ALLOWED_CONTINUITY_PHRASES) >= 10
