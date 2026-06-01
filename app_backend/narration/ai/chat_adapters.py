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
import logging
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

logger = logging.getLogger("MKStudio.Narration.ChatAdapters")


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

    # Heuristic markers that a model emits hidden ``reasoning_tokens``
    # before its visible output. When any of these appear in the model id
    # we widen ``max_tokens`` so the budget covers thinking *and* writing.
    # Conservative — false positives only cost a slightly larger ceiling
    # (the API still bills only what the model actually produced).
    _REASONING_MARKERS = (
        "gemini-3", "gemini-pro", "gemini-3.1", "gemini-3.5",
        "thinking", "reasoning", "agentic",
        "gpt-5", "o1-", "o3-", "o4-",
    )
    # Floor for known reasoning models — small reasoning floors burn the
    # whole budget on the hidden trace and never reach the writer.
    _REASONING_FLOOR = 4000

    def __init__(self, client: Any, *, default_model: str = "") -> None:
        self._client = client
        # Per-site CallProfile.model can be empty when the user picks
        # "Dùng Model chính" in the AI settings UI. Fall back to this
        # process-wide default before the adapter's last-resort literal,
        # so the runtime main_model actually flows through.
        self._default_model = (default_model or "").strip()

    @property
    def supports_images(self) -> bool:
        return True

    @property
    def max_images_per_call(self) -> int:
        return 16

    @classmethod
    def _is_reasoning_model(cls, model: str) -> bool:
        slug = (model or "").strip().lower()
        if not slug:
            return False
        return any(marker in slug for marker in cls._REASONING_MARKERS)

    @classmethod
    def _resolve_max_tokens(cls, model: str, requested: int) -> int:
        """Bump ``max_tokens`` for reasoning models so the hidden chain
        of thought doesn't eat the whole budget before any visible
        output is emitted. Non-reasoning models pass through unchanged.
        """
        if not cls._is_reasoning_model(model):
            return max(1, int(requested))
        return max(int(requested or 0), cls._REASONING_FLOOR)

    def complete(self, messages: list[ChatMessage], *, profile: CallProfile) -> ChatResult:
        payload_messages = _to_openai_messages(messages, inline_images=True)
        # Model thực sự gọi: ưu tiên model cấu hình cho call_site này; khi
        # trống (UI chọn "Dùng Model chính") mới rơi về main_model. KHÔNG còn
        # silent fallback sang model khác hay literal "gpt-4o-mini" — nếu model
        # này lỗi, ta raise lên ChatRouter để nó fallback theo backend chain
        # (ví dụ sang Copilot) đúng như cấu hình, không âm thầm đổi model.
        chosen_model = (profile.model or "").strip() or self._default_model
        if not chosen_model:
            raise ChatError(
                f"Chưa cấu hình model cho call_site={profile.call_site} "
                "(model cho site này rỗng và main_model cũng trống).",
                backend=self.name,
            )
        effective_max_tokens = self._resolve_max_tokens(chosen_model, profile.max_tokens)
        logger.info(
            "provider_adapter.call call_site=%s model=%r temperature=%s max_tokens=%s",
            profile.call_site, chosen_model, profile.temperature, effective_max_tokens,
        )
        try:
            raw = self._client.chat_completion(
                payload_messages,
                model=chosen_model,
                temperature=profile.temperature,
                max_tokens=effective_max_tokens,
            )
        except AIProviderError as exc:
            if exc.error_code in {"http_429", "copilot_rate_limited"}:
                raise RateLimited(str(exc), backend=self.name, retryable=True) from exc
            raise ChatError(str(exc), backend=self.name, retryable=exc.retryable) from exc
        return ChatResult(
            text=_extract_text(raw),
            raw=raw,
            provider="provider",
            model=chosen_model,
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
