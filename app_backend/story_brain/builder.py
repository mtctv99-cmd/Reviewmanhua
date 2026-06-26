"""WikiBuilder — auto-consolidate story brain sau mỗi run.

Chạy SAU khi NarrationAgent.run() hoàn tất 1 batch (1 chap). Nhiệm vụ:
1. Extract characters mới từ vision evidence → upsert vào DB.
2. Summarize chapter arc (beats) từ frame results → ghi rolling_summary.
3. Index frame facts vào memory_docs cho RAG.

Không phải agent loop (không tool-calling). Đơn giản: 1 LLM call gộp
evidence → structured output → ghi DB. Rẻ, predictable, dễ debug.

Khi không có LLM (router unavailable), skip consolidation — không block run.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from app_backend.story_brain.store import StoryBrainStore

logger = logging.getLogger("MKStudio.StoryBrain.WikiBuilder")

_CONSOLIDATE_SYSTEM = """\
Bạn là trợ lý phân tích truyện manhwa. Nhận danh sách evidence + narration
của 1 chap (nhiều frame), trả về JSON gồm:
1. characters: nhân vật xuất hiện (tên, ngoại hình, vai trò, giọng nói).
2. chapter_summary: tóm tắt chap dạng beats (HOOK/SETUP/CLIMAX/AFTERMATH).
3. key_facts: 3-5 sự kiện quan trọng nhất (cho RAG).

Output JSON duy nhất, không giải thích:
{
  "characters": [
    {"canonical_name": "...", "aliases": [...], "role": "...",
     "appearance": "...", "speech_style": "...", "status_notes": "..."}
  ],
  "chapter_summary": "HOOK: ... | SETUP: ... | CLIMAX: ... | AFTERMATH: ...",
  "key_facts": ["...", "...", "..."]
}
"""


class WikiBuilder:
    """Auto-consolidate story brain sau mỗi run."""

    def __init__(
        self,
        store: StoryBrainStore,
        router: Any | None = None,
        profile: Any | None = None,
    ) -> None:
        self._store = store
        self._router = router
        self._profile = profile

    async def consolidate(
        self,
        *,
        story_id: str,
        project_uid: str,
        chapter_index: int,
        frame_results: list[Any],
    ) -> dict[str, Any]:
        """Consolidate 1 chap sau run. Trả dict summary cho logging.

        Nếu router unavailable → skip, trả {"skipped": True}.
        """
        if not story_id or not frame_results:
            return {"skipped": True, "reason": "no_data"}

        # Build evidence digest cho LLM
        digest_lines: list[str] = []
        for r in frame_results:
            fi = getattr(r, "frame_index", "?")
            visual = getattr(r, "visual_event", "") or ""
            narration = getattr(r, "narration_text", "") or ""
            chars = getattr(r, "characters_visible", []) or []
            emotion = getattr(r, "emotion", "") or ""
            line = f"F{fi}: {visual}"
            if narration:
                line += f' → "{narration[:120]}"'
            if chars:
                line += f" [chars: {', '.join(chars[:4])}]"
            if emotion:
                line += f" ({emotion})"
            digest_lines.append(line)

        digest = "\n".join(digest_lines[:50])  # cap 50 frames

        # LLM call
        if self._router is None or not self._router.available_backends():
            # No LLM → fallback: chỉ index facts, không extract chars/summary
            self._index_facts_simple(story_id, frame_results)
            return {"skipped": True, "reason": "no_router", "facts_indexed": len(frame_results)}

        try:
            from app_backend.narration.ai.chat_port import ChatMessage

            messages = [
                ChatMessage(role="system", text=_CONSOLIDATE_SYSTEM),
                ChatMessage(
                    role="user",
                    text=f"Chap {chapter_index}, {len(frame_results)} frames:\n{digest}",
                ),
            ]
            result = await asyncio.to_thread(self._router.complete, messages, profile=self._profile)
            data = self._parse_json(result.text)
        except Exception as exc:
            logger.warning("wiki_builder.llm_failed: %s", exc)
            self._index_facts_simple(story_id, frame_results)
            return {"skipped": True, "reason": str(exc)}

        # Process characters
        chars_added = 0
        for char_raw in data.get("characters") or []:
            if not isinstance(char_raw, dict):
                continue
            name = str(char_raw.get("canonical_name") or "").strip()
            if not name:
                continue
            try:
                self._store.upsert_character(
                    story_id,
                    canonical_name=name,
                    aliases=list(char_raw.get("aliases") or []),
                    role=str(char_raw.get("role") or ""),
                    appearance=str(char_raw.get("appearance") or ""),
                    speech_style=str(char_raw.get("speech_style") or ""),
                    status_notes=str(char_raw.get("status_notes") or ""),
                    confidence=0.8,
                )
                chars_added += 1
            except Exception as exc:
                logger.warning("wiki_builder.char_upsert_failed name=%s: %s", name, exc)

        # Process chapter summary
        summary = str(data.get("chapter_summary") or "").strip()
        if summary:
            try:
                self._store.set_chapter_summary(
                    project_uid=project_uid,
                    story_id=story_id,
                    chapter_index=chapter_index,
                    rolling_summary=summary,
                )
            except Exception as exc:
                logger.warning("wiki_builder.chapter_summary_failed: %s", exc)

        # Index key facts
        facts = [str(f).strip() for f in (data.get("key_facts") or []) if str(f).strip()]
        self._index_facts(story_id, facts, chapter_index)

        return {
            "skipped": False,
            "characters_added": chars_added,
            "summary_len": len(summary),
            "facts_indexed": len(facts),
        }

    def _index_facts_simple(self, story_id: str, frame_results: list[Any]) -> None:
        """Fallback: index visual_event + narration_text as story_fact."""
        for r in frame_results:
            visual = str(getattr(r, "visual_event", "") or "").strip()
            if visual and visual != "extraction_failed":
                try:
                    self._store._svc.adapter.add_memory_doc(
                        story_id=story_id,
                        doc_type="story_fact",
                        content_text=visual[:300],
                        metadata={
                            "source": "wiki_builder_simple",
                            "frame_index": getattr(r, "frame_index", None),
                        },
                    )
                except Exception:
                    pass

    def _index_facts(self, story_id: str, facts: list[str], chapter_index: int) -> None:
        for fact in facts[:10]:
            try:
                self._store._svc.adapter.add_memory_doc(
                    story_id=story_id,
                    doc_type="story_fact",
                    content_text=fact[:500],
                    metadata={
                        "source": "wiki_builder",
                        "chapter_index": chapter_index,
                    },
                )
            except Exception:
                pass

    @staticmethod
    def _parse_json(text: str) -> dict[str, Any]:
        t = (text or "").strip()
        if t.startswith("```"):
            lines = t.split("\n")
            t = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
        try:
            obj = json.loads(t)
            return obj if isinstance(obj, dict) else {}
        except (json.JSONDecodeError, ValueError):
            start = t.find("{")
            if start >= 0:
                try:
                    return json.loads(t[start:])
                except (json.JSONDecodeError, ValueError):
                    return {}
            return {}
