"""ChatPort — unified LLM interface for the narration engine.

Both the browser Copilot client and the OpenAI-compatible provider client
are wrapped behind this single Protocol so the agent picks a backend
per-call via a CallProfile, instead of being hard-wired to one client.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass(slots=True)
class ChatMessage:
    """One chat turn. ``image_paths`` carries on-disk image files that the
    backend uploads as real attachments (Copilot) or encodes as data URLs
    (provider). Keep <= ChatPort.max_images_per_call images per message."""

    role: str  # "system" | "user" | "assistant"
    text: str = ""
    image_paths: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ChatResult:
    """Normalised completion result, backend-agnostic."""

    text: str
    raw: dict | None = None
    provider: str = ""
    model: str = ""
    usage: dict | None = None


class ChatError(Exception):
    """Base error for chat backends."""

    def __init__(self, message: str, *, backend: str = "", retryable: bool = False):
        super().__init__(message)
        self.backend = backend
        self.retryable = retryable


class RateLimited(ChatError):
    """Backend signalled a rate limit; router should fall back / retry."""


@runtime_checkable
class ChatPort(Protocol):
    """Minimal contract every chat backend implements."""

    name: str

    def complete(self, messages: list[ChatMessage], *, profile: "CallProfile") -> ChatResult:
        ...

    @property
    def supports_images(self) -> bool:
        ...

    @property
    def max_images_per_call(self) -> int:
        ...


# Re-export to avoid a circular import at type-check time; CallProfile lives
# in call_profile.py and is imported lazily by adapters/router.
from app_backend.narration.ai.call_profile import CallProfile  # noqa: E402,F401
