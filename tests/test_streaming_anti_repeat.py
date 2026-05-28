"""Unit tests for the enhanced anti-repeat guard and name memory enforcement."""

from app_backend.streaming_pipeline.validation.anti_repeat import (
    apply_anti_repeat_guard,
    compress_review_lead_against_ocr,
    enforce_name_memory,
    find_closest_known_name,
    repair_text_with_known_names,
    should_reduce_lead_to_minimal,
)


def test_should_reduce_lead_when_lead_paraphrases_ocr():
    narration = "Đừng hòng chạy thoát, Lâm Phong gằn giọng đáp trả."
    ocr = "Đừng hòng chạy thoát"
    assert should_reduce_lead_to_minimal(narration, ocr) is True


def test_should_not_reduce_lead_when_independent():
    narration = "Lâm Phong tung cú đấm, đối thủ ngã vật ra sàn."
    ocr = "Đừng hòng chạy thoát"
    assert should_reduce_lead_to_minimal(narration, ocr) is False


def test_compress_review_lead_drops_paraphrased_lead():
    narration = "Đừng hòng chạy thoát, Lâm Phong gằn giọng đáp trả."
    ocr = "Đừng hòng chạy thoát"
    cleaned = compress_review_lead_against_ocr(narration, ocr)
    assert cleaned.startswith("Lâm Phong")
    assert "Đừng hòng chạy thoát" not in cleaned


def test_compress_review_lead_keeps_distinct_lead():
    narration = "Trong tích tắc, đối thủ áp sát lưng Lâm Phong."
    cleaned = compress_review_lead_against_ocr(narration, "Đừng hòng chạy thoát")
    assert cleaned == narration


def test_find_closest_known_name_within_distance():
    known = ["Lâm Phong", "Trưởng lão Hắc"]
    assert find_closest_known_name("Lâm Phon", known) == "Lâm Phong"


def test_find_closest_known_name_returns_none_when_far():
    known = ["Lâm Phong"]
    assert find_closest_known_name("ZZ Hung", known) is None


def test_repair_text_with_known_names_fixes_ocr_drift():
    repaired = repair_text_with_known_names("Lâm Phon hô lớn", ["Lâm Phong"])
    assert "Lâm Phong" in repaired


def test_enforce_name_memory_applies_manual_corrections():
    text = "Trong tích tắc, OldName giật mình."
    fixed = enforce_name_memory(text, {"OldName": "Lâm Phong"}, ["Lâm Phong"])
    assert "Lâm Phong" in fixed
    assert "OldName" not in fixed


def test_apply_anti_repeat_guard_with_name_corrections():
    narration = "OldName tung cú đấm thẳng mặt, đối thủ bay ngang qua sảnh."
    cleaned = apply_anti_repeat_guard(
        narration,
        previous_narrations=[],
        ocr_text="",
        max_words=32,
        manual_identity_corrections={"OldName": "Lâm Phong"},
        known_names=["Lâm Phong"],
    )
    assert cleaned.startswith("Lâm Phong")
    assert "OldName" not in cleaned


def test_apply_anti_repeat_guard_compresses_paraphrased_lead():
    narration = "Đừng hòng chạy thoát, Lâm Phong gằn giọng nói lại."
    cleaned = apply_anti_repeat_guard(
        narration,
        previous_narrations=[],
        ocr_text="Đừng hòng chạy thoát",
    )
    assert cleaned.startswith("Lâm Phong")


def test_apply_anti_repeat_guard_truncates_to_max_words():
    long_text = " ".join(["từ"] * 50)
    cleaned = apply_anti_repeat_guard(long_text, max_words=10)
    assert len(cleaned.split()) == 10
