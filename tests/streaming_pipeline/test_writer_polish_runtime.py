"""Test that WriterPoolWorker applies narration_polish at runtime."""

from __future__ import annotations


from app_backend.streaming_pipeline.models import (
    CharacterDecisionPacket,
    CharacterEntry,
    CharacterMatch,
    PermanentContext,
)
from app_backend.streaming_pipeline.pools.writer import WriterPoolWorker


def _worker() -> WriterPoolWorker:
    # WriterPoolWorker.__init__ needs an engine + settings; build a bare
    # instance via __new__ to test the pure polish helper in isolation.
    return WriterPoolWorker.__new__(WriterPoolWorker)


def _permanent_with_locks(*locks: str) -> PermanentContext:
    ctx = PermanentContext.empty()
    for i, lock in enumerate(locks):
        ctx.character_registry[f"char_{i}"] = CharacterEntry(
            id=f"char_{i}",
            display_name=lock,
            visual_descriptors=[],
            usage_rule="neutral_ref",
            character_reference_lock=lock,
        )
    return ctx


def test_runtime_polish_strips_template_prefix() -> None:
    worker = _worker()
    ctx = PermanentContext.empty()
    decision = CharacterDecisionPacket(frame_index=0)
    out = worker._apply_narration_polish("Khung này hắn cau mày.", ctx, decision)
    assert not out.startswith("Khung này")
    assert out.startswith("Hắn")


def test_runtime_polish_dedupes_long_label() -> None:
    worker = _worker()
    ctx = _permanent_with_locks("thanh niên áo đỏ viền vàng")
    decision = CharacterDecisionPacket(frame_index=0)
    text = (
        "Trong tích tắc, thanh niên áo đỏ viền vàng siết tay, "
        "thanh niên áo đỏ viền vàng quát lớn."
    )
    out = worker._apply_narration_polish(text, ctx, decision)
    assert out.count("thanh niên áo đỏ viền vàng") == 1


def test_runtime_polish_substitutes_can_name_focus() -> None:
    worker = _worker()
    ctx = PermanentContext.empty()
    decision = CharacterDecisionPacket(frame_index=0)
    decision.matched_characters.append(
        CharacterMatch(
            visual_ref="c1",
            character_id="c1",
            canonical_name="Lưu Hồng Viễn",
            reference_lock="Lưu Hồng Viễn",
            usage_rule="can_name",
            confidence=0.9,
        )
    )
    out = worker._apply_narration_polish("Thanh niên cau mày.", ctx, decision)
    assert "Lưu Hồng Viễn" in out


def test_runtime_polish_skips_when_two_can_name_focus() -> None:
    worker = _worker()
    ctx = PermanentContext.empty()
    decision = CharacterDecisionPacket(frame_index=0)
    for name in ("Lưu Hồng Viễn", "Kim Thịnh Mỹ"):
        decision.matched_characters.append(
            CharacterMatch(
                visual_ref=name,
                character_id=name,
                canonical_name=name,
                reference_lock=name,
                usage_rule="can_name",
                confidence=0.9,
            )
        )
    out = worker._apply_narration_polish("Thanh niên cau mày.", ctx, decision)
    # Ambiguous focus → no name substitution
    assert "Lưu Hồng Viễn" not in out
    assert out.startswith("Thanh niên")


def test_runtime_polish_handles_empty() -> None:
    worker = _worker()
    ctx = PermanentContext.empty()
    decision = CharacterDecisionPacket(frame_index=0)
    assert worker._apply_narration_polish("", ctx, decision) == ""
