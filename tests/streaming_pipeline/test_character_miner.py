"""Unit tests for character_miner."""

from __future__ import annotations

from app_backend.streaming_pipeline.postproc.character_miner import (
    build_alias_lookup,
    mine_canonical_names,
)


def _frame(*updates: dict) -> dict:
    return {"character_updates": list(updates)}


def test_mines_proper_noun_from_name_field() -> None:
    frames = {
        "0": _frame({"id": "kim_thinh_my", "name": "Kim Thịnh Mỹ"}),
        "1": _frame({"id": "kim_thinh_my", "name": "Kim Thịnh Mỹ"}),
    }
    out = mine_canonical_names(frames)
    assert out == {"kim_thinh_my": "Kim Thịnh Mỹ"}


def test_skips_generic_descriptions() -> None:
    frames = {
        "0": _frame({"id": "char_red_01", "name": "người đàn ông áo đỏ"}),
        "1": _frame({"id": "char_red_01", "name": "thanh niên áo đỏ"}),
    }
    out = mine_canonical_names(frames)
    assert out == {}


def test_picks_most_frequent_when_multiple_proper_nouns() -> None:
    frames = {
        "0": _frame({"id": "x", "name": "Lưu Hồng Viễn"}),
        "1": _frame({"id": "x", "name": "Lưu Hồng Viễn"}),
        "2": _frame({"id": "x", "name": "Hồng Viễn"}),
    }
    out = mine_canonical_names(frames)
    assert out["x"] == "Lưu Hồng Viễn"


def test_alias_lookup_keeps_only_unique_descriptions() -> None:
    frames = {
        "0": _frame(
            {
                "id": "fat",
                "name": "Lưu Hồng Viễn",
                "narrator_ref_used": "người đàn ông mập",
            }
        ),
        "1": _frame(
            {
                "id": "kim",
                "name": "Kim Thịnh Mỹ",
                "narrator_ref_used": "kim tiểu thư",
            }
        ),
    }
    aliases = build_alias_lookup(frames)
    assert aliases["người đàn ông mập"] == "Lưu Hồng Viễn"
    assert aliases["kim tiểu thư"] == "Kim Thịnh Mỹ"


def test_alias_lookup_drops_pronouns() -> None:
    frames = {
        "0": _frame(
            {
                "id": "kim",
                "name": "Kim Thịnh Mỹ",
                "narrator_ref_used": "nàng",
            }
        ),
        "1": _frame(
            {
                "id": "kim",
                "name": "Kim Thịnh Mỹ",
                "narrator_ref_used": "cô ta",
            }
        ),
    }
    aliases = build_alias_lookup(frames)
    assert "nàng" not in aliases
    assert "cô ta" not in aliases


def test_alias_lookup_drops_aliases_tied_to_two_ids() -> None:
    frames = {
        "0": _frame(
            {
                "id": "ida",
                "name": "Tên A",
                "narrator_ref_used": "thanh niên áo đen",
            }
        ),
        "1": _frame(
            {
                "id": "idb",
                "name": "Tên B",
                "narrator_ref_used": "thanh niên áo đen",
            }
        ),
    }
    aliases = build_alias_lookup(frames)
    assert "thanh niên áo đen" not in aliases


def test_handles_empty_input() -> None:
    assert mine_canonical_names({}) == {}
    assert build_alias_lookup({}) == {}
