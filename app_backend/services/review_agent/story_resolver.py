from __future__ import annotations

import os
from typing import Any


def resolve_review_agent_story_id(
    *,
    payload_story_id: str | None = None,
    story_context_service: Any = None,
    project_service: Any = None,
) -> str:
    if payload_story_id:
        if story_context_service is not None:
            story = story_context_service.get_story(payload_story_id)
            if story is not None:
                return story.story_id
        return payload_story_id

    project_uid = None
    project_path = None

    if project_service is not None:
        project_uid = project_service.manager.get_project_uid()
        project_path = str(project_service.manager.file_path or "").strip()

    if story_context_service is not None:
        if project_uid:
            binding = story_context_service.get_project_story_binding(project_uid)
            if binding is not None:
                return binding.story_id

        if project_path and os.path.isabs(project_path):
            derived_uid = story_context_service.get_project_uid(
                project_path,
                os.path.splitext(os.path.basename(project_path))[0],
            )
            if derived_uid != project_uid:
                binding = story_context_service.get_project_story_binding(derived_uid)
                if binding is not None:
                    return binding.story_id

        if project_service is not None:
            story_context = project_service.manager.get_story_context()
            story_id = str((story_context or {}).get("story_id") or "").strip()
            if story_id:
                existing = story_context_service.get_story(story_id)
                if existing is not None:
                    if project_uid:
                        story_context_service.bind_project_to_story(
                            project_uid=project_uid,
                            project_name=str(project_service.manager.project_name or "").strip(),
                            story_id=story_id,
                            project_path=project_path,
                        )
                    return story_id

    raise ValueError(
        "Chưa có story nào gắn với project này. "
        "Vui lòng tạo hoặc chọn story trong tab Story trước khi chạy Review Agent."
    )
