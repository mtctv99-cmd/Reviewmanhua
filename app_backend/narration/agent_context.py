from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from app_backend.narration.models import CharLocks, Draft, Evidence, Scene
from app_backend.narration.visual_history import append_visual_event

logger = logging.getLogger("MKStudio.Narration.Agent.Context")

_COMPRESS_SYSTEM_PROMPT = """\
Bạn là trợ lý biên kịch manhwa. Nhiệm vụ của bạn là cập nhật và nén bản tóm tắt diễn biến chính của câu chuyện từ đầu chương đến hiện tại.
Đầu vào gồm:
1. Bản tóm tắt cũ (nếu có).
2. Kịch bản chi tiết của các phân cảnh mới nhất.

Hãy tạo ra một bản tóm tắt cốt truyện mới cập nhật:
- Viết bằng tiếng Việt tự nhiên, cực kỳ súc tích (tối đa 150-200 từ).
- Chỉ tập trung vào hành động, sự kiện cốt lõi, sự thay đổi trạng thái của các nhân vật chính.
- TUYỆT ĐỐI KHÔNG chứa thông tin OCR, không chứa lời thoại cụ thể, không chứa ký tự tiếng Trung/tiếng Anh không dịch.
- Không mô tả từng khung hình riêng lẻ mà gộp thành mạch truyện liền mạch.

Đầu ra là đoạn văn duy nhất, không giải thích gì thêm.
"""


def tail_sentences(text: str, max_sentences: int = 2, max_chars: int = 180) -> str:
    """Return the last 1-2 sentences of a narration, for continuation hints.

    Option 2: the agent feeds this back to the Writer so frame N+1 can NOI
    tiep mach cua frame N (dung dai tu / connector) thay vi dung lai boi canh.
    Cat theo dau cau cuoi cung; gioi han do dai de prompt khong phinh.
    """
    clean = (text or "").strip()
    if not clean:
        return ""

    pieces = re.split(r"(?<=[.!?\u2026])\s+", clean)
    pieces = [p.strip() for p in pieces if p.strip()]
    if not pieces:
        return clean[-max_chars:]
    tail = " ".join(pieces[-max_sentences:]).strip()
    if len(tail) > max_chars:
        tail = tail[-max_chars:]
    return tail


def collect_recent_characters(scene_history: list[Any], registry: dict[str, Any]) -> list[str]:
    """Aggregate character IDs + recent visual states for Vision hint.

    Vision dùng để re-identify nhân vật quen. Trích xuất trạng thái visual
    gần nhất (quỳ, bị thương, cầm kiếm...) từ core_message/visual_event.
    """
    counts: dict[str, int] = {}
    for memory in scene_history:
        for char_id in memory.characters_introduced or []:
            cid = str(char_id).strip()
            if cid:
                counts[cid] = counts.get(cid, 0) + 1
    if not counts:
        return []
    # Sort theo tần suất xuất hiện giảm dần, chỉ lấy top 8.
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]

    out: list[str] = []
    for cid, n in ordered:
        # Dò tìm visual state gần nhất của nhân vật này từ history
        entry = registry.get(cid) or {}
        name = (
            str(entry.get("display_name") or entry.get("character_reference_lock") or cid)
            .strip()
            .lower()
        )
        rel = entry.get("relationships") or {}
        aliases = str(rel.get("aliases", "")).strip().lower() if isinstance(rel, dict) else ""
        names_to_match = [
            nm for nm in [name] + [a.strip() for a in aliases.split(",")] if len(nm) > 2
        ]

        recent_state = ""
        for memory in reversed(scene_history):
            text_to_search = f"{memory.last_visual_event} | {memory.core_message}".strip()
            if not text_to_search:
                continue
            text_lower = text_to_search.lower()
            if any(nm in text_lower for nm in names_to_match):
                state_cand = memory.last_visual_event or memory.core_message
                if state_cand:
                    recent_state = state_cand[:120].strip()
                    break

        if recent_state:
            out.append(f"{cid} ({n}x, recent state: {recent_state})")
        else:
            out.append(f"{cid} ({n}x)")
    return out


def collect_recent_emotions(scene_history: list[Any]) -> list[str]:
    """Last 4 scenes' emotion arc — gives Vision tone continuity hint."""
    out: list[str] = []
    for memory in scene_history:
        arc = (memory.emotion_arc or "").strip()
        if arc:
            out.append(arc)
    return out


async def update_chapter_progress_summary(
    run_state: Any,
    writer: Any,
    new_narrations: list[str],
    project_dir: Any = None,
) -> None:
    """Cập nhật tóm tắt tiến trình chương bằng LLM."""
    if not writer or not getattr(writer, "_router", None):
        return

    old_summary = run_state.chapter_progress_summary or "Chưa có diễn biến trước đó."
    new_text = "\n".join(new_narrations)

    user_content = (
        f"=== BẢN TÓM TẮT CŨ ===\n{old_summary}\n\n"
        f"=== DIỄN BIẾN MỚI ===\n{new_text}\n\n"
        f"Hãy cập nhật bản tóm tắt cốt truyện mới."
    )

    try:
        from app_backend.narration.ai.chat_port import ChatMessage

        messages = [
            ChatMessage(role="system", text=_COMPRESS_SYSTEM_PROMPT),
            ChatMessage(role="user", text=user_content),
        ]
        result = await asyncio.to_thread(
            writer._router.complete,
            messages,
            profile=writer._profile,
        )
        summary = (result.text or "").strip()
        if summary:
            run_state.chapter_progress_summary = summary
            logger.info("agent.chapter_progress_summary updated: %s", summary[:120])
            if project_dir:
                try:
                    prog_file = Path(project_dir) / "chapter_progress.txt"
                    prog_file.write_text(summary, encoding="utf-8")
                except Exception as exc:
                    logger.warning("agent.save_chapter_progress_failed: %s", exc)
    except Exception as exc:
        logger.warning("agent.compress_progress_summary failed, keeping old: %s", exc)
