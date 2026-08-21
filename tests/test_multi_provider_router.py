import pytest
from app_backend.narration.ai.chat_port import ChatError, ChatMessage, ChatPort, ChatResult, RateLimited
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.router import ChatRouter, AllBackendsFailed


class MockPort(ChatPort):
    def __init__(self, name: str, behavior="ok", response_text="Mock success"):
        self._name = name
        self.behavior = behavior
        self.response_text = response_text
        self.call_count = 0

    @property
    def name(self) -> str:
        return self._name

    def complete(self, messages: list[ChatMessage], *, profile: CallProfile) -> ChatResult:
        self.call_count += 1
        if self.behavior == "rate_limit":
            raise RateLimited(f"Rate limited on {self._name}", backend=self._name)
        elif self.behavior == "503_error":
            raise ChatError(f"HTTP 503 error on {self._name}", backend=self._name)
        elif self.behavior == "fail":
            raise ChatError(f"General failure on {self._name}", backend=self._name)
        return ChatResult(
            text=f"{self.response_text} from {self._name}",
            model=profile.model or "mock-model",
            provider=self._name,
        )


def test_router_multi_provider_fallback():
    # Primary fails with 503, fallback provider succeeds
    primary_port = MockPort("primary_gw", behavior="503_error")
    fallback_port = MockPort("backup_gw", behavior="ok", response_text="Backup answered")

    router = ChatRouter(
        provider=primary_port,
        gw_backup=fallback_port,
    )

    profile = CallProfile(
        call_site="writer",
        backend="provider",
        model="test-model",
        fallback_providers=["gw_backup"],
    )

    messages = [ChatMessage(role="user", text="Hello")]
    res = router.complete(messages, profile=profile)

    assert res.text == "Backup answered from backup_gw"
    assert primary_port.call_count == 1
    assert fallback_port.call_count == 1


def test_router_cooldown_skips_failed_provider_on_next_call():
    primary_port = MockPort("primary_gw", behavior="503_error")
    fallback_port = MockPort("backup_gw", behavior="ok")

    router = ChatRouter(
        provider=primary_port,
        gw_backup=fallback_port,
        cooldown_seconds=60.0,
    )

    profile = CallProfile(
        call_site="writer",
        backend="provider",
        model="test-model",
        fallback_providers=["gw_backup"],
    )

    messages = [ChatMessage(role="user", text="Hello")]
    
    # Call 1: primary fails, falls back to backup
    res1 = router.complete(messages, profile=profile)
    assert res1.text == "Mock success from backup_gw"
    assert primary_port.call_count == 1

    # Call 2: primary is in cooldown, router immediately dispatches to backup without hitting primary
    res2 = router.complete(messages, profile=profile)
    assert res2.text == "Mock success from backup_gw"
    assert primary_port.call_count == 1  # Not called again!
    assert fallback_port.call_count == 2
