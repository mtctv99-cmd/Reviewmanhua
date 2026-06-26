"""Tests cho StoryBrainStore + WikiBuilder (dùng tmp DB)."""

from __future__ import annotations

import json

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.core.story_context_service import StoryContextService
from app_backend.story_brain.builder import WikiBuilder
from app_backend.story_brain.store import StoryBrainStore


def _make_svc(tmp_path) -> StoryContextService:
    db = tmp_path / "test.db"
    adapter = StoryContextSQLiteAdapter(str(db))
    return StoryContextService(adapter)


# --------------------------- Store ---------------------------


def test_store_upsert_character_and_list(tmp_path):
    svc = _make_svc(tmp_path)
    store = StoryBrainStore(svc)
    story = svc.adapter.upsert_story(story_name="Bộ C", style_profile={})
    sid = story.story_id

    c1 = store.upsert_character(
        sid,
        canonical_name="Diệp Dương",
        aliases=["kiếm đế", "tông chủ"],
        role="nam chính",
        appearance="thanh niên áo xanh",
        speech_style="ngạo nghễ",
    )
    assert c1.canonical_name == "Diệp Dương"
    assert "kiếm đế" in c1.aliases

    chars = store.list_characters(sid)
    assert len(chars) == 1
    assert chars[0].canonical_name == "Diệp Dương"


def test_store_list_stories_with_data_filters_empty(tmp_path):
    svc = _make_svc(tmp_path)
    store = StoryBrainStore(svc)
    s1 = svc.adapter.upsert_story(story_name="Có data", style_profile={})
    svc.adapter.upsert_story(story_name="Rỗng", style_profile={})
    # add 1 char to s1
    store.upsert_character(s1.story_id, canonical_name="X")

    out = store.list_stories_with_data()
    names = [s["name"] for s in out]
    assert "Có data" in names
    assert "Rỗng" not in names


# --------------------------- WikiBuilder ---------------------------


class _FakeFrameResult:
    def __init__(self, idx, visual, narration="", chars=None, emotion=""):
        self.frame_index = idx
        self.visual_event = visual
        self.narration_text = narration
        self.characters_visible = chars or []
        self.emotion = emotion


class _FakeRouter:
    def __init__(self, response_text):
        self._response = response_text

    def available_backends(self):
        return ["fake"]

    def complete(self, messages, profile=None):
        class R:
            pass

        r = R()
        r.text = self._response
        return r


def test_wiki_builder_consolidate_extracts_chars_and_summary(tmp_path):
    svc = _make_svc(tmp_path)
    store = StoryBrainStore(svc)
    story = svc.adapter.upsert_story(story_name="Bộ D", style_profile={})
    sid = story.story_id

    response = json.dumps(
        {
            "characters": [
                {
                    "canonical_name": "Diệp Dương",
                    "role": "nam chính",
                    "appearance": "áo xanh",
                    "speech_style": "ngạo nghễ",
                    "aliases": ["kiếm đế"],
                },
                {"canonical_name": "Mỹ nữ áo đỏ", "role": "phụ"},
            ],
            "chapter_summary": "HOOK: A | CLIMAX: B",
            "key_facts": ["fact 1", "fact 2"],
        },
        ensure_ascii=False,
    )

    builder = WikiBuilder(store, router=_FakeRouter(response))
    frames = [_FakeFrameResult(0, "vis 0"), _FakeFrameResult(1, "vis 1")]

    import asyncio

    out = asyncio.run(
        builder.consolidate(
            story_id=sid,
            project_uid="proj1",
            chapter_index=1,
            frame_results=frames,
        )
    )

    assert out["skipped"] is False
    assert out["characters_added"] == 2
    assert out["facts_indexed"] == 2

    chars = store.list_characters(sid)
    names = {c.canonical_name for c in chars}
    assert "Diệp Dương" in names
    assert "Mỹ nữ áo đỏ" in names


def test_wiki_builder_skip_when_no_router(tmp_path):
    svc = _make_svc(tmp_path)
    store = StoryBrainStore(svc)
    story = svc.adapter.upsert_story(story_name="Bộ E", style_profile={})
    sid = story.story_id

    builder = WikiBuilder(store, router=None)
    frames = [_FakeFrameResult(0, "vis 0")]

    import asyncio

    out = asyncio.run(
        builder.consolidate(
            story_id=sid,
            project_uid="p",
            chapter_index=1,
            frame_results=frames,
        )
    )

    assert out["skipped"] is True
    assert out["reason"] == "no_router"


def test_wiki_builder_empty_results(tmp_path):
    svc = _make_svc(tmp_path)
    store = StoryBrainStore(svc)
    builder = WikiBuilder(store, router=_FakeRouter("{}"))

    import asyncio

    out = asyncio.run(
        builder.consolidate(
            story_id="s1",
            project_uid="p",
            chapter_index=1,
            frame_results=[],
        )
    )
    assert out["skipped"] is True
