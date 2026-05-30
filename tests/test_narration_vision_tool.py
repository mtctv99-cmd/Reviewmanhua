"""Stage 3 tests: VisionTool multi-image evidence extraction."""

import asyncio
import json

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatResult
from app_backend.narration.models import FrameRef, Scene
from app_backend.narration.tools.vision_tool import (
    EXTRACTION_FAILED_MARKER,
    VisionTool,
)


class _FakeRouter:
    """Captures the messages and returns a canned ChatResult (or raises)."""

    def __init__(self, *, text="", raise_exc=None):
        self._text = text
        self._raise = raise_exc
        self.last_messages = None
        self.last_profile = None

    def complete(self, messages, *, profile):
        self.last_messages = messages
        self.last_profile = profile
        if self._raise:
            raise self._raise
        return ChatResult(text=self._text, provider="fake")


def _profile():
    return CallProfile(call_site="vision", backend="provider", model="m")


def _scene(indices):
    return Scene(scene_id="s0", frame_indices=list(indices))


def _frames(indices):
    return [FrameRef(index=i, image_path="") for i in indices]


def _run(coro):
    return asyncio.run(coro)


def _frames_payload(items):
    return json.dumps({"frames": items}, ensure_ascii=False)


def test_multi_image_returns_one_evidence_per_frame_in_order():
    payload = _frames_payload([
        {"frame_index": 2, "visual_event": "Cảnh hai", "confidence": 0.8},
        {"frame_index": 1, "visual_event": "Cảnh một", "confidence": 0.9},
        {"frame_index": 3, "visual_event": "Cảnh ba", "confidence": 0.7},
    ])
    tool = VisionTool(_FakeRouter(text=payload), _profile())
    out = _run(tool.analyze(_scene([1, 2, 3]), _frames([1, 2, 3])))
    # Output follows scene order, not response order.
    assert [e.frame_index for e in out] == [1, 2, 3]
    assert out[0].visual_event == "Cảnh một"
    assert out[1].visual_event == "Cảnh hai"
    assert not any(e.extraction_failed for e in out)


def test_missing_frame_becomes_failed_placeholder():
    payload = _frames_payload([
        {"frame_index": 1, "visual_event": "Có", "confidence": 0.9},
    ])
    tool = VisionTool(_FakeRouter(text=payload), _profile())
    out = _run(tool.analyze(_scene([1, 2]), _frames([1, 2])))
    assert out[1].frame_index == 2
    assert out[1].extraction_failed
    assert out[1].visual_event == EXTRACTION_FAILED_MARKER
    # Thin/failed evidence triggers D1 re-vision per the model contract.
    assert out[1].is_thin()


def test_foreign_script_is_scrubbed():
    payload = _frames_payload([
        {
            "frame_index": 1,
            "visual_event": "Thiếu niên 修炼 vung kiếm",
            "ocr_blocks": ["哈哈 cười lớn"],
            "ocr_typed": [{"text": "你好 chào", "type": "dialogue", "speaker_id": ""}],
            "confidence": 0.8,
        },
    ])
    tool = VisionTool(_FakeRouter(text=payload), _profile())
    out = _run(tool.analyze(_scene([1]), _frames([1])))
    ev = out[0]
    assert "修炼" not in ev.visual_event
    assert all("哈" not in b for b in ev.ocr_blocks)
    assert all("你" not in o["text"] for o in ev.ocr_typed)


def test_router_error_yields_placeholders():
    tool = VisionTool(_FakeRouter(raise_exc=ChatError("boom", backend="provider")), _profile())
    out = _run(tool.analyze(_scene([1, 2]), _frames([1, 2])))
    assert len(out) == 2
    assert all(e.extraction_failed for e in out)


def test_analyze_single_returns_one_evidence():
    payload = _frames_payload([
        {"frame_index": 5, "visual_event": "Một mình", "confidence": 0.6},
    ])
    tool = VisionTool(_FakeRouter(text=payload), _profile())
    ev = _run(tool.analyze_single(FrameRef(index=5, image_path="")))
    assert ev.frame_index == 5
    assert ev.visual_event == "Một mình"
    assert not ev.extraction_failed


def test_analyze_single_accepts_bare_object():
    # Some models drop the 'frames' wrapper on a single-frame call.
    payload = json.dumps({"frame_index": 9, "visual_event": "Trực tiếp"}, ensure_ascii=False)
    tool = VisionTool(_FakeRouter(text=payload), _profile())
    ev = _run(tool.analyze_single(FrameRef(index=9, image_path="")))
    assert ev.frame_index == 9
    assert ev.visual_event == "Trực tiếp"


def test_ocr_typed_invalid_type_falls_back_to_irrelevant():
    payload = _frames_payload([
        {
            "frame_index": 1,
            "visual_event": "x",
            "ocr_typed": [{"text": "abc", "type": "bogus", "speaker_id": ""}],
            "confidence": 0.5,
        },
    ])
    tool = VisionTool(_FakeRouter(text=payload), _profile())
    out = _run(tool.analyze(_scene([1]), _frames([1])))
    assert out[0].ocr_typed[0]["type"] == "irrelevant"


def test_empty_scene_returns_empty():
    tool = VisionTool(_FakeRouter(text="{}"), _profile())
    assert _run(tool.analyze(_scene([]), _frames([]))) == []


def test_profile_is_forwarded_to_router():
    payload = _frames_payload([{"frame_index": 1, "visual_event": "x", "confidence": 0.5}])
    router = _FakeRouter(text=payload)
    prof = _profile()
    tool = VisionTool(router, prof)
    _run(tool.analyze(_scene([1]), _frames([1])))
    assert router.last_profile is prof
    # System + user messages, user message carries the frame labels.
    assert router.last_messages[0].role == "system"
    assert "frame 1" in router.last_messages[1].text


def test_ocr_typed_keeps_speaker_metadata():
    payload = _frames_payload([
        {
            "frame_index": 1,
            "visual_event": "x",
            "ocr_typed": [
                {
                    "text": "Ngươi là ai?",
                    "type": "dialogue",
                    "speaker_id": "c1",
                    "speaker_ref": "thiếu niên áo trắng",
                    "speaker_confidence": 0.85,
                    "speaker_evidence": "đuôi bóng thoại trỏ vào miệng người áo trắng",
                    "speaker_visibility": "visible",
                },
                {
                    "text": "BÙM",
                    "type": "sound_effect",
                    "speaker_id": "",
                    "speaker_ref": "",
                    "speaker_confidence": 0.0,
                    "speaker_visibility": "unknown",
                },
            ],
            "confidence": 0.7,
        },
    ])
    tool = VisionTool(_FakeRouter(text=payload), _profile())
    out = _run(tool.analyze(_scene([1]), _frames([1])))
    rows = out[0].ocr_typed
    assert rows[0]["speaker_id"] == "c1"
    assert rows[0]["speaker_ref"] == "thiếu niên áo trắng"
    assert rows[0]["speaker_confidence"] == 0.85
    assert rows[0]["speaker_visibility"] == "visible"
    assert rows[0]["speaker_evidence"].startswith("đuôi bóng thoại")
    # SFX gets safe defaults.
    assert rows[1]["speaker_visibility"] == "unknown"
    assert rows[1]["speaker_confidence"] == 0.0


def test_ocr_typed_invalid_visibility_falls_back_to_unknown():
    payload = _frames_payload([
        {
            "frame_index": 1,
            "visual_event": "x",
            "ocr_typed": [
                {
                    "text": "Có người nói",
                    "type": "dialogue",
                    "speaker_visibility": "bogus",
                    "speaker_confidence": "not-a-number",
                },
            ],
            "confidence": 0.5,
        },
    ])
    tool = VisionTool(_FakeRouter(text=payload), _profile())
    out = _run(tool.analyze(_scene([1]), _frames([1])))
    row = out[0].ocr_typed[0]
    assert row["speaker_visibility"] == "unknown"
    assert row["speaker_confidence"] == 0.0
    assert row["speaker_id"] == ""


def test_ocr_typed_clamps_confidence_and_trims_evidence():
    long_note = "x" * 200
    payload = _frames_payload([
        {
            "frame_index": 1,
            "visual_event": "x",
            "ocr_typed": [
                {
                    "text": "Câu thoại",
                    "type": "dialogue",
                    "speaker_confidence": 1.7,
                    "speaker_evidence": long_note,
                    "speaker_visibility": "ambiguous",
                },
            ],
            "confidence": 0.5,
        },
    ])
    tool = VisionTool(_FakeRouter(text=payload), _profile())
    out = _run(tool.analyze(_scene([1]), _frames([1])))
    row = out[0].ocr_typed[0]
    assert row["speaker_confidence"] == 1.0
    assert len(row["speaker_evidence"]) <= 120
    assert row["speaker_visibility"] == "ambiguous"
