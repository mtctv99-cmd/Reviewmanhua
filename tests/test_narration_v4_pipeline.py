from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app_backend.narration.models import FrameRef
from app_backend.narration.v4.pipeline_v4 import MultiAgentPipelineV4


@pytest.mark.asyncio
async def test_multi_agent_pipeline_v4_success_flow():
    # Setup mock router và adapters
    mock_router = MagicMock()
    mock_complete = MagicMock()
    mock_router.complete = mock_complete

    # Giả lập Trạm 1: Detector Agent trả về JSON
    detector_resp = MagicMock()
    detector_resp.text = """
    {
      "visible_characters": [{"id": "char_1", "desc": "Thanh niên mặc giáp vàng", "gender": "male"}],
      "visual_action": "Thanh niên chém kiếm rực lửa",
      "sound_effects": ["Ầm"],
      "ocr_mapping": [{"text": "Tất cả xông lên!", "speaker_id": "char_1", "type": "dialogue"}]
    }
    """

    # Giả lập Trạm 2: Writer Agent trả về JSON
    writer_resp = MagicMock()
    writer_resp.text = """
    {
      "narration_text": "Lâm Phong lập tức rút kiếm, ngước nhìn đối thủ cười lạnh: \\"Tất cả xông lên!\\"",
      "compressed_summary": "Lâm Phong rút kiếm hô hào tấn công."
    }
    """

    # mock complete cuộc gọi AI
    mock_complete.side_effect = [detector_resp, writer_resp]

    # Mock Project Service
    mock_project_service = MagicMock()
    mock_project_service.get_story_binding.return_value = {"story_id": "story_test"}
    mock_project_service.list_frames.return_value = [
        {"index": 0, "text_export": "Tất cả xông lên!"}
    ]

    # Mock Event Hub & StoryContextService
    mock_event_hub = MagicMock()
    mock_adapter = MagicMock()
    mock_adapter.get_story_profile.return_value = MagicMock(
        summary="Tóm tắt truyện", world_rules="", style_guide=""
    )
    mock_adapter.list_lore_docs.return_value = []

    mock_svc = MagicMock()
    mock_svc.adapter = mock_adapter

    # Mock CharacterBible
    mock_bible = MagicMock()
    mock_bible.render_for_vision.return_value = "=== DANH SÁCH NHÂN VẬT ==="
    mock_bible.render_for_detector.return_value = "=== NHÂN VẬT DETECTOR ==="
    mock_bible.render_for_writer.return_value = "=== NHÂN VẬT WRITER ==="
    mock_bible.all_entries.return_value = []

    mock_profile = MagicMock()
    profiles = {"vision": mock_profile, "writer": mock_profile}

    pipeline = MultiAgentPipelineV4(
        router=mock_router,
        profiles=profiles,
        character_bible=mock_bible,
        project_service=mock_project_service,
        event_hub=mock_event_hub,
        story_context_service=mock_svc,
        project_dir="/mock/dir",
    )

    frames = [FrameRef(index=0, image_path="/mock/img.jpg")]
    results = await pipeline.run(frames, force=True, start_frame_index=0)

    assert len(results) == 1
    res = results[0]
    assert res.frame_index == 0
    assert "Lâm Phong lập tức rút kiếm" in res.narration_text
    assert res.scene_purpose == "action"
    assert res.visual_event == "Thanh niên chém kiếm rực lửa"
    assert len(res.characters_visible) == 1
    assert res.characters_visible[0] == "char_1"
    assert res.speaker_id == "char_1"


def test_critic_agent_cleans_empty_quotes():
    from app_backend.narration.v4.critic_agent import DeterministicCriticAgent

    mock_bible = MagicMock()
    mock_bible.all_entries.return_value = []

    critic = DeterministicCriticAgent(mock_bible)

    # Case 1: Chinese fullwidth punctuation quote
    text1 = 'Giữa không gian u tối, thanh niên gào lên: "！？"'
    is_ok1, repaired1, errors1 = critic.verify_and_repair(text1, "", {})
    assert not is_ok1
    assert "！？" not in repaired1
    assert repaired1 == "Giữa không gian u tối, thanh niên gào lên."

    # Case 2: Comma and exclamation
    text2 = 'Hắn quay phắt lại uất ức: "，！"'
    is_ok2, repaired2, errors2 = critic.verify_and_repair(text2, "", {})
    assert not is_ok2
    assert repaired2 == "Hắn quay phắt lại uất ức."

    # Case 3: Regular empty quote
    text3 = 'Hắn ngửa mặt cười lớn: ""'
    is_ok3, repaired3, errors3 = critic.verify_and_repair(text3, "", {})
    assert not is_ok3
    assert repaired3 == "Hắn ngửa mặt cười lớn."


@pytest.mark.asyncio
async def test_multi_agent_pipeline_v4_stops_on_failed_frame():
    mock_router = MagicMock()
    mock_complete = MagicMock()
    mock_router.complete = mock_complete

    # Detector response hợp lệ cho cả 2 frame
    detector_resp = MagicMock()
    detector_resp.text = """
    {
      "visible_characters": [{"id": "char_1", "desc": "Thanh niên", "gender": "male"}],
      "visual_action": "Thanh niên đứng nhìn",
      "ocr_mapping": []
    }
    """

    # Frame 0: Writer sinh kịch bản lỗi rỗng (không có narration_text) khiến retry 5 lần và fail
    writer_invalid_resp = MagicMock()
    writer_invalid_resp.text = "{}"

    # Frame 0 gọi detector (1) + writer 5 lần (attempt 0..4) -> 6 calls
    mock_complete.side_effect = [
        detector_resp,
        writer_invalid_resp,
        writer_invalid_resp,
        writer_invalid_resp,
        writer_invalid_resp,
        writer_invalid_resp,
    ]

    mock_project_service = MagicMock()
    mock_project_service.get_story_binding.return_value = None
    mock_project_service.list_frames.return_value = [
        {"index": 0, "text_export": ""},
        {"index": 1, "text_export": ""},
    ]

    mock_event_hub = MagicMock()
    mock_svc = MagicMock()

    mock_bible = MagicMock()
    mock_bible.render_for_vision.return_value = "=== DANH SÁCH NHÂN VẬT ==="
    mock_bible.render_for_detector.return_value = "=== NHÂN VẬT DETECTOR ==="
    mock_bible.render_for_writer.return_value = "=== NHÂN VẬT WRITER ==="
    mock_bible.all_entries.return_value = []

    mock_profile = MagicMock()
    profiles = {"vision": mock_profile, "writer": mock_profile}

    pipeline = MultiAgentPipelineV4(
        router=mock_router,
        profiles=profiles,
        character_bible=mock_bible,
        project_service=mock_project_service,
        event_hub=mock_event_hub,
        story_context_service=mock_svc,
        project_dir="/mock/dir",
    )

    frames = [
        FrameRef(index=0, image_path="/mock/img0.jpg"),
        FrameRef(index=1, image_path="/mock/img1.jpg"),
    ]
    results = await pipeline.run(frames, force=True, start_frame_index=0)

    # Pipeline phải dừng lại (break) ngay khi Frame 0 thất bại sau các lần thử, không chạy Frame 1
    assert len(results) == 0


@pytest.mark.asyncio
async def test_multi_agent_pipeline_v4_uses_project_chapter_summary_and_split_contexts():
    mock_router = MagicMock()
    detector_resp = MagicMock()
    detector_resp.text = (
        '{"visible_characters": [], "visual_action": "Nhân vật mở bí cảnh", "ocr_mapping": []}'
    )
    writer_resp = MagicMock()
    writer_resp.text = '{"narration_text": "Bí cảnh cũ bất ngờ mở ra trước mắt hắn.", "compressed_summary": "Bí cảnh mở ra."}'
    mock_router.complete = MagicMock(side_effect=[detector_resp, writer_resp])

    mock_project_service = MagicMock()
    mock_project_service.get_story_binding.return_value = {"story_id": "story_shared"}
    mock_project_service.list_frames.return_value = [{"index": 0, "text_export": ""}]
    mock_project_service.manager.get_story_context.return_value = {
        "story_id": "story_shared",
        "chapter_index": 7,
    }
    mock_project_service.manager.get_project_uid.return_value = "project_a"

    mock_story_context_service = MagicMock()
    mock_story_context_service.ensure_chapter.return_value = "project_a_ch7"
    mock_story_context_service.get_rolling_summary.return_value = (
        "Chương trước: hắn đã lấy chìa khóa bí cảnh."
    )

    mock_bible = MagicMock()
    mock_bible.render_for_vision.return_value = "VISION_CONTEXT_SHOULD_NOT_BE_USED"
    mock_bible.render_for_detector.return_value = "DETECTOR_CONTEXT"
    mock_bible.render_for_writer.return_value = "WRITER_CONTEXT"
    mock_bible.all_entries.return_value = []

    pipeline = MultiAgentPipelineV4(
        router=mock_router,
        profiles={"vision": MagicMock(), "writer": MagicMock()},
        character_bible=mock_bible,
        project_service=mock_project_service,
        event_hub=MagicMock(),
        story_context_service=mock_story_context_service,
        project_dir="/mock/dir",
    )

    results = await pipeline.run([FrameRef(index=0, image_path="/mock/img.jpg")])

    assert len(results) == 1
    mock_story_context_service.ensure_chapter.assert_called_once_with(
        "project_a", "story_shared", 7
    )
    mock_story_context_service.get_rolling_summary.assert_called_once_with("project_a_ch7")
    detector_user = mock_router.complete.call_args_list[0].args[0][1].text
    writer_user = mock_router.complete.call_args_list[1].args[0][1].text
    assert "DETECTOR_CONTEXT" in detector_user
    assert "WRITER_CONTEXT" in writer_user
    assert "Chương trước: hắn đã lấy chìa khóa bí cảnh." in writer_user
    assert "VISION_CONTEXT_SHOULD_NOT_BE_USED" not in detector_user
    assert "VISION_CONTEXT_SHOULD_NOT_BE_USED" not in writer_user


@pytest.mark.asyncio
async def test_multi_agent_pipeline_v4_uses_main_model_only_on_final_retry():
    from app_backend.narration.ai.call_profile import CallProfile

    mock_router = MagicMock()
    detector_resp = MagicMock()
    detector_resp.text = (
        '{"visible_characters": [], "visual_action": "Nhân vật nhìn quanh", "ocr_mapping": []}'
    )
    writer_bad = MagicMock()
    writer_bad.text = "{}"
    mock_router.complete = MagicMock(
        side_effect=[
            detector_resp,
            writer_bad,
            detector_resp,
            writer_bad,
            detector_resp,
            writer_bad,
        ]
    )

    mock_project_service = MagicMock()
    mock_project_service.get_story_binding.return_value = None
    mock_project_service.list_frames.return_value = [{"index": 0, "text_export": ""}]

    mock_bible = MagicMock()
    mock_bible.render_for_detector.return_value = "DETECTOR_CONTEXT"
    mock_bible.render_for_writer.return_value = "WRITER_CONTEXT"
    mock_bible.all_entries.return_value = []

    pipeline = MultiAgentPipelineV4(
        router=mock_router,
        profiles={
            "vision": CallProfile(call_site="vision", backend="provider", model="G/gemini-3.1-pro"),
            "writer": CallProfile(call_site="writer", backend="provider", model="G/gemini-3.1-pro"),
        },
        character_bible=mock_bible,
        project_service=mock_project_service,
        event_hub=MagicMock(),
        story_context_service=MagicMock(),
        project_dir="/mock/dir",
        main_model="Review",
    )

    await pipeline.run([FrameRef(index=0, image_path="/mock/img.jpg")])

    used_models = [call.kwargs["profile"].model for call in mock_router.complete.call_args_list]
    assert used_models == [
        "G/gemini-3.1-pro",
        "G/gemini-3.1-pro",
        "G/gemini-3.1-pro",
        "G/gemini-3.1-pro",
        "Review",
        "Review",
    ]
