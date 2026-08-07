"""Schema body cho /pipeline/render-full chap nhan profile."""

from fastapi.testclient import TestClient

import app_backend.api.deps as deps
from app_backend.api.schemas.projects import PipelineRenderFullRequest
from app_backend.main import app


def test_render_full_request_accepts_profile_and_legacy_fields():
    req = PipelineRenderFullRequest.model_validate(
        {
            "force_text": True,
            "start_frame_index": 5,
            "profile": {"output": {"resolution": "720p"}},
        }
    )
    assert req.force_text is True
    assert req.start_frame_index == 5
    assert req.profile is not None
    assert req.profile.output.resolution == "720p"


def test_render_full_request_profile_optional():
    req = PipelineRenderFullRequest.model_validate({"force_text": False, "start_frame_index": 0})
    assert req.profile is None


class _StubJob:
    def __init__(self, job_id):
        self.id = job_id

    def to_dict(self):
        return {"id": self.id, "type": "render", "status": "queued", "progress": 0}


class _StubJobManager:
    def __init__(self):
        self.last_render_full_profile = "<unset>"
        self.last_render_full_force_tts = None

    async def enqueue_render_full(
        self, force_text, force_tts=False, start_frame_index=None, profile=None
    ):
        self.last_render_full_profile = profile
        self.last_render_full_force_tts = force_tts
        return _StubJob("job_render_full_1")


class _StubContainer:
    def __init__(self):
        self.job_manager = _StubJobManager()


def _client_with_stub():
    stub = _StubContainer()
    app.dependency_overrides[deps.get_container] = lambda: stub
    return TestClient(app), stub


def _clear_override():
    app.dependency_overrides.pop(deps.get_container, None)


def test_render_full_route_accepts_profile_in_body():
    client, stub = _client_with_stub()
    try:
        response = client.post(
            "/pipeline/render-full",
            json={
                "force_text": True,
                "start_frame_index": 0,
                "profile": {"output": {"resolution": "720p"}},
            },
        )
        assert response.status_code == 200
        assert stub.job_manager.last_render_full_profile is not None
        assert stub.job_manager.last_render_full_profile["output"]["resolution"] == "720p"
    finally:
        _clear_override()


def test_render_full_request_accepts_force_tts():
    req = PipelineRenderFullRequest.model_validate({"force_tts": True})
    assert req.force_tts is True


def test_render_full_route_passes_force_tts_to_job_manager():
    client, stub = _client_with_stub()
    try:
        response = client.post("/pipeline/render-full", json={"force_tts": True})
        assert response.status_code == 200
        assert stub.job_manager.last_render_full_force_tts is True
    finally:
        _clear_override()
