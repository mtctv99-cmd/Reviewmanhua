"""Miscellaneous utility functions for AI adapter formatting/parsing."""

from __future__ import annotations

import json
import re
from typing import Any

TRANSPORT_PROFILE_OPENAI = "openai_compatible"
TRANSPORT_PROFILE_GEMINI = "gemini_native"
TRANSPORT_PROFILE_OLLAMA = "ollama"

_SUMMARY_SPEECH_TYPES = {"quote", "thought", "reaction", "silence"}
_SUMMARY_NOISE_TOKEN_PATTERN = re.compile(
    r"\b(?:hihi|hi hi|haha|ha ha|hehe|he he|ừm+|ưm+|hưm+|ờm+|a\.{1,}|ah\.{1,}|ơ\.{1,}|ờ\.{1,})\b",
    re.IGNORECASE,
)


def _format_context_hint_for_prompt(hint_text: str) -> str:
    hint = str(hint_text or "").strip()
    if not hint:
        return ""
    try:
        parsed = json.loads(hint)
    except Exception:
        return hint
    return f"```json\n{json.dumps(parsed, ensure_ascii=False, indent=2)}\n```"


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
    updated_messages.insert(0, {"role": "system", "content": hint})
    payload["messages"] = updated_messages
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
    from dataclasses import asdict, is_dataclass

    if is_dataclass(value):
        return _json_ready(asdict(value))
    if isinstance(value, dict):
        return {str(key): _json_ready(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_ready(item) for item in value]
    if isinstance(value, tuple):
        return [_json_ready(item) for item in value]
    return value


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
    payload: Any,
    data: dict[str, Any],
) -> dict[str, str]:
    from app_backend.core.ports.ai_models import SummaryInput

    if not isinstance(payload, SummaryInput):
        resolved_refs: list[str] = []
    else:
        resolved_refs = (
            [
                str(item.preferred_ref or "").strip()
                for item in payload.context_packet.resolved_entities
                if str(item.preferred_ref or "").strip()
            ]
            if payload.context_packet is not None
            else []
        )

    speaker_anchor = _strip_summary_noise(data.get("speaker_anchor") or "")
    if not speaker_anchor:
        speaker_anchor = resolved_refs[0] if resolved_refs else ""
    if not speaker_anchor:
        speaker_anchor = (
            _strip_summary_noise((payload.vision.characters or [""])[0])
            if hasattr(payload, "vision") and hasattr(payload.vision, "characters")
            else ""
        )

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
