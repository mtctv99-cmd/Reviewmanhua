import json
from pathlib import Path

from fastapi import APIRouter, Depends

from app_backend.api.deps import get_container
from app_backend.api.schemas.common import ApiResponse
from app_backend.api.schemas.review_agent import (
    ReviewAgentApplyRequest,
    ReviewAgentCriticRunRequest,
    ReviewAgentRenderRequest,
    ReviewAgentRunRequest,
    ReviewAgentYoutubePackageRequest,
    ReviewCharacterPatchRequest,
    ReviewSceneRewriteRequest,
    ReviewScriptPatchRequest,
    HybridPipelineRequest,
)
from app_backend.services.review_agent import (
    ReviewAgentPublisher,
    ScriptSegment,
    YouTubePackageGenerator,
)
from app_backend.services.review_agent.apply import apply_review_segments_to_project
from app_backend.services.review_agent.critic import EvidenceCritic
from app_backend.services.review_agent.story_resolver import resolve_review_agent_story_id
from app_backend.services.service_container import ServiceContainer

router = APIRouter(prefix="/review-agent", tags=["review-agent"])


@router.get("/state", response_model=ApiResponse)
def get_review_agent_state(
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    return ApiResponse(
        data={
            "status": "ready",
            "projectLoaded": bool(
                container.project_service.get_current_project_summary().get("has_project")
            ),
            "capabilities": {
                "characters": True,
                "scenes": True,
                "script": True,
                "render": True,
            },
        }
    )


@router.post("/run", response_model=ApiResponse)
async def run_review_agent(
    payload: ReviewAgentRunRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    job = await container.job_manager.enqueue_review_agent_run(payload.model_dump())
    return ApiResponse(data=job.to_dict())


def _resolve_review_story_id(container: ServiceContainer, story_id: str | None) -> str:
    return resolve_review_agent_story_id(
        payload_story_id=story_id,
        story_context_service=container.story_context_service,
        project_service=container.project_service,
    )


@router.get("/characters", response_model=ApiResponse)
def list_review_agent_characters(
    story_id: str | None = None,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    resolved_story_id = _resolve_review_story_id(container, story_id)
    adapter = container.story_context_service.adapter
    characters = [
        {
            "character_id": character.character_id,
            "story_id": character.story_id,
            "canonical_name": character.canonical_name,
            "aliases": character.aliases,
            "gender_hint": character.gender_hint,
            "role": character.role,
            "appearance_summary": character.appearance_summary,
            "speech_style": character.speech_style,
            "relationship_notes": character.relationship_notes,
            "status_notes": character.status_notes,
            "confidence": character.confidence,
            "updated_at": character.updated_at,
        }
        for character in adapter.get_characters(resolved_story_id)
    ]
    return ApiResponse(
        data={
            "story_id": resolved_story_id,
            "characters": characters,
            "links": adapter.list_review_character_links(resolved_story_id),
        }
    )


@router.patch("/characters/{character_id}", response_model=ApiResponse)
def patch_review_agent_character(
    character_id: str,
    payload: ReviewCharacterPatchRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    resolved_story_id = _resolve_review_story_id(container, payload.story_id)
    adapter = container.story_context_service.adapter
    existing = next(
        (
            character
            for character in adapter.get_characters(resolved_story_id)
            if character.character_id == character_id
        ),
        None,
    )
    if existing is None:
        return ApiResponse(data={"character_id": character_id, "updated": False})

    updated = adapter.upsert_character(
        story_id=resolved_story_id,
        character_id=character_id,
        canonical_name=payload.canonical_name or existing.canonical_name,
        aliases=payload.aliases if payload.aliases is not None else existing.aliases,
        gender_hint=existing.gender_hint,
        role=payload.role if payload.role is not None else existing.role,
        appearance_summary=(
            payload.appearance_summary
            if payload.appearance_summary is not None
            else existing.appearance_summary
        ),
        speech_style=existing.speech_style,
        relationship_notes=(
            payload.relationship_notes
            if payload.relationship_notes is not None
            else existing.relationship_notes
        ),
        status_notes="user_confirmed" if payload.user_confirmed else existing.status_notes,
        confidence=payload.confidence if payload.confidence is not None else existing.confidence,
    )
    return ApiResponse(
        data={
            "character_id": updated.character_id,
            "story_id": updated.story_id,
            "canonical_name": updated.canonical_name,
            "aliases": updated.aliases,
            "role": updated.role,
            "appearance_summary": updated.appearance_summary,
            "relationship_notes": updated.relationship_notes,
            "status_notes": updated.status_notes,
            "confidence": updated.confidence,
            "updated": True,
        }
    )


@router.get("/scenes", response_model=ApiResponse)
def list_review_agent_scenes(
    story_id: str | None = None,
    run_id: str | None = None,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    resolved_story_id = story_id
    if resolved_story_id is None and run_id is None:
        resolved_story_id = _resolve_review_story_id(container, None)
    scenes = container.story_context_service.adapter.list_review_scenes(
        story_id=resolved_story_id,
        run_id=run_id,
    )
    return ApiResponse(
        data={
            "run_id": scenes[0]["run_id"] if scenes else run_id,
            "story_id": scenes[0]["story_id"] if scenes else resolved_story_id,
            "scenes": scenes,
        }
    )


def _json_list(value: str | None) -> list:
    if not value:
        return []
    parsed = json.loads(value)
    return parsed if isinstance(parsed, list) else []


def _critic_report_to_dict(report) -> dict:
    return {
        "passed": report.passed,
        "score": report.score,
        "issues": [
            {
                "type": issue.type,
                "severity": issue.severity,
                "problem": issue.problem,
                "fix_instruction": issue.fix_instruction,
                "frame": issue.frame,
            }
            for issue in report.issues
        ],
    }


def _script_segment_from_row(row: dict) -> ScriptSegment:
    return ScriptSegment.from_dict(
        {
            "segment_id": row["id"],
            "scene_id": row["scene_id"] or "",
            "frames": list(range(row["frame_start"], row["frame_end"] + 1)),
            "text_tts": row["text_tts"],
            "target_duration_sec": row["target_duration_sec"],
            "evidence_links": _json_list(row["evidence_links_json"]),
            "status": row["status"],
        }
    )


@router.get("/script", response_model=ApiResponse)
def list_review_agent_script(
    run_id: str,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    segments = [
        {
            "segment_id": row["id"],
            "run_id": row["run_id"],
            "story_id": row["story_id"],
            "scene_id": row["scene_id"],
            "segment_index": row["segment_index"],
            "frame_start": row["frame_start"],
            "frame_end": row["frame_end"],
            "frames": list(range(row["frame_start"], row["frame_end"] + 1)),
            "text_tts": row["text_tts"],
            "target_duration_sec": row["target_duration_sec"],
            "evidence_links": _json_list(row["evidence_links_json"]),
            "critic_report": json.loads(row["critic_report_json"] or "{}"),
            "status": row["status"],
            "updated_at": row["updated_at"],
        }
        for row in container.story_context_service.adapter.list_review_script_segments(run_id)
    ]
    return ApiResponse(data={"run_id": run_id, "segments": segments})


@router.patch("/script/{segment_id}", response_model=ApiResponse)
def patch_review_agent_script_segment(
    segment_id: str,
    payload: ReviewScriptPatchRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    adapter = container.story_context_service.adapter
    existing = next(
        (
            row
            for row in adapter.list_review_script_segments(payload.run_id)
            if row["id"] == segment_id
        ),
        None,
    )
    if existing is None:
        return ApiResponse(data={"segment_id": segment_id, "updated": False})

    status = payload.status or existing["status"]
    if payload.user_edited:
        status = "user_edited"
    updated = adapter.upsert_review_script_segment(
        segment_id=segment_id,
        run_id=existing["run_id"],
        story_id=existing["story_id"],
        segment_index=existing["segment_index"],
        frame_start=existing["frame_start"],
        frame_end=existing["frame_end"],
        text_tts=payload.text_tts if payload.text_tts is not None else existing["text_tts"],
        evidence_links=_json_list(existing["evidence_links_json"]),
        status=status,
        scene_id=existing["scene_id"],
        target_duration_sec=existing["target_duration_sec"],
        critic_report=json.loads(existing["critic_report_json"] or "{}"),
    )
    return ApiResponse(
        data={
            "segment_id": updated["id"],
            "run_id": updated["run_id"],
            "text_tts": updated["text_tts"],
            "status": updated["status"],
            "updated": True,
        }
    )


@router.post("/rewrite-scene", response_model=ApiResponse)
def rewrite_review_agent_scene(
    payload: ReviewSceneRewriteRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    adapter = container.story_context_service.adapter
    rows = [
        row
        for row in adapter.list_review_script_segments(payload.run_id)
        if row["scene_id"] == payload.scene_id
    ]
    rewritten_segments = []
    skipped_segments = []
    for row in rows:
        if row["status"] in {"user_edited", "approved"}:
            skipped_segments.append(row["id"])
            continue
        evidence_links = _json_list(row["evidence_links_json"])
        frame_label = f"frame {row['frame_start']}-{row['frame_end']}"
        updated = adapter.upsert_review_script_segment(
            segment_id=row["id"],
            run_id=row["run_id"],
            story_id=row["story_id"],
            segment_index=row["segment_index"],
            frame_start=row["frame_start"],
            frame_end=row["frame_end"],
            text_tts=(
                f"Máº¡ch truyá»‡n Ä‘Æ°á»£c ká»ƒ láº¡i ngáº¯n gá»n theo {frame_label}, " "giá»¯ Ä‘Ãºng evidence Ä‘Ã£ cÃ³."
            ),
            evidence_links=evidence_links,
            status="draft",
            scene_id=row["scene_id"],
            target_duration_sec=row["target_duration_sec"],
            critic_report=json.loads(row["critic_report_json"] or "{}"),
        )
        rewritten_segments.append(updated["id"])
    return ApiResponse(
        data={
            "run_id": payload.run_id,
            "scene_id": payload.scene_id,
            "rewritten_segments": rewritten_segments,
            "skipped_segments": skipped_segments,
        }
    )


@router.post("/critic/run", response_model=ApiResponse)
def run_review_agent_critic(
    payload: ReviewAgentCriticRunRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    adapter = container.story_context_service.adapter
    rows = adapter.list_review_script_segments(payload.run_id)
    segments = [_script_segment_from_row(row) for row in rows]
    report = EvidenceCritic().review(segments=segments)
    report_payload = _critic_report_to_dict(report)
    updated_segments = []
    for row in rows:
        evidence_links = _json_list(row["evidence_links_json"])
        updated = adapter.upsert_review_script_segment(
            segment_id=row["id"],
            run_id=row["run_id"],
            story_id=row["story_id"],
            segment_index=row["segment_index"],
            frame_start=row["frame_start"],
            frame_end=row["frame_end"],
            text_tts=row["text_tts"],
            evidence_links=evidence_links,
            status="needs_revision" if not report.passed else row["status"],
            scene_id=row["scene_id"],
            target_duration_sec=row["target_duration_sec"],
            critic_report=report_payload,
        )
        updated_segments.append(updated["id"])
    return ApiResponse(
        data={
            "run_id": payload.run_id,
            "passed": report.passed,
            "score": report.score,
            "issues": report_payload["issues"],
            "updated_segments": updated_segments,
        }
    )


@router.post("/apply", response_model=ApiResponse)
def apply_review_agent_segments(
    payload: ReviewAgentApplyRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    adapter = container.story_context_service.adapter
    rows = adapter.list_review_script_segments(payload.run_id)
    apply_result = apply_review_segments_to_project(
        container.project_service,
        rows,
        segment_ids=payload.segment_ids,
        overwrite_user_edited=payload.overwrite_user_edited,
    )

    return ApiResponse(
        data={
            "run_id": payload.run_id,
            **apply_result,
        }
    )


@router.post("/youtube-package", response_model=ApiResponse)
def generate_review_agent_youtube_package(
    payload: ReviewAgentYoutubePackageRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    generator = YouTubePackageGenerator(
        container.story_context_service.adapter,
        container.project_service,
    )
    if payload.output_dir:
        result = generator.export_package(payload.run_id, output_dir=payload.output_dir)
    else:
        result = generator.generate_metadata(payload.run_id)
    return ApiResponse(data=result)


@router.post("/render", response_model=ApiResponse)
async def render_review_agent_video(
    payload: ReviewAgentRenderRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    publisher = ReviewAgentPublisher(
        container.story_context_service.adapter,
        container.project_service,
    )
    preflight = publisher.preflight(payload.run_id)
    tts_plan = publisher.build_tts_plan(payload.run_id)

    is_fake = payload.options.get("execute_fake")
    is_tts = payload.options.get("execute_tts")
    is_render = payload.options.get("execute_render")

    if is_fake or is_tts or is_render:
        audio_files = payload.options.get("audio_files") or []
        stages = {"preflight": preflight, "tts_plan": tts_plan}

        if preflight["ok"] and tts_plan["ok"] and (is_fake or is_tts):

            async def fake_synthesize(job: dict, out_file: Path) -> dict:
                out_file.write_bytes(b"fake review agent audio")
                return {"duration_sec": job.get("target_duration_sec") or 0}

            async def fake_render(render_plan: dict, output_file: Path) -> dict:
                output_file.write_bytes(b"fake review agent mp4")
                return {
                    "duration_sec": sum(
                        (clip.get("audio_duration_sec") or 0) for clip in render_plan["clips"]
                    )
                }

            tts_result = await publisher.generate_tts_audio(
                payload.run_id,
                synthesize=fake_synthesize if is_fake else None,
                tts_service=container.tts_service,
            )
            stages["tts_result"] = tts_result
            audio_files = tts_result["tts"].get("audio_files") or []

        render_plan = publisher.build_render_plan(payload.run_id, audio_files=audio_files)
        stages["render_plan"] = render_plan

        if render_plan["ok"] and (is_fake or is_render):
            render_result = await publisher.execute_render_plan(
                payload.run_id,
                audio_files=audio_files,
                render=(
                    fake_render
                    if is_fake
                    else container.render_video_service.render_review_agent_plan
                ),
            )
            stages["render_result"] = render_result

        issues = [issue for stage in stages.values() for issue in stage["issues"]]
        status = "completed" if is_fake and not issues else "ready"
        if issues:
            status = "blocked"
        return ApiResponse(
            data={
                "status": status,
                "run_id": payload.run_id,
                "issues": issues,
                "stages": stages,
            }
        )

    job = await container.job_manager.enqueue_review_agent_publish({"run_id": payload.run_id})
    return ApiResponse(data=job.to_dict())


@router.post("/hybrid-pipeline", response_model=ApiResponse)
async def run_hybrid_pipeline(
    payload: HybridPipelineRequest,
    container: ServiceContainer = Depends(get_container),
) -> ApiResponse:
    """Run hybrid pipeline for fast batch text generation."""
    job = await container.job_manager.enqueue_hybrid_pipeline(payload.model_dump())
    return ApiResponse(data=job.to_dict())
