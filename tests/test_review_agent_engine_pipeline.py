import pytest

pytestmark = pytest.mark.skip(
    reason="review_agent feature WIP — engine pipeline phụ thuộc schema chưa được wire."
)

import json

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.core.ports.ai_models import CharacterEvidence, EvidencePacket, TextBlock
from app_backend.services.review_agent import (
    ReviewAgentEngine,
    ReviewAgentRunConfig,
    ReviewScanFrameInput,
)


class FakeVisionWriterAdapter:
    def __init__(self, client, model):
        self.client = client
        self.model = model

    def extract_evidence(self, payload):
        return (
            EvidencePacket(
                panel_id="frame_1",
                visual_facts={
                    "actions": ["Lâm Phong đối mặt kẻ địch trong đại sảnh"],
                    "scene": "đại sảnh",
                    "detailed_scene_events": "Lâm Phong đối mặt kẻ địch trong đại sảnh",
                },
                characters_visible=[
                    CharacterEvidence(
                        local_ref="person_1",
                        role_hint="Lâm Phong",
                        gender_guess="male",
                        confidence=0.92,
                    )
                ],
                text_blocks=[
                    TextBlock(
                        block_id="line_1",
                        block_type="dialogue",
                        raw_text="Ngươi còn dám trở lại?",
                        translated_text="Ngươi còn dám trở lại?",
                        is_story_text=True,
                        confidence=0.9,
                    )
                ],
                metadata={"confidence": 0.9},
            ),
            None,
        )

    def generate_script(self, payloads, system_prompt):
        assert "CONTEXT PACKET" in system_prompt
        return "Lâm Phong lạnh lùng đáp trả kẻ địch trước mặt."


class FakeInvalidRepairAdapter(FakeVisionWriterAdapter):
    def __init__(self, client, model):
        super().__init__(client, model)
        self.generate_calls = 0

    def generate_script(self, payloads, system_prompt):
        self.generate_calls += 1
        if self.generate_calls == 1:
            return "Trong frame này Lâm Phong xuất hiện."
        return "Trong frame này bản sửa vẫn lỗi."


def test_review_agent_engine_runs_evidence_context_writer_pipeline(tmp_path, monkeypatch):
    import app_backend.adapters.ai.openai_compatible_adapter as ai_module

    monkeypatch.setattr(ai_module, "OpenAICompatibleVisionAdapter", FakeVisionWriterAdapter)

    image = tmp_path / "frame.jpg"
    image.write_bytes(b"fake-image")
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    story = adapter.upsert_story("Pipeline story")
    engine = ReviewAgentEngine(
        db_adapter=adapter,
        client=object(),
        model="fake-model",
        story_context_service=None,
    )

    result = engine.run_full_workflow(
        config=ReviewAgentRunConfig(mode="engaging"),
        story_id=story.story_id,
        project_uid="project-1",
        frames=[ReviewScanFrameInput(frame_index=1, media_path=str(image), image_hash="hash-1")],
    )

    assert result.status == "completed"
    assert result.critic_report["passed"] is True
    rows = adapter.list_review_script_segments(result.run_id)
    assert rows[0]["text_tts"] == "Lâm Phong lạnh lùng đáp trả kẻ địch trước mặt."

    evidence_links = json.loads(rows[0]["evidence_links_json"])
    critic_report = json.loads(rows[0]["critic_report_json"])
    pipeline_state = critic_report["pipeline_state"]

    assert evidence_links[0]["frame"] == 1
    assert pipeline_state["context_packet"]["frame_role"] == "dialogue"
    assert pipeline_state["context_packet"]["character_reference_lock"]["person_1"] == "Lâm Phong"
    assert pipeline_state["evidence_packet"]["panel_id"] == "frame_1"


def test_review_agent_engine_does_not_accept_invalid_repair(tmp_path, monkeypatch):
    import app_backend.adapters.ai.openai_compatible_adapter as ai_module

    monkeypatch.setattr(ai_module, "OpenAICompatibleVisionAdapter", FakeInvalidRepairAdapter)

    image = tmp_path / "frame.jpg"
    image.write_bytes(b"fake-image")
    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    story = adapter.upsert_story("Repair story")
    engine = ReviewAgentEngine(
        db_adapter=adapter,
        client=object(),
        model="fake-model",
        story_context_service=None,
    )

    result = engine.run_full_workflow(
        config=ReviewAgentRunConfig(mode="engaging"),
        story_id=story.story_id,
        project_uid="project-1",
        frames=[ReviewScanFrameInput(frame_index=1, media_path=str(image), image_hash="hash-1")],
    )

    rows = adapter.list_review_script_segments(result.run_id)
    critic_report = json.loads(rows[0]["critic_report_json"])

    assert rows[0]["text_tts"] == "Trong frame này Lâm Phong xuất hiện."
    assert rows[0]["status"] == "needs_revision"
    assert critic_report["passed"] is False


def test_review_agent_aggregate_allows_warning_only_reports():
    report = ReviewAgentEngine._aggregate_critic_report(
        [
            {
                "critic_report_json": json.dumps(
                    {
                        "passed": True,
                        "score": 0.92,
                        "issues": [
                            {
                                "type": "repeated_opener",
                                "severity": "medium",
                                "problem": "warning only",
                            }
                        ],
                    }
                )
            }
        ]
    )

    assert report["passed"] is True
    assert report["score"] == 0.92
    assert report["issues"][0]["severity"] == "medium"
