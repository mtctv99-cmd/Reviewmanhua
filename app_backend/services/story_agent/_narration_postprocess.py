"""Deterministic narration cleanup before final validation."""

from __future__ import annotations

import re
from typing import Any

from app_backend.core.domain.ai_pipeline_models import NarrationPostProcessResult

_SPACE_RE = re.compile(r"\s+")
_TECHNICAL_PATTERNS = [
    re.compile(r"\bOCR\b", re.IGNORECASE),
    re.compile(r"\bFrame\b", re.IGNORECASE),
    re.compile(r"\btext\b", re.IGNORECASE),
    re.compile(r"\bkhung\s+hình\b", re.IGNORECASE),
    re.compile(r"\btrong\s+ảnh\b", re.IGNORECASE),
]
_NOISE_REPLACEMENTS = {
    "hihi": "",
    "haha": "",
    "hehe": "",
    "khụ khụ": "khụ",
    "hộc hộc": "thở dốc",
    "phòngngự": "phòng ngự",
    "phòngự": "phòng ngự",
    "linhlực": "linh lực",
    "kimđan": "kim đan",
}
_PROVIDER_PREFIX_RE = re.compile(
    r"^(?:generating\s+response|thinking|processing|đang\s+tạo\s+phản\s+hồi)\s*[:：\-–—]*\s*",
    re.IGNORECASE,
)


def postprocess_narration(
    text: str,
    summary_payload: dict[str, Any] | None,
    context_packet: dict[str, Any] | None,
    recent_narrations: list[str] | None,
    known_names: list[str] | None,
    max_chars: int = 240,
) -> dict[str, Any]:
    """Clean narration text without making any AI calls."""

    original = str(text or "")
    cleaned = original.strip()
    fixes: list[str] = []
    flags: list[str] = []

    cleaned = _remove_provider_prefix(cleaned, fixes)
    cleaned = _replace_noise(cleaned, fixes)
    cleaned = _remove_technical_tokens(cleaned, fixes)
    cleaned = _dedupe_repeated_clauses(cleaned, fixes)
    cleaned = _remove_repeated_recent_opener(cleaned, recent_narrations or [], fixes)
    cleaned = _normalize_spacing(cleaned)
    cleaned = _restore_required_ocr_quote(cleaned, context_packet or {}, fixes)
    cleaned = _quote_safe_trim(cleaned, max_chars, fixes, flags)
    cleaned = _normalize_spacing(cleaned)

    result = NarrationPostProcessResult(
        text_tts=cleaned,
        changed=cleaned != original,
        fixes=_dedup(fixes),
        flags=_dedup(flags),
    )
    return result.model_dump()


def _remove_provider_prefix(text: str, fixes: list[str]) -> str:
    cleaned = _PROVIDER_PREFIX_RE.sub("", text).strip()
    if cleaned != text:
        fixes.append("provider_prefix")
    return cleaned


def _replace_noise(text: str, fixes: list[str]) -> str:
    cleaned = text
    for old, new in _NOISE_REPLACEMENTS.items():
        updated = re.sub(re.escape(old), new, cleaned, flags=re.IGNORECASE)
        if updated != cleaned:
            fixes.append("noise_token")
            cleaned = updated
    return cleaned


def _remove_technical_tokens(text: str, fixes: list[str]) -> str:
    cleaned = text
    for pattern in _TECHNICAL_PATTERNS:
        updated = pattern.sub("", cleaned)
        if updated != cleaned:
            fixes.append("technical_token")
            cleaned = updated
    return cleaned


def _dedupe_repeated_clauses(text: str, fixes: list[str]) -> str:
    compressed = _dedupe_repeated_opening_phrase(text)
    if compressed != text:
        fixes.append("dedupe")
        text = compressed

    parts = re.split(r"([,;.!?]\s+)", text)
    if len(parts) < 3:
        return text

    output: list[str] = []
    previous_clause = ""
    changed = False
    for index in range(0, len(parts), 2):
        clause = parts[index]
        separator = parts[index + 1] if index + 1 < len(parts) else ""
        normalized = _clause_key(clause)
        if previous_clause and normalized and normalized == previous_clause:
            changed = True
            if output and output[-1].strip() in {",", ";"}:
                output.pop()
            output.append(separator)
            continue
        output.append(clause)
        if separator:
            output.append(separator)
        if normalized:
            previous_clause = normalized

    cleaned = "".join(output).strip()
    if changed:
        fixes.append("dedupe")
    return cleaned or text


def _dedupe_repeated_opening_phrase(text: str) -> str:
    match = re.match(r"^(.{6,80}?),\s*\1\b(.*)$", text, flags=re.IGNORECASE)
    if not match:
        return text
    return f"{match.group(1)}{match.group(2)}"


def _remove_repeated_recent_opener(
    text: str, recent_narrations: list[str], fixes: list[str]
) -> str:
    words = text.split()
    if len(words) < 5:
        return text
    opener = _word_key(" ".join(words[:4]))
    for narration in recent_narrations:
        recent_words = str(narration or "").split()
        if len(recent_words) < 4:
            continue
        if opener == _word_key(" ".join(recent_words[:4])):
            remainder = " ".join(words[4:]).lstrip(" ,;:-")
            if remainder:
                fixes.append("recent_opener")
                return remainder[0].upper() + remainder[1:]
    return text


def _restore_required_ocr_quote(text: str, context_packet: dict[str, Any], fixes: list[str]) -> str:
    if not text:
        return text
    for block in context_packet.get("ocr_blocks") or []:
        if not isinstance(block, dict):
            continue
        if str(block.get("type") or "").strip().lower() != "dialogue":
            continue
        if str(block.get("importance") or "").strip().lower() not in {"high", "medium"}:
            continue
        quote = str(block.get("translated_text") or block.get("raw_text") or "").strip()
        if not quote:
            continue
        quote_key = re.sub(r"[“”\"'.,!?;:…\s]+", " ", quote.lower()).strip()
        text_key = re.sub(r"[“”\"'.,!?;:…\s]+", " ", text.lower()).strip()
        if quote_key and quote_key not in text_key:
            updated = re.sub(r'"[^"]+"', f'"{quote}"', text, count=1)
            if updated != text:
                fixes.append("restored_required_ocr_quote")
                return updated
    return text


def _quote_safe_trim(text: str, max_chars: int, fixes: list[str], flags: list[str]) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text

    last_quote_start = text.rfind('"', 0, max_chars + 1)
    if last_quote_start != -1:
        quote_end = text.find('"', last_quote_start + 1)
        if quote_end != -1 and quote_end + 1 <= len(text):
            candidate = text[: quote_end + 1].strip()
            if len(candidate) <= max(max_chars, quote_end + 1):
                fixes.append("trim")
                return candidate

    candidate = text[:max_chars].rstrip()
    sentence_end = max(candidate.rfind("."), candidate.rfind("!"), candidate.rfind("?"))
    if sentence_end > max_chars // 2:
        candidate = candidate[: sentence_end + 1]
    elif " " in candidate:
        candidate = candidate.rsplit(" ", 1)[0].rstrip(" ,;:-")
    if candidate.count('"') % 2:
        candidate = candidate.rsplit('"', 1)[0].rstrip(" ,;:-")
        flags.append("trimmed_unclosed_quote")
    fixes.append("trim")
    return candidate


def _normalize_spacing(text: str) -> str:
    cleaned = _SPACE_RE.sub(" ", text).strip()
    cleaned = re.sub(r"\s+([,;.!?])", r"\1", cleaned)
    cleaned = re.sub(r"([:])\s*\"", r'\1 "', cleaned)
    cleaned = re.sub(r"\s+\"", ' "', cleaned)
    return cleaned.strip(" ,;:-")


def _clause_key(text: str) -> str:
    return _word_key(text).strip(" ,;.!?:-")


def _word_key(text: str) -> str:
    return re.sub(r"[^\wÀ-ỹ]+", " ", text.lower(), flags=re.UNICODE).strip()


def _dedup(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result
