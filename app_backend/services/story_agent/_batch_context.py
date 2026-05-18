from __future__ import annotations

import re
from collections import Counter
from typing import Any

from app_backend.services.story_agent._text_utils import _safe_text

DEFAULT_WINDOW_SIZE = 15
_OVERUSED_STYLE_WORDS = ["lạnh", "sát ý", "thế cục", "khí"]
_ALIAS_HINT_RE = re.compile(
    r"(?:gọi|được gọi|danh xưng|biệt danh)[^\n“”\"]*[“\"]([^“”\"]{2,40})[”\"]", re.IGNORECASE
)
_ALIAS_PLAIN_RE = re.compile(
    r"gọi\s+[^\n]{0,20}\s+là\s+([A-ZÀ-Ỵ][\wÀ-ỹ]*(?:\s+[A-ZÀ-Ỵ][\wÀ-ỹ]*){1,4})", re.IGNORECASE
)
_PROPER_NAME_RE = re.compile(r"\b([A-ZÀ-Ỵ][\wÀ-ỹ]*(?:\s+[A-ZÀ-Ỵ][\wÀ-ỹ]*){1,4})\b")
_NAME_REVEAL_RE = re.compile(
    r"Tên\s+([A-ZÀ-Ỵ][\wÀ-ỹ]*(?:\s+[A-ZÀ-Ỵ][\wÀ-ỹ]*){1,4})\s+xuất hiện", re.IGNORECASE
)
_GENERIC_NAME_STOPWORDS = {
    "Một người",
    "Đám người",
    "Mọi người",
    "Tổng bộ Griffin",
    "Griffin",
}


def _block_text(block: dict[str, Any]) -> str:
    return _safe_text(
        block.get("translated_text")
        or block.get("content")
        or block.get("translated")
        or block.get("raw_text")
        or block.get("raw")
    )


def _important_blocks(evidence: dict[str, Any]) -> list[str]:
    blocks = evidence.get("ocr_blocks") if isinstance(evidence.get("ocr_blocks"), list) else []
    result: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        text = _block_text(block)
        if not text:
            continue
        importance = _safe_text(block.get("importance")).lower()
        confidence = 0.0
        try:
            confidence = float(block.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if importance == "high" or confidence >= 0.9:
            result.append(text)
    return result


def _candidate_names_from_evidence(evidence: dict[str, Any]) -> list[str]:
    candidates: list[str] = []
    for character in evidence.get("characters_visible") or []:
        if not isinstance(character, dict):
            continue
        for key in ("display_hint", "label", "name", "matched_character_id"):
            value = _safe_text(character.get(key))
            if value:
                candidates.append(value)
    for text in _important_blocks(evidence):
        for match in _PROPER_NAME_RE.findall(text):
            if match not in _GENERIC_NAME_STOPWORDS:
                candidates.append(match)
    return candidates


def _extract_aliases(texts: list[str], name: str) -> list[str]:
    aliases: list[str] = []
    for text in texts:
        for alias in list(_ALIAS_HINT_RE.findall(text)) + list(_ALIAS_PLAIN_RE.findall(text)):
            clean = _safe_text(alias).strip(" .,;:!?…")
            if clean and clean != name and clean not in aliases:
                aliases.append(clean)
    return aliases[:6]


def _extract_main_character(
    frame_indices: list[int], evidence_by_frame: dict[int, dict[str, Any]], texts: list[str]
) -> dict[str, Any] | None:
    counts: Counter[str] = Counter()
    for frame_index in frame_indices:
        evidence = evidence_by_frame.get(frame_index) or {}
        event = _safe_text(evidence.get("key_event") or evidence.get("visual_event"))
        for reveal in _NAME_REVEAL_RE.findall(event):
            clean = _safe_text(reveal)
            if clean and clean not in _GENERIC_NAME_STOPWORDS:
                counts[clean] += 5
        for candidate in _candidate_names_from_evidence(evidence):
            counts[candidate] += 1
    if not counts:
        return None
    name = counts.most_common(1)[0][0]
    aliases = _extract_aliases(texts, name)
    return {
        "char_id": "main_1",
        "name": name,
        "aliases": aliases,
        "allowed_refs": [name, "hắn"],
        "forbidden_refs": ["người kia", "nhân vật", "nhân vật chính", "thanh niên lạ"],
        "traits": [],
    }


def _build_beat_map(
    frame_indices: list[int], evidence_by_frame: dict[int, dict[str, Any]]
) -> list[dict[str, Any]]:
    beats: list[dict[str, Any]] = []
    for frame_index in frame_indices:
        evidence = evidence_by_frame.get(frame_index) or {}
        event = _safe_text(evidence.get("key_event") or evidence.get("visual_event"))
        important = _important_blocks(evidence)
        beat = event or (important[0] if important else "")
        if beat:
            beats.append({"frame": frame_index, "beat": beat[:220]})
    return beats[:30]


def _phrase_counts(texts: list[str]) -> Counter[str]:
    counter: Counter[str] = Counter()
    lowered = "\n".join(texts).lower()
    for word in _OVERUSED_STYLE_WORDS:
        counter[word] = lowered.count(word)
    return counter


def build_window_story_context(
    *,
    window_id: str,
    frame_indices: list[int],
    evidence_by_frame: dict[int, dict[str, Any]],
    previous_global_context: dict[str, Any] | None,
) -> dict[str, Any]:
    previous_global_context = (
        previous_global_context if isinstance(previous_global_context, dict) else {}
    )
    important_texts: list[str] = []
    events: list[str] = []
    for frame_index in frame_indices:
        evidence = evidence_by_frame.get(frame_index) or {}
        event = _safe_text(evidence.get("key_event") or evidence.get("visual_event"))
        if event:
            events.append(event)
        important_texts.extend(_important_blocks(evidence))

    all_texts = events + important_texts
    main_character = _extract_main_character(frame_indices, evidence_by_frame, all_texts)
    summary_parts = []
    if main_character:
        aliases = ", ".join(main_character.get("aliases") or [])
        summary_parts.append(
            f"{main_character['name']} xuất hiện" f" với các danh xưng {aliases}."
            if aliases
            else f"{main_character['name']} xuất hiện."
        )
    summary_parts.extend(events[:5])
    arc_summary = " ".join(part for part in summary_parts if part).strip()

    frame_range = [min(frame_indices), max(frame_indices)] if frame_indices else [0, 0]
    phrase_counts = _phrase_counts(all_texts)
    avoid_words = [word for word in _OVERUSED_STYLE_WORDS if phrase_counts[word] >= 2]
    if not avoid_words:
        avoid_words = _OVERUSED_STYLE_WORDS[:]

    relationship_map = previous_global_context.get("relationship_map")
    open_threads = previous_global_context.get("open_threads")
    return {
        "window_id": window_id,
        "frame_range": frame_range,
        "arc_summary": arc_summary,
        "current_conflict": _safe_text(previous_global_context.get("current_conflict")),
        "main_characters": [main_character] if main_character else [],
        "relationship_map": relationship_map if isinstance(relationship_map, dict) else {},
        "beat_map": _build_beat_map(frame_indices, evidence_by_frame),
        "tone_curve": ["dark_action", "drama", "build_up"],
        "important_ocr": important_texts[:30],
        "open_threads": open_threads[:8] if isinstance(open_threads, list) else [],
        "style_contract": {
            "voice": "manhua dark action, drama, kể video ngắn, có chút genz vừa phải",
            "sentence_shape": "một câu gọn, có nhịp nối, không văn báo cáo",
            "avoid_words_if_overused": avoid_words,
            "avoid_phrases": ["một giọng nói vang lên", "nhân vật chính", "trong khung hình"],
        },
    }


def update_global_story_context(
    previous_global_context: dict[str, Any] | None,
    window_context: dict[str, Any],
    *,
    last_completed_window: str,
) -> dict[str, Any]:
    previous_global_context = (
        previous_global_context if isinstance(previous_global_context, dict) else {}
    )
    previous_locked = previous_global_context.get("locked_characters")
    locked_characters = dict(previous_locked) if isinstance(previous_locked, dict) else {}
    for character in window_context.get("main_characters") or []:
        if isinstance(character, dict) and _safe_text(character.get("char_id")):
            locked_characters[_safe_text(character.get("char_id"))] = character

    previous_summary = _safe_text(previous_global_context.get("chapter_summary_so_far"))
    window_summary = _safe_text(window_context.get("arc_summary"))
    chapter_summary = previous_summary
    if window_summary and window_summary not in previous_summary:
        chapter_summary = " ".join(
            item for item in [previous_summary, window_summary] if item
        ).strip()

    relationship_map = window_context.get("relationship_map") or previous_global_context.get(
        "relationship_map"
    )
    open_threads = window_context.get("open_threads") or previous_global_context.get("open_threads")
    style_contract = (
        window_context.get("style_contract")
        if isinstance(window_context.get("style_contract"), dict)
        else {}
    )
    previous_style = (
        previous_global_context.get("style_memory")
        if isinstance(previous_global_context.get("style_memory"), dict)
        else {}
    )
    recent_openers = (
        style_contract.get("recent_openers") or previous_style.get("recent_openers") or []
    )
    overused_words = style_contract.get("avoid_words_if_overused") or []

    return {
        "last_completed_window": last_completed_window,
        "chapter_summary_so_far": chapter_summary,
        "current_conflict": _safe_text(window_context.get("current_conflict")),
        "locked_characters": locked_characters,
        "relationship_map": relationship_map if isinstance(relationship_map, dict) else {},
        "open_threads": list(open_threads)[:8] if isinstance(open_threads, list) else [],
        "style_memory": {
            "recent_openers": (
                list(recent_openers)[-10:] if isinstance(recent_openers, list) else []
            ),
            "overused_words": list(overused_words) if isinstance(overused_words, list) else [],
        },
    }
