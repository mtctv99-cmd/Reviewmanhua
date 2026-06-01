from __future__ import annotations

import pytest

from app_backend.core.adapters.story_db import StoryContextSQLiteAdapter
from app_backend.core.story_context_service import StoryContextService
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatResult
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.tools.learner_tool import LearnerTool
from app_backend.story_brain.loader import load_context_pack
from app_backend.story_brain.packer import for_writer


class FakePort:
    name = "provider"

    def complete(self, messages, profile):
        return ChatResult(
            text="Tránh lặp từ 'cậu' hai lần liên tiếp.",
            raw={}, provider="provider", model="test",
        )


@pytest.mark.asyncio
async def test_learner_tool_extracts_lesson():
    router = ChatRouter(provider=FakePort(), copilot=None)
    profile = CallProfile(call_site="critic", backend="provider", model="test")
    learner = LearnerTool(router, profile)

    lesson = await learner.extract_lesson(
        old_text="Cậu đi vào phòng. Cậu ngồi xuống.",
        new_text="Hắn đi vào phòng, sau đó ngồi xuống ghế gỗ.",
        issues=["repetition"],
    )
    assert lesson == "Tránh lặp từ 'cậu' hai lần liên tiếp."


def test_story_lessons_crud_and_writer_pack(tmp_path):
    svc = StoryContextService(StoryContextSQLiteAdapter(str(tmp_path / "story.db")))
    story = svc.create_story("Lesson Test")
    lesson = svc.add_lesson(
        story.story_id,
        scope="writer",
        trigger="age_reference",
        rule_text="Với người trung niên, dùng người đàn ông thay vì thanh niên.",
        source="test",
    )

    lessons = svc.list_lessons(story.story_id, scope="writer")
    assert len(lessons) == 1
    assert lessons[0].lesson_id == lesson.lesson_id
    assert "người đàn ông" in lessons[0].rule_text

    pack = load_context_pack(story.story_id, svc)
    block = for_writer(pack)
    assert "=== BÀI HỌC ĐÃ HỌC" in block
    assert "người đàn ông" in block

    svc.touch_lesson(lesson.lesson_id)
    assert svc.delete_lesson(lesson.lesson_id) is True
    assert svc.list_lessons(story.story_id, scope="writer") == []
