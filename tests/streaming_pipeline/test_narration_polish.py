"""Unit tests for narration_polish post-pass."""

from __future__ import annotations

from app_backend.streaming_pipeline.postproc.narration_polish import (
    PolishStats,
    polish_narration,
)


def test_strips_khung_nay_prefix() -> None:
    out, stats = polish_narration("Khung này thanh niên cau mày.")
    assert out.startswith("Thanh niên")
    assert "Khung này" not in out
    assert "template_prefix_stripped" in stats.flags
    assert stats.template_prefix_stripped == 1


def test_strips_canh_chuyen_sang_prefix() -> None:
    out, _ = polish_narration("Cảnh chuyển sang đại sảnh.")
    assert out == "Đại sảnh."


def test_substitutes_focus_display_name() -> None:
    out, stats = polish_narration(
        "Khung này thanh niên cau mày.",
        focus_display_name="Lưu Hồng Viễn",
    )
    assert out == "Lưu Hồng Viễn cau mày."
    assert "name_substituted" in stats.flags


def test_keeps_proper_noun_capitalization_after_substitution() -> None:
    out, _ = polish_narration(
        "Đứng từ bên ngoài, hắn cau mày nghĩ thầm.",
        focus_display_name="Lưu Hồng Viễn",
    )
    # Proper noun stays Title Case even when replacing a lowercase pronoun.
    assert "Lưu Hồng Viễn" in out


def test_normalizes_long_ellipsis() -> None:
    out, stats = polish_narration("đại sảnh......")
    assert "......" not in out
    assert "…" in out
    assert "ellipsis_normalized" in stats.flags


def test_dedupes_repeated_long_label() -> None:
    text = (
        "Trong tích tắc, ánh mắt thanh niên áo đỏ viền vàng siết lại, "
        "thanh niên áo đỏ viền vàng âm thầm suy đoán."
    )
    out, stats = polish_narration(
        text,
        label_pool=["thanh niên áo đỏ viền vàng"],
    )
    assert out.count("thanh niên áo đỏ viền vàng") == 1
    assert "hắn ta" in out
    assert "label_deduped" in stats.flags


def test_strips_leading_punctuation() -> None:
    out, stats = polish_narration(",  hắn gật đầu.")
    assert out == "Hắn gật đầu."
    assert "leading_punct_stripped" in stats.flags


def test_skip_substitution_for_pronoun_only_opening() -> None:
    # When the Writer intentionally opened with a pronoun (consecutive
    # same-speaker), we must not promote that pronoun back to a name.
    out, stats = polish_narration(
        "Hắn cau mày suy nghĩ.",
        focus_display_name="Lưu Hồng Viễn",
    )
    assert out == "Hắn cau mày suy nghĩ."
    assert "name_substituted" not in stats.flags


def test_capitalizes_first_letter() -> None:
    out, _ = polish_narration("vậy là xong.")
    assert out == "Vậy là xong."


def test_handles_empty_input() -> None:
    out, stats = polish_narration("")
    assert out == ""
    assert stats == PolishStats()


def test_polish_stats_add_merges_flags() -> None:
    a = PolishStats(template_prefix_stripped=1, flags=["template_prefix_stripped"])
    b = PolishStats(name_substituted=1, flags=["name_substituted"])
    a.add(b)
    assert a.template_prefix_stripped == 1
    assert a.name_substituted == 1
    assert "template_prefix_stripped" in a.flags
    assert "name_substituted" in a.flags
