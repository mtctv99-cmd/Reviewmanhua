from app_backend.core.ports.ai_models import CharacterEvidence, EvidencePacket, TextBlock
from app_backend.services.review_agent.context_engine import (
    ReviewNarrativeContextEngine,
    ReviewNarrativeMemory,
)


def test_context_engine_builds_dialogue_packet_with_character_lock():
    engine = ReviewNarrativeContextEngine()
    evidence = EvidencePacket(
        panel_id="frame_1",
        visual_facts={"actions": ["Lâm Phong đối mặt kẻ địch"], "scene": "đại sảnh"},
        characters_visible=[
            CharacterEvidence(
                local_ref="person_1",
                role_hint="Lâm Phong",
                gender_guess="male",
                confidence=0.91,
            )
        ],
        text_blocks=[
            TextBlock(
                block_id="b1",
                block_type="dialogue",
                raw_text="Ngươi còn dám trở lại?",
                translated_text="Ngươi còn dám trở lại?",
                is_story_text=True,
                confidence=0.86,
            )
        ],
        metadata={"confidence": 0.88},
    )

    packet = engine.build_packet(
        evidence=evidence,
        frame_index=1,
        total_frames=8,
        story_context={"characters": ["Lâm Phong (main) [protagonist] - áo xanh"]},
        memory=None,
    )

    assert packet.frame_role == "dialogue"
    assert packet.tempo == "short"
    assert packet.must_include == ["Ngươi còn dám trở lại?"]
    assert packet.resolved_characters[0].usage_rule == "can_name"
    assert packet.character_reference_lock["person_1"] == "Lâm Phong"


def test_context_memory_feeds_recent_narration_and_opener_history():
    engine = ReviewNarrativeContextEngine()
    memory = ReviewNarrativeMemory()
    first = engine.build_packet(
        evidence=EvidencePacket(panel_id="frame_1", visual_facts={"actions": ["cửa mở"]}),
        frame_index=1,
        total_frames=2,
        story_context={},
        memory=memory,
    )
    memory.remember(text_tts="Ngay sau đó, cánh cửa lớn bật mở.", packet=first)

    second = engine.build_packet(
        evidence=EvidencePacket(
            panel_id="frame_2", visual_facts={"actions": ["đối thủ xuất hiện"]}
        ),
        frame_index=2,
        total_frames=2,
        story_context={},
        memory=memory,
    )

    assert second.recent_narrations == ["Ngay sau đó, cánh cửa lớn bật mở."]
    assert second.opener_history == ["ngay sau đó, cánh"]
    assert second.continuity_line != "Ngay sau đó,"


def test_context_engine_accepts_actions_as_string():
    engine = ReviewNarrativeContextEngine()

    packet = engine.build_packet(
        evidence=EvidencePacket(
            panel_id="frame_1",
            visual_facts={"actions": "cửa lớn mở ra giữa đại sảnh"},
            metadata={"confidence": 0.8},
        ),
        frame_index=1,
        total_frames=1,
        story_context={},
        memory=None,
    )

    assert packet.main_event == "cửa lớn mở ra giữa đại sảnh"
    assert packet.evidence_summary.startswith("cửa lớn mở ra")
