from app_backend.services.review_agent import (
    CriticReport,
    FrameEvidence,
    FrameObservation,
    ReviewAgentEngine,
    ReviewAgentRunConfig,
    ScriptSegment,
)


def test_review_agent_config_defaults_and_clamps_frame_start():
    config = ReviewAgentRunConfig.from_dict({"frame_start": -5, "mode": "unknown"})

    assert config.project_id == "current"
    assert config.mode == "engaging"
    assert config.frame_start == 1


def test_frame_observation_parses_nested_evidence():
    observation = FrameObservation.from_dict(
        {
            "frame_index": 1,
            "image_hash": "abc123",
            "ocr_blocks": [
                {
                    "text": "Lâm Phong, ngươi còn sống?",
                    "type": "dialogue",
                    "speaker_candidate": "person_2",
                    "target_candidate": "person_1",
                    "confidence": 0.83,
                }
            ],
            "visual_characters": [
                {
                    "temp_id": "person_1",
                    "description": "nam tóc đen mặc áo xanh",
                    "position": "center",
                    "emotion": "lạnh lùng",
                    "confidence": 0.88,
                }
            ],
            "visual_events": [
                {
                    "summary": "nam tóc đen đối mặt nhóm người trong đại sảnh",
                    "type": "confrontation",
                    "confidence": 0.81,
                }
            ],
            "uncertainties": ["chưa xác định chắc người nói câu thoại đầu"],
        }
    )
    evidence = FrameEvidence.from_observation(observation)

    assert observation.frame_index == 1
    assert observation.ocr_blocks[0].type == "dialogue"
    assert observation.visual_characters[0].temp_id == "person_1"
    assert evidence.character_temp_ids == ["person_1"]
    assert evidence.event_summaries == ["nam tóc đen đối mặt nhóm người trong đại sảnh"]
    assert 0.8 <= evidence.confidence <= 0.9


def test_script_segment_and_critic_report_parse_contracts():
    segment = ScriptSegment.from_dict(
        {
            "segment_id": "seg_001",
            "scene_id": "scene_001",
            "frames": [1, 2, 3],
            "text_tts": "Không ai ngờ, kẻ từng bị vứt bỏ lại mở mắt.",
            "target_duration_sec": 9,
            "style_tags": ["hook"],
            "evidence_links": [
                {"sentence_index": 0, "frame": 1, "reason": "nhân vật chính tỉnh lại"}
            ],
        }
    )
    report = CriticReport.from_dict(
        {
            "pass": False,
            "score": 0.74,
            "issues": [
                {
                    "type": "too_verbose",
                    "severity": "medium",
                    "problem": "Đoạn này dài hơn target.",
                    "fix_instruction": "Rút còn 2 câu.",
                }
            ],
        }
    )

    assert segment.evidence_links[0].frame == 1
    assert report.passed is False
    assert report.issues[0].type == "too_verbose"


def test_contracts_tolerate_malformed_ai_payloads():
    config = ReviewAgentRunConfig.from_dict(
        {"model_overrides": ["bad"], "frame_start": "abc", "frame_end": "bad"}
    )
    observation = FrameObservation.from_dict(
        {
            "frame_index": "bad",
            "ocr_blocks": [{"text": "...", "type": "not-real", "order": "bad"}],
        }
    )
    segment = ScriptSegment.from_dict(
        {
            "frames": ["1", "bad"],
            "evidence_links": [{"sentence_index": "bad", "frame": "bad", "risk": "weird"}],
            "status": "weird",
        }
    )
    report = CriticReport.from_dict({"issues": [{"severity": "critical", "frame": "bad"}]})

    assert config.model_overrides == {}
    assert config.frame_start == 1
    assert config.frame_end == 0
    assert observation.frame_index == 0
    assert observation.ocr_blocks[0].type == "other"
    assert observation.ocr_blocks[0].order == 1
    assert segment.frames == [1, 0]
    assert segment.evidence_links[0].risk == "low"
    assert segment.status == "draft"
    assert report.issues[0].severity == "medium"
    assert report.issues[0].frame == 0


def test_review_agent_engine_state_defaults():
    engine = ReviewAgentEngine()
    assert engine._client is None
    assert engine._model == ""
