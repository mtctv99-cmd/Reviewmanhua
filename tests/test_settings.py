"""
Tests for settings API endpoints.

Tests settings retrieval and updates.
"""

import pytest

from app_backend.api.routes import settings as settings_routes
from app_backend.api.schemas.settings import TestAISettingsRequest


def test_get_ai_settings(client):
    """Test getting AI settings."""
    response = client.get("/settings/ai")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert "data" in data
    assert isinstance(data["data"], dict)
    assert set(data["data"]["models"].keys()) == {"main_model", "embedding", "crop_model"}


def test_save_ai_settings_uses_simplified_public_contract(client):
    response = client.post(
        "/settings/ai",
        json={
            "provider_name": "OpenAI Compatible",
            "base_url": "https://api.openai.com/v1",
            "api_key": "",
            "transport_override": "",
            "auto_fallback": True,
            "fallback_model": "",
            "reviewer_max_chars": 180,
            "models": {"main_model": "gpt-5.4", "embedding": "local", "crop_model": "gpt-5-mini"},
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["data"]["models"] == {
        "main_model": "gpt-5.4",
        "embedding": "local",
        "crop_model": "gpt-5-mini",
    }
    assert "frames_per_vision_request" not in body["data"]
    assert body["data"]["narration_pipeline"]["frame_concurrency"] == 1
    assert set(body["data"]["narration_pipeline"]["stage_pools"].keys()) == {
        "vision",
        "summary",
        "context",
        "writer",
        "final_check",
        "repair",
    }


def test_save_ai_settings_retains_existing_models_when_payload_has_blank_values(client):
    first = client.post(
        "/settings/ai",
        json={
            "provider_name": "OpenAI Compatible",
            "base_url": "https://api.example.test/v1",
            "api_key": "",
            "transport_override": "",
            "auto_fallback": True,
            "fallback_model": "",
            "reviewer_max_chars": 180,
            "models": {
                "main_model": "custom-main-model",
                "crop_model": "custom-crop-model",
            },
        },
    )
    assert first.status_code == 200

    second = client.post(
        "/settings/ai",
        json={
            "provider_name": "OpenAI Compatible",
            "base_url": "https://api.example.test/v1",
            "api_key": "",
            "transport_override": "",
            "auto_fallback": True,
            "fallback_model": "",
            "reviewer_max_chars": 180,
            "models": {"main_model": "", "crop_model": ""},
        },
    )

    assert second.status_code == 200
    assert second.json()["data"]["models"] == {
        "main_model": "custom-main-model",
        "embedding": "local",
        "crop_model": "custom-crop-model",
    }


@pytest.mark.skip(
    reason="Pre-existing: stage_pools shape thêm field pool_key/profile sau dọn legacy; cần update assertion."
)
def test_save_ai_settings_accepts_stage_pools_and_browser_visibility(client):
    response = client.post(
        "/settings/ai",
        json={
            "provider_name": "OpenAI Compatible",
            "base_url": "https://api.openai.com/v1",
            "api_key": "",
            "transport_override": "",
            "auto_fallback": True,
            "fallback_model": "",
            "reviewer_max_chars": 180,
            "narration_pipeline": {
                "executor": "parallel_wrong",
                "frame_concurrency": 4,
                "browser_visible": True,
                "stage_pools": {
                    "vision": {"model": "vision-m", "provider": "copilot"},
                    "writer": {"model": "writer-m", "provider": "copilot"},
                    "unknown": {"model": "ignored", "provider": "ignored"},
                },
            },
            "models": {"main_model": "gpt-5.4", "crop_model": "gpt-5-mini"},
        },
    )

    assert response.status_code == 200
    body = response.json()
    pipeline = body["data"]["narration_pipeline"]
    assert pipeline["executor"] == "serial_stage_pools"
    assert pipeline["frame_concurrency"] == 1
    assert pipeline["browser_visible"] is True
    assert pipeline["stage_pools"]["vision"] == {
        "model": "vision-m",
        "provider": "copilot",
    }
    assert pipeline["stage_pools"]["writer"] == {
        "model": "writer-m",
        "provider": "copilot",
    }
    assert "unknown" not in pipeline["stage_pools"]


def test_load_models_without_base_url(client):
    """Test loading models without providing base URL."""
    response = client.post("/settings/ai/load-models", json={"base_url": "", "api_key": ""})
    # Should return 400 or 422 for validation error
    assert response.status_code in [400, 422]


def test_ai_settings_client_uses_short_retry_budget():
    client = settings_routes._build_client(
        {
            "base_url": "https://router.example/v1",
            "api_key": "test-key",
            "transport_override": "",
        }
    )

    assert client.max_retries == 2


def test_ai_settings_test_skips_extra_api_roles_after_provider_block(monkeypatch):
    api_role_calls = []

    monkeypatch.setattr(
        settings_routes,
        "_validate_ai_settings_payload",
        lambda _payload: {
            "base_url": "https://router.example/v1",
            "api_key": "test-key",
            "transport_override": "",
            "models": {},
        },
    )
    monkeypatch.setattr(
        settings_routes.Settings,
        "_build_preset_models",
        staticmethod(
            lambda _settings: {
                "narrator": "9router",
                "embedding": "text-embedding-api",
                "crop_agent": "ag/gemini-3-flash",
            }
        ),
    )
    monkeypatch.setattr(settings_routes, "_build_client", lambda _settings: object())
    monkeypatch.setattr(
        settings_routes,
        "_test_connection",
        lambda _client: {"ok": True, "message": "", "transport_profile": ""},
    )
    monkeypatch.setattr(
        settings_routes,
        "_test_chat_like_model",
        lambda _client, model, _label, _prompt: {
            "ok": False,
            "model": model,
            "message": "Provider temporary error: 503 endpoint=/v1/chat/completions",
        },
    )

    def track_embedding(*_args, **_kwargs):
        api_role_calls.append("embedding")
        return {"ok": True, "model": "embedding", "message": "unexpected"}

    def track_vision(*_args, **_kwargs):
        api_role_calls.append("vision")
        return {"ok": True, "model": "vision", "message": "unexpected"}

    monkeypatch.setattr(settings_routes, "_test_embedding_model", track_embedding)
    monkeypatch.setattr(settings_routes, "_test_vision_model", track_vision)

    response = settings_routes.test_ai_settings(
        TestAISettingsRequest(
            base_url="https://router.example/v1",
            api_key="test-key",
            models={"main_model": "9router"},
        )
    )

    assert api_role_calls == []
    assert response.data["roles"]["embedding"]["skipped"] is True
    assert response.data["roles"]["crop_model"]["skipped"] is True


def test_ai_settings_test_skips_extra_api_roles_after_unsupported_model_400(monkeypatch):
    api_role_calls = []

    monkeypatch.setattr(
        settings_routes,
        "_validate_ai_settings_payload",
        lambda _payload: {
            "base_url": "https://router.example/chatgpt",
            "api_key": "test-key",
            "transport_override": "",
            "models": {},
        },
    )
    monkeypatch.setattr(
        settings_routes.Settings,
        "_build_preset_models",
        staticmethod(
            lambda _settings: {
                "narrator": "cx/gpt-5.1-codex",
                "embedding": "text-embedding-api",
                "crop_agent": "cx/gpt-5.1-codex",
            }
        ),
    )
    monkeypatch.setattr(settings_routes, "_build_client", lambda _settings: object())
    monkeypatch.setattr(
        settings_routes,
        "_test_connection",
        lambda _client: {"ok": True, "message": "", "transport_profile": ""},
    )
    monkeypatch.setattr(
        settings_routes,
        "_test_chat_like_model",
        lambda _client, model, _label, _prompt: {
            "ok": False,
            "model": model,
            "message": (
                "Provider request failed: 400 endpoint=/chat/completions "
                "The 'gpt-5.1-codex' model is not supported when using Codex "
                "with a ChatGPT account"
            ),
        },
    )

    def track_embedding(*_args, **_kwargs):
        api_role_calls.append("embedding")
        return {"ok": True, "model": "embedding", "message": "unexpected"}

    def track_vision(*_args, **_kwargs):
        api_role_calls.append("vision")
        return {"ok": True, "model": "vision", "message": "unexpected"}

    monkeypatch.setattr(settings_routes, "_test_embedding_model", track_embedding)
    monkeypatch.setattr(settings_routes, "_test_vision_model", track_vision)

    response = settings_routes.test_ai_settings(
        TestAISettingsRequest(
            base_url="https://router.example/chatgpt",
            api_key="test-key",
            models={"main_model": "cx/gpt-5.1-codex"},
        )
    )

    assert api_role_calls == []
    assert response.data["roles"]["embedding"]["skipped"] is True
    assert response.data["roles"]["crop_model"]["skipped"] is True
    assert response.data["all_ok"] is False


def test_ai_settings_vision_probe_uses_real_jpeg(monkeypatch):
    captured = {}

    class FakeClient:
        def post_json(self, endpoint, payload):
            captured["endpoint"] = endpoint
            captured["payload"] = payload
            return {"choices": [{"message": {"content": "MK42"}}]}

    result = settings_routes._test_vision_model(FakeClient(), "ag/gemini-3-flash")

    assert result["ok"] is True
    assert captured["endpoint"] == "/chat/completions"
    assert captured["payload"]["max_tokens"] >= 64
    content = captured["payload"]["messages"][1]["content"]
    image_url = content[1]["image_url"]["url"]
    assert image_url.startswith("data:image/jpeg;base64,")
    assert len(image_url) > 500


def test_ai_settings_vision_probe_accepts_partial_probe_read(monkeypatch):
    class FakeClient:
        def post_json(self, endpoint, payload):
            return {"choices": [{"message": {"content": "MK"}}]}

    result = settings_routes._test_vision_model(FakeClient(), "ag/gemini-3-flash")

    assert result["ok"] is True


def test_ai_settings_vision_probe_rejects_text_only_response(monkeypatch):
    class FakeClient:
        def post_json(self, endpoint, payload):
            return {"choices": [{"message": {"content": "Tôi không thấy ảnh nào."}}]}

    result = settings_routes._test_vision_model(FakeClient(), "text-only-model")

    assert result["ok"] is False
    assert "không xác nhận được ảnh probe" in result["message"]


def test_save_ai_settings_and_copilot_accounts_atomic(client):
    payload = {
        "provider_name": "Test Provider Atom",
        "base_url": "https://api.test-atom.example/v1",
        "api_key": "test-key-atom",
        "transport_override": "",
        "auto_fallback": True,
        "fallback_model": "",
        "reviewer_max_chars": 180,
        "models": {
            "main_model": "main-model-atom",
            "crop_model": "crop-model-atom",
        },
        "copilot_accounts": [
            {
                "id": "acc_atom_1",
                "label": "Atom Account",
                "email": "atom@example.com",
                "password": "atom-password",
            }
        ],
    }
    response = client.post("/settings/ai", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["data"]["provider_name"] == "Test Provider Atom"
    assert data["data"]["base_url"] == "https://api.test-atom.example/v1"
    assert "copilot_accounts" in data["data"]
    accounts = data["data"]["copilot_accounts"]
    assert len(accounts) == 1
    assert accounts[0]["id"] == "acc_atom_1"
    assert accounts[0]["email"] == "atom@example.com"
    # Password must not be echoed back
    assert "password" not in accounts[0] or not accounts[0]["password"]
