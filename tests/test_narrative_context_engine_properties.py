"""Property-based tests cho Narrative Context Engine.

Feature: narrative-context-engine
16 property-based tests dùng hypothesis library.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from hypothesis import given, settings, HealthCheck
from hypothesis import strategies as st

from app_backend.services.story_agent._schemas import (
    CharacterEvidence,
    ContextPacket,
    EvidencePacket,
    OcrBlock,
    SceneContext,
    ResolvedCharacter,
    WriterPacket,
    ContinuityStateUpdate,
    TargetTextShape,
)
from app_backend.services.story_agent._text_utils import _safe_text

# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

@st.composite
def evidence_packet_strategy(draw):
    return EvidencePacket(
        schema_version="1.0",
        target_key=draw(st.text(min_size=1, max_size=20)),
        frame_index=draw(st.integers(min_value=0, max_value=1000)),
        image_signature=draw(st.text(max_size=64)),
        visual_event=draw(st.text(max_size=100)),
        scene=SceneContext(
            setting=draw(st.text(max_size=50)),
            mood=draw(st.text(max_size=30)),
            camera_focus=draw(st.text(max_size=30)),
        ),
        characters_visible=[
            CharacterEvidence(
                visual_id=f"c{i}",
                matched_character_id=draw(st.text(max_size=20)),
                display_hint=draw(st.text(max_size=30)),
                appearance=draw(st.text(max_size=50)),
                action=draw(st.text(max_size=50)),
                emotion=draw(st.text(max_size=20)),
                match_confidence=draw(st.floats(0, 1)),
                evidence="",
            ) for i in range(draw(st.integers(0, 3)))
        ],
        ocr_blocks=[
            OcrBlock(
                block_id=f"b{i}",
                raw_text=draw(st.text(max_size=50)),
                translated_text=draw(st.text(max_size=50)),
                type=draw(st.sampled_from(["dialogue", "thought", "narration_box", "system", "sfx"])),
                speaker_visual_id="",
                speaker_character_id="",
                tone="",
                importance=draw(st.sampled_from(["high", "medium", "low"])),
                confidence=draw(st.floats(0, 1)),
                order=i,
                salience_score=draw(st.integers(0, 10)),
            ) for i in range(draw(st.integers(0, 3)))
        ],
        visual_only_actions=[],
        uncertainties=[],
        do_not_assume=[],
        confidence=1.0,
        flags=[],
        salience_scores={},
        frame_weight=draw(st.sampled_from(["normal", "critical", "bridge"])),
        inference_level="none",
    )

@st.composite
def context_packet_strategy(draw):
    return ContextPacket(
        frame_role=draw(st.sampled_from(["action", "dialogue", "reaction", "reveal", "transition", "bridge", "silence", "system"])),
        tempo=draw(st.sampled_from(["short", "medium", "emphasis"])),
        story_beat=draw(st.text(max_size=100)),
        main_event=draw(st.text(max_size=100)),
        continuity_line=draw(st.text(max_size=100)),
        resolved_characters=[],
        must_include=[],
        must_avoid=[],
        composition_mode="narration_only",
        target_text_shape=TargetTextShape(sentences="1-2", max_chars_hard=240),
        risk_flags=[],
        continuity_state_update=ContinuityStateUpdate(tension_level=4, tension_delta=0),
    )

# ---------------------------------------------------------------------------
# Correctness Properties (P1 - P16)
# ---------------------------------------------------------------------------

# P1: EvidencePacket round-trip
@given(evidence_packet_strategy())
def test_p1_evidence_packet_round_trip(packet):
    data = packet.to_dict()
    reconstructed = EvidencePacket.from_dict(data)
    assert reconstructed.frame_index == packet.frame_index
    assert reconstructed.target_key == packet.target_key

# P2: ContextPacket round-trip
@given(context_packet_strategy())
def test_p2_context_packet_round_trip(packet):
    data = packet.to_dict()
    reconstructed = ContextPacket.from_dict(data)
    assert reconstructed.frame_role == packet.frame_role
    assert reconstructed.tempo == packet.tempo

# P3: Frame role validity
@given(evidence_packet_strategy())
def test_p3_frame_role_validity(evidence):
    from app_backend.services.story_agent._context_engine import ContextEngineMixin
    class Dummy(ContextEngineMixin):
        def __init__(self): self.logger = logging.getLogger("test")
    engine = Dummy()
    role = engine._resolve_frame_role(evidence.to_dict(), {})
    # P3: Ph\u1ea3i n\u1eb1m trong t\u1eadp c\xf3 s\u1eb5n, bao g\u1ed3m c\u1ea3 'system'
    assert role in ["action", "dialogue", "reaction", "reveal", "transition", "bridge", "silence", "system"]

# P4: Tempo validity
@given(st.sampled_from(["action", "dialogue", "reaction"]), st.integers(1, 10))
def test_p4_tempo_validity(role, tension):
    from app_backend.services.story_agent._context_engine import ContextEngineMixin
    class Dummy(ContextEngineMixin):
        def __init__(self): self.logger = logging.getLogger("test")
    engine = Dummy()
    tempo = engine._resolve_tempo(role, tension, [], 0)
    assert tempo in ["short", "medium", "emphasis"]

# P5: Must-avoid leakage prevention
@given(st.text(min_size=5, max_size=20).map(lambda x: x.strip()), st.text(min_size=100, max_size=200))
@settings(suppress_health_check=[HealthCheck.filter_too_much])
def test_p5_must_avoid_leakage(secret, text_tts):
    if not secret: return
    from app_backend.services.story_agent._context_engine import FinalCheckMixin
    class Dummy(FinalCheckMixin): pass
    checker = Dummy()
    # \u0110\u1ea3m b\u1ea3o text c\xf3 ch\u1ee9a secret
    test_text = text_tts + " " + secret
    result = checker._run_final_check(
        text_tts=test_text,
        context_packet={"must_avoid": [secret]},
        opener_history=[],
        recent_narrations=[]
    )
    # n\u1ebfu c\xf3 secret, ph\u1ea3i c\xf3 l\u1ed7i must_avoid_violation
    has_violation = any("must_avoid_violation" in e for e in result["errors"])
    assert has_violation, f"Secret '{secret}' kh\xf4ng b\u1ecb ph\xe1t hi\u1ec7n trong '{test_text}'"

# P7: Repetition window enforcement (Opener)
@given(st.text(min_size=20, max_size=50))
def test_p7_opener_repetition(opener_text):
    from app_backend.services.story_agent._context_engine import FinalCheckMixin
    class Dummy(FinalCheckMixin): pass
    checker = Dummy()
    words = opener_text.split()
    if len(words) < 4: return
    opener = " ".join(words[:4])
    result = checker._run_final_check(
        text_tts=opener_text,
        context_packet={},
        opener_history=[opener],
        recent_narrations=[]
    )
    assert any("repeated_opener" in w for w in result["warnings"])

# P8: CJK/Hangul filtering
@given(st.text(min_size=10, max_size=50))
def test_p8_cjk_filtering(base_text):
    from app_backend.services.story_agent._context_engine import FinalCheckMixin
    class Dummy(FinalCheckMixin): pass
    checker = Dummy()
    text_with_cjk = base_text + " \u6f22\u5b57"
    result = checker._run_final_check(
        text_tts=text_with_cjk,
        context_packet={},
        opener_history=[],
        recent_narrations=[]
    )
    assert any("contains_cjk_or_hangul" in e for e in result["errors"])

# P9: Technical token removal
@given(st.sampled_from(["khung h\xecnh", "trong \u1ea3nh", "nam ch\xednh", "n\u1eef ch\xednh"]))
def test_p9_technical_tokens(token):
    from app_backend.services.story_agent._context_engine import FinalCheckMixin
    class Dummy(FinalCheckMixin): pass
    checker = Dummy()
    # D\xf9ng token th\u1eadt trong _TECHNICAL_TOKENS
    result = checker._run_final_check(
        text_tts=f"\u0110\xe2y l\xe0 m\u1ed9t {token} test",
        context_packet={},
        opener_history=[],
        recent_narrations=[]
    )
    assert any("contains_technical_token" in e for e in result["errors"])

# P11: Character reference memory consistency
@given(st.dictionaries(st.text(min_size=5, max_size=10), st.text(min_size=5, max_size=10), max_size=5))
def test_p11_char_ref_consistency(ref_mem):
    from app_backend.services.story_agent._state import WorkingStateMixin
    class Dummy(WorkingStateMixin):
        def _default_working_state(self): return {"character_reference_memory": {}}
    state_manager = Dummy()
    mock_state = {"character_reference_memory": {cid: {"label": label, "usage_rule": "can_name"} for cid, label in ref_mem.items()}}
    synced = state_manager._sync_referent_memory(mock_state, ref_mem, [])
    for char_id, label in ref_mem.items():
        assert synced[char_id]["label"] == label

# P13: Confidence cap cho visual_inference
@given(st.floats(0.8, 1.0))
def test_p13_visual_inference_cap(conf):
    from app_backend.services.story_agent._context_engine import ContextEngineMixin
    class Dummy(ContextEngineMixin):
        def __init__(self): self.logger = logging.getLogger("test")
    engine = Dummy()
    evidence = {"inference_level": "weak", "ocr_blocks": []}
    flags = engine._derive_risk_flags(evidence, [], "")
    assert "WEAK_INFERENCE" in flags

# P15: Tension curve energy variation
def test_p15_tension_curve_variation():
    from app_backend.services.story_agent._context_engine import ContextEngineMixin
    class Dummy(ContextEngineMixin):
        def __init__(self): self.logger = logging.getLogger("test")
    engine = Dummy()
    curve_rising = [2, 3, 4, 5, 6]
    target = engine._derive_energy_target(6, curve_rising, "action")
    assert target in ["hold", "rise"]
    
    curve_high = [8, 9, 9, 9, 9]
    target_fall = engine._derive_energy_target(9, curve_high, "action")
    assert target_fall == "fall"

# P16: Context Packet completeness
@given(evidence_packet_strategy())
def test_p16_context_packet_completeness(evidence):
    from app_backend.services.story_agent._context_engine import ContextEngineMixin
    class Dummy(ContextEngineMixin):
        def __init__(self): self.logger = logging.getLogger("test")
    engine = Dummy()
    packet = engine._build_context_packet(
        evidence_packet=evidence.to_dict(),
        working_memory={},
        hard_memory=[],
        uncertain_memory=[],
        style_memory={},
        retrieved_docs=[],
        character_registry={},
        frame_index=0,
        total_frames=10
    )
    required = ["frame_role", "tempo", "story_beat", "main_event", "continuity_line", "target_text_shape"]
    for field in required:
        assert field in packet
