"""ContextPacker — render ContextPack thành prompt block cho từng tool.

Tách khỏi models.py để giữ dataclass thuần data. Mỗi hàm render trả về
string sẵn sàng nối vào prompt; rỗng khi không có data (backward-compat).

Naming block giữ tiếng Việt + marker === ... === để khớp style prompt
hiện tại của WriterTool/VisionTool.
"""

from __future__ import annotations

from app_backend.story_brain.models import (
    ChapterArc,
    CharacterCard,
    ContextPack,
)

_MAX_ACTIVE_CHARS = 6
_MAX_CHAPTER_SUMMARIES = 3


def render_characters(chars: tuple[CharacterCard, ...]) -> str:
    """L2 block — nhân vật active của scene hiện tại."""
    if not chars:
        return ""
    lines: list[str] = ["=== NHÂN VẬT TRONG MẠCH (dùng tên + giọng đúng) ==="]
    for c in chars[:_MAX_ACTIVE_CHARS]:
        head = f"- {c.canonical_name}"
        if c.role:
            head += f" ({c.role})"
        lines.append(head)
        if c.aliases:
            lines.append(f"    tên gọi khác: {', '.join(c.aliases[:5])}")
        if c.appearance:
            lines.append(f"    ngoại hình: {c.appearance}")
        if c.speech_style:
            lines.append(f"    giọng nói: {c.speech_style}")
        if c.status_notes:
            lines.append(f"    trạng thái: {c.status_notes}")
        if c.catchphrase:
            lines.append(f'    câu cửa miệng: "{c.catchphrase}"')
    return "\n".join(lines)


def render_chapter_arcs(arcs: tuple[ChapterArc, ...]) -> str:
    """L3 block — tóm tắt vài chap gần nhất để giữ mạch dài."""
    if not arcs:
        return ""
    lines: list[str] = ["=== CHƯƠNG TRƯỚC (giữ mạch, KHÔNG kể lại) ==="]
    for arc in arcs[-_MAX_CHAPTER_SUMMARIES:]:
        lines.append(arc.display_short())
        for beat in arc.beats[:6]:
            lines.append(f"    • {beat}")
        if arc.emotional_arc:
            lines.append(f"    cảm xúc: {arc.emotional_arc}")
    return "\n".join(lines)


def render_lessons(lessons: tuple[str, ...]) -> str:
    """Lessons learned from user corrections / review pass."""
    if not lessons:
        return ""
    lines = ["=== BÀI HỌC ĐÃ HỌC (ưu tiên cao, áp dụng trước khi viết) ==="]
    for lesson in lessons[:5]:
        clean = str(lesson or "").strip()
        if clean:
            lines.append(f"- {clean}")
    return "\n".join(lines)


def _join(blocks: list[str]) -> str:
    return "\n\n".join(b for b in blocks if b and b.strip())


def for_writer(pack: ContextPack) -> str:
    """Writer cần 3 lớp: nhân vật + chap trước + RAG. (Style/tone đã ở system prompt.)"""
    return _join(
        [
            render_lessons(pack.lessons),
            render_characters(pack.active_characters),
            render_chapter_arcs(pack.chapter_summaries),
            pack.rag_block.strip(),
        ]
    )


def for_director(pack: ContextPack) -> str:
    """Đóng gói Brain dành riêng cho Director (lessons, active characters, chapters)."""
    return _join(
        [
            render_lessons(pack.lessons),
            render_characters(pack.active_characters),
            render_chapter_arcs(pack.chapter_summaries),
        ]
    )


def for_vision(pack: ContextPack) -> str:
    """Vision cần character cards (để re-identify nhân vật quen)."""
    return render_characters(pack.active_characters)


def for_critic(pack: ContextPack) -> str:
    """Critic cần nhân vật + RAG (để verify canon)."""
    return _join(
        [
            render_characters(pack.active_characters),
            pack.rag_block.strip(),
        ]
    )


def for_scene_planner(pack: ContextPack) -> str:
    """ScenePlanner cần chap trước (để bố cục pacing)."""
    return render_chapter_arcs(pack.chapter_summaries)
