from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.models import FrameRef
from app_backend.narration.v4.critic_agent import DeterministicCriticAgent
from app_backend.narration.v4.detector_agent import _normalize_detector_output
from app_backend.narration.v4.pipeline_v4 import MultiAgentPipelineV4
from app_backend.narration.v4.writer_agent import _normalize_writer_output, _scrub_writer_context


def _project_service(frames: list[dict] | None = None):
    svc = MagicMock()
    svc.manager.get_story_context.return_value = {}
    svc.list_frames.return_value = frames or []
    return svc


def _bible():
    bible = MagicMock()
    bible.render_for_detector.return_value = "DETECTOR_CONTEXT"
    bible.render_for_writer.return_value = "WRITER_CONTEXT"
    bible.all_entries.return_value = []
    return bible


def _pipeline(router: MagicMock, frames: list[dict] | None = None, *, main_model: str = ""):
    return MultiAgentPipelineV4(
        router=router,
        profiles={
            "vision": CallProfile(call_site="vision", backend="provider", model="vision-model"),
            "writer": CallProfile(call_site="writer", backend="provider", model="writer-model"),
        },
        character_bible=_bible(),
        project_service=_project_service(frames),
        event_hub=MagicMock(),
        story_context_service=MagicMock(),
        project_dir="/mock/dir",
        main_model=main_model,
    )


def _resp(text: str):
    obj = MagicMock()
    obj.text = text
    return obj


def test_normalize_detector_output_accepts_legacy_fields():
    data = _normalize_detector_output(
        {
            "visible_characters": [{"id": " char_1 ", "desc": "đang vung kiếm", "gender": "male"}],
            "visual_event": "nhân vật tấn công",
            "sound_effects": [" Ầm ", ""],
            "ocr_mapping": [{"text": "Tới đây!", "speaker_id": " char_1 ", "type": "weird"}],
        }
    )

    assert data["visible_characters"] == [
        {"id": "char_1", "description": "đang vung kiếm", "gender": "male"}
    ]
    assert data["visual_action"] == "nhân vật tấn công"
    assert data["sound_effects"] == ["Ầm"]
    assert data["ocr_mapping"] == [
        {"text": "Tới đây!", "speaker_id": "char_1", "type": "dialogue"}
    ]


def test_normalize_writer_output_maps_alias_and_summary_fallback():
    assert _normalize_writer_output({"caption": "  Hắn lao lên.  "}) == {
        "narration_text": "Hắn lao lên.",
        "compressed_summary": "Hắn lao lên.",
    }
    assert _normalize_writer_output({}) == {}


@pytest.mark.asyncio
async def test_multi_agent_pipeline_v4_success_flow():
    router = MagicMock()
    router.complete.side_effect = [
        _resp(
            '{"visible_characters":[{"id":"char_1","desc":"Thanh niên mặc giáp vàng","gender":"male"}],'
            '"visual_action":"Thanh niên chém kiếm rực lửa",'
            '"sound_effects":["Ầm"],'
            '"ocr_mapping":[{"text":"Tất cả xông lên!","speaker_id":"char_1","type":"dialogue"}]}'
        ),
        _resp(
            '{"narration_text":"Lâm Phong lập tức rút kiếm, ngước nhìn đối thủ cười lạnh: '
            '\"Tất cả xông lên!\"","compressed_summary":"Lâm Phong rút kiếm hô hào tấn công."}'
        ),
    ]
    pipeline = _pipeline(router, [{"index": 0, "text_export": "Tất cả xông lên!"}])

    results = await pipeline.run([FrameRef(index=0, image_path="/mock/img.jpg")])

    assert len(results) == 1
    res = results[0]
    assert "Lâm Phong lập tức rút kiếm" in res.narration_text
    assert res.scene_purpose == "action"
    assert res.visual_event == "Thanh niên chém kiếm rực lửa"
    assert res.characters_visible == ["char_1"]
    assert res.speaker_id == "char_1"


def test_critic_agent_cleans_empty_quotes():
    critic = DeterministicCriticAgent(_bible())

    is_ok1, repaired1, _ = critic.verify_and_repair(
        'Giữa không gian u tối, thanh niên gào lên: "！？"', "", {"ocr_mapping": []}
    )
    assert not is_ok1
    assert repaired1 == "Giữa không gian u tối, thanh niên gào lên."

    is_ok2, repaired2, _ = critic.verify_and_repair(
        'Hắn quay phắt lại uất ức: "，！"', "", {"ocr_mapping": []}
    )
    assert not is_ok2
    assert repaired2 == "Hắn quay phắt lại uất ức."

    is_ok3, repaired3, _ = critic.verify_and_repair('Hắn ngửa mặt cười lớn: ""', "", {"ocr_mapping": []})
    assert not is_ok3
    assert repaired3 == "Hắn ngửa mặt cười lớn."


@pytest.mark.asyncio
async def test_multi_agent_pipeline_v4_fail_fast_returns_failed_result():
    router = MagicMock()
    router.complete.side_effect = [
        _resp('{"visible_characters":[],"visual_action":"Thanh niên đứng nhìn","ocr_mapping":[]}'),
        _resp("{}"),
        _resp('{"visible_characters":[],"visual_action":"Thanh niên đứng nhìn","ocr_mapping":[]}'),
        _resp("{}"),
        _resp('{"visible_characters":[],"visual_action":"Thanh niên đứng nhìn","ocr_mapping":[]}'),
        _resp("{}"),
    ]
    pipeline = _pipeline(router, [{"index": 0, "text_export": ""}, {"index": 1, "text_export": ""}])

    results = await pipeline.run(
        [FrameRef(index=0, image_path="/mock/img0.jpg"), FrameRef(index=1, image_path="/mock/img1.jpg")],
        continue_on_error=False,
    )

    assert len(results) == 1
    assert results[0].error == "detector_or_writer_failed"
    assert results[0].needs_review is True


@pytest.mark.asyncio
async def test_multi_agent_pipeline_v4_uses_project_chapter_summary_and_split_contexts():
    router = MagicMock()
    router.complete.side_effect = [
        _resp('{"visible_characters":[],"visual_action":"Nhân vật mở bí cảnh","ocr_mapping":[]}'),
        _resp('{"narration_text":"Bí cảnh cũ bất ngờ mở ra trước mắt hắn.","compressed_summary":"Bí cảnh mở ra."}'),
    ]

    project_service = _project_service([{"index": 0, "text_export": ""}])
    project_service.manager.get_story_context.return_value = {"story_id": "story_shared", "chapter_index": 7}
    project_service.manager.get_project_uid.return_value = "project_a"

    story_context_service = MagicMock()
    story_context_service.ensure_chapter.return_value = "project_a_ch7"
    story_context_service.get_rolling_summary.return_value = "Chương trước: hắn đã lấy chìa khóa bí cảnh."

    bible = _bible()
    bible.render_for_detector.return_value = "DETECTOR_CONTEXT"
    bible.render_for_writer.return_value = "WRITER_CONTEXT"

    pipeline = MultiAgentPipelineV4(
        router=router,
        profiles={"vision": MagicMock(), "writer": MagicMock()},
        character_bible=bible,
        project_service=project_service,
        event_hub=MagicMock(),
        story_context_service=story_context_service,
        project_dir="/mock/dir",
    )

    results = await pipeline.run([FrameRef(index=0, image_path="/mock/img.jpg")])

    assert len(results) == 1
    story_context_service.ensure_chapter.assert_called_once_with("project_a", "story_shared", 7)
    detector_user = router.complete.call_args_list[0].args[0][1].text
    writer_user = router.complete.call_args_list[1].args[0][1].text
    assert "DETECTOR_CONTEXT" in detector_user
    assert "WRITER_CONTEXT" in writer_user
    assert "Chương trước: hắn đã lấy chìa khóa bí cảnh." in writer_user


@pytest.mark.asyncio
async def test_multi_agent_pipeline_v4_uses_main_model_only_on_final_retry():
    router = MagicMock()
    router.complete.side_effect = [
        _resp('{"visible_characters":[],"visual_action":"Nhân vật nhìn quanh","ocr_mapping":[]}'),
        _resp("{}"),
        _resp('{"visible_characters":[],"visual_action":"Nhân vật nhìn quanh","ocr_mapping":[]}'),
        _resp("{}"),
        _resp('{"visible_characters":[],"visual_action":"Nhân vật nhìn quanh","ocr_mapping":[]}'),
        _resp("{}"),
    ]
    pipeline = _pipeline(router, [{"index": 0, "text_export": ""}], main_model="Review")

    await pipeline.run([FrameRef(index=0, image_path="/mock/img.jpg")], continue_on_error=False)

    assert [call.kwargs["profile"].model for call in router.complete.call_args_list] == [
        "vision-model",
        "writer-model",
        "vision-model",
        "writer-model",
        "Review",
        "Review",
    ]


def test_critic_agent_allows_translated_quote_from_cjk_ocr():
    critic = DeterministicCriticAgent(_bible())

    is_ok, repaired, _ = critic.verify_and_repair(
        'Hắn gào lên trong tuyệt vọng: "Các người sợ chết, lẽ nào tôi đáng chết sao?!"',
        "你们怕死，难道我就该死吗？",
        {"ocr_mapping": [{"text": "自动翻译", "type": "dialogue"}]},
    )

    assert is_ok
    assert "Các người sợ chết" in repaired
    assert '"' in repaired


def test_writer_context_scrubs_internal_placeholders():
    text = "character_0 gặp Unknown Man 1 rồi bị Debt Collector 2 đe dọa."

    assert _scrub_writer_context(text) == text


@pytest.mark.asyncio
async def test_narration_v4_eval_sample_continues_after_failed_frame():
    router = MagicMock()
    router.complete.side_effect = [
        _resp('{"visible_characters":[{"id":"hero","desc":"áo đen","gender":"male"}],"visual_action":"Anh ta đỡ đòn","ocr_mapping":[{"text":"Còn 100 linh thạch!","speaker_id":"hero","type":"dialogue"}]}'),
        _resp('{"narration_text":"Anh ta nghiến răng quát lớn: \"Còn 100 linh thạch!\"","compressed_summary":"Anh ta đòi 100 linh thạch."}'),
        _resp('{"visible_characters":[{"id":"hero","desc":"áo đen","gender":"male"}],"visual_action":"Anh ta lao tới","ocr_mapping":[]}'),
        _resp('{"text":"Ngay sau đó, anh ta lao tới phản công chớp nhoáng."}'),
        _resp('{"visible_characters":[],"visual_action":"Màn bụi che kín chiến trường","ocr_mapping":[]}'),
        _resp("{}"),
        _resp('{"visible_characters":[],"visual_action":"Màn bụi che kín chiến trường","ocr_mapping":[]}'),
        _resp("{}"),
        _resp('{"visible_characters":[],"visual_action":"Màn bụi che kín chiến trường","ocr_mapping":[]}'),
        _resp("{}"),
    ]
    frames = [
        {"index": 0, "text_export": "Còn 100 linh thạch!"},
        {"index": 1, "text_export": ""},
        {"index": 2, "text_export": ""},
    ]
    pipeline = _pipeline(router, frames)

    results = await pipeline.run([FrameRef(i, f"/mock/{i}.jpg") for i in range(3)], continue_on_error=True)

    assert len(results) == 3
    assert results[0].error == ""
    assert "character_" not in results[0].narration_text
    assert results[1].narration_text == "Ngay sau đó, anh ta lao tới phản công chớp nhoáng."
    assert results[2].error == "detector_or_writer_failed"
    assert results[2].needs_review is True
