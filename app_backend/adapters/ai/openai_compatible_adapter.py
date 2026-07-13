from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import asdict, is_dataclass
from typing import Any
from urllib.parse import urlparse

import requests

from app_backend.core.ports.ai_models import (
    CaptionPacket,
    CharacterEvidence,
    EvidencePacket,
    SummaryInput,
    SummaryOutput,
    TextBlock,
    VisionInput,
    VisionOutput,
)
from app_backend.core.ports.ai_ports import (
    AIProviderError,
    AIResultMeta,
    AIUsage,
    EmbeddingModelPort,
    SummaryModelPort,
    VisionModelPort,
)

LOGGER = logging.getLogger("MKStudio.OpenAICompatible")


def _format_context_hint_for_prompt(hint_text: str) -> str:
    hint = str(hint_text or "").strip()
    if not hint:
        return ""
    try:
        parsed = json.loads(hint)
    except Exception:
        return hint
    return f"```json\n{json.dumps(parsed, ensure_ascii=False, indent=2)}\n```"


TRANSPORT_PROFILE_AUTO = "auto"
TRANSPORT_PROFILE_OPENAI = "openai_compatible"
TRANSPORT_PROFILE_GEMINI = "gemini_native"
TRANSPORT_PROFILE_OLLAMA = "ollama"
SUPPORTED_TRANSPORT_PROFILES = {
    TRANSPORT_PROFILE_AUTO,
    TRANSPORT_PROFILE_OPENAI,
    TRANSPORT_PROFILE_GEMINI,
    TRANSPORT_PROFILE_OLLAMA,
}
TRANSPORT_PROFILE_LABELS = {
    TRANSPORT_PROFILE_AUTO: "Tự nhận diện",
    TRANSPORT_PROFILE_OPENAI: "OpenAI-compatible",
    TRANSPORT_PROFILE_GEMINI: "Google Gemini",
    TRANSPORT_PROFILE_OLLAMA: "Ollama",
}


def normalize_transport_profile(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if not raw or raw in {"auto", "detect"}:
        return TRANSPORT_PROFILE_AUTO
    aliases = {
        "openai": TRANSPORT_PROFILE_OPENAI,
        "openai_compatible": TRANSPORT_PROFILE_OPENAI,
        "router": TRANSPORT_PROFILE_OPENAI,
        "generic_router": TRANSPORT_PROFILE_OPENAI,
        "gemini": TRANSPORT_PROFILE_GEMINI,
        "gemini_native": TRANSPORT_PROFILE_GEMINI,
        "google": TRANSPORT_PROFILE_GEMINI,
        "google_gemini": TRANSPORT_PROFILE_GEMINI,
        "ollama": TRANSPORT_PROFILE_OLLAMA,
    }
    mapped = aliases.get(raw, raw)
    return mapped if mapped in SUPPORTED_TRANSPORT_PROFILES else TRANSPORT_PROFILE_AUTO


def transport_profile_label(value: Any) -> str:
    normalized = normalize_transport_profile(value)
    return TRANSPORT_PROFILE_LABELS.get(normalized, "Tự nhận diện")


def infer_transport_profile(base_url: str) -> str:
    try:
        parsed = urlparse(str(base_url or "").strip())
    except Exception:
        return TRANSPORT_PROFILE_OPENAI
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").lower()
    joined = f"{host}{path}"
    if "/openai" in path:
        return TRANSPORT_PROFILE_OPENAI
    if (
        "generativelanguage.googleapis.com" in joined
        or "googleapis.com" in joined
        or "gemini" in joined
    ):
        return TRANSPORT_PROFILE_GEMINI
    if (
        "ollama" in joined
        or ":11434" in host
        or host.startswith("localhost:11434")
        or host.startswith("127.0.0.1:11434")
    ):
        return TRANSPORT_PROFILE_OLLAMA
    return TRANSPORT_PROFILE_OPENAI


def _dedupe_keep_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in values:
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


def _strip_model_prefix(value: str) -> str:
    text = str(value or "").strip()
    if text.startswith("models/"):
        return text.split("/", 1)[1].strip()
    if text.startswith("ag/"):
        return text.split("/", 1)[1].strip()
    return text


def _extract_data_url_parts(url: str) -> tuple[str, str] | None:
    raw = str(url or "").strip()
    match = re.match(r"^data:([^;]+);base64,(.+)$", raw, re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    return match.group(1).strip() or "image/png", match.group(2).strip()


def _message_content_to_plain_text(content: Any) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        chunks: list[str] = []
        for item in content:
            if isinstance(item, str):
                text = item.strip()
                if text:
                    chunks.append(text)
                continue
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "").strip().lower()
            if item_type == "text":
                text = str(item.get("text") or "").strip()
                if text:
                    chunks.append(text)
        return "\n".join(chunks).strip()
    if isinstance(content, dict):
        text = str(content.get("text") or content.get("content") or "").strip()
        return text
    return ""


def _is_json_object_response_format(value: Any) -> bool:
    return isinstance(value, dict) and str(value.get("type") or "").strip().lower() == "json_object"


def _messages_contain_json_word(messages: Any) -> bool:
    if not isinstance(messages, list):
        return False
    chunks: list[str] = []
    for item in messages:
        if not isinstance(item, dict):
            continue
        text = _message_content_to_plain_text(item.get("content"))
        if text:
            chunks.append(text)
    return bool(re.search(r"\bjson\b", "\n".join(chunks), re.IGNORECASE))


def _ensure_json_mode_message_hint(payload: dict[str, Any]) -> dict[str, Any]:
    if not _is_json_object_response_format(payload.get("response_format")):
        return payload
    messages = payload.get("messages")
    if not isinstance(messages, list) or _messages_contain_json_word(messages):
        return payload

    hint = "Return only a valid JSON object. Do not include markdown or extra text."
    updated_messages = [dict(item) if isinstance(item, dict) else item for item in messages]
    for item in updated_messages:
        if not isinstance(item, dict):
            continue
        if str(item.get("role") or "").strip().lower() != "system":
            continue
        content = item.get("content")
        if isinstance(content, str):
            item["content"] = f"{content.rstrip()}\n\n{hint}"
            payload["messages"] = updated_messages
            return payload

    payload["messages"] = [{"role": "system", "content": hint}, *updated_messages]
    return payload


def _message_content_to_ollama_payload(content: Any) -> tuple[str, list[str]]:
    if isinstance(content, str):
        return content.strip(), []
    text_chunks: list[str] = []
    images: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, str):
                text = item.strip()
                if text:
                    text_chunks.append(text)
                continue
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "").strip().lower()
            if item_type == "text":
                text = str(item.get("text") or "").strip()
                if text:
                    text_chunks.append(text)
                continue
            if item_type != "image_url":
                continue
            image_url = item.get("image_url")
            if isinstance(image_url, dict):
                image_url = image_url.get("url")
            parts = _extract_data_url_parts(str(image_url or ""))
            if parts is not None:
                images.append(parts[1])
    return "\n".join(text_chunks).strip(), images


def _messages_to_ollama_messages(messages: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(messages, list):
        return out
    for item in messages:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user").strip() or "user"
        content_text, images = _message_content_to_ollama_payload(item.get("content"))
        msg: dict[str, Any] = {"role": role, "content": content_text}
        if images:
            msg["images"] = images
        out.append(msg)
    return out


def _messages_to_gemini_payload(
    messages: Any,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    system_texts: list[str] = []
    contents: list[dict[str, Any]] = []
    if not isinstance(messages, list):
        return None, contents
    for item in messages:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user").strip().lower() or "user"
        content = item.get("content")
        parts: list[dict[str, Any]] = []
        if isinstance(content, str):
            text = content.strip()
            if text:
                parts.append({"text": text})
        elif isinstance(content, list):
            for block in content:
                if isinstance(block, str):
                    text = block.strip()
                    if text:
                        parts.append({"text": text})
                    continue
                if not isinstance(block, dict):
                    continue
                block_type = str(block.get("type") or "").strip().lower()
                if block_type == "text":
                    text = str(block.get("text") or "").strip()
                    if text:
                        parts.append({"text": text})
                    continue
                if block_type != "image_url":
                    continue
                image_url = block.get("image_url")
                if isinstance(image_url, dict):
                    image_url = image_url.get("url")
                data_parts = _extract_data_url_parts(str(image_url or ""))
                if data_parts is not None:
                    parts.append(
                        {
                            "inlineData": {
                                "mimeType": data_parts[0],
                                "data": data_parts[1],
                            }
                        }
                    )
                    continue
                if str(image_url or "").strip():
                    parts.append({"fileData": {"mimeType": "image/*", "fileUri": str(image_url)}})
        if not parts:
            continue
        if role == "system":
            for part in parts:
                text = str(part.get("text") or "").strip()
                if text:
                    system_texts.append(text)
            continue
        gemini_role = "model" if role == "assistant" else "user"
        contents.append({"role": gemini_role, "parts": parts})
    system_instruction = None
    if system_texts:
        system_instruction = {"parts": [{"text": "\n\n".join(system_texts).strip()}]}
    return system_instruction, contents


VISION_SCHEMA_HINT = {
    "characters": ["..."],
    "characters_visible": [
        {
            "local_ref": "char_a",
            "gender_guess": "male/female/unknown",
            "age_band": "child/teen/adult/elder/unknown",
            "appearance": ["ao_den", "toc_trang"],
            "role_hint": "...",
            "position": "left/right/center",
            "confidence": 0.0,
        }
    ],
    "actions": ["..."],
    "scene": "...",
    "ocr_text": "...",
    "speech_and_narration": "...",
    "text_blocks": [
        {
            "block_id": "t1",
            "block_type": "speech_bubble",
            "raw_text": "...",
            "translated_text": "...",
            "source_lang": "zh/vi/ja/ko/unknown",
            "is_story_text": True,
            "confidence": 0.0,
            "name_candidates": ["..."],
        }
    ],
    "detailed_scene_events": "...",
    "caption": "<mô tả tùy chọn>. <văn bản trích xuất> — có thể chỉ trích khi thoại/hộp kể đã đủ",
    "reasoning_short": "...",
    "needs_human_review": False,
    "emotion": "...",
    "objects": ["..."],
    "confidence": 0.0,
    "uncertainty_notes": "...",
}


SUMMARY_SCHEMA_HINT = {
    "speaker_anchor": "...",
    "continuity_line": "...",
    "core_message_vi": "...",
    "speech_type": "quote/thought/reaction/silence",
    "carry_name_next": "...",
    "tone_hint": "...",
    "emotion": "...",
    "caption": "...",
    "reasoning_short": "...",
    "needs_human_review": False,
}


_SUMMARY_SPEECH_TYPES = {"quote", "thought", "reaction", "silence"}
_SUMMARY_NOISE_TOKEN_PATTERN = re.compile(
    r"\b(?:hihi|hi hi|haha|ha ha|hehe|he he|ừm+|ưm+|hưm+|ờm+|a\.{1,}|ah\.{1,}|ơ\.{1,}|ờ\.{1,})\b",
    re.IGNORECASE,
)


def _text_lang_hint(text: str) -> str:
    value = str(text or "")
    if re.search(r"[\u4e00-\u9fff]", value):
        return "zh"
    if re.search(r"[\u3040-\u30ff]", value):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", value):
        return "ko"
    if re.search(r"[A-Za-z]", value):
        return "latin"
    return "unknown"


def _safe_summary_speech_type(value: Any) -> str:
    raw = _normalize_spaces(str(value or "")).lower()
    if raw in _SUMMARY_SPEECH_TYPES:
        return raw
    return "reaction"


def _strip_summary_noise(text: Any) -> str:
    value = _normalize_spaces(str(text or ""))
    if not value:
        return ""
    value = _SUMMARY_NOISE_TOKEN_PATTERN.sub(" ", value)
    value = re.sub(r"\s{2,}", " ", value).strip(" ,.;:-")
    return _normalize_spaces(value)


def _limit_summary_words(text: Any, max_words: int) -> str:
    value = _normalize_spaces(str(text or ""))
    if not value:
        return ""
    words = [item for item in value.split(" ") if item]
    if len(words) <= max(1, max_words):
        return value
    return " ".join(words[: max(1, max_words)]).strip(" ,.;:-")


class OpenAICompatibleClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        transport_profile: str = TRANSPORT_PROFILE_AUTO,
        timeout_sec: int = 300,  # 5 minutes for batch processing
        max_retries: int = 5,
        backoff_sec: float = 1.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.transport_profile = normalize_transport_profile(transport_profile)
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries
        self.backoff_sec = backoff_sec
        self._last_transport_profile = normalize_transport_profile(transport_profile)
        if self._last_transport_profile == TRANSPORT_PROFILE_AUTO:
            self._last_transport_profile = infer_transport_profile(self.base_url)
        self._last_probe_message = ""

    def _base_has_v1_prefix(self) -> bool:
        try:
            parsed = urlparse(self.base_url)
            path = (parsed.path or "").rstrip("/")
            return path.endswith("/v1")
        except Exception:
            return False

    def _transport_candidates(self) -> list[str]:
        if self.transport_profile != TRANSPORT_PROFILE_AUTO:
            return [self.transport_profile]
        # Production safety: a configured base URL belongs to one API family. Trying
        # Gemini/Ollama after an OpenAI-compatible provider error turns real 429/404
        # failures into misleading HTML/invalid_json cascades.
        return [infer_transport_profile(self.base_url)]

    def get_effective_transport_profile(self) -> str:
        return self._last_transport_profile or infer_transport_profile(self.base_url)

    def get_effective_transport_label(self) -> str:
        return transport_profile_label(self.get_effective_transport_profile())

    def get_last_probe_message(self) -> str:
        return self._last_probe_message

    def _set_transport_state(self, profile: str, message: str = "") -> None:
        self._last_transport_profile = normalize_transport_profile(profile)
        if self._last_transport_profile == TRANSPORT_PROFILE_AUTO:
            self._last_transport_profile = infer_transport_profile(self.base_url)
        if message:
            self._last_probe_message = message

    def _endpoint_candidates(self, endpoint: str, profile: str | None = None) -> list[str]:
        endpoint = endpoint or ""
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"

        normalized_profile = normalize_transport_profile(profile or self.transport_profile)
        if normalized_profile == TRANSPORT_PROFILE_AUTO:
            normalized_profile = infer_transport_profile(self.base_url)

        if normalized_profile == TRANSPORT_PROFILE_OLLAMA:
            if endpoint.endswith("/models"):
                return _dedupe_keep_order(["/api/tags", "/v1/models", "/models"])
            if "chat/completions" in endpoint:
                return _dedupe_keep_order(
                    ["/api/chat", "/v1/chat/completions", "/chat/completions"]
                )
            return [endpoint]

        if normalized_profile == TRANSPORT_PROFILE_GEMINI:
            if endpoint.endswith("/models"):
                parsed = urlparse(self.base_url)
                path = (parsed.path or "").rstrip("/")
                candidates = ["/v1beta/models", "/v1/models", "/models"]
                if path.endswith("/v1beta") or path.endswith("/v1"):
                    candidates.insert(0, "/models")
                return _dedupe_keep_order(candidates)
            return [endpoint]

        base_has_v1 = self._base_has_v1_prefix()
        candidates: list[str] = []

        # Prefer canonical OpenAI-style /v1 routes when base_url is root
        # (e.g. http://127.0.0.1:8317).
        # If base_url already contains /v1, avoid duplicated /v1/v1 paths.
        if endpoint.startswith("/v1/"):
            if base_has_v1:
                candidates.extend([endpoint[3:]])
            else:
                candidates.extend([endpoint, endpoint[3:]])
        else:
            if base_has_v1:
                candidates.extend([endpoint])
            else:
                candidates.extend([f"/v1{endpoint}", endpoint])

        # Dedupe while preserving order.
        seen: set[str] = set()
        ordered: list[str] = []
        for item in candidates:
            if item not in seen:
                seen.add(item)
                ordered.append(item)
        return ordered

    def _headers(
        self,
        profile: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, str]:
        normalized_profile = normalize_transport_profile(profile or self.transport_profile)
        if normalized_profile == TRANSPORT_PROFILE_AUTO:
            normalized_profile = infer_transport_profile(self.base_url)
        headers = {"Content-Type": "application/json"}
        key = str(self.api_key or "").strip()
        if key:
            if normalized_profile == TRANSPORT_PROFILE_GEMINI:
                headers["x-goog-api-key"] = key
            else:
                headers["Authorization"] = f"Bearer {key}"
        if extra_headers:
            headers.update({k: v for k, v in extra_headers.items() if str(v or "").strip()})
        return headers

    @staticmethod
    def _stage_pool_headers(stage_pool: Any) -> dict[str, str]:
        if not isinstance(stage_pool, dict):
            return {}
        stage = str(stage_pool.get("stage") or "").strip()
        pool_key = str(stage_pool.get("pool_key") or stage).strip()
        provider = str(stage_pool.get("provider") or "").strip()
        browser_visible = bool(stage_pool.get("browser_visible"))
        headers = {
            "X-MK-Studio-Stage": stage,
            "X-MK-Studio-Pool-Key": pool_key,
            "X-MK-Studio-Browser-Visible": "1" if browser_visible else "0",
        }
        if provider:
            headers["X-MK-Studio-Stage-Provider"] = provider
        return headers

    def _request_json_with_variants(
        self,
        *,
        method: str,
        endpoint_variants: list[str],
        payload: dict[str, Any] | None = None,
        profile: str,
        model_name: str = "",
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        LOGGER.info(
            "provider_%s_json:start profile=%s endpoints=%s model=%s",
            method.lower(),
            profile,
            endpoint_variants,
            model_name or "<none>",
        )
        for attempt in range(1, self.max_retries + 1):
            should_retry = False
            for endpoint_variant in endpoint_variants:
                url = f"{self.base_url}{endpoint_variant}"
                try:
                    if method.upper() == "POST":
                        resp = requests.post(
                            url,
                            headers=self._headers(profile, extra_headers),
                            json=payload,
                            timeout=self.timeout_sec,
                        )
                    else:
                        resp = requests.get(
                            url,
                            headers=self._headers(profile, extra_headers),
                            timeout=self.timeout_sec,
                        )

                    if resp.status_code == 404 and endpoint_variant != endpoint_variants[-1]:
                        continue

                    if resp.status_code >= 500 or resp.status_code == 429:
                        raise AIProviderError(
                            (
                                f"Provider temporary error: {resp.status_code} "
                                f"endpoint={endpoint_variant}"
                                + (f" model={model_name}" if model_name else "")
                            ),
                            error_code=f"http_{resp.status_code}",
                            retryable=True,
                        )
                    if resp.status_code >= 400:
                        raise AIProviderError(
                            (
                                "Provider request failed: "
                                f"{resp.status_code} endpoint={endpoint_variant} "
                                f"{_response_text_utf8(resp)[:250]}"
                                + (f" model={model_name}" if model_name else "")
                            ),
                            error_code=f"http_{resp.status_code}",
                            retryable=False,
                        )
                    parsed = _parse_http_response_json_dict(resp)
                    self._set_transport_state(
                        profile,
                        f"{transport_profile_label(profile)} hoạt động qua {endpoint_variant}.",
                    )
                    LOGGER.info(
                        "provider_%s_json:success profile=%s endpoint=%s model=%s status=%s attempt=%s",
                        method.lower(),
                        profile,
                        endpoint_variant,
                        model_name or "<none>",
                        resp.status_code,
                        attempt,
                    )
                    return parsed
                except (requests.Timeout, requests.ConnectionError) as exc:
                    last_error = exc
                    should_retry = True
                    LOGGER.warning(
                        "provider_%s_json:network_error profile=%s endpoint=%s model=%s attempt=%s error=%s",
                        method.lower(),
                        profile,
                        endpoint_variant,
                        model_name or "<none>",
                        attempt,
                        exc,
                    )
                    break
                except AIProviderError as exc:
                    last_error = exc
                    LOGGER.warning(
                        "provider_%s_json:provider_error profile=%s endpoint=%s model=%s attempt=%s retryable=%s error=%s",
                        method.lower(),
                        profile,
                        endpoint_variant,
                        model_name or "<none>",
                        attempt,
                        exc.retryable,
                        exc,
                    )
                    if not exc.retryable:
                        raise
                    if exc.error_code == "http_429":
                        raise
                    should_retry = True
                    break
            if not should_retry or attempt >= self.max_retries:
                break
            time.sleep(self.backoff_sec * attempt)

        if isinstance(last_error, AIProviderError):
            raise last_error
        raise AIProviderError(
            f"Provider unavailable: {last_error}",
            error_code="network_unavailable",
            retryable=True,
        )

    def _post_json_openai_compatible(
        self,
        endpoint: str,
        payload: dict[str, Any],
        model_name: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        return self._request_json_with_variants(
            method="POST",
            endpoint_variants=self._endpoint_candidates(endpoint, TRANSPORT_PROFILE_OPENAI),
            payload=payload,
            profile=TRANSPORT_PROFILE_OPENAI,
            model_name=model_name,
            extra_headers=extra_headers,
        )

    def _get_json_openai_compatible(self, endpoint: str) -> dict[str, Any]:
        return self._request_json_with_variants(
            method="GET",
            endpoint_variants=self._endpoint_candidates(endpoint, TRANSPORT_PROFILE_OPENAI),
            profile=TRANSPORT_PROFILE_OPENAI,
        )

    def _post_json_ollama_chat(self, payload: dict[str, Any], model_name: str) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": model_name,
            "messages": _messages_to_ollama_messages(payload.get("messages")),
            "stream": False,
        }
        if payload.get("temperature") is not None:
            body["options"] = {"temperature": payload.get("temperature")}

        response_format = payload.get("response_format")
        if (
            isinstance(response_format, dict)
            and str(response_format.get("type") or "").strip().lower() == "json_object"
        ):
            body["format"] = "json"

        return self._request_json_with_variants(
            method="POST",
            endpoint_variants=self._endpoint_candidates(
                "/chat/completions", TRANSPORT_PROFILE_OLLAMA
            ),
            payload=body,
            profile=TRANSPORT_PROFILE_OLLAMA,
            model_name=model_name,
        )

    def _gemini_generate_content_endpoint(self, model_name: str) -> str:
        model_id = _strip_model_prefix(model_name) or model_name
        parsed = urlparse(self.base_url)
        path = (parsed.path or "").rstrip("/")
        if path.endswith("/v1beta") or path.endswith("/v1"):
            return f"/models/{model_id}:generateContent"
        return f"/v1beta/models/{model_id}:generateContent"

    def _post_json_gemini_native(self, payload: dict[str, Any], model_name: str) -> dict[str, Any]:
        system_instruction, contents = _messages_to_gemini_payload(payload.get("messages"))
        if not contents:
            raise AIProviderError(
                "Gemini request is missing contents",
                error_code="invalid_input",
                retryable=False,
            )
        body: dict[str, Any] = {"contents": contents}
        generation_config: dict[str, Any] = {}
        if payload.get("temperature") is not None:
            generation_config["temperature"] = payload.get("temperature")
        if payload.get("max_tokens") is not None:
            generation_config["maxOutputTokens"] = payload.get("max_tokens")
        response_format = payload.get("response_format")
        if (
            isinstance(response_format, dict)
            and str(response_format.get("type") or "").strip().lower() == "json_object"
        ):
            generation_config["responseMimeType"] = "application/json"
        if system_instruction is not None:
            body["systemInstruction"] = system_instruction
        if generation_config:
            body["generationConfig"] = generation_config
        return self._request_json_with_variants(
            method="POST",
            endpoint_variants=[self._gemini_generate_content_endpoint(model_name)],
            payload=body,
            profile=TRANSPORT_PROFILE_GEMINI,
            model_name=model_name,
        )

    def _list_models_openai_compatible(self) -> list[str]:
        payload = self._get_json_openai_compatible("/models")
        data = payload.get("data") or []
        items: list[str] = []
        seen: set[str] = set()
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                model_id = str(item.get("id") or "").strip()
                if not model_id or model_id in seen:
                    continue
                seen.add(model_id)
                items.append(model_id)
        if not items:
            raise AIProviderError(
                "Provider không trả về model nào ở /models.",
                error_code="empty_models",
                retryable=False,
            )
        return items

    def _list_models_gemini_native(self) -> list[str]:
        payload = self._request_json_with_variants(
            method="GET",
            endpoint_variants=self._endpoint_candidates("/models", TRANSPORT_PROFILE_GEMINI),
            profile=TRANSPORT_PROFILE_GEMINI,
        )
        data = payload.get("models") or []
        items: list[str] = []
        seen: set[str] = set()
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                methods = item.get("supportedGenerationMethods") or []
                if isinstance(methods, list) and methods:
                    if not any(
                        str(method).lower().endswith("generatecontent") for method in methods
                    ):
                        continue
                model_id = _strip_model_prefix(str(item.get("name") or "").strip())
                if not model_id or model_id in seen:
                    continue
                seen.add(model_id)
                items.append(model_id)
        if not items:
            raise AIProviderError(
                "Google Gemini không trả về model generateContent nào.",
                error_code="empty_models",
                retryable=False,
            )
        return items

    def _list_models_ollama(self) -> list[str]:
        payload = self._request_json_with_variants(
            method="GET",
            endpoint_variants=self._endpoint_candidates("/models", TRANSPORT_PROFILE_OLLAMA),
            profile=TRANSPORT_PROFILE_OLLAMA,
        )
        data = payload.get("models") or payload.get("data") or []
        items: list[str] = []
        seen: set[str] = set()
        if isinstance(data, list):
            for item in data:
                if not isinstance(item, dict):
                    continue
                model_id = str(
                    item.get("name") or item.get("model") or item.get("id") or ""
                ).strip()
                if not model_id or model_id in seen:
                    continue
                seen.add(model_id)
                items.append(model_id)
        if not items:
            raise AIProviderError(
                "Ollama không trả về model nào (kiểm tra URL hoặc model tải về).",
                error_code="empty_models",
                retryable=False,
            )
        return items

    def probe_connection(self) -> dict[str, Any]:
        last_error: Exception | None = None
        for profile in self._transport_candidates():
            try:
                if profile == TRANSPORT_PROFILE_GEMINI:
                    models = self._list_models_gemini_native()
                elif profile == TRANSPORT_PROFILE_OLLAMA:
                    models = self._list_models_ollama()
                else:
                    models = self._list_models_openai_compatible()
                message = (
                    f"Nhận diện {transport_profile_label(profile)}. "
                    f"Đã tải được {len(models)} model."
                )
                self._set_transport_state(profile, message)
                return {
                    "ok": True,
                    "detected_profile": profile,
                    "transport_label": transport_profile_label(profile),
                    "message": message,
                    "count": len(models),
                }
            except Exception as exc:
                last_error = exc
        return {
            "ok": False,
            "detected_profile": self.get_effective_transport_profile(),
            "transport_label": self.get_effective_transport_label(),
            "message": str(last_error or "Không kết nối được tới provider."),
            "count": 0,
        }

    def chat_completion(
        self,
        messages: list,
        model: str = "gpt-4o-mini",
        temperature: float = 0.3,
        max_tokens: int = 4000,
        **kwargs,
    ) -> dict:
        """Call the chat completion API."""
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            **kwargs,
        }
        return self.post_json("/v1/chat/completions", payload)

    def post_json(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        payload = dict(payload)
        stage_pool = payload.pop("_mk_stage_pool", None)
        extra_headers = self._stage_pool_headers(stage_pool)
        ep = endpoint or ""
        if "chat/completions" in ep and "stream" not in payload:
            payload["stream"] = False
        if "chat/completions" in ep:
            payload = _ensure_json_mode_message_hint(payload)
        model_name = str(payload.get("model") or "").strip()
        if "chat/completions" not in ep:
            return self._post_json_openai_compatible(
                endpoint,
                payload,
                model_name,
                extra_headers=extra_headers,
            )

        last_error: Exception | None = None
        for profile in self._transport_candidates():
            try:
                if profile == TRANSPORT_PROFILE_GEMINI:
                    return self._post_json_gemini_native(payload, model_name)
                if profile == TRANSPORT_PROFILE_OLLAMA:
                    return self._post_json_ollama_chat(payload, model_name)
                return self._post_json_openai_compatible(
                    endpoint,
                    payload,
                    model_name,
                    extra_headers=extra_headers,
                )
            except Exception as exc:
                last_error = exc
                if self.transport_profile != TRANSPORT_PROFILE_AUTO:
                    raise
                if isinstance(exc, AIProviderError):
                    if not exc.retryable:
                        raise
                    if str(exc.error_code or "").startswith("http_"):
                        raise
                    if exc.error_code in {
                        "invalid_json",
                        "empty_choices",
                        "empty_content",
                        "agent_tool_failed",
                    }:
                        raise
                continue

        if isinstance(last_error, AIProviderError):
            raise last_error
        raise AIProviderError(
            f"Provider unavailable: {last_error}",
            error_code="network_unavailable",
            retryable=True,
        )

    def get_json(self, endpoint: str) -> dict[str, Any]:
        return self._get_json_openai_compatible(endpoint)

    def list_models(self) -> list[str]:
        last_error: Exception | None = None
        for profile in self._transport_candidates():
            try:
                if profile == TRANSPORT_PROFILE_GEMINI:
                    items = self._list_models_gemini_native()
                elif profile == TRANSPORT_PROFILE_OLLAMA:
                    items = self._list_models_ollama()
                else:
                    items = self._list_models_openai_compatible()
                self._set_transport_state(
                    profile,
                    f"Nhận diện {transport_profile_label(profile)} và tải được {len(items)} model.",
                )
                return items
            except Exception as exc:
                last_error = exc
                if self.transport_profile != TRANSPORT_PROFILE_AUTO:
                    raise
                continue

        if isinstance(last_error, AIProviderError):
            raise last_error
        raise AIProviderError(
            f"Provider unavailable: {last_error}",
            error_code="network_unavailable",
            retryable=True,
        )


def _extract_usage(payload: dict[str, Any]) -> AIUsage:
    usage = payload.get("usage") or {}
    return AIUsage(
        prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
        completion_tokens=int(usage.get("completion_tokens", 0) or 0),
        total_tokens=int(usage.get("total_tokens", 0) or 0),
    )


def _text_from_content_block(block: Any) -> str:
    """Trích chữ từ một phần tử trong message.content (OpenAI / Anthropic / gateway)."""
    if isinstance(block, str):
        return block.strip()
    if not isinstance(block, dict):
        return ""
    for key in ("text", "output_text", "content"):
        v = block.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _text_from_assistant_message(message: dict[str, Any]) -> str:
    """Lấy chuỗi từ message hoặc delta (OpenAI / proxy)."""
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, dict):
        t = _text_from_content_block(content)
        if t:
            return t
    if isinstance(content, list):
        chunks: list[str] = []
        for c in content:
            piece = _text_from_content_block(c)
            if piece:
                chunks.append(piece)
        if chunks:
            return "\n".join(chunks).strip()
    if isinstance(message.get("refusal"), str) and message["refusal"].strip():
        return str(message["refusal"]).strip()
    return ""


def _first_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices:
        raise AIProviderError(
            "No choices returned by provider",
            error_code="empty_choices",
            retryable=False,
        )
    choice0 = choices[0] or {}
    for key in ("message", "delta"):
        msg = choice0.get(key)
        if isinstance(msg, dict):
            t = _text_from_assistant_message(msg)
            if t:
                return t
    if isinstance(choice0.get("text"), str) and choice0["text"].strip():
        return str(choice0["text"]).strip()
    raise AIProviderError("Provider content is empty", error_code="empty_content", retryable=True)


def _gemini_style_to_openai_chat(value: dict[str, Any]) -> dict[str, Any] | None:
    """Google Gemini (OpenAI-compatible) thường có candidates[].content.parts[].text."""
    cands = value.get("candidates")
    if not isinstance(cands, list) or not cands:
        return None
    first = cands[0] if isinstance(cands[0], dict) else {}
    finish_reason = first.get("finishReason") or first.get("finish_reason") or "unknown"
    safety = first.get("safetyRatings") or first.get("safety_ratings") or []

    parts = (
        (((first.get("content") or {}).get("parts")) or [])
        if isinstance(first.get("content"), dict)
        else []
    )
    texts: list[str] = []
    for p in parts:
        if isinstance(p, dict) and isinstance(p.get("text"), str) and p["text"].strip():
            texts.append(p["text"].strip())
    if not texts:
        if finish_reason != "stop" and finish_reason != "unknown":
            LOGGER.warning(
                "gemini_empty_content finish_reason=%s safety=%s",
                finish_reason,
                safety,
            )
        return None
    joined = "\n".join(texts)
    return {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": joined},
                "finish_reason": finish_reason,
            }
        ]
    }


def _anthropic_envelope_to_openai_chat(value: dict[str, Any]) -> dict[str, Any] | None:
    """Envelope kiểu Anthropic: type=message, content=[{type,text}, ...]."""
    if value.get("type") != "message":
        return None
    raw = value.get("content")
    if not isinstance(raw, list):
        return None
    return {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": raw},
                "finish_reason": "stop",
            }
        ]
    }


def _ollama_envelope_to_openai_chat(value: dict[str, Any]) -> dict[str, Any] | None:
    """Envelope kiểu Ollama: {message:{role,content}, ...} hoặc {response:"..."}."""
    # Handle format: {model, message: {role, content}, done}
    if "message" in value and isinstance(value.get("message"), dict):
        msg = value["message"]
        content = msg.get("content")
        if isinstance(content, str):
            out: dict[str, Any] = {
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": str(msg.get("role") or "assistant"),
                            "content": content,
                        },
                        "finish_reason": "stop" if value.get("done") else "max_tokens",
                    }
                ]
            }
            if isinstance(value.get("model"), str):
                out["model"] = value["model"]
            return out
    message = value.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            out = {
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": str(message.get("role") or "assistant"),
                            "content": content.strip(),
                        },
                        "finish_reason": "stop",
                    }
                ]
            }
            if isinstance(value.get("model"), str):
                out["model"] = value["model"]
            return out
    response_text = value.get("response")
    if isinstance(response_text, str) and response_text.strip():
        return {
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": response_text.strip()},
                    "finish_reason": "stop",
                }
            ]
        }
    return None


def _find_openai_chat_completion_dict(obj: Any, depth: int = 0) -> dict[str, Any] | None:
    """Tìm object có key choices[] (proxy bọc sâu: data.result, mảng, ...). choices rỗng vẫn hợp lệ."""
    if depth > 8:
        return None
    if isinstance(obj, dict):
        if "choices" in obj and isinstance(obj.get("choices"), list):
            return obj
        for v in obj.values():
            found = _find_openai_chat_completion_dict(v, depth + 1)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _find_openai_chat_completion_dict(item, depth + 1)
            if found is not None:
                return found
    return None


def _coerce_http_body_to_openai_chat_dict(value: Any) -> dict[str, Any]:
    """Chuẩn hóa body HTTP thành dict dạng OpenAI chat.completion (có choices)."""
    if isinstance(value, str):
        s = value.strip()
        if (s.startswith("{") or s.startswith("[")) and len(s) > 1:
            try:
                return _coerce_http_body_to_openai_chat_dict(json.loads(s))
            except (json.JSONDecodeError, RecursionError):
                pass
    if isinstance(value, dict):
        g = _gemini_style_to_openai_chat(value)
        if g is not None:
            return g
        a = _anthropic_envelope_to_openai_chat(value)
        if a is not None:
            return a
        o = _ollama_envelope_to_openai_chat(value)
        if o is not None:
            return o
        if str(value.get("jsonrpc")) == "2.0" and isinstance(value.get("result"), dict):
            inner = value["result"]
            found = _find_openai_chat_completion_dict(inner)
            if found is not None:
                return found
        found = _find_openai_chat_completion_dict(value)
        if found is not None:
            return found
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                try:
                    return _coerce_http_body_to_openai_chat_dict(item)
                except AIProviderError:
                    continue
        found = _find_openai_chat_completion_dict(value)
        if found is not None:
            return found
    raise AIProviderError(
        "Provider response must be a JSON object",
        error_code="invalid_json",
        retryable=False,
    )


def _parse_first_json_value(text: str) -> Any:
    """Decode the first JSON value from model text; ignore trailing 'extra data'."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("empty model JSON text")
    fence = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```\s*$", raw, re.IGNORECASE)
    if fence:
        raw = fence.group(1).strip()
    decoder = json.JSONDecoder()

    def _decode_fragment(s: str) -> Any:
        chunk = s.lstrip()
        if not chunk:
            raise ValueError("empty model JSON text")
        try:
            obj, _end = decoder.raw_decode(chunk)
            return obj
        except json.JSONDecodeError as e:
            # Hai object JSON nối nhau, hoặc JSON + chữ thừa: json.loads báo "Extra data".
            # raw_decode đôi khi cũng ném Extra data tùy bản Python / nội dung.
            err = str(e)
            if "Extra data" in err and getattr(e, "pos", None) is not None:
                pos = int(e.pos)
                if pos > 0:
                    try:
                        return json.loads(chunk[:pos])
                    except json.JSONDecodeError:
                        pass
            raise

    try:
        return _decode_fragment(raw)
    except (json.JSONDecodeError, ValueError):
        pass
    for opener in ("{", "["):
        start = raw.find(opener)
        if start >= 0:
            try:
                return _decode_fragment(raw[start:])
            except (json.JSONDecodeError, ValueError):
                continue
    raise ValueError("no JSON value found in model text")


def _response_text_utf8(resp: requests.Response) -> str:
    """Decode body as UTF-8 (JSON RFC 8259). ``requests`` may use ISO-8859-1 if charset is missing."""
    data = resp.content or b""
    if not data:
        return ""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        enc = (getattr(resp, "encoding", None) or "").strip()
        if enc and enc.lower() not in ("utf-8", "utf8"):
            try:
                return data.decode(enc)
            except (UnicodeDecodeError, LookupError):
                pass
        return data.decode("utf-8", errors="replace")


def _looks_like_openai_sse(text: str) -> bool:
    """Phản hồi dạng text/event-stream (dòng bắt đầu bằng data:). Không dùng substring \\ndata: — JSON pretty-print có thể chứa nhầm."""
    t = (text or "").lstrip()
    if t.startswith("data:"):
        return True
    first = (text or "").splitlines()[0].strip() if text else ""
    return first.startswith("data:")


def _parse_sse_openai_chat_completion(body: str) -> dict[str, Any] | None:
    """
    Gộp các chunk SSE OpenAI-style (choices[].delta.content) thành một chat.completion giả.
    Dùng khi provider bỏ qua stream:false hoặc chỉ hỗ trợ streaming.
    """
    if not _looks_like_openai_sse(body):
        return None
    parts: list[str] = []
    usage: dict[str, Any] | None = None
    model_id: str | None = None
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            chunk = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(chunk.get("model"), str):
            model_id = chunk["model"]
        u = chunk.get("usage")
        if isinstance(u, dict):
            usage = u
        choices = chunk.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            continue
        ch0 = choices[0]
        delta = ch0.get("delta") or {}
        msg = ch0.get("message") or {}
        for key in ("content",):
            c = delta.get(key)
            if isinstance(c, str) and c:
                parts.append(c)
            elif isinstance(c, list):
                for block in c:
                    if isinstance(block, dict):
                        t = block.get("text")
                        if isinstance(t, str) and t:
                            parts.append(t)
        mc = msg.get("content")
        if isinstance(mc, str) and mc:
            parts.append(mc)
        elif isinstance(mc, list):
            for block in mc:
                if isinstance(block, dict):
                    t = block.get("text")
                    if isinstance(t, str) and t:
                        parts.append(t)
    if not parts:
        return None
    joined = "".join(parts)
    out: dict[str, Any] = {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": joined},
                "finish_reason": "stop",
            }
        ]
    }
    if model_id:
        out["model"] = model_id
    if usage:
        out["usage"] = usage
    return out


def _parse_http_response_json_dict(resp: requests.Response) -> dict[str, Any]:
    """Parse HTTP body; chuẩn hóa chat completion; hỗ trợ SSE nếu provider trả stream."""
    raw_text = _response_text_utf8(resp)
    ct = (resp.headers.get("content-type") or "").lower()

    if "text/event-stream" in ct or _looks_like_openai_sse(raw_text):
        sse = _parse_sse_openai_chat_completion(raw_text)
        if sse is not None:
            return sse

    try:
        value = _parse_first_json_value(raw_text)
    except ValueError as e:
        sse2 = _parse_sse_openai_chat_completion(raw_text)
        if sse2 is not None:
            return sse2
        LOGGER.error(
            "HTTP response parse failed; content_type=%s body_snippet=%s",
            ct or "<none>",
            raw_text[:500],
        )
        raise AIProviderError(
            f"Invalid JSON response: {e}",
            error_code="invalid_json",
            retryable=False,
        ) from e
    try:
        return _coerce_http_body_to_openai_chat_dict(value)
    except AIProviderError:
        pass
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict):
        value = value[0]
    if isinstance(value, dict):
        return value
    raise AIProviderError(
        "Provider response must be a JSON object",
        error_code="invalid_json",
        retryable=False,
    )


def _parse_json_object_from_model_text(text: str) -> dict[str, Any]:
    """Parse the first JSON object from model output (vision/summary)."""
    obj = _parse_first_json_value(text)
    if not isinstance(obj, dict):
        raise ValueError("model JSON must be a JSON object")
    return obj


def _normalize_spaces(text: str) -> str:
    return " ".join(str(text or "").split()).strip()


def _safe_block_type(value: str) -> str:
    normalized = _normalize_spaces(value).lower().replace("-", "_")
    allowed = {
        "speech_bubble",
        "narration_box",
        "sfx",
        "signboard",
        "watermark_logo",
        "decorative_text",
        "unknown",
    }
    return normalized if normalized in allowed else "unknown"


def _json_ready(value: Any) -> Any:
    if value is None:
        return None
    if is_dataclass(value):
        return _json_ready(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_ready(item) for item in value]
    if isinstance(value, tuple):
        return [_json_ready(item) for item in value]
    return value


def _text_blocks_have_usable_story_text(blocks: list[TextBlock]) -> bool:
    """Khớp logic lọc story text trong pipeline: thoại/hộp kể + is_story_text + có chữ."""
    story_types = {"speech_bubble", "narration_box"}
    for block in blocks:
        if block.block_type not in story_types:
            continue
        if not block.is_story_text:
            continue
        merged = _normalize_spaces(str(block.translated_text or block.raw_text or "").strip())
        if merged:
            return True
    return False


def _parse_text_blocks(data: dict[str, Any]) -> list[TextBlock]:
    blocks = data.get("text_blocks") or []
    parsed: list[TextBlock] = []
    if isinstance(blocks, list):
        for idx, block in enumerate(blocks, start=1):
            if not isinstance(block, dict):
                continue
            raw_text = str(block.get("raw_text") or "").strip()
            translated_text = str(block.get("translated_text") or "").strip()
            source_lang = str(block.get("source_lang") or "").strip().lower()
            if not source_lang:
                source_lang = _text_lang_hint(raw_text or translated_text)
            block_type = _safe_block_type(str(block.get("block_type") or ""))
            # Mặc định: thoại bong bóng + hộp dẫn là nội dung truyện nếu model không gửi cờ.
            default_story = block_type in ("speech_bubble", "narration_box")
            if "is_story_text" in block:
                is_story_text = bool(block.get("is_story_text"))
            else:
                is_story_text = default_story
            parsed.append(
                TextBlock(
                    block_id=str(block.get("block_id") or f"t{idx}"),
                    block_type=block_type,
                    raw_text=raw_text,
                    translated_text=translated_text or raw_text,
                    source_lang=source_lang,
                    is_story_text=is_story_text,
                    confidence=float(block.get("confidence") or 0.0),
                    name_candidates=[
                        str(x).strip()
                        for x in (block.get("name_candidates") or [])
                        if str(x).strip()
                    ],
                    metadata={
                        k: v
                        for k, v in block.items()
                        if k
                        not in {
                            "block_id",
                            "block_type",
                            "raw_text",
                            "translated_text",
                            "source_lang",
                            "is_story_text",
                            "confidence",
                            "name_candidates",
                        }
                    },
                )
            )
    if parsed:
        if _text_blocks_have_usable_story_text(parsed):
            return parsed
        extracted = str(data.get("speech_and_narration") or data.get("ocr_text") or "").strip()
        if extracted:
            parsed.append(
                TextBlock(
                    block_id="t_fallback",
                    block_type="speech_bubble",
                    raw_text=extracted,
                    translated_text=extracted,
                    source_lang=_text_lang_hint(extracted),
                    is_story_text=True,
                    confidence=float(data.get("confidence") or 0.0),
                )
            )
        return parsed

    extracted = str(data.get("speech_and_narration") or data.get("ocr_text") or "").strip()
    if not extracted:
        return []
    return [
        TextBlock(
            block_id="t1",
            block_type="speech_bubble",
            raw_text=extracted,
            translated_text=extracted,
            source_lang=_text_lang_hint(extracted),
            is_story_text=True,
            confidence=float(data.get("confidence") or 0.0),
        )
    ]


def _parse_characters(data: dict[str, Any]) -> list[CharacterEvidence]:
    visible = data.get("characters_visible") or []
    parsed: list[CharacterEvidence] = []
    if isinstance(visible, list):
        for idx, item in enumerate(visible, start=1):
            if not isinstance(item, dict):
                continue
            parsed.append(
                CharacterEvidence(
                    local_ref=str(item.get("local_ref") or f"char_{idx}"),
                    gender_guess=str(item.get("gender_guess") or ""),
                    age_band=str(item.get("age_band") or ""),
                    appearance=[
                        str(x).strip() for x in (item.get("appearance") or []) if str(x).strip()
                    ],
                    role_hint=str(item.get("role_hint") or ""),
                    position=str(item.get("position") or ""),
                    confidence=float(item.get("confidence") or data.get("confidence") or 0.0),
                    metadata={
                        k: v
                        for k, v in item.items()
                        if k
                        not in {
                            "local_ref",
                            "gender_guess",
                            "age_band",
                            "appearance",
                            "role_hint",
                            "position",
                            "confidence",
                        }
                    },
                )
            )
    if parsed:
        return parsed

    return [
        CharacterEvidence(
            local_ref=f"char_{idx}",
            role_hint=str(name or "").strip(),
            confidence=float(data.get("confidence") or 0.0),
        )
        for idx, name in enumerate((data.get("characters") or []), start=1)
        if str(name or "").strip()
    ]


def _build_evidence_packet(
    data: dict[str, Any], payload: VisionInput, panel_id: str
) -> EvidencePacket:
    return EvidencePacket(
        panel_id=panel_id,
        image_source=str(payload.image_url or ""),
        visual_facts={
            "actions": [str(x) for x in (data.get("actions") or [])],
            "scene": str(data.get("scene") or ""),
            "emotion": str(data.get("emotion") or ""),
            "objects": [str(x) for x in (data.get("objects") or [])],
            "detailed_scene_events": str(data.get("detailed_scene_events") or ""),
        },
        characters_visible=_parse_characters(data),
        text_blocks=_parse_text_blocks(data),
        hard_flags={
            "ocr_uncertain": "ocr" in str(data.get("uncertainty_notes") or "").lower(),
            "identity_uncertain": "identity" in str(data.get("uncertainty_notes") or "").lower(),
        },
        metadata={
            "caption_candidate": str(data.get("caption") or ""),
            "reasoning_short": str(data.get("reasoning_short") or ""),
            "confidence": float(data.get("confidence") or 0.0),
            "uncertainty_notes": str(data.get("uncertainty_notes") or ""),
            "needs_human_review": bool(data.get("needs_human_review", False)),
        },
    )


def _take_max_sentences(text: str, max_sentences: int = 2) -> str:
    cleaned = _normalize_spaces(text)
    if not cleaned:
        return ""
    normalized = cleaned.replace("!", ".").replace("?", ".")
    parts = [p.strip(" .") for p in normalized.split(".") if p.strip(" .")]
    if not parts:
        return cleaned
    return ". ".join(parts[: max(1, max_sentences)]).strip()


def _ensure_natural_lead(description_text: str, has_previous_context: bool) -> str:
    text = _normalize_spaces(description_text)
    if not text:
        return ""
    if not has_previous_context:
        return text

    lowered = text.lower()
    discourse_markers = (
        "trong cảnh này",
        "ngay sau đó",
        "tiếp theo",
        "lúc này",
        "cùng lúc",
        "đồng thời",
        "sau đó",
        "kế đó",
    )
    if lowered.startswith(discourse_markers):
        return text
    return f"Ngay sau đó, {text}".strip()


def _compose_tts_caption(description_text: str, extracted_text: str) -> str:
    description = _take_max_sentences(description_text, max_sentences=2)
    extracted = _normalize_spaces(extracted_text)

    if description and description[-1] not in ".!?":
        description = f"{description}."

    if description and extracted:
        return f"{description} {extracted}".strip()
    if description:
        return description
    return extracted


def _normalize_intermediate_scaffold(
    payload: SummaryInput,
    data: dict[str, Any],
) -> dict[str, str]:
    resolved_refs: list[str] = []
    if payload.context_packet is not None:
        resolved_refs = [
            str(item.preferred_ref or "").strip()
            for item in payload.context_packet.resolved_entities
            if str(item.preferred_ref or "").strip()
        ]

    speaker_anchor = _strip_summary_noise(data.get("speaker_anchor") or "")
    if not speaker_anchor:
        speaker_anchor = resolved_refs[0] if resolved_refs else ""
    if not speaker_anchor:
        speaker_anchor = _strip_summary_noise((payload.vision.characters or [""])[0])

    return {
        "speaker_anchor": speaker_anchor,
        "continuity_line": _limit_summary_words(
            _strip_summary_noise(data.get("continuity_line") or ""),
            8,
        ),
        "core_message_vi": _limit_summary_words(
            _strip_summary_noise(data.get("core_message_vi") or ""),
            18,
        ),
        "speech_type": _safe_summary_speech_type(data.get("speech_type")),
        "carry_name_next": _strip_summary_noise(
            data.get("carry_name_next") or speaker_anchor or ""
        ),
        "tone_hint": _limit_summary_words(
            _strip_summary_noise(data.get("tone_hint") or ""),
            4,
        ),
        "emotion": _limit_summary_words(
            _strip_summary_noise(data.get("emotion") or ""),
            4,
        ),
    }


def _compose_scaffold_caption(
    *,
    scaffold: dict[str, str],
    description_text: str,
    extracted_text: str,
    has_previous_context: bool,
) -> str:
    description = _strip_summary_noise(description_text)
    extracted = _normalize_spaces(extracted_text)
    continuity = _strip_summary_noise(scaffold.get("continuity_line") or "")
    speaker_anchor = _strip_summary_noise(scaffold.get("speaker_anchor") or "")
    tone_hint = _strip_summary_noise(scaffold.get("tone_hint") or scaffold.get("emotion") or "")
    core_message = _strip_summary_noise(scaffold.get("core_message_vi") or "")
    speech_type = _safe_summary_speech_type(scaffold.get("speech_type"))

    if continuity and not has_previous_context:
        continuity = ""

    if description:
        if continuity and not description.lower().startswith(continuity.lower()):
            description = f"{continuity} {description}".strip()
    else:
        lead_parts = [part for part in (continuity, speaker_anchor, tone_hint) if part]
        description = _normalize_spaces(" ".join(lead_parts))
        if extracted and description:
            if speech_type == "thought":
                description = f"{description} nghĩ thầm"
            elif speech_type == "silence":
                description = f"{description} lặng đi"
        elif core_message:
            description = (
                f"{description}: {core_message}".strip(": ").strip()
                if description
                else core_message
            )

    if not extracted and core_message:
        normalized_description = _normalize_spaces(description).lower()
        normalized_core = _normalize_spaces(core_message).lower()
        if not normalized_description:
            description = core_message
        elif normalized_core and normalized_core not in normalized_description:
            separator = " " if description.endswith((".", "!", "?")) else ", "
            description = f"{description}{separator}{core_message}".strip()

    return _compose_tts_caption(description, extracted)


class OpenAICompatibleVisionAdapter(VisionModelPort):
    def __init__(self, client: OpenAICompatibleClient, model: str, instruction_prompt: str = ""):
        self.client = client
        self.model = model
        self.instruction_prompt = (instruction_prompt or "").strip()

    def _request_vision_payload(self, payload: VisionInput) -> tuple[dict[str, Any], AIResultMeta]:
        if not payload.image_b64 and not payload.image_url:
            raise AIProviderError(
                "Vision input missing image payload",
                error_code="invalid_input",
                retryable=False,
            )

        image_part = (
            {"type": "image_url", "image_url": {"url": payload.image_url}}
            if payload.image_url
            else {
                "type": "image_url",
                "image_url": {"url": f"data:{payload.mime_type};base64,{payload.image_b64}"},
            }
        )

        base_system = (
            "Bạn là biên tập viên review truyện tranh chuyên nghiệp cho YouTube, "
            "giọng kể giàu cảm xúc nhưng kiểm chứng chặt bằng hình ảnh. "
            "Mục tiêu: tạo caption nghe tự nhiên như người kể thật, mượt khi đọc "
            "thành tiếng, có chuyển ý hợp ngữ cảnh. "
            "Tuyệt đối không bịa dữ kiện ngoài ảnh + context."
        )

        schema_guard = (
            "\n\n"
            "RÀNG BUỘC HỆ THỐNG (không được bỏ qua):\n"
            "- speech_and_narration chỉ lấy thoại bong bóng + hộp dẫn truyện, giữ "
            "nguyên nguyên văn (không sửa chữ, không viết lại).\n"
            "- nếu thoại/narration là tiếng Trung, hãy dịch sang tiếng Việt theo đúng "
            "ngữ cảnh truyện, ưu tiên từ ngữ sắc thái Hán-Việt; tuyệt đối không "
            "phiên âm pinyin.\n"
            "- nếu thoại/narration là tiếng Anh, hãy dịch sang tiếng Việt tự nhiên, "
            "đúng ngữ cảnh truyện, không giữ nguyên câu tiếng Anh trong output cuối.\n"
            "- Loại bỏ logo/watermark/tên thương hiệu/chữ trang trí.\n"
            "- xưng hô trong mô tả: ưu tiên tự nhiên kiểu review "
            "(thanh niên/anh ta/cô gái/cô ta/hắn ta/ông ta) khi phù hợp ngữ cảnh.\n"
            "- tránh gọi nhân vật bằng mô tả ngoại hình máy móc như 'nam tóc đen', "
            "'cô gái tóc bạc', 'người đàn ông áo đen'. Chỉ dùng mô tả ngoại hình khi "
            "thật sự cần để phân biệt nhiều người trong cùng khung.\n"
            "- nếu chưa biết tên, gọi mặc định là thanh niên; không lạm dụng mô tả màu tóc/quần áo làm tên gọi chính.\n"
            "- Không dùng cụm meta 'nhân vật chính', 'nữ chính', 'nam chính' trong caption; có thể dùng 'main' khi hợp giọng review. Hạn chế từ 'gã'; ưu tiên tên chắc chắn hoặc 'thanh niên'.\n"
            "- caption: **không phải lúc nào cũng cần lớp mô tả riêng** — nếu thoại + hộp dẫn truyện "
            "đã đủ mạch và đủ ý, có thể để caption **chủ yếu hoặc toàn bộ** là phần trích (speech_and_narration / "
            "bản dịch), mô tả cực ngắn hoặc rỗng; không bịa thêm câu dẫn dài khi không cần. "
            "Nếu có cả hai: <mô tả ngắn gọn nếu giúp nối mạch>. <văn bản trích / bản dịch>. "
            "Nếu không có văn bản trên trang => chỉ mô tả 1-2 câu, không thoại giả.\n"
            "- toàn bộ caption ưu tiên quanh 75 ký tự; nếu dài thì tự bỏ ý phụ, "
            "giữ ý đắt nhất, không cắt lửng.\n"
            "- mô tả phải ngắn: ưu tiên 1 câu, chỉ dùng 2 câu khi thật sự cần; "
            "tránh câu dài lan man.\n"
            "- phần mô tả phải liền mạch như lời bình: có chuyển ý, có trọng tâm, "
            "tránh câu cụt/khô/kiểu liệt kê.\n"
            "- tránh các mở đầu vô hồn như: 'Trong ảnh có', 'Nhân vật đang', trừ "
            "khi không còn cách diễn đạt tự nhiên hơn.\n"
            "- không kết caption bằng dấu lửng kiểu ... hoặc … trừ khi chính lời thoại trong ảnh là như vậy.\n"
            "- needs_human_review=true khi chữ mờ/thiếu bằng chứng/chủ thể hành động không chắc.\n"
            "- Chỉ trả về JSON object nghiêm ngặt với đúng các key: "
            f"{json.dumps(VISION_SCHEMA_HINT, ensure_ascii=False)}"
        )

        if self.instruction_prompt:
            # Settings prompt now acts as primary writing/directive layer.
            system = f"{self.instruction_prompt.strip()}\n{schema_guard}"
        else:
            system = f"{base_system}{schema_guard}"
        user_parts = [
            "Phân tích ảnh và chỉ trả về JSON hợp lệ.",
            "Nếu không chắc, giảm confidence và nêu rõ uncertainty_notes.",
            "Không được bịa dữ kiện ngoài ảnh + context được cung cấp.",
            "Ưu tiên chất lượng kể chuyện cho caption nhưng vẫn tuyệt đối trung thực "
            "với bằng chứng hình ảnh.",
            "Không dùng cụm meta 'nhân vật chính', 'nữ chính', 'nam chính' trong caption; có thể dùng 'main' khi hợp giọng review. Hạn chế từ 'gã'; dùng tên chắc chắn hoặc 'thanh niên'.",
            "Nếu chữ trên trang đã kể đủ: không ép thêm lớp mô tả reviewer — ưu tiên trích đúng thoại/hộp kể.",
            "BẮT BUỘC dùng context "
            "(session_window/chapter_rolling_summary/retrieved_docs) để nối mạch kể chuyện.",
            "Viết mô tả như người kể chuyện thật: trơn, có nhịp, không liệt kê máy móc.",
            "Giữ caption ngắn gọn: ưu tiên quanh 75 ký tự; 1 câu là tốt nhất, tối đa 2 câu rất ngắn.",
            "Nếu ý quá dài, tự bỏ ý phụ thay vì cắt lửng bằng dấu ba chấm.",
            "Nếu gặp chữ Trung trong thoại/narration, hãy dịch sang tiếng Việt đúng "
            "ngữ cảnh, thiên về sắc thái Hán-Việt, không pinyin.",
            "Nếu gặp chữ Anh trong thoại/narration, hãy dịch sang tiếng Việt tự nhiên "
            "và phù hợp ngữ cảnh truyện.",
        ]
        hint = _format_context_hint_for_prompt(payload.hint_text)
        if hint:
            user_parts.append("Context JSON (phải đọc kỹ trước khi viết):")
            user_parts.append(hint)
        user = "\n".join(user_parts).strip()

        body = {
            "model": self.model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user},
                        image_part,
                    ],
                },
            ],
            "temperature": 0.45,
        }

        raw = self.client.post_json("/chat/completions", body)
        text = _first_content(raw)
        try:
            data = _parse_json_object_from_model_text(text)
        except Exception as e:
            raise AIProviderError(
                f"Vision JSON parse failed: {e}",
                error_code="invalid_json",
                retryable=False,
            )
        return data, AIResultMeta(
            provider=self.client.base_url,
            model=self.model,
            raw_response=raw,
            usage=_extract_usage(raw),
        )

    def extract_evidence(self, payload: VisionInput) -> tuple[EvidencePacket, AIResultMeta]:
        data, meta = self._request_vision_payload(payload)
        hint_packet: dict[str, Any] = {}
        try:
            hint_packet = json.loads(str(payload.hint_text or "") or "{}")
        except Exception:
            hint_packet = {}
        panel_id = str(hint_packet.get("frame_id") or "panel")
        return _build_evidence_packet(data, payload, panel_id), meta

    def extract_facts(self, payload: VisionInput) -> tuple[VisionOutput, AIResultMeta]:
        LOGGER.info(
            "vision_extract:start model=%s has_image_b64=%s has_image_url=%s",
            self.model,
            bool(payload.image_b64),
            bool(payload.image_url),
        )
        data, meta = self._request_vision_payload(payload)
        hint_packet: dict[str, Any] = {}
        try:
            hint_packet = json.loads(str(payload.hint_text or "") or "{}")
        except Exception:
            hint_packet = {}
        panel_id = str(hint_packet.get("frame_id") or "panel")
        evidence_packet = _build_evidence_packet(data, payload, panel_id)
        out = VisionOutput(
            characters=[str(x) for x in (data.get("characters") or [])],
            actions=[str(x) for x in (data.get("actions") or [])],
            scene=str(data.get("scene") or ""),
            ocr_text=str(data.get("ocr_text") or ""),
            speech_and_narration=str(
                data.get("speech_and_narration") or data.get("ocr_text") or ""
            ),
            detailed_scene_events=str(data.get("detailed_scene_events") or data.get("scene") or ""),
            caption=str(data.get("caption") or ""),
            reasoning_short=str(data.get("reasoning_short") or ""),
            needs_human_review=bool(data.get("needs_human_review", False)),
            emotion=str(data.get("emotion") or ""),
            objects=[str(x) for x in (data.get("objects") or [])],
            confidence=float(data.get("confidence") or 0.0),
            uncertainty_notes=str(data.get("uncertainty_notes") or ""),
            evidence_packet=evidence_packet,
        )
        LOGGER.info(
            "vision_extract:success model=%s text_blocks=%s speech_len=%s confidence=%.3f needs_review=%s",
            self.model,
            len(evidence_packet.text_blocks),
            len(out.speech_and_narration or ""),
            out.confidence,
            out.needs_human_review,
        )
        return out, meta


class OpenAICompatibleSummaryAdapter(SummaryModelPort):
    def __init__(self, client: OpenAICompatibleClient, model: str, instruction_prompt: str = ""):
        self.client = client
        self.model = model
        self.instruction_prompt = (instruction_prompt or "").strip()

    def summarize(self, payload: SummaryInput) -> tuple[SummaryOutput, AIResultMeta]:
        LOGGER.info(
            "summary_summarize:start model=%s session_window=%s retrieved_docs=%s has_evidence=%s",
            self.model,
            len(payload.session_window or []),
            len(payload.retrieved_docs or []),
            payload.evidence_packet is not None,
        )
        system = (
            "Bạn là biên tập viên tường thuật truyện tranh cho TTS tiếng Việt. "
            "Chỉ dùng dữ kiện được cung cấp, không bịa, không suy diễn quá dữ kiện. "
            "BẮT BUỘC viết liền mạch theo dòng diễn biến khi có phần mô tả; ưu tiên từ nối tự "
            "nhiên (ví dụ: Ngay sau đó, Cùng lúc đó). "
            "Khi dùng speech_and_narration (văn bản trích từ ảnh), phải giữ nguyên "
            "đúng chuỗi đã được vision trả ra; nếu vision đã dịch sang tiếng Việt thì "
            "không được tự dịch lại hay sửa nghĩa. "
            "Chỉ giữ thoại bong bóng hoặc dẫn truyện; loại bỏ logo, watermark, tên "
            "thương hiệu, chữ trang trí. "
            "**Không phải lúc nào cũng cần lớp mô tả riêng:** nếu speech_and_narration đã đủ hay và đủ nhịp, "
            "caption có thể chỉ là phần trích (hoặc mô tả cực ngắn + trích); không bịa thêm đoạn reviewer dài. "
            "Format linh hoạt: hoặc <mô tả ngắn>. <văn bản trích xuất>, hoặc chỉ <văn bản trích> khi không cần mô tả. "
            "Toàn bộ caption ưu tiên quanh 75 ký tự. "
            "Không dùng cụm meta 'nhân vật chính', 'nữ chính', 'nam chính' trong caption; có thể dùng 'main' khi hợp giọng review. Hạn chế từ 'gã'; nếu không chắc thì dùng 'thanh niên'."
            "Phần <mô tả> (nếu có) tối đa 2 câu, không liệt kê khô, đọc mượt cho TTS. "
            "Nếu không có speech_and_narration thì caption chỉ gồm phần <mô tả>. "
            "Phần trích (nếu có) giữ nguyên chuỗi speech_and_narration đã được chuẩn hóa ở bước vision. "
            "Đồng thời phải tự rút ra một scaffold trung gian kiểu cũ: "
            "speaker_anchor = cách gọi ổn định nhất cho khung hiện tại; "
            "continuity_line = nhịp nối ngắn với khung trước khi thực sự cần; "
            "core_message_vi = 1 lõi nghĩa duy nhất, ngắn, sạch, tối đa khoảng 18 từ; "
            "speech_type = quote/thought/reaction/silence. "
            "Nếu context đã biết tên nhân vật, không hạ xuống các cách gọi mơ hồ như hắn/cô ta/người kia. "
            "carry_name_next phải giữ tên/nhãn ổn định nhất để dùng cho khung sau. "
            "Loại bỏ filler/từ rác như hihi, haha, hehe, ừm, hưm, a..., ah.... "
            "Nếu dài, tự bỏ ý phụ thay vì cắt lửng; không kết bằng ... hoặc …. "
            "Trả về JSON object nghiêm ngặt với đúng các key: "
            f"{json.dumps(SUMMARY_SCHEMA_HINT, ensure_ascii=False)}"
        )
        if self.instruction_prompt:
            system = f"{system}\n\nProject-specific instruction:\n{self.instruction_prompt}"

        user = {
            "vision_json": {
                "characters": payload.vision.characters,
                "actions": payload.vision.actions,
                "scene": payload.vision.scene,
                "ocr_text": payload.vision.ocr_text,
                "speech_and_narration": payload.vision.speech_and_narration,
                "detailed_scene_events": payload.vision.detailed_scene_events,
                "emotion": payload.vision.emotion,
                "objects": payload.vision.objects,
                "confidence": payload.vision.confidence,
                "uncertainty_notes": payload.vision.uncertainty_notes,
            },
            "session_window": payload.session_window,
            "chapter_rolling_summary": payload.chapter_rolling_summary,
            "retrieved_docs": payload.retrieved_docs,
            "evidence_packet": _json_ready(payload.evidence_packet),
            "context_packet": _json_ready(payload.context_packet),
            "requirements": [
                "Caption phải bám sát context truyện và dữ kiện ảnh.",
                "Trả thêm speaker_anchor / continuity_line / core_message_vi / speech_type để giữ continuity ổn định.",
                "Nếu speech_and_narration đã đủ: không ép thêm đoạn mô tả reviewer — có thể chỉ trích.",
                "Nếu context đã biết tên nhân vật: giữ nguyên ở speaker_anchor/carry_name_next; không đổi thành cách gọi mơ hồ.",
                "Phần mô tả (khi có) phải liền mạch với mạch truyện gần nhất "
                "(session_window/chapter summary/retrieved docs).",
                "Ưu tiên dùng speech_and_narration nguyên văn làm phần trích dẫn "
                "văn bản trong ảnh.",
                "Chỉ giữ thoại bong bóng hoặc dẫn truyện; không lấy "
                "logo/watermark/tên thương hiệu.",
                "continuity_line chỉ dùng khi thật sự giúp nối cảnh; nếu không cần thì để rỗng.",
                "carry_name_next phải là cách gọi ổn định nhất cho frame kế tiếp.",
                "Loại bỏ filler/từ rác kiểu hihi, haha, hehe, ừm, hưm, a..., ah....",
                "Phần mô tả cảnh (nếu cần) viết tiếng Việt tự nhiên, tối đa 2 câu.",
                "Toàn bộ caption ưu tiên quanh 75 ký tự.",
                "Nếu speech_and_narration rỗng thì chỉ trả phần mô tả, không được bịa phần trích dẫn.",
                "Caption cuối: hoặc <mô tả>. <trích>, hoặc chỉ <trích> khi mô tả không cần thiết.",
                "Nếu dài, tự bỏ ý phụ; không cắt lửng bằng ... hoặc ….",
                "Đặt needs_human_review=true khi bằng chứng yếu hoặc mơ hồ.",
            ],
        }

        body = {
            "model": self.model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.2,
        }

        raw = self.client.post_json("/chat/completions", body)
        text = _first_content(raw)
        try:
            data = _parse_json_object_from_model_text(text)
        except Exception as e:
            raise AIProviderError(
                f"Summary JSON parse failed: {e}",
                error_code="invalid_json",
                retryable=False,
            )

        model_caption = str(data.get("caption") or "").strip()
        extracted_text = str(
            payload.vision.speech_and_narration or payload.vision.ocr_text or ""
        ).strip()
        description_text = (
            model_caption
            or str(payload.vision.detailed_scene_events or payload.vision.scene or "").strip()
        )

        # Nếu model đã lồng sẵn đoạn trích, chỉ lấy phần mô tả trước đoạn trích để tránh lặp.
        normalized_model = _normalize_spaces(model_caption)
        normalized_extracted = _normalize_spaces(extracted_text)
        if normalized_model and normalized_extracted:
            pos = normalized_model.find(normalized_extracted)
            if pos >= 0:
                description_text = normalized_model[:pos].strip(" .")

        description_text = _ensure_natural_lead(
            description_text,
            has_previous_context=bool(payload.session_window),
        )
        intermediate_scaffold = _normalize_intermediate_scaffold(payload, data)
        final_caption = _compose_scaffold_caption(
            scaffold=intermediate_scaffold,
            description_text=description_text,
            extracted_text=extracted_text,
            has_previous_context=bool(payload.session_window),
        ) or _compose_tts_caption(description_text, extracted_text)
        resolved_refs: list[str] = []
        if payload.context_packet is not None:
            resolved_refs = [
                str(item.preferred_ref or "").strip()
                for item in payload.context_packet.resolved_entities
                if str(item.preferred_ref or "").strip()
            ]

        out = SummaryOutput(
            caption=final_caption or model_caption,
            reasoning_short=str(data.get("reasoning_short") or ""),
            needs_human_review=bool(data.get("needs_human_review", False)),
            caption_packet=CaptionPacket(
                panel_id=(
                    (payload.context_packet.panel_id if payload.context_packet else "")
                    or (payload.evidence_packet.panel_id if payload.evidence_packet else "")
                    or "panel"
                ),
                caption=final_caption or model_caption,
                description_part=description_text,
                quoted_part=extracted_text,
                references_used=resolved_refs,
                metadata={"intermediate_scaffold": intermediate_scaffold},
            ),
        )
        LOGGER.info(
            "summary_summarize:success model=%s caption_len=%s needs_review=%s quoted_len=%s",
            self.model,
            len(out.caption or ""),
            out.needs_human_review,
            len(extracted_text),
        )
        return out, AIResultMeta(
            provider=self.client.base_url,
            model=self.model,
            raw_response=raw,
            usage=_extract_usage(raw),
        )


class OpenAICompatibleEmbeddingAdapter(EmbeddingModelPort):
    def __init__(self, client: OpenAICompatibleClient, model: str):
        self.client = client
        self.model = model

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        LOGGER.info("embedding_embed:start model=%s count=%s", self.model, len(texts))
        body = {
            "model": self.model,
            "input": texts,
        }
        raw = self.client.post_json("/embeddings", body)
        data = raw.get("data") or []
        LOGGER.info(
            "embedding_embed:success model=%s vectors=%s",
            self.model,
            len(data) if isinstance(data, list) else 0,
        )
        vectors: list[list[float]] = []
        for item in data:
            emb = item.get("embedding") or []
            vectors.append([float(x) for x in emb])
        if len(vectors) != len(texts):
            raise AIProviderError(
                "Embedding size mismatch",
                error_code="embedding_size_mismatch",
                retryable=False,
            )
        return vectors
