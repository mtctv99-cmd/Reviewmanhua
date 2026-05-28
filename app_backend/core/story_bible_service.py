from __future__ import annotations

import re
from typing import Any

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter

_BIBLE_SECTIONS = {
    "character": "characters",
    "glossary": "glossary",
    "translation_rule": "translation_rules",
    "tone_rule": "tone",
    "world_rule": "world_rules",
    "timeline": "timeline",
}


class StoryBibleService:
    def __init__(self, adapter: StoryContextSQLiteAdapter):
        self.adapter = adapter

    def get_bible_snapshot(
        self, story_id: str, project_story_bible: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        profile = self.adapter.get_story_profile(story_id)
        snapshot: dict[str, Any] = {
            "story_id": story_id,
            "story_name": profile.story_name,
            "characters": {},
            "glossary": {},
            "translation_rules": {},
            "tone": {
                "tone": profile.tone,
                "style_guide": profile.style_guide,
                "narration_notes": profile.narration_notes,
                "tts_notes": profile.tts_notes,
                "forbidden_patterns": profile.forbidden_patterns,
                "writing_language": profile.writing_language,
            },
            "world_rules": [profile.world_rules] if profile.world_rules else [],
            "timeline": [],
            "locked_terms": {},
        }
        if isinstance(project_story_bible, dict):
            self._merge_project_bible(snapshot, project_story_bible)
        for char in self.adapter.get_characters(story_id):
            snapshot["characters"][char.character_id] = {
                "name": char.canonical_name,
                "aliases": char.aliases,
                "role": char.role,
                "gender_hint": char.gender_hint,
                "speech_style": char.speech_style,
                "relationship_notes": char.relationship_notes,
                "status_notes": char.status_notes,
                "confidence": char.confidence,
                "source": "profile_character",
                "locked": False,
            }
        for doc in self.adapter.get_lore_docs(story_id):
            key = doc.entities[0] if doc.entities else doc.content[:48]
            snapshot["world_rules"].append(
                {
                    "key": key,
                    "content": doc.content,
                    "doc_type": doc.doc_type,
                    "tags": doc.tags,
                    "priority": doc.priority,
                    "source": doc.source or "story_lore",
                }
            )
        for entry in self.adapter.list_bible_entries(story_id):
            section = _BIBLE_SECTIONS.get(entry.entry_type)
            if not section:
                continue
            value = dict(entry.value or {})
            value.setdefault("source", entry.source)
            value.setdefault("confidence", entry.confidence)
            value.setdefault("locked", entry.locked)
            if section in {"characters", "glossary", "translation_rules"}:
                snapshot[section][entry.key] = value
                if entry.locked and section in {"glossary", "translation_rules"}:
                    snapshot["locked_terms"][entry.key] = value
            elif section == "tone":
                snapshot["tone"][entry.key] = value
            elif section in {"world_rules", "timeline"}:
                snapshot[section].append({"key": entry.key, **value})
        return snapshot

    def _merge_project_bible(self, snapshot: dict[str, Any], project_bible: dict[str, Any]) -> None:
        if project_bible.get("narrator_voice"):
            snapshot["tone"]["narrator_voice"] = project_bible.get("narrator_voice")
        if isinstance(project_bible.get("forbidden_phrases"), list):
            snapshot["tone"]["forbidden_phrases"] = project_bible.get("forbidden_phrases")
        if isinstance(project_bible.get("xung_ho_policy"), dict):
            snapshot["translation_rules"]["xung_ho_policy"] = {
                "value": project_bible.get("xung_ho_policy"),
                "source": "project_settings",
                "locked": False,
                "confidence": 1.0,
            }

    def merge_running_glossary(
        self, running_glossary: dict[str, Any] | None, scene_outline: dict[str, Any] | None
    ) -> dict[str, Any]:
        merged = dict(running_glossary or {})
        outline = scene_outline if isinstance(scene_outline, dict) else {}
        glossary = outline.get("glossary") if isinstance(outline.get("glossary"), dict) else {}
        for term, value in glossary.items():
            clean = self._safe_text(term)
            if not clean:
                continue
            if isinstance(value, dict):
                payload = dict(value)
            else:
                payload = {"definition": self._safe_text(value)}
            payload.setdefault("source", "scene_outline")
            payload.setdefault("locked", False)
            payload.setdefault("confidence", 0.6)
            merged[clean] = payload
        return merged

    def extract_bible_slice(
        self,
        *,
        snapshot: dict[str, Any],
        ocr_blocks: list[dict[str, Any]] | None = None,
        scene_outline: dict[str, Any] | None = None,
        running_glossary: dict[str, Any] | None = None,
        recent_frames: list[dict[str, Any]] | None = None,
        previous_bible_slice: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        outline = scene_outline if isinstance(scene_outline, dict) else {}
        search_text = self._build_search_text(ocr_blocks or [], outline, recent_frames or [])
        previous = previous_bible_slice if isinstance(previous_bible_slice, dict) else {}
        characters = self._match_map(
            snapshot.get("characters"), search_text, previous.get("characters")
        )
        merged_glossary = {
            **(snapshot.get("glossary") if isinstance(snapshot.get("glossary"), dict) else {}),
            **(running_glossary or {}),
        }
        glossary = self._match_map(merged_glossary, search_text, previous.get("glossary"))
        translation_rules = dict(
            snapshot.get("translation_rules")
            if isinstance(snapshot.get("translation_rules"), dict)
            else {}
        )
        locked_terms = {
            term: value
            for term, value in snapshot.get("locked_terms", {}).items()
            if self._contains_term(search_text, term) or term in glossary
        }
        recent_terms: list[str] = []
        for frame in recent_frames or []:
            if isinstance(frame, dict):
                recent_terms.extend(
                    self._safe_text(term) for term in frame.get("important_terms") or []
                )
        active_terms = sorted(
            set(term for term in [*glossary.keys(), *locked_terms.keys(), *recent_terms] if term)
        )[:12]
        return {
            "characters": characters,
            "glossary": glossary,
            "translation_rules": translation_rules,
            "tone": snapshot.get("tone") if isinstance(snapshot.get("tone"), dict) else {},
            "world_rules": (snapshot.get("world_rules") or [])[:8],
            "recent_timeline": (snapshot.get("timeline") or [])[-3:],
            "locked_terms": locked_terms,
            "active_terms": active_terms,
        }

    def record_bible_suggestions(
        self,
        *,
        story_id: str,
        suggestions: list[dict[str, Any]] | None,
        source_stage: str,
        frame_index: int | None = None,
    ) -> list[str]:
        ids: list[str] = []
        for item in suggestions or []:
            if not isinstance(item, dict) or not item:
                continue
            rec = self.adapter.add_bible_suggestion(
                story_id=story_id,
                patch=item,
                source_stage=source_stage,
                source_frame_index=frame_index,
                reason=self._safe_text(item.get("reason")),
                confidence=float(item.get("confidence") or 0.0),
            )
            ids.append(rec.suggestion_id)
        return ids

    def approve_suggestion(self, story_id: str, suggestion_id: str) -> dict[str, Any]:
        suggestions = self.adapter.list_bible_suggestions(story_id)
        suggestion = next((s for s in suggestions if s.suggestion_id == suggestion_id), None)
        if suggestion is None:
            raise ValueError("Không tìm thấy Bible suggestion.")
        patch = suggestion.patch or {}
        key = self._safe_text(patch.get("key") or patch.get("term") or patch.get("name"))
        if not key:
            raise ValueError("Bible suggestion thiếu key.")
        entry = self.adapter.upsert_bible_entry(
            story_id=story_id,
            entry_type=self._safe_text(patch.get("entry_type") or patch.get("type") or "glossary"),
            key=key,
            value=patch.get("value") if isinstance(patch.get("value"), dict) else patch,
            locked=bool(patch.get("locked", False)),
            source="ai_suggested",
            confidence=float(patch.get("confidence") or suggestion.confidence or 0.0),
        )
        self.adapter.update_bible_suggestion_status(story_id, suggestion_id, "approved")
        return {"approved": True, "entry_id": entry.entry_id}

    def reject_suggestion(self, story_id: str, suggestion_id: str) -> bool:
        updated = self.adapter.update_bible_suggestion_status(story_id, suggestion_id, "rejected")
        return updated is not None

    def _match_map(
        self,
        values: Any,
        search_text: str,
        previous_values: Any = None,
    ) -> dict[str, Any]:
        source = values if isinstance(values, dict) else {}
        matched: dict[str, Any] = {}
        for key, value in source.items():
            terms = [key]
            if isinstance(value, dict):
                for alias_key in ("aliases", "alias", "name", "canonical_name"):
                    alias_value = value.get(alias_key)
                    if isinstance(alias_value, list):
                        terms.extend(str(item) for item in alias_value)
                    elif alias_value:
                        terms.append(str(alias_value))
            if any(self._contains_term(search_text, term) for term in terms):
                matched[key] = value
        if not matched and isinstance(previous_values, dict):
            for key, value in list(previous_values.items())[:4]:
                matched[key] = value
        return matched

    def _build_search_text(
        self,
        ocr_blocks: list[dict[str, Any]],
        scene_outline: dict[str, Any],
        recent_frames: list[dict[str, Any]],
    ) -> str:
        parts: list[str] = []
        for block in ocr_blocks:
            if isinstance(block, dict):
                parts.append(self._safe_text(block.get("translated_text") or block.get("raw_text")))
        parts.append(self._safe_text(scene_outline.get("summary")))
        glossary = (
            scene_outline.get("glossary") if isinstance(scene_outline.get("glossary"), dict) else {}
        )
        parts.extend(str(key) for key in glossary.keys())
        for frame in recent_frames[-3:]:
            if isinstance(frame, dict):
                parts.append(self._safe_text(frame.get("key_ocr")))
                for term in frame.get("important_terms") or []:
                    parts.append(self._safe_text(term))
        return " ".join(part for part in parts if part).lower()

    def _contains_term(self, search_text: str, term: str) -> bool:
        clean = self._safe_text(term).lower()
        if not clean:
            return False
        if re.search(r"\w", clean):
            return clean in search_text
        return False

    def _safe_text(self, value: Any) -> str:
        return str(value or "").strip()
