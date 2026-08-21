"""Tests for Tier 1 Vision Reader data structures, schemas, and invariants.

Validates:
- FrameEvidence factual representation (zero prose/hallucination)
- Thin evidence detection logic (is_thin)
- LookaheadBuffer windowing data structures (5-10 frames), continuity, and prefetch
- VisionAnalyzer extraction coercion and anti-hallucination text cleaning
- Character candidate and OCR typing preservation
"""

from __future__ import annotations

from unittest.mock import MagicMock

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.models import (
    DirectorPlan,
    Evidence,
    FrameEvidence,
    FrameRef,
    VisionOutput,
)
from app_backend.narration.vision_stream import LookaheadBuffer, VisionAnalyzer


def test_frame_evidence_defaults_and_fields():
    """Verify FrameEvidence fields, types, and defaults."""
    ev = FrameEvidence(frame_index=0)
    assert ev.frame_index == 0
    assert ev.frame_type == "action"
    assert ev.visual_event == ""
    assert ev.visual_events == []
    assert ev.characters == []
    assert ev.characters_visible == []
    assert ev.unmatched_candidates == []
    assert ev.location == ""
    assert ev.dialogue_ocr == []
    assert ev.ocr_typed == []
    assert ev.importance == 0.5
    assert ev.confidence == 0.0
    assert ev.extraction_failed is False
    assert ev.is_thin() is True  # Empty visual events and 0 confidence


def test_frame_evidence_factual_data():
    """Verify FrameEvidence holds factual visual and OCR extractions without prose."""
    ev = FrameEvidence(
        frame_index=1,
        frame_type="dialogue",
        visual_event="Khương Thái Hằng đứng trên vách đá nhìn xuống vực thẳm",
        visual_events=["Khương Thái Hằng nhìn xuống vực", "Gió thổi mạnh làm tung áo choàng"],
        location="Đỉnh Ma Vực",
        characters=[{"name": "Khương Thái Hằng", "role": "protagonist", "confidence": 0.95}],
        characters_visible=["char_main"],
        dialogue_ocr=["Ta sẽ không lùi bước!"],
        ocr_typed=[
            {"type": "dialogue", "speaker": "Khương Thái Hằng", "text": "Ta sẽ không lùi bước!"}
        ],
        emotion="quyết đoán",
        camera_focus="close-up",
        scene_tension=0.75,
        scene_tempo="medium",
        importance=0.9,
        confidence=0.92,
        director_plan=DirectorPlan(
            story_function="buildup",
            beat="resolve",
            must_keep_ocr=["Ta sẽ không lùi bước!"],
            avoid=["trong ảnh"],
        ),
    )

    assert ev.frame_index == 1
    assert ev.location == "Đỉnh Ma Vực"
    assert len(ev.visual_events) == 2
    assert len(ev.dialogue_ocr) == 1
    assert ev.director_plan is not None
    assert ev.director_plan.story_function == "buildup"
    assert ev.is_thin() is False


def test_frame_evidence_is_thin_rules():
    """Verify is_thin logic under edge cases and boundary conditions."""
    # 1. extraction_failed -> True
    ev_failed = FrameEvidence(frame_index=1, extraction_failed=True, confidence=1.0)
    assert ev_failed.is_thin() is True

    # 2. empty visual_event and empty visual_events -> True
    ev_empty = FrameEvidence(frame_index=2, confidence=0.8)
    assert ev_empty.is_thin() is True

    # 3. low confidence (< 0.35) despite visual event -> True
    ev_low_conf = FrameEvidence(
        frame_index=3,
        visual_event="Nhân vật đi bộ",
        confidence=0.30,
    )
    assert ev_low_conf.is_thin() is True

    # 4. valid visual event and confidence >= 0.35 -> False
    ev_valid1 = FrameEvidence(
        frame_index=4,
        visual_event="Nhân vật vung kiếm",
        confidence=0.35,
    )
    assert ev_valid1.is_thin() is False

    # 5. valid visual_events list and confidence >= 0.35 -> False
    ev_valid2 = FrameEvidence(
        frame_index=5,
        visual_events=["Chiêu thức bùng nổ"],
        confidence=0.85,
    )
    assert ev_valid2.is_thin() is False


def test_evidence_alias_identity():
    """Verify Evidence is an exact alias/subclass of FrameEvidence for backward compatibility."""
    assert Evidence is FrameEvidence
    ev = Evidence(frame_index=10, visual_event="Pháo hoa nổ", confidence=0.9)
    assert isinstance(ev, FrameEvidence)
    assert ev.frame_index == 10


def test_lookahead_buffer_full_lifecycle():
    """Verify LookaheadBuffer adding, window slicing, tail handling, and capacity limit."""
    buf = LookaheadBuffer(window_size=5, max_buffer_size=15)
    assert buf.window_size == 5
    assert len(buf) == 0

    # Nạp 10 frames vào buffer
    for i in range(1, 11):
        ev = FrameEvidence(
            frame_index=i,
            visual_event=f"Hành động khung {i}",
            dialogue_ocr=[f"Thoại {i}"] if i % 2 == 0 else [],
            confidence=0.9,
        )
        buf.add_evidence(ev)

    assert len(buf) == 10
    assert buf.has_frame(5) is True
    assert buf.has_frame(11) is False

    # Lấy preview window 5 frames từ frame 3
    previews = buf.get_preview_evidences(current_fid=3, window_size=5)
    assert [p.frame_index for p in previews] == [4, 5, 6, 7, 8]

    # Lấy lookahead dict từ frame 7 (tail boundary: chỉ còn 8, 9, 10)
    lookahead_dict = buf.get_lookahead_evidences(current_fid=7, window_size=5)
    assert list(lookahead_dict.keys()) == [8, 9, 10]

    # Kiểm tra Dialogue continuity
    dialogues = buf.get_dialogue_continuity(current_fid=3, window_size=5)
    # Các frame chẵn (4, 6, 8) có thoại
    diag_frames = [d["frame_index"] for d in dialogues]
    assert diag_frames == [4, 6, 8]
    assert dialogues[0]["text"] == "Thoại 4"

    # Kiểm tra Action sequence
    actions = buf.get_action_sequence(current_fid=1, window_size=3)
    assert len(actions) == 3
    assert actions[0] == "F2: Hành động khung 2"
    assert actions[1] == "F3: Hành động khung 3"
    assert actions[2] == "F4: Hành động khung 4"

    # Kiểm tra Prefetch window calculation
    all_image_paths = {i: f"path/to/{i}.jpg" for i in range(1, 20)}
    needed = buf.prefetch_window(current_fid=8, images_paths=all_image_paths, window_size=5)
    # Frames 9, 10 đã có trong buffer; frames 11, 12, 13 cần prefetch
    assert needed == [11, 12, 13]

    # Prune before
    buf.prune_before(6)
    assert buf.has_frame(5) is False
    assert buf.has_frame(6) is True
    assert len(buf) == 5  # 6, 7, 8, 9, 10

    # Clear
    buf.clear()
    assert len(buf) == 0


def test_lookahead_buffer_capacity_overflow():
    """Verify LookaheadBuffer enforces max capacity and drops oldest frames."""
    buf = LookaheadBuffer(window_size=5, max_buffer_size=5)
    for i in range(1, 11):
        buf.add_evidence(FrameEvidence(frame_index=i, visual_event=f"Event {i}", confidence=0.9))

    assert len(buf) == 5
    # Oldest frames (1-5) should be pruned, remaining (6-10)
    assert buf.has_frame(1) is False
    assert buf.has_frame(6) is True
    assert buf.has_frame(10) is True


def test_vision_analyzer_coercion_factual_structure():
    """Verify VisionAnalyzer coercion correctly parses all factual fields without hallucination."""
    mock_router = MagicMock()
    bible = CharacterBible(story_id="test_story")
    analyzer = VisionAnalyzer(
        router=mock_router,
        profile=CallProfile(call_site="vision", model="mock_vision"),
        character_bible=bible,
    )

    raw_data = {
        "frame_index": 5,
        "frame_type": "action",
        "visual_event": "Khương Thái Hằng vung hắc kiếm chém tan linh lực",
        "visual_events": [
            "Khương Thái Hằng vung hắc kiếm",
            "Linh lực đối phương vỡ vụn",
        ],
        "location": "Quảng trường Thanh Vân Tông",
        "characters": [
            {"id": "char_main", "name": "Khương Thái Hằng", "confidence": 0.95},
            {"id": "unknown_disciple", "name": "Đệ tử áo xanh", "confidence": 0.6},
        ],
        "text_elements": [
            {
                "text": "Xem kiếm của ta!",
                "type": "dialogue",
                "speaker_id": "char_main",
                "speaker_ref": "Khương Thái Hằng",
            },
            {
                "text": "BOOM!",
                "type": "sound_effect",
                "speaker_id": "sound_effect",
            },
        ],
        "emotion": "uy nghiêm",
        "camera_focus": "wide-angle",
        "importance": 0.85,
        "scene_tension": 0.9,
        "scene_tempo": "high",
        "confidence": 0.94,
    }

    ev = analyzer._coerce_evidence(raw_data, fallback_index=5)

    assert ev.frame_index == 5
    assert ev.frame_type == "action"
    assert ev.visual_event == "Khương Thái Hằng vung hắc kiếm chém tan linh lực"
    assert len(ev.visual_events) >= 2
    assert ev.location == "Quảng trường Thanh Vân Tông"
    assert "char_main" in ev.characters_visible
    assert len(ev.unmatched_candidates) == 1
    assert len(ev.dialogue_ocr) == 1
    assert ev.dialogue_ocr[0] == "Xem kiếm của ta!"
    assert ev.importance == 0.85
    assert ev.importance_score == 0.85
    assert ev.scene_tempo == "high"
    assert ev.confidence == 0.94
    assert ev.extraction_failed is False
    assert ev.is_thin() is False


def test_vision_analyzer_coercion_cjk_scrubbing():
    """Verify VisionAnalyzer cleans CJK foreign script from factual descriptions."""
    mock_router = MagicMock()
    bible = CharacterBible(story_id="test_story")
    analyzer = VisionAnalyzer(
        router=mock_router,
        profile=CallProfile(call_site="vision", model="mock_vision"),
        character_bible=bible,
    )

    raw_data = {
        "frame_index": 7,
        "visual_event": "Nhân vật xuất kiếm 拔剑出鞘 đánh bại đối thủ",
        "emotion": "tức giận 愤怒",
        "location": "Vương phủ 王府",
        "confidence": 0.9,
    }

    ev = analyzer._coerce_evidence(raw_data, fallback_index=7)
    assert "拔剑出鞘" not in ev.visual_event
    assert "愤怒" not in ev.emotion
    assert "王府" not in ev.location


def test_vision_output_to_evidence_conversion():
    """Verify VisionOutput converts cleanly to FrameEvidence."""
    vo = VisionOutput(
        frame_index=12,
        frame_type="dialogue_heavy",
        visual_event="Hai nhân vật đàm đạo bên hồ sen",
        characters=[{"id": "char_main", "role": "main"}],
        text_elements=[{"text": "Bí mật này không thể lộ ra.", "type": "dialogue"}],
        emotion="trầm tư",
        importance_score=0.7,
        scene_tension=0.3,
        scene_tempo="low",
        confidence=0.88,
    )

    mock_router = MagicMock()
    analyzer = VisionAnalyzer(
        router=mock_router,
        profile=CallProfile(call_site="vision", model="mock_vision"),
        character_bible=CharacterBible(story_id="s1"),
    )

    ev = analyzer.to_evidence(vo)
    assert ev.frame_index == 12
    assert ev.frame_type == "dialogue_heavy"
    assert ev.visual_event == "Hai nhân vật đàm đạo bên hồ sen"
    assert ev.importance == 0.7
    assert len(ev.dialogue_ocr) == 1
    assert ev.dialogue_ocr[0] == "Bí mật này không thể lộ ra."
    assert ev.is_thin() is False


def test_frame_ref_dataclass():
    """Verify FrameRef path and hash encapsulation."""
    fref = FrameRef(index=7, image_path="frames/ch1_007.jpg", image_hash="abc123hash")
    assert fref.index == 7
    assert fref.image_path == "frames/ch1_007.jpg"
    assert fref.image_hash == "abc123hash"
