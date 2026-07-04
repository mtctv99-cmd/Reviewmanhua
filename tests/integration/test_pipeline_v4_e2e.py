from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app_backend.narration.models import FrameRef


def test_pipeline_run_batch_v4_endpoint(client):
    """Test POST /pipeline/run-batch accepting agent_mode 'v4'."""
    with patch(
        "app_backend.services.narration_pipeline_service.NarrationPipelineService.validate_ai_runtime_ready"
    ):
        resp = client.post(
            "/pipeline/run-batch",
            json={
                "force": True,
                "dry_run": True,
                "agent_mode": "v4",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert "data" in data
        assert "id" in data["data"]


def test_pipeline_run_batch_v5_endpoint(client):
    """Test POST /pipeline/run-batch accepting agent_mode 'v5'."""
    with patch(
        "app_backend.services.narration_pipeline_service.NarrationPipelineService.validate_ai_runtime_ready"
    ):
        resp = client.post(
            "/pipeline/run-batch",
            json={
                "force": True,
                "dry_run": True,
                "agent_mode": "v5",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert "data" in data
        assert "id" in data["data"]


def test_pipeline_run_frame_v5_endpoint(client):
    """Test POST /pipeline/run-frame accepting agent_mode 'v5'."""
    with patch(
        "app_backend.services.narration_pipeline_service.NarrationPipelineService.validate_ai_runtime_ready"
    ):
        resp = client.post(
            "/pipeline/run-frame",
            json={
                "frame_index": 0,
                "force": True,
                "dry_run": True,
                "agent_mode": "v5",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert "data" in data
        assert "id" in data["data"]


def test_pipeline_run_batch_default_v5(client):
    """Test POST /pipeline/run-batch defaults to v5."""
    with patch(
        "app_backend.services.narration_pipeline_service.NarrationPipelineService.validate_ai_runtime_ready"
    ):
        resp = client.post(
            "/pipeline/run-batch",
            json={
                "force": True,
                "dry_run": True,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True


def test_pipeline_run_frame_v4_endpoint(client):
    """Test POST /pipeline/run-frame accepting agent_mode 'v4'."""
    with patch(
        "app_backend.services.narration_pipeline_service.NarrationPipelineService.validate_ai_runtime_ready"
    ):
        resp = client.post(
            "/pipeline/run-frame",
            json={
                "frame_index": 0,
                "force": True,
                "dry_run": True,
                "agent_mode": "v4",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert "data" in data
        assert "id" in data["data"]


@pytest.mark.asyncio
async def test_pipeline_v4_execution_e2e():
    """Test end-to-end execution of MultiAgentPipelineV4."""
    mock_router = MagicMock()
    mock_complete = MagicMock()
    mock_router.complete = mock_complete

    # Mock Detector (Trạm 1) & Writer (Trạm 2) AI responses
    detector_resp = MagicMock()
    detector_resp.text = """
    {
      "visible_characters": [{"id": "char_hero", "desc": "Thanh niên tay cầm thần kiếm", "gender": "male"}],
      "visual_action": "Dũng sĩ vung kiếm chém tan tảng đá lớn",
      "sound_effects": ["Rầm"],
      "ocr_mapping": [{"text": "Phá cho ta!", "speaker_id": "char_hero", "type": "dialogue"}]
    }
    """

    writer_resp = MagicMock()
    writer_resp.text = """
    {
      "narration_text": "Lâm Phong tập trung linh lực vào thanh thần kiếm rồi thét lớn: \\"Phá cho ta!\\"",
      "compressed_summary": "Lâm Phong chém nát tảng đá."
    }
    """

    mock_complete.side_effect = [detector_resp, writer_resp]

    mock_project_service = MagicMock()
    mock_project_service.get_story_binding.return_value = {"story_id": "story_e2e"}
    mock_project_service.list_frames.return_value = [
        {"index": 0, "text_export": "Phá cho ta!"}
    ]

    mock_event_hub = MagicMock()
    mock_adapter = MagicMock()
    mock_adapter.get_story_profile.return_value = MagicMock(
        summary="Truyện tiên hiệp", world_rules="Cảnh giới tu luyện", style_guide=""
    )
    mock_adapter.list_lore_docs.return_value = []

    mock_svc = MagicMock()
    mock_svc.adapter = mock_adapter

    mock_bible = MagicMock()
    mock_bible.render_for_vision.return_value = "=== DANH SÁCH NHÂN VẬT ==="
    mock_bible.all_entries.return_value = []

    mock_profile = MagicMock()
    profiles = {"vision": mock_profile, "writer": mock_profile}

    from app_backend.narration.v4.pipeline_v4 import MultiAgentPipelineV4

    pipeline = MultiAgentPipelineV4(
        router=mock_router,
        profiles=profiles,
        character_bible=mock_bible,
        project_service=mock_project_service,
        event_hub=mock_event_hub,
        story_context_service=mock_svc,
        project_dir="/tmp/mock_e2e",
    )

    frames = [FrameRef(index=0, image_path="/tmp/mock_e2e/cut_001.jpg")]
    results = await pipeline.run(frames, force=True, start_frame_index=0)

    # Verification
    assert len(results) == 1
    res = results[0]
    assert res.frame_index == 0
    assert "Phá cho ta!" in res.narration_text
    assert "Lâm Phong" in res.narration_text
    assert res.visual_event == "Dũng sĩ vung kiếm chém tan tảng đá lớn"
    assert res.speaker_id == "char_hero"
    assert res.vision_confidence > 0
