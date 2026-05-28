import asyncio
import base64
import logging
import mimetypes
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Any
from urllib.parse import urlparse

import requests

from app_backend.copilot_engine.browser_service import CopilotBrowserService

logger = logging.getLogger("MKStudio.CopilotEngine")

SUPPORTED_MODELS = {
    "copilot": "default",
}
DEFAULT_MODEL = "copilot"
MAX_TURNS_PER_CHAT = 29
MAX_MESSAGES = 32
MAX_CONTENT_PARTS = 16
MAX_TEXT_CHARS = 60000
MAX_PROMPT_CHARS = 60000
MAX_ATTACHMENTS = 5
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
ATTACHMENT_DOWNLOAD_TIMEOUT_SEC = 30
SUPPORTED_ATTACHMENT_MIME_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/csv": ".csv",
    "application/json": ".json",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
}


@dataclass
class CopilotEngineStatus:
    ready: bool = True
    browser_ready: bool = False
    queue_length: int = 0
    active: bool = False
    turn_count: int = 0
    last_error: str = ""


@dataclass
class CopilotEngine:
    timeout_sec: float = 120.0
    user_data_dir: str | None = None
    headless: bool | None = None
    browser: CopilotBrowserService | None = None
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _sync_lock: RLock = field(default_factory=RLock)
    _active: bool = False
    _turn_count: int = 0
    _last_error: str = ""

    def status(self) -> dict[str, Any]:
        browser = self._browser()
        browser_status = browser.status()
        status = CopilotEngineStatus(
            browser_ready=bool(browser_status.get("browser_ready")),
            active=self._active,
            turn_count=int(browser_status.get("turn_count") or self._turn_count),
            last_error=self._last_error or str(browser_status.get("last_error") or ""),
        )
        data = status.__dict__
        data.update(
            {
                "headless": browser_status.get("headless"),
                "profile_dir": browser_status.get("profile_dir"),
            }
        )
        return data

    def is_healthy(self) -> bool:
        if self._last_error:
            return False
        try:
            bs = self._browser()
            if bs._last_error:
                return False
            return True
        except Exception:
            return False

    def is_browser_ready(self) -> bool:
        try:
            return self._browser().ready
        except Exception:
            return False

    async def complete_chat(self, request: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            return await asyncio.to_thread(self.complete_chat_sync, request)

    def complete_chat_sync(self, request: dict[str, Any]) -> dict[str, Any]:
        with self._sync_lock:
            self._active = True
            try:
                model = str(request.get("model") or DEFAULT_MODEL).strip() or DEFAULT_MODEL
                if model not in SUPPORTED_MODELS:
                    raise ValueError(f"Copilot model không hỗ trợ: {model}")
                prepared = prepare_messages_for_copilot(request.get("messages") or [])
                prompt = prepared["prompt"]
                attachment_paths = prepared["attachment_paths"]
                if not prompt.strip():
                    raise ValueError("Copilot request không có nội dung messages.")
                try:
                    content = self._sync_send_to_copilot(
                        prompt,
                        model,
                        attachment_paths=attachment_paths,
                    )
                finally:
                    _cleanup_temp_attachments(attachment_paths)
                self._turn_count += 1
                if self._turn_count >= MAX_TURNS_PER_CHAT:
                    self._turn_count = 0
                self._last_error = ""
                return build_chat_completion_response(model=model, content=content)
            except Exception as exc:
                self._last_error = str(exc)
                raise
            finally:
                self._active = False

    def _sync_send_to_copilot(
        self,
        prompt: str,
        model: str,
        *,
        attachment_paths: list[str] | None = None,
    ) -> str:
        return self._browser().ask(
            prompt,
            model=model,
            timeout_sec=int(self.timeout_sec),
            attachment_paths=attachment_paths or [],
        )

    def _browser(self) -> CopilotBrowserService:
        if self.browser is None:
            self.browser = CopilotBrowserService(
                chat_timeout_sec=int(self.timeout_sec),
                user_data_dir=self.user_data_dir,
                headless=self.headless,
            )
        return self.browser


def compose_messages_prompt(messages: list[dict[str, Any]]) -> str:
    return str(prepare_messages_for_copilot(messages)["prompt"])


def prepare_messages_for_copilot(messages: list[dict[str, Any]]) -> dict[str, Any]:
    if len(messages) > MAX_MESSAGES:
        raise ValueError(f"Copilot request vượt quá {MAX_MESSAGES} messages.")
    # DEBUG: trace what shape we actually receive at runtime so we can
    # distinguish "vision pool sent text-only string" from "engine ate the
    # image_url part". Logged at INFO with truncated content.
    try:
        _shape = []
        for _m in messages or []:
            if not isinstance(_m, dict):
                _shape.append(f"<{type(_m).__name__}>")
                continue
            _c = _m.get("content")
            if isinstance(_c, str):
                _shape.append(f"{_m.get('role')}=str:{len(_c)}")
            elif isinstance(_c, list):
                _types = [
                    p.get("type") if isinstance(p, dict) else type(p).__name__
                    for p in _c
                ]
                _shape.append(f"{_m.get('role')}=list{_types}")
            else:
                _shape.append(f"{_m.get('role')}={type(_c).__name__}")
        logger.info("copilot.prepare_messages.shape %s", _shape)
    except Exception:
        pass
    system_parts: list[str] = []
    conversation_parts: list[str] = []
    current_parts: list[str] = []
    attachment_paths: list[str] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "user").strip() or "user"
        before_attachments = len(attachment_paths)
        try:
            parsed = _content_to_text_and_attachments(message.get("content"), attachment_paths)
        except Exception as exc:
            logger.warning(
                "copilot.prepare_messages.attachment_failed role=%s error=%s",
                role,
                str(exc),
            )
            raise
        if len(attachment_paths) > MAX_ATTACHMENTS:
            raise ValueError(f"Copilot request vượt quá {MAX_ATTACHMENTS} file đính kèm.")
        text = parsed.strip()
        if not text and len(attachment_paths) > before_attachments:
            text = "File đính kèm."
        if not text:
            continue
        if role == "system":
            system_parts.append(text)
        elif role == "user":
            current_parts.append(text)
        else:
            conversation_parts.append(f"[{role}]\n{text}")

    sections: list[str] = []
    if system_parts:
        sections.append("System instructions:\n" + "\n\n".join(system_parts))
    if conversation_parts:
        sections.append("Conversation/context:\n" + "\n\n".join(conversation_parts))
    if current_parts:
        sections.append("Current request:\n" + "\n\n".join(current_parts))
    prompt = "\n\n".join(sections)
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"Copilot prompt vượt quá {MAX_PROMPT_CHARS} ký tự.")
    return {"prompt": prompt, "attachment_paths": attachment_paths}


def _content_to_text(content: Any) -> str:
    attachment_paths: list[str] = []
    try:
        return _content_to_text_and_attachments(content, attachment_paths)
    finally:
        _cleanup_temp_attachments(attachment_paths)


def _content_to_text_and_attachments(content: Any, attachment_paths: list[str]) -> str:
    if isinstance(content, str):
        text = content.strip()
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError(f"Copilot message vượt quá {MAX_TEXT_CHARS} ký tự.")
        return text
    if isinstance(content, list):
        if len(content) > MAX_CONTENT_PARTS:
            raise ValueError(f"Copilot message vượt quá {MAX_CONTENT_PARTS} content parts.")
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type")
            if item_type == "text":
                text = str(item.get("text") or "").strip()
                if len(text) > MAX_TEXT_CHARS:
                    raise ValueError(f"Copilot content part vượt quá {MAX_TEXT_CHARS} ký tự.")
                if text:
                    parts.append(text)
            elif item_type == "image_url":
                attachment_paths.append(_attachment_url_to_path(item.get("image_url")))
            elif item_type in {"file", "file_url", "input_file"}:
                attachment_paths.append(
                    _attachment_url_to_path(item.get("file") or item.get("file_url") or item)
                )
        return "\n".join(parts).strip()
    return ""


def _attachment_url_to_path(value: Any) -> str:
    if isinstance(value, dict):
        value = (
            value.get("url") or value.get("path") or value.get("file_url") or value.get("file_path")
        )
    raw_url = str(value or "").strip()
    if not raw_url:
        raise ValueError("Copilot file đính kèm rỗng.")
    if raw_url.startswith("data:"):
        return _data_url_to_temp_attachment(raw_url)
    if raw_url.startswith("file://"):
        path = Path(urlparse(raw_url).path)
        if not path.exists():
            raise ValueError("Copilot file đính kèm không tồn tại.")
        _validate_existing_attachment(path)
        return str(path)
    if raw_url.startswith("http://") or raw_url.startswith("https://"):
        return _download_attachment_to_temp_file(raw_url)
    path = Path(raw_url)
    if path.exists():
        _validate_existing_attachment(path)
        return str(path)
    raise ValueError("Copilot chỉ hỗ trợ file đính kèm dạng data URL, file path hoặc HTTP(S).")


def _data_url_to_temp_attachment(data_url: str) -> str:
    header, sep, encoded = data_url.partition(",")
    if not sep or ";base64" not in header:
        raise ValueError("Copilot data URL file đính kèm không hợp lệ.")
    mime_type = header[5:].split(";", 1)[0].lower()
    suffix = SUPPORTED_ATTACHMENT_MIME_TYPES.get(mime_type)
    if not suffix:
        raise ValueError(f"Copilot không hỗ trợ định dạng file {mime_type}.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise ValueError("Copilot data URL file đính kèm không decode được.") from exc
    return _write_temp_attachment(data, suffix)


def _download_attachment_to_temp_file(url: str) -> str:
    response = requests.get(url, timeout=ATTACHMENT_DOWNLOAD_TIMEOUT_SEC)
    response.raise_for_status()
    content_type = str(response.headers.get("content-type") or "").split(";", 1)[0].lower()
    suffix = SUPPORTED_ATTACHMENT_MIME_TYPES.get(content_type)
    if not suffix:
        guessed = mimetypes.guess_type(urlparse(url).path)[0] or ""
        suffix = SUPPORTED_ATTACHMENT_MIME_TYPES.get(guessed.lower())
    if not suffix:
        raise ValueError("Copilot không nhận diện được định dạng file tải về.")
    return _write_temp_attachment(response.content, suffix)


def _validate_existing_attachment(path: Path) -> None:
    if not path.is_file():
        raise ValueError("Copilot file đính kèm không hợp lệ.")
    if path.stat().st_size > MAX_ATTACHMENT_BYTES:
        raise ValueError(f"Copilot file đính kèm vượt quá {MAX_ATTACHMENT_BYTES} bytes.")


def _write_temp_attachment(data: bytes, suffix: str) -> str:
    if not data:
        raise ValueError("Copilot file đính kèm rỗng.")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise ValueError(f"Copilot file đính kèm vượt quá {MAX_ATTACHMENT_BYTES} bytes.")
    temp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix, prefix="mk-copilot-")
    try:
        temp.write(data)
        return temp.name
    finally:
        temp.close()


def _cleanup_temp_attachments(attachment_paths: list[str]) -> None:
    for path in attachment_paths:
        name = Path(path).name
        if not name.startswith("mk-copilot-"):
            continue
        try:
            Path(path).unlink(missing_ok=True)
        except Exception:
            pass


def build_models_response() -> dict[str, Any]:
    return {
        "object": "list",
        "data": [
            {"id": model_id, "object": "model", "owned_by": "mk-studio"}
            for model_id in SUPPORTED_MODELS
        ],
    }


def build_chat_completion_response(model: str, content: str) -> dict[str, Any]:
    now = int(time.time())
    return {
        "id": f"chatcmpl-mk-copilot-{now}",
        "object": "chat.completion",
        "created": now,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }
