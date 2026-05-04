from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from app_backend.api.deps import get_container
from app_backend.main import create_app


class _DummyJob:
    def __init__(self, job_type: str, payload: dict):
        self.id = "job-1"
        self.type = job_type
        self.status = "queued"
        self.payload = payload

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.type,
            "status": self.status,
            "payload": self.payload,
        }


def test_run_frame_route_forwards_dry_run_flag() -> None:
    captured: dict = {}

    async def enqueue_pipeline_frame(frame_index: int, force: bool, dry_run: bool):
        captured.update(
            {
                "frame_index": frame_index,
                "force": force,
                "dry_run": dry_run,
            }
        )
        return _DummyJob(
            "pipeline.run-frame",
            {"frame_index": frame_index, "force": force, "dry_run": dry_run},
        )

    container = SimpleNamespace(
        job_manager=SimpleNamespace(enqueue_pipeline_frame=enqueue_pipeline_frame),
        pipeline_service=None,
        project_service=None,
    )
    app = create_app()
    app.dependency_overrides[get_container] = lambda: container

    try:
        client = TestClient(app)
        response = client.post(
            "/pipeline/run-frame",
            json={"frame_index": 5, "force": True, "dry_run": True},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert captured == {"frame_index": 5, "force": True, "dry_run": True}
    assert body["data"]["payload"]["dry_run"] is True


def test_run_batch_route_forwards_dry_run_flag() -> None:
    captured: dict = {}

    async def enqueue_pipeline_batch(
        force: bool,
        dry_run: bool,
        start_frame_index: int = 0,
    ):
        captured.update(
            {
                "force": force,
                "dry_run": dry_run,
                "start_frame_index": start_frame_index,
            }
        )
        return _DummyJob(
            "pipeline.run-batch",
            {
                "force": force,
                "dry_run": dry_run,
                "start_frame_index": start_frame_index,
            },
        )

    container = SimpleNamespace(
        job_manager=SimpleNamespace(enqueue_pipeline_batch=enqueue_pipeline_batch),
        pipeline_service=None,
        project_service=None,
    )
    app = create_app()
    app.dependency_overrides[get_container] = lambda: container

    try:
        client = TestClient(app)
        response = client.post(
            "/pipeline/run-batch",
            json={
                "force": False,
                "dry_run": True,
                "start_frame_index": 3,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert captured == {
        "force": False,
        "dry_run": True,
        "start_frame_index": 3,
    }
    assert body["data"]["payload"]["dry_run"] is True


def test_run_batch_route_continue_review_uses_pipeline_start_and_disables_force() -> None:
    captured: dict = {}

    class _Pipeline:
        def validate_ai_runtime_ready(self) -> None:
            captured["preflight"] = True

        def find_continue_review_start_index(self) -> int:
            return 7

    async def enqueue_pipeline_batch(
        force: bool,
        dry_run: bool,
        start_frame_index: int = 0,
    ):
        captured.update(
            {
                "force": force,
                "dry_run": dry_run,
                "start_frame_index": start_frame_index,
            }
        )
        return _DummyJob(
            "pipeline.run-batch",
            {
                "force": force,
                "dry_run": dry_run,
                "start_frame_index": start_frame_index,
            },
        )

    container = SimpleNamespace(
        job_manager=SimpleNamespace(enqueue_pipeline_batch=enqueue_pipeline_batch),
        pipeline_service=_Pipeline(),
        project_service=None,
    )
    app = create_app()
    app.dependency_overrides[get_container] = lambda: container

    try:
        client = TestClient(app)
        response = client.post(
            "/pipeline/run-batch",
            json={
                "force": True,
                "dry_run": False,
                "continue_review": True,
                "start_frame_index": 99,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert captured == {
        "preflight": True,
        "force": False,
        "dry_run": False,
        "start_frame_index": 7,
    }
    assert body["data"]["payload"]["force"] is False
    assert body["data"]["payload"]["start_frame_index"] == 7


def test_run_batch_route_continue_review_returns_400_when_no_incomplete_frame() -> None:
    class _Pipeline:
        def find_continue_review_start_index(self):
            return None

    async def enqueue_pipeline_batch(**_kwargs):
        raise AssertionError("enqueue_pipeline_batch should not be called")

    container = SimpleNamespace(
        job_manager=SimpleNamespace(enqueue_pipeline_batch=enqueue_pipeline_batch),
        pipeline_service=_Pipeline(),
        project_service=None,
    )
    app = create_app()
    app.dependency_overrides[get_container] = lambda: container

    try:
        client = TestClient(app)
        response = client.post(
            "/pipeline/run-batch",
            json={
                "force": True,
                "dry_run": False,
                "continue_review": True,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 400
    body = response.json()
    assert body["ok"] is False
    assert body["data"] is None
    assert (
        body["error"] == "Không có khung nào còn trống chữ để tiếp tục (cần có ảnh và ô chữ trống)."
    )


def test_run_batch_route_rejects_provider_before_enqueueing_job() -> None:
    class _Pipeline:
        def validate_ai_runtime_ready(self) -> None:
            raise ValueError("Provider AI từ chối model/request.")

    async def enqueue_pipeline_batch(**_kwargs):
        raise AssertionError("enqueue_pipeline_batch should not be called")

    container = SimpleNamespace(
        job_manager=SimpleNamespace(enqueue_pipeline_batch=enqueue_pipeline_batch),
        pipeline_service=_Pipeline(),
        project_service=None,
    )
    app = create_app()
    app.dependency_overrides[get_container] = lambda: container

    try:
        client = TestClient(app)
        response = client.post(
            "/pipeline/run-batch",
            json={"force": False, "dry_run": False},
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 400
    body = response.json()
    assert body["ok"] is False
    assert body["data"] is None
    assert body["error"] == "Provider AI từ chối model/request."
