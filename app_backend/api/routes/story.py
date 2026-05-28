from fastapi import APIRouter

from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.story import (
    CharacterCreate,
    CharacterPatch,
    CreateStoryRequest,
    LoreDocCreate,
    StoryBibleEntryCreate,
    StoryBibleEntryPatch,
    StoryBibleSuggestionCreate,
    StoryProfilePatch,
)
from app_backend.core.story_context_service import StoryContextService

router = APIRouter(prefix="/story", tags=["story"])


@router.get("/stories", response_model=ApiResponse)
def list_stories() -> ApiResponse:
    """Danh sách story arc trong DB; nếu trống thì tạo một bản mặc định."""
    svc = StoryContextService.get_instance()
    records = svc.list_stories()
    if not records:
        svc.create_story("Story arc mặc định")
        records = svc.list_stories()
    data = [
        {
            "id": r.story_id,
            "name": r.story_name,
            "profileCount": svc.count_project_bindings_for_story(r.story_id),
        }
        for r in records
    ]
    return ApiResponse(data=data)


@router.post("/stories", response_model=ApiResponse)
def create_story(payload: CreateStoryRequest) -> ApiResponse:
    name = (payload.name or "").strip()
    if not name:
        raise ValueError("Nhập tên story arc.")
    svc = StoryContextService.get_instance()
    rec = svc.create_story(name)
    return ApiResponse(
        data={
            "id": rec.story_id,
            "name": rec.story_name,
            "profileCount": 0,
        }
    )


@router.delete("/stories/{story_id}", response_model=ApiResponse)
def delete_story(story_id: str) -> ApiResponse:
    clean_story_id = (story_id or "").strip()
    if not clean_story_id:
        raise ValueError("Story arc không hợp lệ.")
    svc = StoryContextService.get_instance()
    deleted = svc.delete_story(clean_story_id)
    if not deleted:
        raise ValueError("Không thể xóa story arc.")
    return ApiResponse(data={"deleted": True, "story_id": clean_story_id})


# --- Story Profile ---


@router.get("/stories/{story_id}/profile", response_model=ApiResponse)
def get_story_profile(story_id: str) -> ApiResponse:
    """GET story profile fields. Requirements: 17.1"""
    try:
        svc = StoryContextService.get_instance()
        profile = svc.adapter.get_story_profile(story_id)
        return ApiResponse(
            data={
                "story_id": profile.story_id,
                "story_name": profile.story_name,
                "summary": profile.summary,
                "tone": profile.tone,
                "style_guide": profile.style_guide,
                "forbidden_patterns": profile.forbidden_patterns,
                "narration_notes": profile.narration_notes,
                "tts_notes": profile.tts_notes,
                "world_rules": profile.world_rules,
                "writing_language": profile.writing_language,
                "profile_version": profile.profile_version,
            }
        )
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.patch("/stories/{story_id}/profile", response_model=ApiResponse)
def patch_story_profile(story_id: str, payload: StoryProfilePatch) -> ApiResponse:
    """PATCH story profile fields. Requirements: 17.2"""
    try:
        svc = StoryContextService.get_instance()
        fields = {k: v for k, v in payload.model_dump().items() if v is not None}
        svc.adapter.update_story_profile(story_id, fields)
        return ApiResponse(data={"updated": True, "story_id": story_id})
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


# --- Character Registry ---


@router.get("/stories/{story_id}/characters", response_model=ApiResponse)
def list_characters(story_id: str) -> ApiResponse:
    """GET character registry. Requirements: 17.3"""
    try:
        svc = StoryContextService.get_instance()
        chars = svc.adapter.get_characters(story_id)
        return ApiResponse(
            data=[
                {
                    "character_id": c.character_id,
                    "story_id": c.story_id,
                    "canonical_name": c.canonical_name,
                    "aliases": c.aliases,
                    "gender_hint": c.gender_hint,
                    "role": c.role,
                    "appearance_summary": c.appearance_summary,
                    "speech_style": c.speech_style,
                    "relationship_notes": c.relationship_notes,
                    "status_notes": c.status_notes,
                    "confidence": c.confidence,
                    "updated_at": c.updated_at,
                }
                for c in chars
            ]
        )
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.post("/stories/{story_id}/characters", response_model=ApiResponse)
def create_character(story_id: str, payload: CharacterCreate) -> ApiResponse:
    """POST add character. Requirements: 17.4"""
    try:
        svc = StoryContextService.get_instance()
        char = svc.adapter.upsert_character(
            story_id=story_id,
            canonical_name=payload.canonical_name,
            aliases=payload.aliases,
            gender_hint=payload.gender_hint,
            role=payload.role,
            appearance_summary=payload.appearance_summary,
            speech_style=payload.speech_style,
            relationship_notes=payload.relationship_notes,
            status_notes=payload.status_notes,
            confidence=payload.confidence,
        )
        return ApiResponse(
            data={"character_id": char.character_id, "canonical_name": char.canonical_name}
        )
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.patch("/stories/{story_id}/characters/{character_id}", response_model=ApiResponse)
def update_character(story_id: str, character_id: str, payload: CharacterPatch) -> ApiResponse:
    """PATCH update character. Requirements: 17.5"""
    try:
        svc = StoryContextService.get_instance()
        chars = svc.adapter.get_characters(story_id)
        existing = next((c for c in chars if c.character_id == character_id), None)
        if not existing:
            return ApiResponse(ok=False, error=f"Character {character_id} not found")
        patch = payload.model_dump(exclude_none=True)
        svc.adapter.upsert_character(
            story_id=story_id,
            character_id=character_id,
            canonical_name=patch.get("canonical_name", existing.canonical_name),
            aliases=patch.get("aliases", existing.aliases),
            gender_hint=patch.get("gender_hint", existing.gender_hint),
            role=patch.get("role", existing.role),
            appearance_summary=patch.get("appearance_summary", existing.appearance_summary),
            speech_style=patch.get("speech_style", existing.speech_style),
            relationship_notes=patch.get("relationship_notes", existing.relationship_notes),
            status_notes=patch.get("status_notes", existing.status_notes),
            confidence=patch.get("confidence", existing.confidence),
        )
        return ApiResponse(data={"updated": True, "character_id": character_id})
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.delete("/stories/{story_id}/characters/{character_id}", response_model=ApiResponse)
def delete_character(story_id: str, character_id: str) -> ApiResponse:
    """DELETE character. Requirements: 17.6"""
    try:
        svc = StoryContextService.get_instance()
        deleted = svc.adapter.delete_character(character_id, story_id=story_id)
        if not deleted:
            return ApiResponse(ok=False, error=f"Character {character_id} not found")
        return ApiResponse(data={"deleted": True, "character_id": character_id})
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


# --- Lore Docs ---


@router.get("/stories/{story_id}/lore-docs", response_model=ApiResponse)
def list_lore_docs(story_id: str) -> ApiResponse:
    """GET lore docs ordered by priority. Requirements: 17.7"""
    try:
        svc = StoryContextService.get_instance()
        docs = svc.adapter.get_lore_docs(story_id)
        return ApiResponse(
            data=[
                {
                    "doc_id": d.doc_id,
                    "story_id": d.story_id,
                    "doc_type": d.doc_type,
                    "content": d.content,
                    "tags": d.tags,
                    "entities": d.entities,
                    "priority": d.priority,
                    "source": d.source,
                    "updated_at": d.updated_at,
                }
                for d in docs
            ]
        )
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.post("/stories/{story_id}/lore-docs", response_model=ApiResponse)
def create_lore_doc(story_id: str, payload: LoreDocCreate) -> ApiResponse:
    """POST add lore doc. Requirements: 17.8"""
    try:
        svc = StoryContextService.get_instance()
        doc = svc.adapter.add_lore_doc(
            story_id=story_id,
            doc_type=payload.doc_type,
            content=payload.content,
            tags=payload.tags,
            entities=payload.entities,
            priority=payload.priority,
            source=payload.source,
        )
        return ApiResponse(data={"doc_id": doc.doc_id})
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.delete("/stories/{story_id}/lore-docs/{doc_id}", response_model=ApiResponse)
def delete_lore_doc(story_id: str, doc_id: int) -> ApiResponse:
    """DELETE lore doc. Requirements: 17.9"""
    try:
        svc = StoryContextService.get_instance()
        deleted = svc.adapter.delete_lore_doc(doc_id, story_id=story_id)
        if not deleted:
            return ApiResponse(ok=False, error=f"Lore doc {doc_id} not found")
        return ApiResponse(data={"deleted": True, "doc_id": doc_id})
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.get("/stories/{story_id}/bible", response_model=ApiResponse)
def get_story_bible(story_id: str) -> ApiResponse:
    try:
        svc = StoryContextService.get_instance()
        return ApiResponse(data=svc.story_bible.get_bible_snapshot(story_id))
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.post("/stories/{story_id}/bible/entries", response_model=ApiResponse)
def create_story_bible_entry(story_id: str, payload: StoryBibleEntryCreate) -> ApiResponse:
    try:
        svc = StoryContextService.get_instance()
        entry = svc.adapter.upsert_bible_entry(
            story_id=story_id,
            entry_type=payload.entry_type,
            key=payload.key,
            value=payload.value,
            locked=payload.locked,
            source=payload.source,
            confidence=payload.confidence,
        )
        return ApiResponse(data=entry.__dict__)
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.patch("/stories/{story_id}/bible/entries/{entry_id}", response_model=ApiResponse)
def patch_story_bible_entry(
    story_id: str, entry_id: str, payload: StoryBibleEntryPatch
) -> ApiResponse:
    try:
        svc = StoryContextService.get_instance()
        entry = svc.adapter.update_bible_entry(
            story_id=story_id,
            entry_id=entry_id,
            fields=payload.model_dump(exclude_none=True),
        )
        if entry is None:
            return ApiResponse(ok=False, error=f"Bible entry {entry_id} not found")
        return ApiResponse(data=entry.__dict__)
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.delete("/stories/{story_id}/bible/entries/{entry_id}", response_model=ApiResponse)
def delete_story_bible_entry(story_id: str, entry_id: str) -> ApiResponse:
    try:
        svc = StoryContextService.get_instance()
        deleted = svc.adapter.delete_bible_entry(story_id, entry_id)
        if not deleted:
            return ApiResponse(ok=False, error=f"Bible entry {entry_id} not found")
        return ApiResponse(data={"deleted": True, "entry_id": entry_id})
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.get("/stories/{story_id}/bible/suggestions", response_model=ApiResponse)
def list_story_bible_suggestions(story_id: str, status: str = "pending") -> ApiResponse:
    try:
        svc = StoryContextService.get_instance()
        clean_status = status if status else None
        suggestions = svc.adapter.list_bible_suggestions(story_id, clean_status)
        return ApiResponse(data=[item.__dict__ for item in suggestions])
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.post("/stories/{story_id}/bible/suggestions", response_model=ApiResponse)
def create_story_bible_suggestion(
    story_id: str, payload: StoryBibleSuggestionCreate
) -> ApiResponse:
    try:
        svc = StoryContextService.get_instance()
        suggestion = svc.adapter.add_bible_suggestion(
            story_id=story_id,
            patch=payload.patch,
            source_stage=payload.source_stage,
            source_frame_index=payload.source_frame_index,
            reason=payload.reason,
            confidence=payload.confidence,
        )
        return ApiResponse(data=suggestion.__dict__)
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.post(
    "/stories/{story_id}/bible/suggestions/{suggestion_id}/approve", response_model=ApiResponse
)
def approve_story_bible_suggestion(story_id: str, suggestion_id: str) -> ApiResponse:
    try:
        svc = StoryContextService.get_instance()
        return ApiResponse(data=svc.story_bible.approve_suggestion(story_id, suggestion_id))
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))


@router.post(
    "/stories/{story_id}/bible/suggestions/{suggestion_id}/reject", response_model=ApiResponse
)
def reject_story_bible_suggestion(story_id: str, suggestion_id: str) -> ApiResponse:
    try:
        svc = StoryContextService.get_instance()
        rejected = svc.story_bible.reject_suggestion(story_id, suggestion_id)
        if not rejected:
            return ApiResponse(ok=False, error=f"Bible suggestion {suggestion_id} not found")
        return ApiResponse(data={"rejected": True, "suggestion_id": suggestion_id})
    except Exception as e:
        return ApiResponse(ok=False, error=str(e))
