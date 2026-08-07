"""OpenAI-compatible HTTP client with transport profile routing."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

import requests

from app_backend.core.ports.ai_ports import AIProviderError

from ._transport import (
    TRANSPORT_PROFILE_AUTO,
    TRANSPORT_PROFILE_GEMINI,
    TRANSPORT_PROFILE_OLLAMA,
    TRANSPORT_PROFILE_OPENAI,
    infer_transport_profile,
    normalize_transport_profile,
    transport_profile_label,
)
from ._utils import (
    _dedupe_keep_order,
    _ensure_json_mode_message_hint,
    _messages_to_gemini_payload,
    _messages_to_ollama_messages,
    _strip_model_prefix,
)

LOGGER = logging.getLogger("MKStudio.OpenAICompatible")


class OpenAICompatibleClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        transport_profile: str = TRANSPORT_PROFILE_AUTO,
        timeout_sec: int = 300,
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
                            f"Provider temporary error: {resp.status_code} "
                            f"endpoint={endpoint_variant}"
                            + (f" model={model_name}" if model_name else ""),
                            error_code=f"http_{resp.status_code}",
                            retryable=True,
                        )
                    if resp.status_code >= 400:
                        raise AIProviderError(
                            "Provider request failed: "
                            f"{resp.status_code} endpoint={endpoint_variant} "
                            f"{_response_text_utf8(resp)[:250]}"
                            + (f" model={model_name}" if model_name else ""),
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
                endpoint, payload, model_name, extra_headers=extra_headers
            )
        last_error: Exception | None = None
        for profile in self._transport_candidates():
            try:
                if profile == TRANSPORT_PROFILE_GEMINI:
                    return self._post_json_gemini_native(payload, model_name)
                if profile == TRANSPORT_PROFILE_OLLAMA:
                    return self._post_json_ollama_chat(payload, model_name)
                return self._post_json_openai_compatible(
                    endpoint, payload, model_name, extra_headers=extra_headers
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


def _response_text_utf8(resp: requests.Response) -> str:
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
    t = (text or "").lstrip()
    if t.startswith("data:"):
        return True
    first = (text or "").splitlines()[0].strip() if text else ""
    return first.startswith("data:")


def _parse_sse_openai_chat_completion(body: str) -> dict[str, Any] | None:
    if not _looks_like_openai_sse(body):
        return None
    parts: list[str] = []
    usage: dict[str, Any] | None = None
    model_id: str | None = None
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload_str = line[5:].strip()
        if not payload_str or payload_str == "[DONE]":
            continue
        try:
            chunk = json.loads(payload_str)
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


def _gemini_style_to_openai_chat(value: dict[str, Any]) -> dict[str, Any] | None:
    cands = value.get("candidates")
    if not isinstance(cands, list) or not cands:
        return None
    first = cands[0] if isinstance(cands[0], dict) else {}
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
        return None
    joined = "\n".join(texts)
    return {
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": joined},
                "finish_reason": "stop",
            }
        ]
    }


def _anthropic_envelope_to_openai_chat(value: dict[str, Any]) -> dict[str, Any] | None:
    if value.get("type") != "message":
        return None
    raw = value.get("content")
    if not isinstance(raw, list):
        return None
    return {
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": raw}, "finish_reason": "stop"}
        ]
    }


def _ollama_envelope_to_openai_chat(value: dict[str, Any]) -> dict[str, Any] | None:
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
        "Provider response must be a JSON object", error_code="invalid_json", retryable=False
    )


def _parse_first_json_value(text: str) -> Any:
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


def _parse_http_response_json_dict(resp: requests.Response) -> dict[str, Any]:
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
        "Provider response must be a JSON object", error_code="invalid_json", retryable=False
    )


def _parse_json_object_from_model_text(text: str) -> dict[str, Any]:
    obj = _parse_first_json_value(text)
    if not isinstance(obj, dict):
        raise ValueError("model JSON must be a JSON object")
    return obj


def _extract_usage(payload: dict[str, Any]) -> AIUsage:
    from app_backend.core.ports.ai_ports import AIUsage

    usage = payload.get("usage") or {}
    return AIUsage(
        prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
        completion_tokens=int(usage.get("completion_tokens", 0) or 0),
        total_tokens=int(usage.get("total_tokens", 0) or 0),
    )


def _text_from_content_block(block: Any) -> str:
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
            "No choices returned by provider", error_code="empty_choices", retryable=False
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
    raise AIProviderError("Provider content is empty", error_code="empty_content", retryable=False)
