"""BrainLoader — load BrainSeed từ DB, assemble ContextPack.

Đọc StoryContextService (đã có) để lấy characters + chapters, rồi biến
thành ContextPack immutable cho agent dùng.

L1 (style/tone) đã gộp vào system prompt Writer — loader KHÔNG xử lý nữa.
Pack chỉ còn: L2 Characters + L3 ChapterArcs + L4 RAG.

Khi story_id rỗng → trả ContextPack.empty(). Backward-compatible.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app_backend.story_brain.models import (
    BrainSeed,
    ChapterArc,
    CharacterCard,
    ContextPack,
)

logger = logging.getLogger("MKStudio.StoryBrain.Loader")

_MAX_CHAPTERS = 3
_MAX_ACTIVE_CHARS = 6


def _char_from_db(row: Any) -> CharacterCard:
    """Convert DB CharacterRecord → CharacterCard dataclass."""
    aliases_raw = getattr(row, "aliases", None) or []
    if isinstance(aliases_raw, str):
        try:
            aliases_raw = json.loads(aliases_raw)
        except (json.JSONDecodeError, ValueError):
            aliases_raw = [aliases_raw] if aliases_raw.strip() else []
    return CharacterCard(
        character_id=str(getattr(row, "character_id", "") or ""),
        canonical_name=str(getattr(row, "canonical_name", "") or ""),
        aliases=tuple(str(a) for a in aliases_raw if a),
        role=str(getattr(row, "role", "") or ""),
        appearance=str(getattr(row, "appearance_summary", "") or ""),
        speech_style=str(getattr(row, "speech_style", "") or ""),
        relationship_notes=str(getattr(row, "relationship_notes", "") or ""),
        status_notes=str(getattr(row, "status_notes", "") or ""),
        confidence=float(getattr(row, "confidence", 1.0) or 1.0),
        revealed_at_chapter=int(getattr(row, "revealed_at_chapter", 1) or 1),
    )


def _chapter_from_db(row: Any) -> ChapterArc:
    """Convert DB chapter row → ChapterArc dataclass."""
    if isinstance(row, dict):
        summary = str(row.get("rolling_summary", "") or "")
        chapter_index = int(row.get("chapter_index", 0) or 0)
        chapter_id = str(row.get("chapter_id", "") or "")
    else:
        summary = str(getattr(row, "rolling_summary", "") or "")
        chapter_index = int(getattr(row, "chapter_index", 0) or 0)
        chapter_id = str(getattr(row, "chapter_id", "") or "")
    beats = [p.strip() for p in summary.split("|") if p.strip()] if summary else []
    return ChapterArc(chapter_index=chapter_index, chapter_id=chapter_id, beats=beats)


def load_seed(story_id: str, story_context_service: Any) -> BrainSeed:
    """Load raw data từ DB cho 1 story. Trả BrainSeed rỗng nếu không tìm thấy."""
    if not story_id or not story_id.strip():
        return BrainSeed(story_id="")
    svc = story_context_service
    try:
        story = svc.adapter.get_story(story_id)
    except Exception:
        logger.warning("brain_loader.story_failed story=%s", story_id)
        return BrainSeed(story_id=story_id)
    if story is None:
        return BrainSeed(story_id=story_id)

    try:
        chars_raw = svc.adapter.get_characters(story_id)
        chars = tuple(_char_from_db(c) for c in chars_raw if c)
    except Exception:
        logger.warning("brain_loader.characters_failed story=%s", story_id)
        chars = ()

    try:
        chaps_raw = (
            svc.adapter.get_chapters(story_id) if hasattr(svc.adapter, "get_chapters") else []
        )
        arcs = tuple(_chapter_from_db(c) for c in chaps_raw[-_MAX_CHAPTERS:] if c)
    except Exception:
        logger.warning("brain_loader.chapters_failed story=%s", story_id)
        arcs = ()

    return BrainSeed(
        story_id=story_id,
        story_name=story.story_name,
        characters=chars,
        chapter_arcs=arcs,
    )


def build_pack(
    seed: BrainSeed,
    *,
    rag_block: str = "",
    active_char_ids: list[str] | None = None,
    lessons: tuple[str, ...] = (),
) -> ContextPack:
    """Biến BrainSeed → ContextPack sẵn sàng inject vào prompt.

    active_char_ids: lọc chỉ chars xuất hiện trong scene hiện tại.
    Nếu None → inject tất cả chars (max 6).
    """
    if not seed.story_id:
        return ContextPack.empty()

    if active_char_ids is not None:
        active_set = set(active_char_ids)
        chars = tuple(c for c in seed.characters if c.character_id in active_set)
    else:
        chars = seed.characters[:_MAX_ACTIVE_CHARS]

    arcs = seed.chapter_arcs[-_MAX_CHAPTERS:]

    return ContextPack(
        story_id=seed.story_id,
        active_characters=chars,
        chapter_summaries=arcs,
        lessons=lessons,
        rag_block=rag_block,
    )


def load_context_pack(
    story_id: str,
    story_context_service: Any,
    *,
    rag_block: str = "",
    active_char_ids: list[str] | None = None,
) -> ContextPack:
    """Convenience: load + build in one call. Also loads lessons."""
    seed = load_seed(story_id, story_context_service)
    lessons: tuple[str, ...] = ()
    if story_id and story_id.strip():
        try:
            lessons_raw = story_context_service.adapter.list_lessons(
                story_id,
                scope="writer",
                limit=10,
            )
            lessons = tuple(l.rule_text for l in lessons_raw if l.rule_text.strip())
        except Exception:
            logger.warning("brain_loader.lessons_failed story=%s", story_id)
    return build_pack(seed, rag_block=rag_block, active_char_ids=active_char_ids, lessons=lessons)
