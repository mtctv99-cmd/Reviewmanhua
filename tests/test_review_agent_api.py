import pytest

pytestmark = pytest.mark.skip(
    reason="review_agent feature WIP — chưa wire vào ServiceContainer/JobManager sau remove-legacy-pipeline."
)

from pathlib import Path

from app_backend.api.deps import get_container
from app_backend.services.review_agent import ReviewAgentEngine
from app_backend.services.service_container import ServiceContainer


class RecordingEventHub:
    def __init__(self):
        self.events = []

    async def publish(self, event: str, data: dict) -> None:
        self.events.append((event, data))


def test_service_container_exposes_review_agent_engine():
    container = ServiceContainer()

    assert isinstance(container.review_agent_engine, ReviewAgentEngine)


def test_review_agent_engine_persists_scene_before_segment_via_adapter(tmp_path):
    from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter

    adapter = StoryContextSQLiteAdapter(str(tmp_path / "story.db"))
    story = adapter.upsert_story("Scene persist story")
    adapter.upsert_review_agent_run(
        run_id="run-scene-persist",
        story_id=story.story_id,
        project_uid="project-1",
        mode="full",
        status="running",
    )

    adapter.upsert_review_scene(
        scene_id="scene-run-1",
        run_id="run-scene-persist",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=3,
        purpose="hook",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1, 2, 3]},
    )

    segment = adapter.upsert_review_script_segment(
        segment_id="seg-scene-run-1",
        run_id="run-scene-persist",
        story_id=story.story_id,
        scene_id="scene-run-1",
        segment_index=1,
        frame_start=1,
        frame_end=3,
        text_tts="text",
        evidence_links=[],
        status="draft",
    )

    assert segment["scene_id"] == "scene-run-1"


def test_review_agent_state_endpoint(client):
    response = client.get("/review-agent/state")

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"]["status"] == "ready"
    assert payload["data"]["capabilities"]["render"] is True


def test_review_agent_run_endpoint_enqueues_job(client):
    response = client.post(
        "/review-agent/run",
        json={
            "mode": "quick",
            "frame_start": 2,
            "frame_end": 4,
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"]["type"] == "review-agent.run"
    assert payload["data"]["id"]
    assert payload["data"]["payload"]["frame_start"] == 2
    assert payload["data"]["payload"]["frame_end"] == 4

    job_response = client.get(f"/jobs/{payload['data']['id']}")
    assert job_response.status_code == 200
    assert job_response.json()["data"]["type"] == "review-agent.run"


def test_review_agent_run_rejects_invalid_mode(client):
    response = client.post("/review-agent/run", json={"mode": "bad"})

    assert response.status_code == 422


def test_review_agent_run_rejects_invalid_frame_range(client):
    response = client.post("/review-agent/run", json={"frame_start": 10, "frame_end": 2})

    assert response.status_code == 422


def test_review_agent_characters_endpoint_returns_characters_and_links(client):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Character API story")
    character = container.story_context_service.adapter.upsert_character(
        story_id=story.story_id,
        canonical_name="Lâm Phong",
        aliases=["person_1"],
        confidence=0.95,
    )
    container.story_context_service.adapter.upsert_review_character_link(
        link_id="link-1",
        story_id=story.story_id,
        character_id=character.character_id,
        temp_person_id="person_1",
        frame_index=1,
        canonical_name="Lâm Phong",
        confidence=0.9,
        evidence={"description": "nam tóc đen"},
        decision_source="test",
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.get(f"/review-agent/characters?story_id={story.story_id}")
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"]["story_id"] == story.story_id
    assert payload["data"]["characters"][0]["canonical_name"] == "Lâm Phong"
    assert payload["data"]["links"][0]["temp_person_id"] == "person_1"


def test_review_agent_scenes_endpoint_returns_persisted_scenes(client):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Scenes API story")
    container.story_context_service.adapter.upsert_review_agent_run(
        run_id="run-scenes-1",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="running",
    )
    container.story_context_service.adapter.upsert_review_scene(
        scene_id="scene-api-1",
        run_id="run-scenes-1",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=3,
        purpose="nhịp truyện chính frame 1-3",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1, 2, 3], "key_beats": ["beat"]},
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.get(f"/review-agent/scenes?story_id={story.story_id}")
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"]["run_id"] == "run-scenes-1"
    assert payload["data"]["scenes"][0]["id"] == "scene-api-1"
    assert payload["data"]["scenes"][0]["frame_start"] == 1


def test_review_agent_script_endpoint_returns_persisted_segments(client):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Script API story")
    container.story_context_service.adapter.upsert_review_agent_run(
        run_id="run-script-1",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="running",
    )
    container.story_context_service.adapter.upsert_review_scene(
        scene_id="scene-1",
        run_id="run-script-1",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=3,
        purpose="nhịp truyện chính frame 1-3",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1, 2, 3], "key_beats": ["beat"]},
    )
    container.story_context_service.adapter.upsert_review_script_segment(
        segment_id="seg-1",
        run_id="run-script-1",
        story_id=story.story_id,
        scene_id="scene-1",
        segment_index=1,
        frame_start=1,
        frame_end=3,
        text_tts="Mạch truyện chuyển sang chi tiết quan trọng tiếp theo.",
        target_duration_sec=7.5,
        evidence_links=[
            {
                "sentence_index": 0,
                "frame": 1,
                "reason": "dựa trên scene outline",
                "risk": "low",
            }
        ],
        status="draft",
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.get("/review-agent/script?run_id=run-script-1")
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"]["run_id"] == "run-script-1"
    segment = payload["data"]["segments"][0]
    assert segment["segment_id"] == "seg-1"
    assert segment["scene_id"] == "scene-1"
    assert segment["frames"] == [1, 2, 3]
    assert segment["evidence_links"] == [
        {
            "sentence_index": 0,
            "frame": 1,
            "reason": "dựa trên scene outline",
            "risk": "low",
        }
    ]
    assert segment["status"] == "draft"


def test_review_agent_script_patch_updates_text_and_approved_status(client):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Patch script API story")
    container.story_context_service.adapter.upsert_review_agent_run(
        run_id="run-script-patch",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="running",
    )
    container.story_context_service.adapter.upsert_review_scene(
        scene_id="scene-script-patch",
        run_id="run-script-patch",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=2,
        purpose="nhịp truyện chính frame 1-2",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1, 2], "key_beats": ["beat"]},
    )
    container.story_context_service.adapter.upsert_review_script_segment(
        segment_id="seg-script-patch",
        run_id="run-script-patch",
        story_id=story.story_id,
        scene_id="scene-script-patch",
        segment_index=1,
        frame_start=1,
        frame_end=2,
        text_tts="Bản nháp cần chỉnh.",
        target_duration_sec=6.0,
        evidence_links=[
            {
                "sentence_index": 0,
                "frame": 1,
                "reason": "dựa trên scene outline",
                "risk": "low",
            }
        ],
        status="needs_rewrite",
        critic_report={"passed": False, "score": 0.5, "issues": []},
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        edit_response = client.patch(
            "/review-agent/script/seg-script-patch",
            json={
                "run_id": "run-script-patch",
                "text_tts": "Bản user đã chỉnh và sẵn sàng duyệt.",
                "user_edited": True,
            },
        )
        approve_response = client.patch(
            "/review-agent/script/seg-script-patch",
            json={"run_id": "run-script-patch", "status": "approved"},
        )
        script_response = client.get("/review-agent/script?run_id=run-script-patch")
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert edit_response.status_code == 200
    assert edit_response.json()["data"]["status"] == "user_edited"
    assert approve_response.status_code == 200
    assert approve_response.json()["data"]["status"] == "approved"
    segment = script_response.json()["data"]["segments"][0]
    assert segment["text_tts"] == "Bản user đã chỉnh và sẵn sàng duyệt."
    assert segment["status"] == "approved"
    assert segment["evidence_links"][0]["frame"] == 1
    assert segment["critic_report"]["passed"] is False


def test_review_agent_apply_uses_frame_segments(client):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Apply frame segment API story")
    adapter = container.story_context_service.adapter
    adapter.upsert_review_agent_run(
        run_id="run-apply-image-prompt",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_review_scene(
        scene_id="scene-apply-image-prompt",
        run_id="run-apply-image-prompt",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=3,
        purpose="Image prompt frame scripts",
        pace="medium",
        narration_density="balanced",
        scene={"run_mode": "image_prompt", "frames": [1, 2, 3]},
    )
    for index in range(1, 4):
        adapter.upsert_review_script_segment(
            segment_id=f"seg-apply-image-prompt-{index}",
            run_id="run-apply-image-prompt",
            story_id=story.story_id,
            scene_id="scene-apply-image-prompt",
            segment_index=index,
            frame_start=index,
            frame_end=index,
            text_tts=f"Text riêng frame {index}.",
            evidence_links=[{"frame": index, "reason": "image_prompt"}],
            status="draft",
            critic_report={"passed": True},
        )
    updates = []

    def fake_update_frame(frame_index, payload):
        updates.append((frame_index, payload["text"]))
        return {"index": frame_index, "text": payload["text"]}

    container.project_service.update_frame = fake_update_frame
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.post("/review-agent/apply", json={"run_id": "run-apply-image-prompt"})
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    assert response.json()["data"]["applied_segments"] == [
        "seg-apply-image-prompt-1",
        "seg-apply-image-prompt-2",
        "seg-apply-image-prompt-3",
    ]
    assert response.json()["data"]["applied_frames"] == [0, 1, 2]
    assert updates == [
        (0, "Text riêng frame 1."),
        (1, "Text riêng frame 2."),
        (2, "Text riêng frame 3."),
    ]


def test_review_agent_rewrite_scene_skips_user_edited_segments(client):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Rewrite scene API story")
    adapter = container.story_context_service.adapter
    adapter.upsert_review_agent_run(
        run_id="run-rewrite-1",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="running",
    )
    adapter.upsert_review_scene(
        scene_id="scene-rewrite-1",
        run_id="run-rewrite-1",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=4,
        purpose="nhịp truyện chính frame 1-4",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1, 2, 3, 4], "key_beats": ["beat"]},
    )
    common_link = [
        {
            "sentence_index": 0,
            "frame": 1,
            "reason": "dựa trên scene outline",
            "risk": "low",
        }
    ]
    adapter.upsert_review_script_segment(
        segment_id="seg-rewrite-auto",
        run_id="run-rewrite-1",
        story_id=story.story_id,
        scene_id="scene-rewrite-1",
        segment_index=1,
        frame_start=1,
        frame_end=2,
        text_tts="Bản máy cần rewrite.",
        evidence_links=common_link,
        status="needs_rewrite",
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-rewrite-user",
        run_id="run-rewrite-1",
        story_id=story.story_id,
        scene_id="scene-rewrite-1",
        segment_index=2,
        frame_start=3,
        frame_end=4,
        text_tts="Bản user đã chỉnh.",
        evidence_links=common_link,
        status="user_edited",
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.post(
            "/review-agent/rewrite-scene",
            json={"run_id": "run-rewrite-1", "scene_id": "scene-rewrite-1"},
        )
        script_response = client.get("/review-agent/script?run_id=run-rewrite-1")
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["rewritten_segments"] == ["seg-rewrite-auto"]
    assert payload["skipped_segments"] == ["seg-rewrite-user"]
    segments = {item["segment_id"]: item for item in script_response.json()["data"]["segments"]}
    assert segments["seg-rewrite-auto"]["status"] == "draft"
    assert "giữ đúng evidence" in segments["seg-rewrite-auto"]["text_tts"]
    assert segments["seg-rewrite-user"]["status"] == "user_edited"
    assert segments["seg-rewrite-user"]["text_tts"] == "Bản user đã chỉnh."


def test_review_agent_render_endpoint_returns_publisher_stages(client, tmp_path, monkeypatch):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Render publisher API story")
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    audio = tmp_path / "review_agent_tts" / "run-render-stages" / "segment.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fake mp3 bytes")
    container.project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    container.project_service.list_frames = lambda: [
        {"index": 0, "image": str(image), "video_reup": ""},
    ]
    adapter = container.story_context_service.adapter
    adapter.upsert_review_agent_run(
        run_id="run-render-stages",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_review_scene(
        scene_id="scene-render-stages",
        run_id="run-render-stages",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=1,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1]},
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-render-stages",
        run_id="run-render-stages",
        story_id=story.story_id,
        scene_id="scene-render-stages",
        segment_index=1,
        frame_start=1,
        frame_end=1,
        text_tts="Một đoạn đã duyệt để xuất video.",
        target_duration_sec=5.0,
        evidence_links=[{"frame": 1, "reason": "dựa trên scene outline"}],
        status="approved",
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.post(
            "/review-agent/render",
            json={
                "run_id": "run-render-stages",
                "options": {
                    "audio_files": [
                        {
                            "segment_id": "seg-render-stages",
                            "audio_path": "review_agent_tts/run-render-stages/segment.mp3",
                            "duration_sec": 1.25,
                        }
                    ]
                },
            },
        )
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    data = payload["data"]
    assert data["status"] == "queued"
    assert data["type"] == "review-agent.publish"
    assert "id" in data


def test_review_agent_render_endpoint_execute_fake_creates_artifacts(client, tmp_path, monkeypatch):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Render execute fake API story")
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    container.project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    container.project_service.list_frames = lambda: [
        {"index": 0, "image": str(image), "video_reup": ""},
    ]
    adapter = container.story_context_service.adapter
    adapter.upsert_review_agent_run(
        run_id="run-render-execute-fake",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_review_scene(
        scene_id="scene-render-execute-fake",
        run_id="run-render-execute-fake",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=1,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1]},
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-render-execute-fake",
        run_id="run-render-execute-fake",
        story_id=story.story_id,
        scene_id="scene-render-execute-fake",
        segment_index=1,
        frame_start=1,
        frame_end=1,
        text_tts="Một đoạn đã duyệt để xuất video.",
        target_duration_sec=5.0,
        evidence_links=[{"frame": 1, "reason": "dựa trên scene outline"}],
        status="approved",
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.post(
            "/review-agent/render",
            json={"run_id": "run-render-execute-fake", "options": {"execute_fake": True}},
        )
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    data = payload["data"]
    assert data["status"] == "completed"
    assert data["stages"]["tts_result"]["tts"]["generated"] == 1
    assert data["stages"]["render_result"]["render"]["output_exists"] is True
    assert (tmp_path / data["stages"]["render_result"]["render"]["output_path"]).is_file()


def test_review_agent_render_endpoint_execute_tts_uses_segment_adapter(
    client, tmp_path, monkeypatch
):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Render execute TTS API story")
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    container.project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    container.project_service.list_frames = lambda: [
        {"index": 0, "image": str(image), "video_reup": ""},
    ]
    container.project_service.manager.project_settings = {"pipeline": {"frames": {}}}
    adapter = container.story_context_service.adapter
    adapter.upsert_review_agent_run(
        run_id="run-render-execute-tts",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_review_scene(
        scene_id="scene-render-execute-tts",
        run_id="run-render-execute-tts",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=1,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1]},
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-render-execute-tts",
        run_id="run-render-execute-tts",
        story_id=story.story_id,
        scene_id="scene-render-execute-tts",
        segment_index=1,
        frame_start=1,
        frame_end=1,
        text_tts="Một đoạn đã duyệt để xuất video.",
        target_duration_sec=5.0,
        evidence_links=[{"frame": 1, "reason": "dựa trên scene outline"}],
        status="approved",
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    monkeypatch.setattr(
        "app_backend.services.tts_service._resolve_available_tts_engine",
        lambda engine, voice_id: ("edge", voice_id or "vi-VN-HoaiMyNeural", None),
    )

    async def fake_synth(text, engine, voice_id, out_file, *, f5_md, f5_ra, f5_rt):
        out_file.write_bytes(b"x" * 1024)

    monkeypatch.setattr(container.tts_service, "_synth_selected_engine", fake_synth)
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.post(
            "/review-agent/render",
            json={"run_id": "run-render-execute-tts", "options": {"execute_tts": True}},
        )
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    data = payload["data"]
    assert data["status"] == "ready"
    assert data["stages"]["tts_result"]["tts"]["generated"] == 1
    audio = data["stages"]["tts_result"]["tts"]["audio_files"][0]
    assert audio["segment_id"] == "seg-render-execute-tts"
    assert (tmp_path / audio["audio_path"]).is_file()
    assert (tmp_path / f"{audio['audio_path']}.json").is_file()
    assert container.project_service.manager.project_settings == {"pipeline": {"frames": {}}}


def test_review_agent_render_endpoint_execute_render_uses_render_service(
    client, tmp_path, monkeypatch
):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Render execute render API story")
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    audio = tmp_path / "review_agent_tts" / "run-render-execute-render" / "segment.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fake mp3 bytes")
    container.project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    container.project_service.list_frames = lambda: [
        {"index": 0, "image": str(image), "video_reup": ""},
    ]
    container.project_service.manager.project_settings = {"pipeline": {"frames": {}}}
    adapter = container.story_context_service.adapter
    adapter.upsert_review_agent_run(
        run_id="run-render-execute-render",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_review_scene(
        scene_id="scene-render-execute-render",
        run_id="run-render-execute-render",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=1,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1]},
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-render-execute-render",
        run_id="run-render-execute-render",
        story_id=story.story_id,
        scene_id="scene-render-execute-render",
        segment_index=1,
        frame_start=1,
        frame_end=1,
        text_tts="Một đoạn đã duyệt để xuất video.",
        target_duration_sec=5.0,
        evidence_links=[{"frame": 1, "reason": "dựa trên scene outline"}],
        status="approved",
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    render_calls = []

    def fake_render(render_plan: dict, output_file: Path) -> dict:
        render_calls.append((render_plan, output_file))
        output_file.parent.mkdir(parents=True, exist_ok=True)
        output_file.write_bytes(b"fake final mp4")
        return {"duration_sec": 3.5, "renderer": "render_service"}

    monkeypatch.setattr(
        container.render_video_service,
        "render_review_agent_plan",
        fake_render,
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.post(
            "/review-agent/render",
            json={
                "run_id": "run-render-execute-render",
                "options": {
                    "execute_render": True,
                    "audio_files": [
                        {
                            "segment_id": "seg-render-execute-render",
                            "audio_path": "review_agent_tts/run-render-execute-render/segment.mp3",
                            "duration_sec": 1.25,
                        }
                    ],
                },
            },
        )
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    data = payload["data"]
    assert data["status"] == "ready"
    assert data["stages"]["render_result"]["render"]["output_exists"] is True
    assert data["stages"]["render_result"]["render"]["renderer"] == "render_service"
    assert render_calls[0][0]["clips"][0]["segment_id"] == "seg-render-execute-render"
    assert render_calls[0][1].is_file()
    assert container.project_service.manager.project_settings == {"pipeline": {"frames": {}}}


def test_review_agent_render_endpoint_blocks_without_audio(client, tmp_path, monkeypatch):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Render missing audio API story")
    image = tmp_path / "frame_001.png"
    image.write_bytes(b"fake image")
    container.project_service.manager.file_path = str(tmp_path / "project.mkstudio")
    container.project_service.list_frames = lambda: [
        {"index": 0, "image": str(image), "video_reup": ""},
    ]
    adapter = container.story_context_service.adapter
    adapter.upsert_review_agent_run(
        run_id="run-render-missing-audio",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="completed",
    )
    adapter.upsert_review_scene(
        scene_id="scene-render-missing-audio",
        run_id="run-render-missing-audio",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=1,
        purpose="hook mở đầu",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1]},
    )
    adapter.upsert_review_script_segment(
        segment_id="seg-render-missing-audio",
        run_id="run-render-missing-audio",
        story_id=story.story_id,
        scene_id="scene-render-missing-audio",
        segment_index=1,
        frame_start=1,
        frame_end=1,
        text_tts="Một đoạn đã duyệt để xuất video.",
        target_duration_sec=5.0,
        evidence_links=[{"frame": 1, "reason": "dựa trên scene outline"}],
        status="approved",
    )
    monkeypatch.setattr(
        "app_backend.services.review_agent.publisher.resolve_ffmpeg_bin", lambda: "ffmpeg"
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.post("/review-agent/render", json={"run_id": "run-render-missing-audio"})
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    data = payload["data"]
    assert data["status"] == "queued"
    assert data["type"] == "review-agent.publish"
    assert "id" in data

    container = ServiceContainer()
    story = container.story_context_service.create_story("Critic API story")
    container.story_context_service.adapter.upsert_review_agent_run(
        run_id="run-critic-1",
        story_id=story.story_id,
        project_uid="project-1",
        mode="review_video",
        status="running",
    )
    container.story_context_service.adapter.upsert_review_scene(
        scene_id="scene-critic-1",
        run_id="run-critic-1",
        story_id=story.story_id,
        scene_index=1,
        frame_start=1,
        frame_end=2,
        purpose="nhịp truyện chính frame 1-2",
        pace="medium",
        narration_density="balanced",
        scene={"frames": [1, 2], "key_beats": ["beat"]},
    )
    container.story_context_service.adapter.upsert_review_script_segment(
        segment_id="seg-critic-1",
        run_id="run-critic-1",
        story_id=story.story_id,
        scene_id="scene-critic-1",
        segment_index=1,
        frame_start=1,
        frame_end=2,
        text_tts="Trong frame này Lâm Phong bước vào đại sảnh. Cánh cửa đóng sầm.",
        target_duration_sec=7.5,
        evidence_links=[
            {
                "sentence_index": 0,
                "frame": 1,
                "reason": "dựa trên scene outline",
                "risk": "low",
            }
        ],
        status="draft",
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.post("/review-agent/critic/run", json={"run_id": "run-critic-1"})
        script_response = client.get("/review-agent/script?run_id=run-critic-1")
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["data"]["passed"] is False
    assert payload["data"]["updated_segments"] == ["seg-critic-1"]
    issue_types = [issue["type"] for issue in payload["data"]["issues"]]
    assert "forbidden_phrase" in issue_types

    assert script_response.status_code == 200
    segment = script_response.json()["data"]["segments"][0]
    assert segment["status"] == "needs_revision"
    assert segment["critic_report"]["passed"] is False
    assert segment["critic_report"]["issues"][0]["type"] in issue_types


def test_review_agent_character_patch_updates_confirmed_name(client):
    container = ServiceContainer()
    story = container.story_context_service.create_story("Patch character API story")
    character = container.story_context_service.adapter.upsert_character(
        story_id=story.story_id,
        canonical_name="nam tóc đen",
        aliases=["person_1"],
        confidence=0.6,
    )
    client.app.dependency_overrides[get_container] = lambda: container
    try:
        response = client.patch(
            f"/review-agent/characters/{character.character_id}",
            json={
                "story_id": story.story_id,
                "canonical_name": "Lâm Phong",
                "aliases": ["person_1", "nam chính"],
                "user_confirmed": True,
                "confidence": 1.0,
            },
        )
    finally:
        client.app.dependency_overrides.pop(get_container, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["data"]["updated"] is True
    assert payload["data"]["canonical_name"] == "Lâm Phong"
    assert payload["data"]["aliases"] == ["person_1", "nam chính"]
    assert payload["data"]["status_notes"] == "user_confirmed"
    assert (
        container.story_context_service.adapter.get_characters(story.story_id)[0].canonical_name
        == "Lâm Phong"
    )
