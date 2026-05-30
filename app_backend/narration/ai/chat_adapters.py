"""Chat backend adapters wrapping the existing, battle-tested clients.

We deliberately do NOT reimplement transport. These adapters convert the
engine's neutral ChatMessage list into the shape each underlying client
already understands, and normalise the reply into a ChatResult.

- CopilotChatAdapter  -> wraps copilot_engine BuiltinCopilotClient
                         (browser; supports up to 5 image attachments).
- ProviderChatAdapter -> wraps adapters.ai OpenAICompatibleClient
                         (OpenAI / Gemini / Ollama; retry + SSE handled there).
"""

from __future__ import annotations

import base64
import mimetypes
from typing import Any

from app_backend.core.ports.ai_ports import AIProviderError
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import (
    ChatError,
    ChatMessage,
    ChatResult,
    RateLimited,
)

_COPILOT_MAX_IMAGES = 5


def _extract_text(raw: dict) -> str:
    choices = raw.get("choices") if isinstance(raw, dict) else None
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            str(p.get("text") or "")
            for p in content
            if isinstance(p, dict) and p.get("type") == "text"
        ]
        return "\n".join(s for s in parts if s).strip()
    return ""


def _image_part_data_url(path: str) -> dict | None:
    # Callers may already hand us a ``data:`` URL (e.g. VisionTool inlines the
    # image). Pass it through instead of trying to open it as a file path.
    if path.startswith("data:"):
        return {"type": "image_url", "image_url": {"url": path}}
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    mime = mimetypes.guess_type(path)[0] or "image/png"
    b64 = base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}


def _to_openai_messages(messages: list[ChatMessage], *, inline_images: bool) -> list[dict]:
    """Render ChatMessage list into OpenAI chat-completion message dicts.

    When ``inline_images`` is True (provider), images become base64 data
    URLs. When False (Copilot), images are passed as image_url parts
    pointing at the file path; the Copilot engine turns those into real
    uploads.
    """
    out: list[dict] = []
    for m in messages:
        if not m.image_paths:
            out.append({"role": m.role, "content": m.text})
            continue
        content: list[dict] = []
        if m.text:
            content.append({"type": "text", "text": m.text})
        for path in m.image_paths:
            if inline_images:
                part = _image_part_data_url(path)
                if part:
                    content.append(part)
            else:
                content.append({"type": "image_url", "image_url": {"url": path}})
        out.append({"role": m.role, "content": content})
    return out


class ProviderChatAdapter:
    """Wraps OpenAICompatibleClient (OpenAI/Gemini/Ollama)."""

    name = "provider"

    def __init__(self, client: Any) -> None:
        self._client = client

    @property
    def supports_images(self) -> bool:
        return True

    @property
    def max_images_per_call(self) -> int:
        return 16

    def complete(self, messages: list[ChatMessage], *, profile: CallProfile) -> ChatResult:
        payload_messages = _to_openai_messages(messages, inline_images=True)
        try:
            raw = self._client.chat_completion(
                payload_messages,
                model=profile.model or "gpt-4o-mini",
                temperature=profile.temperature,
                max_tokens=profile.max_tokens,
            )
        except AIProviderError as exc:
            if exc.error_code in {"http_429", "copilot_rate_limited"}:
                raise RateLimited(str(exc), backend=self.name, retryable=True) from exc
            raise ChatError(str(exc), backend=self.name, retryable=exc.retryable) from exc
        return ChatResult(
            text=_extract_text(raw),
            raw=raw,
            provider="provider",
            model=profile.model,
            usage=raw.get("usage") if isinstance(raw, dict) else None,
        )


class CopilotChatAdapter:
    """Wraps a BuiltinCopilotClient-like object (browser Copilot)."""

    name = "copilot"

    def __init__(self, client: Any) -> None:
        self._client = client

    @property
    def supports_images(self) -> bool:
        return True

    @property
    def max_images_per_call(self) -> int:
        return _COPILOT_MAX_IMAGES

    def complete(self, messages: list[ChatMessage], *, profile: CallProfile) -> ChatResult:
        payload_messages = _to_openai_messages(messages, inline_images=False)
        try:
            raw = self._client.chat_completion(
                payload_messages,
                model=profile.model or "copilot",
                temperature=profile.temperature,
                max_tokens=profile.max_tokens,
            )
        except AIProviderError as exc:
            if exc.error_code in {"copilot_rate_limited", "copilot_all_rate_limited", "http_429"}:
                raise RateLimited(str(exc), backend=self.name, retryable=True) from exc
            raise ChatError(str(exc), backend=self.name, retryable=exc.retryable) from exc
        return ChatResult(
            text=_extract_text(raw),
            raw=raw,
            provider="copilot",
            model=profile.model or "copilot",
            usage=raw.get("usage") if isinstance(raw, dict) else None,
        )
