"""Stage 0 tests: ChatPort adapters + ChatRouter fallback."""

from __future__ import annotations

import pytest

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage, ChatResult, RateLimited
from app_backend.narration.ai.chat_adapters import CopilotChatAdapter, ProviderChatAdapter
from app_backend.narration.ai.router import AllBackendsFailed, ChatRouter


class _FakeOpenAIClient:
    """Mimics OpenAICompatibleClient.chat_completion -> dict."""

    def __init__(self, text="hello", raise_exc=None):
        self.text = text
        self.raise_exc = raise_exc
        self.calls = []

    def chat_completion(self, messages, model="m", temperature=0.3, max_tokens=100):
        self.calls.append({"model": model, "temperature": temperature, "messages": messages})
        if self.raise_exc:
            raise self.raise_exc
        return {"choices": [{"message": {"role": "assistant", "content": self.text}}],
                "usage": {"total_tokens": 7}}


def test_provider_adapter_normalises_result():
    client = _FakeOpenAIClient(text="xin chào")
    adapter = ProviderChatAdapter(client)
    res = adapter.complete(
        [ChatMessage(role="user", text="hi")],
        profile=CallProfile(call_site="writer", model="gpt-5.4", temperature=0.5),
    )
    assert isinstance(res, ChatResult)
    assert res.text == "xin chào"
    assert res.provider == "provider"
    assert client.calls[0]["model"] == "gpt-5.4"
    assert client.calls[0]["temperature"] == 0.5


def test_copilot_adapter_caps_images_metadata():
    adapter = CopilotChatAdapter(_FakeOpenAIClient())
    assert adapter.supports_images is True
    assert adapter.max_images_per_call == 5


def test_router_uses_primary_backend():
    provider = ProviderChatAdapter(_FakeOpenAIClient(text="from-provider"))
    copilot = CopilotChatAdapter(_FakeOpenAIClient(text="from-copilot"))
    router = ChatRouter(provider=provider, copilot=copilot)
    res = router.complete(
        [ChatMessage(role="user", text="hi")],
        profile=CallProfile(call_site="writer", backend="provider"),
    )
    assert res.text == "from-provider"


def test_router_falls_back_on_rate_limit():
    from app_backend.core.ports.ai_ports import AIProviderError
    rl = AIProviderError("429", error_code="http_429", retryable=True)
    provider = ProviderChatAdapter(_FakeOpenAIClient(raise_exc=rl))
    copilot = CopilotChatAdapter(_FakeOpenAIClient(text="copilot-saved-it"))
    router = ChatRouter(provider=provider, copilot=copilot)
    res = router.complete(
        [ChatMessage(role="user", text="hi")],
        profile=CallProfile(call_site="vision", backend="provider", fallback=["copilot"]),
    )
    assert res.text == "copilot-saved-it"


def test_router_auto_prefers_provider_then_copilot():
    provider = ProviderChatAdapter(_FakeOpenAIClient(text="P"))
    copilot = CopilotChatAdapter(_FakeOpenAIClient(text="C"))
    router = ChatRouter(provider=provider, copilot=copilot)
    res = router.complete([ChatMessage(role="user", text="x")],
                          profile=CallProfile(call_site="summary", backend="auto"))
    assert res.text == "P"


def test_router_raises_when_no_backend():
    router = ChatRouter(provider=None, copilot=None)
    with pytest.raises(AllBackendsFailed):
        router.complete([ChatMessage(role="user", text="x")],
                        profile=CallProfile(call_site="writer", backend="provider"))
