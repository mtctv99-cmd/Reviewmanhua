"""Unit tests cho ContextEngineMixin — frame_role, continuity_line, must_avoid, open_threads."""

import logging

from app_backend.services.story_agent._context_engine import ContextEngineMixin


class DummyContextEngine(ContextEngineMixin):
    def __init__(self):
        self.logger = logging.getLogger("test")


def _make_evidence(**overrides) -> dict:
    defaults = {
        "scene": {"setting": "trong rừng", "mood": "căng thẳng", "camera_focus": ""},
        "visual_event": "Hai bên lao vào giao chiến",
        "ocr_blocks": [],
        "characters_visible": [],
        "scene_delta": {},
        "frame_weight": "normal",
        "inference_level": "none",
        "flags": [],
        "do_not_assume": [],
        "uncertainties": [],
        "salience_scores": {},
        "confidence": 1.0,
        "visual_only_actions": [],
        "key_event": "",
    }
    defaults.update(overrides)
    return defaults


def _make_working(**overrides) -> dict:
    defaults = {
        "tension_level": 4,
        "tension_curve": [],
        "consecutive_emphasis_count": 0,
        "open_threads": [],
        "character_reference_memory": {},
        "last_event": "",
        "last_key_event": "",
    }
    defaults.update(overrides)
    return defaults


# -- _resolve_frame_role tests ----------------------------------------------


def test_frame_role_dialogue_when_multiple_dialogue_blocks():
    engine = DummyContextEngine()
    role = engine._resolve_frame_role(
        _make_evidence(
            ocr_blocks=[
                {"type": "dialogue", "importance": "high", "raw_text": "Hello"},
                {"type": "dialogue", "importance": "medium", "raw_text": "World"},
            ]
        ),
        _make_working(),
    )
    assert role == "dialogue"


def test_frame_role_action_when_sfx_present():
    engine = DummyContextEngine()
    role = engine._resolve_frame_role(
        _make_evidence(
            ocr_blocks=[
                {"type": "sfx", "importance": "low", "raw_text": "BOOM"},
            ]
        ),
        _make_working(),
    )
    assert role == "action"


def test_frame_role_transition_when_location_shift():
    engine = DummyContextEngine()
    role = engine._resolve_frame_role(
        _make_evidence(scene_delta={"location_shift": True}),
        _make_working(),
    )
    assert role == "transition"


def test_frame_role_silence_when_no_text_and_no_event():
    engine = DummyContextEngine()
    role = engine._resolve_frame_role(
        _make_evidence(visual_event="", ocr_blocks=[]),
        _make_working(),
    )
    assert role == "silence"


def test_frame_role_reaction_when_strong_emotion():
    engine = DummyContextEngine()
    role = engine._resolve_frame_role(
        _make_evidence(
            visual_event="Nhân vật đứng yên",
            characters_visible=[{"emotion": "shock", "visual_id": "c1"}],
        ),
        _make_working(),
    )
    assert role == "reaction"


def test_frame_role_reveal_when_keyword_detected():
    engine = DummyContextEngine()
    role = engine._resolve_frame_role(
        _make_evidence(visual_event="Phát hiện ra sự thật"),
        _make_working(),
    )
    assert role == "reveal"


def test_frame_role_default_action():
    engine = DummyContextEngine()
    role = engine._resolve_frame_role(
        _make_evidence(visual_event="Họ bước đi trên đường"),
        _make_working(),
    )
    assert role == "action"


def test_frame_role_bridge_when_frame_weight_bridge():
    engine = DummyContextEngine()
    role = engine._resolve_frame_role(
        _make_evidence(frame_weight="bridge"),
        _make_working(),
    )
    assert role == "bridge"


# -- _resolve_tempo tests ---------------------------------------------------


def test_tempo_silence_is_short():
    engine = DummyContextEngine()
    tempo = engine._resolve_tempo(
        frame_role="silence", tension_level=4, tension_curve=[], consecutive_emphasis_count=0
    )
    assert tempo == "short"


def test_tempo_emphasis_when_tension_high():
    engine = DummyContextEngine()
    tempo = engine._resolve_tempo(
        frame_role="action", tension_level=9, tension_curve=[], consecutive_emphasis_count=0
    )
    assert tempo == "emphasis"


def test_tempo_not_emphasis_when_consecutive_emphasis():
    engine = DummyContextEngine()
    tempo = engine._resolve_tempo(
        frame_role="action", tension_level=9, tension_curve=[], consecutive_emphasis_count=2
    )
    assert tempo == "medium"


# -- _resolve_continuity_line tests -----------------------------------------


def test_continuity_line_action_describes_current_visual_context():
    engine = DummyContextEngine()
    line = engine._resolve_continuity_line(
        frame_role="action",
        working_memory=_make_working(current_scene="trong rừng"),
        evidence_packet=_make_evidence(),
    )
    assert "trong rừng" in line
    assert "Hai bên lao vào giao chiến" in line


def test_continuity_line_transition_uses_last_event_when_available():
    engine = DummyContextEngine()
    line = engine._resolve_continuity_line(
        frame_role="transition",
        working_memory=_make_working(last_event="trận chiến trong rừng"),
        evidence_packet=_make_evidence(visual_event="cả nhóm tiến vào lâu đài"),
    )
    assert "trận chiến trong rừng" in line
    assert "cả nhóm tiến vào lâu đài" in line


def test_continuity_line_bridge_uses_last_event():
    engine = DummyContextEngine()
    line = engine._resolve_continuity_line(
        frame_role="bridge",
        working_memory=_make_working(last_event="trận chiến ác liệt"),
        evidence_packet=_make_evidence(),
    )
    assert "trận chiến" in line


# -- _build_must_avoid tests ------------------------------------------------


def test_must_avoid_from_do_not_assume():
    engine = DummyContextEngine()
    avoid = engine._build_must_avoid(
        _make_evidence(do_not_assume=["nhân vật đã chết"]),
        uncertain_memory=[],
        resolved_characters=[],
    )
    assert any("nhân vật đã chết" in a for a in avoid)


def test_must_avoid_from_uncertain_memory():
    engine = DummyContextEngine()
    avoid = engine._build_must_avoid(
        _make_evidence(),
        uncertain_memory=[
            {"content": "có thể là kẻ phản diện", "allowed_usage": "do_not_state_as_fact"}
        ],
        resolved_characters=[],
    )
    assert any("kẻ phản diện" in a for a in avoid)


def test_must_avoid_from_describe_only_character():
    engine = DummyContextEngine()
    avoid = engine._build_must_avoid(
        _make_evidence(),
        uncertain_memory=[],
        resolved_characters=[
            {"usage_rule": "describe_only", "display_name": "Người đàn ông bí ẩn"}
        ],
    )
    assert any("Người đàn ông bí ẩn" in a for a in avoid)


# -- _update_open_threads tests ---------------------------------------------


def test_open_threads_capped_at_6():
    engine = DummyContextEngine()
    threads = engine._update_open_threads(
        current_threads=[f"thread_{i}" for i in range(10)],
        evidence_packet=_make_evidence(),
        frame_role="action",
    )
    assert len(threads) <= 6


def test_open_threads_reveal_resolves_oldest_thread():
    engine = DummyContextEngine()
    threads = engine._update_open_threads(
        current_threads=["ai là thủ phạm?"],
        evidence_packet=_make_evidence(),
        frame_role="reveal",
    )
    assert len(threads) == 0


def test_open_threads_adds_question():
    engine = DummyContextEngine()
    threads = engine._update_open_threads(
        current_threads=[],
        evidence_packet=_make_evidence(
            ocr_blocks=[{"raw_text": "Ai đó?", "translated_text": "Ai đó?"}]
        ),
        frame_role="action",
    )
    assert any("ai đó" in t for t in threads)


# -- _determine_composition_mode tests --------------------------------------


def test_composition_mode_narration_only_for_action():
    engine = DummyContextEngine()
    mode = engine._determine_composition_mode("action", _make_evidence())
    assert mode == "narration_only"


def test_composition_mode_reveal_for_reveal():
    engine = DummyContextEngine()
    mode = engine._determine_composition_mode("reveal", _make_evidence())
    assert mode == "reveal"


def test_text_context_blocks_classify_roles_and_rewrite_policy():
    engine = DummyContextEngine()

    blocks = engine._build_text_context_blocks(
        [
            {"type": "narration_box", "translated_text": "Ba năm sau, tại Vân Lam Tông."},
            {"type": "system", "translated_text": "Cấp độ tăng lên."},
            {"type": "thought_bubble", "translated_text": "Ta tuyệt đối không thể thua."},
        ]
    )

    assert blocks[0]["text_role"] == "narration"
    assert blocks[0]["rewrite_policy"] == "rewrite_or_lightly_extend"
    assert "lời dẫn truyện" in blocks[0]["writer_hint"]
    assert blocks[1]["text_role"] == "system"
    assert blocks[1]["rewrite_policy"] == "compress_as_story_info"
    assert blocks[2]["text_role"] == "thought"
    assert blocks[2]["rewrite_policy"] == "paraphrase_as_inner_voice"
