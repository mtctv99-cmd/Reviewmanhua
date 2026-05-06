from __future__ import annotations

from app_backend.services import pipeline_service
from app_backend.services.pipeline_service import AI_PREFLIGHT_TIMEOUT_SEC, PipelineService


def test_validate_ai_runtime_ready_uses_bounded_provider_timeout(monkeypatch):
    captured: dict = {}
    calls: list[dict] = []

    monkeypatch.setattr(
        pipeline_service.Settings,
        "resolve_ai_runtime",
        lambda: {
            "base_url": "https://provider.example/v1",
            "api_key": "test-key",
            "transport_override": "openai_compatible",
            "models": {"narrator": "slow-model", "unified_vision_analyzer": "slow-model"},
        },
    )

    class _Client:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def post_json(self, endpoint, payload):
            captured["endpoint"] = endpoint
            captured["model"] = payload["model"]
            calls.append({"endpoint": endpoint, "payload": payload})
            return {"choices": [{"message": {"content": "MK42"}}]}

    monkeypatch.setattr(pipeline_service, "OpenAICompatibleClient", _Client)

    service = PipelineService(project_service=None)
    service.validate_ai_runtime_ready()

    assert captured["timeout_sec"] == AI_PREFLIGHT_TIMEOUT_SEC
    assert captured["timeout_sec"] == 30
    assert captured["max_retries"] == 1
    assert captured["endpoint"] == "/chat/completions"
    assert captured["model"] == "slow-model"
    assert len(calls) == 2
    assert calls[1]["payload"]["messages"][1]["content"][1]["type"] == "image_url"


def test_validate_ai_runtime_ready_reports_timeout_context(monkeypatch):
    monkeypatch.setattr(
        pipeline_service.Settings,
        "resolve_ai_runtime",
        lambda: {
            "base_url": "http://localhost:20128/v1",
            "api_key": "test-key",
            "transport_override": "openai_compatible",
            "models": {"narrator": "9router", "unified_vision_analyzer": "9router"},
        },
    )

    class _Client:
        def __init__(self, **kwargs):
            pass

        def post_json(self, endpoint, payload):
            raise TimeoutError("Read timed out")

    monkeypatch.setattr(pipeline_service, "OpenAICompatibleClient", _Client)

    try:
        PipelineService(project_service=None).validate_ai_runtime_ready()
    except ValueError as exc:
        message = str(exc)
    else:
        raise AssertionError("expected ValueError")

    assert "Provider AI không phản hồi sau 30 giây" in message
    assert "http://localhost:20128/v1" in message
    assert "9router" in message


def test_validate_ai_runtime_ready_accepts_partial_probe_read(monkeypatch):
    monkeypatch.setattr(
        pipeline_service.Settings,
        "resolve_ai_runtime",
        lambda: {
            "base_url": "https://provider.example/v1",
            "api_key": "test-key",
            "transport_override": "openai_compatible",
            "models": {"narrator": "slow-model", "unified_vision_analyzer": "slow-model"},
        },
    )

    class _Client:
        def __init__(self, **kwargs):
            pass

        def post_json(self, endpoint, payload):
            if payload["max_tokens"] == 8:
                return {"choices": [{"message": {"content": "ok"}}]}
            return {"choices": [{"message": {"content": "MK"}}]}

    monkeypatch.setattr(pipeline_service, "OpenAICompatibleClient", _Client)

    PipelineService(project_service=None).validate_ai_runtime_ready()


def test_validate_ai_runtime_ready_does_not_block_on_empty_vision_probe(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        pipeline_service.Settings,
        "resolve_ai_runtime",
        lambda: {
            "base_url": "https://provider.example/v1",
            "api_key": "test-key",
            "transport_override": "openai_compatible",
            "models": {"narrator": "slow-model", "unified_vision_analyzer": "slow-model"},
        },
    )

    class _Client:
        def __init__(self, **kwargs):
            pass

        def post_json(self, endpoint, payload):
            calls.append({"endpoint": endpoint, "payload": payload})
            if payload["max_tokens"] == 8:
                return {"choices": [{"message": {"content": "ok"}}]}
            return {"choices": [{"message": {"content": ""}}]}

    monkeypatch.setattr(pipeline_service, "OpenAICompatibleClient", _Client)

    PipelineService(project_service=None).validate_ai_runtime_ready()

    assert len(calls) == 2
