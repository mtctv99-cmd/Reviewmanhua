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
    "caption": "<mô tả>. <văn bản trích xuất>",
    "reasoning_short": "...",
    "needs_human_review": False,
    "emotion": "...",
    "objects": ["..."],
    "confidence": 0.0,
    "uncertainty_notes": "...",
}


SUMMARY_SCHEMA_HINT = {
    "caption": "...",
    "reasoning_short": "...",
    "needs_human_review": False,
}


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


class OpenAICompatibleClient:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout_sec: int = 60,
        max_retries: int = 3,
        backoff_sec: float = 1.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries
        self.backoff_sec = backoff_sec

    def _base_has_v1_prefix(self) -> bool:
        try:
            parsed = urlparse(self.base_url)
            path = (parsed.path or "").rstrip("/")
            return path.endswith("/v1")
        except Exception:
            return False

    def _endpoint_candidates(self, endpoint: str) -> list[str]:
        endpoint = endpoint or ""
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"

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

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def post_json(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        endpoints = self._endpoint_candidates(endpoint)
        last_error: Exception | None = None
        model_name = str(payload.get("model") or "").strip()
        LOGGER.info(
            "provider_post_json:start endpoint=%s candidates=%s model=%s",
            endpoint,
            endpoints,
            model_name or "<none>",
        )
        for attempt in range(1, self.max_retries + 1):
            should_retry = False
            for endpoint_variant in endpoints:
                url = f"{self.base_url}{endpoint_variant}"
                try:
                    resp = requests.post(
                        url,
                        headers=self._headers(),
                        json=payload,
                        timeout=self.timeout_sec,
                    )

                    # Route fallback: if not found, try next endpoint variant.
                    if resp.status_code == 404 and endpoint_variant != endpoints[-1]:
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
                                f"{resp.text[:250]}"
                                + (f" model={model_name}" if model_name else "")
                            ),
                            error_code=f"http_{resp.status_code}",
                            retryable=False,
                        )
                    LOGGER.info(
                        "provider_post_json:success endpoint=%s model=%s status=%s attempt=%s",
                        endpoint_variant,
                        model_name or "<none>",
                        resp.status_code,
                        attempt,
                    )
                    return resp.json()
                except (requests.Timeout, requests.ConnectionError) as e:
                    last_error = e
                    LOGGER.warning(
                        "provider_post_json:network_error endpoint=%s model=%s attempt=%s error=%s",
                        endpoint_variant,
                        model_name or "<none>",
                        attempt,
                        e,
                    )
                    should_retry = True
                    break
                except AIProviderError as e:
                    last_error = e
                    LOGGER.warning(
                        "provider_post_json:provider_error endpoint=%s model=%s attempt=%s retryable=%s error=%s",
                        endpoint_variant,
                        model_name or "<none>",
                        attempt,
                        e.retryable,
                        e,
                    )
                    if not e.retryable:
                        raise
                    should_retry = True
                    break

            if not should_retry:
                break
            if attempt >= self.max_retries:
                break
            time.sleep(self.backoff_sec * attempt)

        if isinstance(last_error, AIProviderError):
            raise last_error
        raise AIProviderError(
            f"Provider unavailable: {last_error}",
            error_code="network_unavailable",
            retryable=True,
        )

    def get_json(self, endpoint: str) -> dict[str, Any]:
        endpoints = self._endpoint_candidates(endpoint)
        last_error: Exception | None = None
        LOGGER.info(
            "provider_get_json:start endpoint=%s candidates=%s",
            endpoint,
            endpoints,
        )
        for attempt in range(1, self.max_retries + 1):
            should_retry = False
            for endpoint_variant in endpoints:
                url = f"{self.base_url}{endpoint_variant}"
                try:
                    resp = requests.get(
                        url,
                        headers=self._headers(),
                        timeout=self.timeout_sec,
                    )

                    if resp.status_code == 404 and endpoint_variant != endpoints[-1]:
                        continue

                    if resp.status_code >= 500 or resp.status_code == 429:
                        raise AIProviderError(
                            f"Provider temporary error: {resp.status_code} endpoint={endpoint_variant}",
                            error_code=f"http_{resp.status_code}",
                            retryable=True,
                        )
                    if resp.status_code >= 400:
                        raise AIProviderError(
                            f"Provider request failed: {resp.status_code} endpoint={endpoint_variant} {resp.text[:250]}",
                            error_code=f"http_{resp.status_code}",
                            retryable=False,
                        )
                    LOGGER.info(
                        "provider_get_json:success endpoint=%s status=%s attempt=%s",
                        endpoint_variant,
                        resp.status_code,
                        attempt,
                    )
                    return resp.json()
                except (requests.Timeout, requests.ConnectionError) as e:
                    last_error = e
                    LOGGER.warning(
                        "provider_get_json:network_error endpoint=%s attempt=%s error=%s",
                        endpoint_variant,
                        attempt,
                        e,
                    )
                    should_retry = True
                    break
                except AIProviderError as e:
                    last_error = e
                    LOGGER.warning(
                        "provider_get_json:provider_error endpoint=%s attempt=%s retryable=%s error=%s",
                        endpoint_variant,
                        attempt,
                        e.retryable,
                        e,
                    )
                    if not e.retryable:
                        raise
                    should_retry = True
                    break

            if not should_retry:
                break
            if attempt >= self.max_retries:
                break
            time.sleep(self.backoff_sec * attempt)

        if isinstance(last_error, AIProviderError):
            raise last_error
        raise AIProviderError(
            f"Provider unavailable: {last_error}",
            error_code="network_unavailable",
            retryable=True,
        )

    def list_models(self) -> list[str]:
        payload = self.get_json("/models")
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
        return items


def _extract_usage(payload: dict[str, Any]) -> AIUsage:
    usage = payload.get("usage") or {}
    return AIUsage(
        prompt_tokens=int(usage.get("prompt_tokens", 0) or 0),
        completion_tokens=int(usage.get("completion_tokens", 0) or 0),
        total_tokens=int(usage.get("total_tokens", 0) or 0),
    )


def _first_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices:
        raise AIProviderError(
            "No choices returned by provider",
            error_code="empty_choices",
            retryable=False,
        )
    message = (choices[0] or {}).get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        chunks: list[str] = []
        for c in content:
            if isinstance(c, dict):
                txt = c.get("text")
                if isinstance(txt, str):
                    chunks.append(txt)
        return "\n".join(chunks).strip()
    raise AIProviderError(
        "Provider content is empty", error_code="empty_content", retryable=False
    )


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
            parsed.append(
                TextBlock(
                    block_id=str(block.get("block_id") or f"t{idx}"),
                    block_type=_safe_block_type(str(block.get("block_type") or "")),
                    raw_text=raw_text,
                    translated_text=translated_text or raw_text,
                    source_lang=source_lang,
                    is_story_text=bool(block.get("is_story_text", False)),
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
                        str(x).strip()
                        for x in (item.get("appearance") or [])
                        if str(x).strip()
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
            "identity_uncertain": "identity"
            in str(data.get("uncertainty_notes") or "").lower(),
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


class OpenAICompatibleVisionAdapter(VisionModelPort):
    def __init__(
        self, client: OpenAICompatibleClient, model: str, instruction_prompt: str = ""
    ):
        self.client = client
        self.model = model
        self.instruction_prompt = (instruction_prompt or "").strip()

    def _request_vision_payload(
        self, payload: VisionInput
    ) -> tuple[dict[str, Any], AIResultMeta]:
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
                "image_url": {
                    "url": f"data:{payload.mime_type};base64,{payload.image_b64}"
                },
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
            "(thanh niên/cô ta/hắn ta/ông ta) khi phù hợp ngữ cảnh.\n"
            "- nếu có bằng chứng mạnh nhân vật trung tâm/protagonist từ ảnh + "
            "context thì được gọi là main hoặc main nhà ta; nếu chưa chắc thì không "
            "gán main.\n"
            "- caption: nếu có văn bản => <mô tả 1-2 câu ngắn, gọn>. <văn bản trích "
            "xuất hoặc bản dịch tiếng Việt>; nếu không có văn bản => chỉ mô tả 1-2 "
            "câu, không thoại giả.\n"
            "- mô tả phải ngắn: ưu tiên 1 câu, chỉ dùng 2 câu khi thật sự cần; "
            "tránh câu dài lan man.\n"
            "- phần mô tả phải liền mạch như lời bình: có chuyển ý, có trọng tâm, "
            "tránh câu cụt/khô/kiểu liệt kê.\n"
            "- tránh các mở đầu vô hồn như: 'Trong ảnh có', 'Nhân vật đang', trừ "
            "khi không còn cách diễn đạt tự nhiên hơn.\n"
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
            "BẮT BUỘC dùng context "
            "(session_window/chapter_rolling_summary/retrieved_docs) để nối mạch kể chuyện.",
            "Viết mô tả như người kể chuyện thật: trơn, có nhịp, không liệt kê máy móc.",
            "Giữ mô tả ngắn gọn (1 câu là tốt nhất, tối đa 2 câu ngắn).",
            "Nếu gặp chữ Trung trong thoại/narration, hãy dịch sang tiếng Việt đúng "
            "ngữ cảnh, thiên về sắc thái Hán-Việt, không pinyin.",
            "Nếu gặp chữ Anh trong thoại/narration, hãy dịch sang tiếng Việt tự nhiên "
            "và phù hợp ngữ cảnh truyện.",
        ]
        hint = str(payload.hint_text or "").strip()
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
            data = json.loads(text)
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

    def extract_evidence(
        self, payload: VisionInput
    ) -> tuple[EvidencePacket, AIResultMeta]:
        data, meta = self._request_vision_payload(payload)
        hint_packet: dict[str, Any] = {}
        try:
            hint_packet = json.loads(str(payload.hint_text or "") or "{}")
        except Exception:
            hint_packet = {}
        panel_id = str(hint_packet.get("frame_id") or "panel")
        return _build_evidence_packet(data, payload, panel_id), meta

    def extract_facts(self, payload: VisionInput) -> tuple[VisionOutput, AIResultMeta]:
        LOGGER.info("vision_extract:start model=%s has_image_b64=%s has_image_url=%s", self.model, bool(payload.image_b64), bool(payload.image_url))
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
            detailed_scene_events=str(
                data.get("detailed_scene_events") or data.get("scene") or ""
            ),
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
    def __init__(
        self, client: OpenAICompatibleClient, model: str, instruction_prompt: str = ""
    ):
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
            "BẮT BUỘC viết liền mạch theo dòng diễn biến, ưu tiên dùng từ nối tự "
            "nhiên (ví dụ: Trong cảnh này, Ngay sau đó, Cùng lúc đó). "
            "Khi dùng speech_and_narration (văn bản trích từ ảnh), phải giữ nguyên "
            "đúng chuỗi đã được vision trả ra; nếu vision đã dịch sang tiếng Việt thì "
            "không được tự dịch lại hay sửa nghĩa. "
            "Chỉ giữ thoại bong bóng hoặc dẫn truyện; loại bỏ logo, watermark, tên "
            "thương hiệu, chữ trang trí. "
            "caption BẮT BUỘC theo format: <mô tả>. <văn bản trích xuất>. "
            "Phần <mô tả> tối đa 2 câu, không liệt kê khô, đọc mượt cho TTS. "
            "Nếu không có speech_and_narration thì caption chỉ gồm phần <mô tả>. "
            "Phần <văn bản trích xuất> giữ nguyên chuỗi speech_and_narration đã được chuẩn hóa ở bước vision. "
            "Trả về JSON object nghiêm ngặt với đúng các key: "
            f"{json.dumps(SUMMARY_SCHEMA_HINT, ensure_ascii=False)}"
        )
        if self.instruction_prompt:
            system = (
                f"{system}\n\nProject-specific instruction:\n{self.instruction_prompt}"
            )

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
                "Phần mô tả phải liền mạch với mạch truyện gần nhất "
                "(session_window/chapter summary/retrieved docs).",
                "Ưu tiên dùng speech_and_narration nguyên văn làm phần trích dẫn "
                "văn bản trong ảnh.",
                "Chỉ giữ thoại bong bóng hoặc dẫn truyện; không lấy "
                "logo/watermark/tên thương hiệu.",
                "Phần mô tả cảnh phải viết lại bằng tiếng Việt tự nhiên, tối đa 2 câu.",
                "Nếu speech_and_narration rỗng thì chỉ trả phần mô tả, không được bịa phần trích dẫn.",
                "Caption cuối cùng phải đúng định dạng: <mô tả>. <văn bản trích xuất>.",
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
            data = json.loads(text)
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
            or str(
                payload.vision.detailed_scene_events or payload.vision.scene or ""
            ).strip()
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

        final_caption = _compose_tts_caption(description_text, extracted_text)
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
        LOGGER.info("embedding_embed:success model=%s vectors=%s", self.model, len(data) if isinstance(data, list) else 0)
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
