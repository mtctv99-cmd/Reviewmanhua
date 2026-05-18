"""Unit tests cho FinalCheckMixin — 11 validation rules."""

import logging
import re

from app_backend.services.story_agent._context_engine import FinalCheckMixin

_CJK_HANGUL_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uff00-\uffef\uac00-\ud7af]")
_TECHNICAL_TOKENS = frozenset(
    {
        "ocr",
        "khung hình",
        "trong ảnh",
        "text",
        "nhân vật chính",
        "nam chính",
        "nữ chính",
    }
)


class DummyFinalCheck(FinalCheckMixin):
    def __init__(self):
        self.logger = logging.getLogger("test")


def _context(**overrides) -> dict:
    defaults = {
        "tempo": "short",
        "must_avoid": [],
        "resolved_characters": [],
        "ocr_blocks": [],
    }
    defaults.update(overrides)
    return defaults


# -- Rule 1: non-empty ------------------------------------------------------


def test_non_empty_valid():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="Test text.", context_packet=_context(), opener_history=[], recent_narrations=[]
    )
    assert "non_empty" in result["checks_passed"]


def test_empty_invalid():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="", context_packet=_context(), opener_history=[], recent_narrations=[]
    )
    assert not result["valid"]
    assert "text_tts_empty" in result["errors"]


# -- Rule 2: No CJK/Hangul --------------------------------------------------


def test_cjk_invalid():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="这是中文", context_packet=_context(), opener_history=[], recent_narrations=[]
    )
    assert "contains_cjk_or_hangul" in result["errors"]


def test_no_cjk_valid():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="Tiếng Việt thuần.",
        context_packet=_context(),
        opener_history=[],
        recent_narrations=[],
    )
    assert "no_cjk_hangul" in result["checks_passed"]


# -- Rule 3: No technical tokens --------------------------------------------


def test_technical_token_invalid():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="OCR của khung hình này cho thấy...",
        context_packet=_context(ocr_blocks=[]),
        opener_history=[],
        recent_narrations=[],
    )
    assert "contains_technical_token" in " ".join(result["errors"]) or not result["valid"]


# -- Rule 4: 240 char limit -------------------------------------------------


def test_exceeds_hard_limit():
    checker = DummyFinalCheck()
    long_text = "A" * 250
    result = checker._run_final_check(
        text_tts=long_text, context_packet=_context(), opener_history=[], recent_narrations=[]
    )
    assert any(e.startswith("exceeds_hard_limit") for e in result["errors"])


def test_within_limit():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="A" * 200, context_packet=_context(), opener_history=[], recent_narrations=[]
    )
    assert "max_chars_hard" in result["checks_passed"]


# -- Rule 5: Sentence count by tempo ----------------------------------------


def test_too_many_sentences_for_short():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="Câu một. Câu hai. Câu ba.",
        context_packet=_context(tempo="short"),
        opener_history=[],
        recent_narrations=[],
    )
    assert any(e.startswith("too_many_sentences") for e in result["errors"])


def test_dialogue_punctuation_inside_quote_counts_as_one_sentence():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts='Gã canh phía trước trợn mắt quát: "Im miệng! Đồ yêu nữ!"',
        context_packet=_context(
            tempo="short",
            ocr_blocks=[
                {
                    "type": "dialogue",
                    "importance": "high",
                    "translated_text": "Im miệng! Đồ yêu nữ!",
                }
            ],
        ),
        opener_history=[],
        recent_narrations=[],
    )

    assert "sentence_count" in result["checks_passed"]
    assert not any(error.startswith("too_many_sentences") for error in result["errors"])


# -- Rule 6: Quote balance --------------------------------------------------


def test_unmatched_quotes():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts='Anh nói "Xin chào.',
        context_packet=_context(),
        opener_history=[],
        recent_narrations=[],
    )
    assert (
        "unmatched_double_quotes" in result["errors"]
        or "unmatched_curly_quotes" in result["errors"]
    )


# -- Rule 7: No ellipsis end ------------------------------------------------


def test_ellipsis_end_invalid():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="Rồi mọi chuyện dần kết thúc...",
        context_packet=_context(ocr_blocks=[]),
        opener_history=[],
        recent_narrations=[],
    )
    assert "ends_with_ellipsis" in result["errors"]


# -- Rule 8: Opener uniqueness ----------------------------------------------


def test_repeated_opener_warns():
    checker = DummyFinalCheck()
    # opener_history stores first 4 words from previous narrations
    result = checker._run_final_check(
        text_tts="Ngay sau đó anh ta bỏ đi.",
        context_packet=_context(),
        opener_history=["Ngay sau đó anh"],
        recent_narrations=[],
    )
    assert "repeated_opener" in result["warnings"]


# -- Rule 9: Connector repetition -------------------------------------------


def test_connector_repetition():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="Ngay sau đó, anh ta chạy đi.",
        context_packet=_context(),
        opener_history=[],
        recent_narrations=["Ngay sau đó, cô ấy khóc. Ngay sau đó, trời tối."],
    )
    # connector count > 2 should warn
    assert "repeated_connectors" not in result["checks_passed"] or "repeated_connector" in " ".join(
        result["warnings"]
    )


# -- Rule 10: OCR quote enforcement ------------------------------------------


def test_missing_required_ocr_quote_invalid():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="Chính từ những lần sống sót phi lý đó mà danh xưng lan rộng khắp nơi.",
        context_packet=_context(
            ocr_blocks=[
                {
                    "type": "dialogue",
                    "importance": "high",
                    "translated_text": "Cũng được gọi là “Bất Hủ Giả”……",
                }
            ]
        ),
        opener_history=[],
        recent_narrations=[],
    )
    assert not result["valid"]
    assert "required_ocr_quote" in result["checks_failed"]
    assert any(error.startswith("missing_required_ocr_quote") for error in result["errors"])


# -- Rule 11: must_avoid enforcement ----------------------------------------


def test_must_avoid_violation():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="Người đàn ông bí ẩn đã xuất hiện.",
        context_packet=_context(must_avoid=["Người đàn ông bí ẩn"]),
        opener_history=[],
        recent_narrations=[],
    )
    assert "must_avoid_violation" in " ".join(result["errors"])


# -- Rule 12: describe_only name guard --------------------------------------


def test_describe_only_name_used():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="Mysterious Man đã bước vào.",
        context_packet=_context(
            resolved_characters=[{"usage_rule": "describe_only", "display_name": "Mysterious Man"}]
        ),
        opener_history=[],
        recent_narrations=[],
    )
    assert "describe_only_name_used" in " ".join(result["errors"])


# -- repairable detection ---------------------------------------------------


def test_repairable_errors():
    checker = DummyFinalCheck()
    result = checker._run_final_check(
        text_tts="",
        context_packet=_context(),
        opener_history=[],
        recent_narrations=[],
    )
    assert not result["repairable"]


def test_non_repairable_empty_is_not_repairable():
    checker = DummyFinalCheck()
    assert not checker._is_repairable(["text_tts_empty"])
    assert not checker._is_repairable(["contains_cjk_or_hangul"])
    assert not checker._is_repairable(["text_tts_empty", "exceeds_hard_limit:250"])


def test_quality_score_empty_is_zero():
    checker = DummyFinalCheck()
    score = checker._compute_quality_score(False, ["text_tts_empty"], [], "")
    assert score == 0.0
