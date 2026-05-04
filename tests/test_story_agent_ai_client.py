import logging

from app_backend.adapters.ai.openai_compatible_adapter import AIProviderError
from app_backend.services.story_agent._ai_client import (
    _ai_image_profiles,
    _build_chat_content,
    _chat_json,
    _fallback_candidates,
    _tool_model,
)


def _safe_runtime_int(value, default=0, min_value=0, max_value=9999):
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = int(default)
    return max(min_value, min(max_value, number))


def test_ai_image_profiles_deduplicates_profiles() -> None:
    profiles = _ai_image_profiles(
        {"ai_image_max_side": 768, "ai_image_quality": 68},
        _safe_runtime_int,
    )

    assert profiles == [(768, 68)]


def test_tool_model_and_fallback_candidates() -> None:
    runtime = {
        "models": {"narrator": "model-a", "vision": "model-v"},
        "fallback_model": "model-f",
        "auto_fallback": True,
    }

    assert _tool_model(runtime, "vision") == "model-v"
    assert _fallback_candidates(runtime, "vision") == ["model-f", "model-a"]


def test_build_chat_content_without_images_returns_json_text() -> None:
    result = _build_chat_content(
        {"row": 1, "text": "xin chào"},
        [],
        max_side=1536,
        quality=82,
        logger=logging.getLogger("test.story_agent_ai_client"),
    )

    assert isinstance(result, str)
    assert '"row": 1' in result


def test_chat_json_salvages_truncated_narration_without_retry() -> None:
    class FakeClient:
        def __init__(self):
            self.max_tokens = []

        def post_json(self, _endpoint, payload):
            self.max_tokens.append(payload["max_tokens"])
            return {
                "choices": [
                    {
                        "finish_reason": "max_tokens",
                        "message": {
                            "content": (
                                '{"narration_text": "Main nhà ta bật dậy giữa khói bụi.", '
                                '"composition_mode": "narration_only"'
                            )
                        },
                    }
                ]
            }

    client = FakeClient()

    result = _chat_json(
        runtime={},
        client=client,
        logger=logging.getLogger("test.story_agent_ai_client"),
        safe_runtime_int=_safe_runtime_int,
        tool_name="narrator",
        system="Trả JSON",
        user_payload={"row": 0},
        max_tokens=950,
        model_override="9router",
    )

    assert result["narration_text"] == "Main nhà ta bật dậy giữa khói bụi."
    assert result["_partial_json_salvage"] is True
    assert result["_model"] == "9router"
    assert client.max_tokens == [950]


def test_chat_json_retries_truncated_router_json() -> None:
    class FakeClient:
        def __init__(self):
            self.max_tokens = []

        def post_json(self, _endpoint, payload):
            self.max_tokens.append(payload["max_tokens"])
            if len(self.max_tokens) == 1:
                return {
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {"content": '{"unknown_payload": "thiếu đoạn kết'},
                        }
                    ]
                }
            return {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"visual_reading": "đã đủ", "confidence": 0.9}'},
                    }
                ]
            }

    client = FakeClient()

    result = _chat_json(
        runtime={"json_repair_attempts": 1},
        client=client,
        logger=logging.getLogger("test.story_agent_ai_client"),
        safe_runtime_int=_safe_runtime_int,
        tool_name="narrator",
        system="Trả JSON",
        user_payload={"row": 0},
        max_tokens=900,
        model_override="9router",
    )

    assert result["visual_reading"] == "đã đủ"
    assert result["_model"] == "9router"
    assert client.max_tokens == [900, 1900]


def test_chat_json_raises_provider_error_when_no_model_configured() -> None:
    class FakeClient:
        def post_json(self, _endpoint, payload):
            raise AssertionError("should not be called")

    try:
        _chat_json(
            runtime={},
            client=FakeClient(),
            logger=logging.getLogger("test.story_agent_ai_client"),
            safe_runtime_int=_safe_runtime_int,
            tool_name="narrator",
            system="Trả JSON",
            user_payload={"row": 0},
        )
    except AIProviderError as exc:
        assert exc.error_code == "agent_tool_failed"
        assert "no_model_configured" in str(exc)
    else:
        raise AssertionError("Expected AIProviderError")
