"""StoryBrainStore — facade thân thiện trên StoryContextService.

Nhiệm vụ:
- Get/set style_profile (tone, forbidden, glossary, xung_ho_policy, examples).
- CRUD characters đơn giản hơn raw adapter (auto build CharacterCard).
- Set rolling_summary cho chapter (dùng bởi WikiBuilder sau run).
- List/find story có data thật (filter rác).

Đây là API mà UI tab "Story Brain" + WikiBuilder gọi tới. Tách khỏi
StoryContextService để giữ service đó là low-level adapter wrapper.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app_backend.core.story_context_service import StoryContextService
from app_backend.story_brain.models import CharacterCard

logger = logging.getLogger("MKStudio.StoryBrain.Store")


class StoryBrainStore:
    """High-level facade cho story context. Mọi UI/agent đụng vào DB
    qua đây thay vì gọi StoryContextService trực tiếp."""

    def __init__(self, svc: StoryContextService | None = None) -> None:
        self._svc = svc or StoryContextService.get_instance()

    # ------------------------------------------------------------------
    # Story-level
    # ------------------------------------------------------------------

    def list_stories_with_data(self) -> list[dict[str, Any]]:
        """Trả về stories có ít nhất 1 binding HOẶC có data thật.

        Filter: bỏ stories rỗng (0 char, 0 doc, 0 binding) — tránh leak
        rác fixture cũ ra UI dropdown.
        """
        out: list[dict[str, Any]] = []
        for s in self._svc.list_stories():
            bindings = self._svc.count_project_bindings_for_story(s.story_id)
            chars = len(self._svc.adapter.get_characters(s.story_id))
            try:
                docs = (
                    self._svc.adapter.count_memory_docs(s.story_id)
                    if hasattr(self._svc.adapter, "count_memory_docs")
                    else 0
                )
            except Exception:
                docs = 0
            if bindings == 0 and chars == 0 and docs == 0:
                continue
            out.append(
                {
                    "id": s.story_id,
                    "name": s.story_name,
                    "bindings": bindings,
                    "characters": chars,
                    "memory_docs": docs,
                }
            )
        return out

    def list_characters(self, story_id: str) -> list[CharacterCard]:
        out: list[CharacterCard] = []
        for c in self._svc.adapter.get_characters(story_id):
            aliases_raw = c.aliases or []
            if isinstance(aliases_raw, str):
                try:
                    aliases_raw = json.loads(aliases_raw)
                except (json.JSONDecodeError, ValueError):
                    aliases_raw = [aliases_raw] if aliases_raw.strip() else []
            out.append(
                CharacterCard(
                    character_id=c.character_id,
                    canonical_name=c.canonical_name,
                    aliases=tuple(str(a) for a in aliases_raw if a),
                    role=c.role or "",
                    appearance=c.appearance_summary or "",
                    speech_style=c.speech_style or "",
                    relationship_notes=c.relationship_notes or "",
                    status_notes=c.status_notes or "",
                    confidence=float(c.confidence or 1.0),
                )
            )
        return out

    def upsert_character(
        self,
        story_id: str,
        *,
        canonical_name: str,
        aliases: list[str] | None = None,
        role: str = "",
        appearance: str = "",
        speech_style: str = "",
        relationship_notes: str = "",
        status_notes: str = "",
        character_id: str | None = None,
        confidence: float = 1.0,
    ) -> CharacterCard:
        """Tạo hoặc update 1 character. Trả về CharacterCard sau ghi."""
        if not canonical_name.strip():
            raise ValueError("canonical_name không được rỗng.")
        record = self._svc.adapter.upsert_character(
            story_id=story_id,
            canonical_name=canonical_name.strip(),
            aliases=list(aliases or []),
            role=role.strip(),
            appearance_summary=appearance.strip(),
            speech_style=speech_style.strip(),
            relationship_notes=relationship_notes.strip(),
            status_notes=status_notes.strip(),
            character_id=character_id,
            confidence=confidence,
        )
        return CharacterCard(
            character_id=record.character_id,
            canonical_name=record.canonical_name,
            aliases=tuple(record.aliases or ()),
            role=record.role or "",
            appearance=record.appearance_summary or "",
            speech_style=record.speech_style or "",
            relationship_notes=record.relationship_notes or "",
            status_notes=record.status_notes or "",
            confidence=float(record.confidence or 1.0),
        )

    def delete_character(self, story_id: str, character_id: str) -> bool:
        if not hasattr(self._svc.adapter, "delete_character"):
            return False
        return bool(self._svc.adapter.delete_character(story_id, character_id))

    # ------------------------------------------------------------------
    # Chapter-level
    # ------------------------------------------------------------------

    def set_chapter_summary(
        self,
        *,
        project_uid: str,
        story_id: str,
        chapter_index: int,
        rolling_summary: str,
    ) -> str:
        """Ghi rolling_summary cho 1 chapter. Tự ensure_chapter nếu chưa có."""
        chapter_id = self._svc.ensure_chapter(
            project_uid=project_uid, story_id=story_id, chapter_index=chapter_index
        )
        if hasattr(self._svc.adapter, "update_chapter_summary"):
            self._svc.adapter.update_chapter_summary(
                chapter_id=chapter_id, rolling_summary=rolling_summary
            )
        return chapter_id
