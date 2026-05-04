"""API routes cho Story Memory RAG manual notes."""

from __future__ import annotations

import json
import os
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app_backend.api.schemas.common import ApiResponse
from app_backend.core.story_context_service import StoryContextService
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/memory", tags=["memory"])


class UpdateMemoryRequest(BaseModel):
    project_id: str | None = None
    memory_id: str
    new_text: str


class AddMemoryRequest(BaseModel):
    project_id: str | None = None
    memory_text: str


class DeleteMemoryRequest(BaseModel):
    project_id: str | None = None
    memory_id: str


class ClearMemoriesRequest(BaseModel):
    project_id: str | None = None


def _parse_metadata(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _memory_doc_to_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("doc_id") or ""),
        "memory": str(row.get("content_text") or ""),
        "created_at": str(row.get("created_at") or ""),
        "metadata": _parse_metadata(row.get("metadata")),
    }


def _resolve_story_id(project_id: str | None = None) -> str:
    container = ServiceContainer.get_instance()
    story_context = StoryContextService.get_instance()
    clean_project_id = (project_id or "").strip()

    if clean_project_id:
        binding = story_context.get_project_story_binding(clean_project_id)
        if binding is not None:
            return binding.story_id
        if os.path.isabs(clean_project_id) or os.path.sep in clean_project_id:
            project_uid = StoryContextService.get_project_uid(
                clean_project_id,
                os.path.splitext(os.path.basename(clean_project_id))[0],
            )
            binding = story_context.get_project_story_binding(project_uid)
            if binding is not None:
                return binding.story_id
        story = story_context.get_story(clean_project_id)
        if story is not None:
            return story.story_id

    story = container.project_service.manager.get_story_context()
    story_id = str((story or {}).get("story_id") or "").strip()
    if story_id:
        return story_id

    raise HTTPException(status_code=400, detail="No story context specified")


def _manual_note_metadata(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    metadata = {"source": "manual_note", "rag_layer": "story_memory"}
    metadata.update(extra or {})
    return metadata


@router.get("/list")
async def list_memories(project_id: str | None = None) -> ApiResponse:
    """
    Liệt kê manual notes trong Story Memory RAG của story hiện tại.
    """
    try:
        story_id = _resolve_story_id(project_id)
        docs = StoryContextService.get_instance().list_recent_memory_docs(
            story_id=story_id,
            doc_type="manual_note",
            limit=200,
        )
        return ApiResponse(ok=True, data=[_memory_doc_to_item(row) for row in docs])
    except Exception as e:
        return ApiResponse(ok=False, data=[], error=str(e))


@router.post("/add")
async def add_memory(request: AddMemoryRequest) -> ApiResponse:
    """
    Thêm một manual note để Story Memory RAG dùng khi chạy batch.
    """
    try:
        story_id = _resolve_story_id(request.project_id)
        memory_text = request.memory_text.strip()
        if not memory_text:
            raise HTTPException(status_code=400, detail="Memory text is empty")

        doc_id = StoryContextService.get_instance().add_story_memory_doc(
            story_id=story_id,
            doc_type="manual_note",
            content_text=memory_text,
            metadata=_manual_note_metadata(),
        )
        return ApiResponse(
            ok=True,
            data={"id": str(doc_id), "memory": memory_text, "metadata": _manual_note_metadata()},
        )
    except HTTPException:
        raise
    except Exception as e:
        return ApiResponse(ok=False, data={}, error=str(e))


@router.patch("/update")
async def update_memory(request: UpdateMemoryRequest) -> ApiResponse:
    """
    Cập nhật một manual note trong Story Memory RAG.
    """
    try:
        story_id = _resolve_story_id(request.project_id)
        try:
            doc_id = int(str(request.memory_id).strip())
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid memory id")

        success = StoryContextService.get_instance().update_story_memory_doc(
            story_id=story_id,
            doc_id=doc_id,
            content_text=request.new_text.strip(),
            metadata=_manual_note_metadata({"updated": True}),
        )
        if not success:
            raise HTTPException(status_code=500, detail="Failed to update memory")
        return ApiResponse(ok=True, data={"id": str(doc_id), "memory": request.new_text.strip()})
    except HTTPException:
        raise
    except Exception as e:
        return ApiResponse(ok=False, data={}, error=str(e))


@router.delete("/delete")
async def delete_memory(request: DeleteMemoryRequest) -> ApiResponse:
    """
    Xóa một manual note.
    """
    try:
        story_id = _resolve_story_id(request.project_id)
        try:
            doc_id = int(str(request.memory_id).strip())
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid memory id")
        success = StoryContextService.get_instance().delete_story_memory_doc(story_id, doc_id)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to delete memory")
        return ApiResponse(ok=True, data={"deleted": True})
    except HTTPException:
        raise
    except Exception as e:
        return ApiResponse(ok=False, data={}, error=str(e))


@router.post("/clear")
async def clear_memories(request: ClearMemoriesRequest) -> ApiResponse:
    """
    Xóa toàn bộ manual notes của story hiện tại.
    """
    try:
        story_id = _resolve_story_id(request.project_id)
        deleted = StoryContextService.get_instance().clear_story_memory_docs_by_type(
            story_id,
            "manual_note",
        )
        return ApiResponse(ok=True, data={"cleared": True, "deleted": deleted})
    except HTTPException:
        raise
    except Exception as e:
        return ApiResponse(ok=False, data={}, error=str(e))
