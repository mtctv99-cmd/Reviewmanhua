from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from app_backend.adapters.ai.openai_compatible_adapter import VisionInput
from app_backend.core.ports.ai_models import EvidencePacket
from app_backend.services.review_agent.context_engine import (
    ReviewNarrativeContextEngine,
    ReviewNarrativeMemory,
    evidence_packet_to_dict,
    fallback_text_from_context,
)
from app_backend.services.review_agent.contracts import (
    CriticReport,
    ReviewAgentRunConfig,
    ReviewRunStatus,
)
from app_backend.services.review_agent.final_check import (
    ReviewFinalChecker,
    final_check_to_critic_report,
)
from app_backend.services.review_agent.prompts import (
    REVIEW_AGENT_PROMPT_ID,
    build_frame_repair_prompt,
    build_frame_writer_prompt,
)

_logger = logging.getLogger("MKStudio.ReviewAgent.Engine")


@dataclass(slots=True)
class ReviewAgentRunState:
    run_id: str
    status: ReviewRunStatus
    config: ReviewAgentRunConfig
    message: str = ""


@dataclass(slots=True)
class ReviewScanFrameInput:
    frame_index: int
    media_path: str
    image_hash: str = ""


@dataclass(slots=True)
class ReviewAgentRunResult:
    run_id: str
    story_id: str
    project_uid: str
    status: ReviewRunStatus
    frame_total: int
    scenes: list[dict[str, Any]]
    script_segments: list[dict[str, Any]]
    critic_report: dict[str, Any]
    character_links: list[dict[str, Any]]
    memory_suggestions: int


ReviewAgentProgressCallback = Callable[[str, int, dict[str, Any]], None]
ReviewAgentCancelCheck = Callable[[], bool]


class ReviewAgentEngine:
    def __init__(
        self,
        *,
        db_adapter: Any | None = None,
        client: Any | None = None,
        model: str = "",
        story_context_service: Any | None = None,
    ) -> None:
        self.db_adapter = db_adapter
        self._client = client
        self._model = model
        self._story_context_service = story_context_service
        self._context_engine = ReviewNarrativeContextEngine()
        self._final_checker = ReviewFinalChecker()

    @staticmethod
    def _completed_at() -> str:
        return datetime.now(UTC).isoformat()

    @staticmethod
    def _critic_report_to_dict(report: CriticReport) -> dict[str, Any]:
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

    def run_full_workflow(
        self,
        *,
        config: ReviewAgentRunConfig,
        story_id: str,
        project_uid: str,
        frames: list[ReviewScanFrameInput],
        project_context: dict[str, Any] | None = None,
        debug_export_dir: str | Path | None = None,
        on_progress: ReviewAgentProgressCallback | None = None,
        cancel_check: ReviewAgentCancelCheck | None = None,
    ) -> ReviewAgentRunResult:
        if self.db_adapter is None:
            raise ValueError("ReviewAgentEngine cần db_adapter.")
        return self._run_simple_workflow(
            config=config,
            story_id=story_id,
            project_uid=project_uid,
            frames=frames,
            project_context=project_context,
            on_progress=on_progress,
            cancel_check=cancel_check,
        )

    def _build_context(
        self,
        story_id: str,
        *,
        project_uid: str = "",
        project_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        context: dict[str, Any] = {
            "characters": [],
            "glossary": [],
            "voice_style": "van noi tieng Viet, ngan, muot, khong bia them",
            "output_language": "vi",
            "previous_segment_summary": "",
            "project": {},
        }
        if project_context:
            self._merge_project_context(context, project_context)
        if self._story_context_service is None:
            return context
        try:
            bible = self._story_context_service.story_bible.get_bible_snapshot(story_id)
        except Exception as exc:
            _logger.warning("build_context:bible_error %s", exc)
            return context
        if not bible:
            return context

        for cid, cinfo in (bible.get("characters") or {}).items():
            if not isinstance(cinfo, dict):
                continue
            name = str(cinfo.get("name") or cid or "").strip()
            aliases = [str(a) for a in (cinfo.get("aliases") or [])[:3] if str(a).strip()]
            role = str(cinfo.get("role") or "").strip()
            gender = str(cinfo.get("gender_hint") or "").strip()
            appearance = str(cinfo.get("appearance_summary") or "").strip()
            parts = [name]
            if aliases:
                parts.append(f"({', '.join(aliases)})")
            if role:
                parts.append(f"[{role}]")
            if gender:
                parts.append(f"({gender})")
            if appearance:
                parts.append(f"- {appearance[:140]}")
            label = " ".join(p for p in parts if p)
            if label:
                context["characters"].append(label)

        for term, entry in (bible.get("glossary") or {}).items():
            context["glossary"].append(f"{term}: {str(entry)[:140]}")

        tone = bible.get("tone") or {}
        if isinstance(tone, dict):
            voice_parts = [
                str(tone.get("tone") or "").strip(),
                str(tone.get("style_guide") or "").strip(),
                str(tone.get("narration_notes") or "").strip(),
            ]
            voice_style = ". ".join(p for p in voice_parts if p)
            if voice_style:
                context["voice_style"] = voice_style[:600]
        try:
            if project_uid:
                binding = self._story_context_service.get_project_story_binding(project_uid)
                if binding is not None:
                    context["project"] = {
                        **context.get("project", {}),
                        "project_name": binding.project_name,
                        "project_path": binding.project_path or "",
                    }
                chapter_id = self._story_context_service.ensure_chapter(project_uid, story_id, 1)
                rolling = self._story_context_service.get_rolling_summary(chapter_id)
                if rolling:
                    context["previous_segment_summary"] = rolling[:1200]
        except Exception as exc:
            _logger.debug("build_context:story_context_error %s", exc)
        return context

    @staticmethod
    def _merge_project_context(context: dict[str, Any], project_context: dict[str, Any]) -> None:
        raw_story = project_context.get("story")
        story: dict[str, Any] = raw_story if isinstance(raw_story, dict) else {}
        raw_pipeline = project_context.get("pipeline")
        pipeline: dict[str, Any] = raw_pipeline if isinstance(raw_pipeline, dict) else {}
        context["project"] = {
            "project_name": str(project_context.get("project_name") or "").strip(),
            "project_path": str(project_context.get("project_path") or "").strip(),
            "story_name": str(story.get("story_name") or "").strip(),
            "story_id": str(story.get("story_id") or "").strip(),
        }
        terminology = pipeline.get("terminology_glossary")
        if isinstance(terminology, dict):
            for term, value in list(terminology.items())[:20]:
                line = f"{term}: {str(value)[:140]}"
                if line not in context["glossary"]:
                    context["glossary"].append(line)
        entity_registry = pipeline.get("entity_registry")
        if isinstance(entity_registry, dict):
            for key, value in list(entity_registry.items())[:20]:
                if isinstance(value, dict):
                    label = str(value.get("name") or key).strip()
                    desc = str(value.get("description") or value.get("summary") or "").strip()
                    if desc:
                        label = f"{label} - {desc[:140]}"
                else:
                    label = f"{key}: {str(value)[:140]}"
                if label and label not in context["characters"]:
                    context["characters"].append(label)
        raw_generator = pipeline.get("generator")
        generator: dict[str, Any] = raw_generator if isinstance(raw_generator, dict) else {}
        raw_project_bible = generator.get("story_bible")
        project_bible: dict[str, Any] = (
            raw_project_bible if isinstance(raw_project_bible, dict) else {}
        )
        narrator_voice = str(project_bible.get("narrator_voice") or "").strip()
        if narrator_voice:
            context["voice_style"] = f"{context['voice_style']}. narrator_voice={narrator_voice}"
        raw_runtime = pipeline.get("agent_runtime_state")
        runtime: dict[str, Any] = raw_runtime if isinstance(raw_runtime, dict) else {}
        lines = runtime.get("chapter_script_lines")
        if isinstance(lines, list) and lines:
            context["previous_segment_summary"] = " ".join(str(item) for item in lines[-12:])[:1200]
        elif runtime.get("chapter_script"):
            chapter_script = str(runtime.get("chapter_script") or "")
            context["previous_segment_summary"] = chapter_script[-1200:]

    @staticmethod
    def _guess_mime(path: Path) -> str:
        ext = path.suffix.lower()
        if ext == ".png":
            return "image/png"
        if ext == ".webp":
            return "image/webp"
        if ext in (".bmp",):
            return "image/bmp"
        if ext in (".gif",):
            return "image/gif"
        return "image/jpeg"

    @staticmethod
    def _empty_evidence_packet(*, frame: ReviewScanFrameInput, reason: str) -> EvidencePacket:
        return EvidencePacket(
            panel_id=f"frame_{frame.frame_index}",
            image_source=frame.media_path,
            visual_facts={
                "actions": [],
                "scene": "",
                "emotion": "",
                "objects": [],
                "detailed_scene_events": "",
            },
            characters_visible=[],
            text_blocks=[],
            hard_flags={"missing_evidence": True},
            metadata={
                "confidence": 0.0,
                "uncertainty_notes": reason,
                "needs_human_review": True,
                "image_hash": frame.image_hash,
            },
        )

    @staticmethod
    def _build_vision_hint(
        context: dict[str, Any],
        *,
        frame: ReviewScanFrameInput,
        total_frames: int,
        story_id: str,
    ) -> str:
        return json.dumps(
            {
                "frame_id": f"frame_{frame.frame_index}",
                "frame_index": frame.frame_index,
                "total_frames": total_frames,
                "story_id": story_id,
                "story_name": (context.get("project") or {}).get("story_name", ""),
                "known_characters": context.get("characters", [])[:30],
                "glossary": context.get("glossary", [])[:20],
                "previous_segment_summary": context.get("previous_segment_summary", ""),
                "instruction": (
                    "Chi trich xuat bang chung nhin thay va OCR. Khong viet text_tts final "
                    "trong buoc vision."
                ),
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _evidence_links_for_frame(
        *,
        frame_index: int,
        context_packet: dict[str, Any],
    ) -> list[dict[str, Any]]:
        reason = str(
            context_packet.get("main_event")
            or context_packet.get("evidence_summary")
            or "vision evidence"
        ).strip()
        risk_flags = context_packet.get("risk_flags") or []
        return [
            {
                "sentence_index": 0,
                "frame": frame_index,
                "reason": reason[:180],
                "risk": "medium" if risk_flags else "low",
            }
        ]

    @staticmethod
    def _target_duration(text: str) -> float:
        if not text:
            return 2.0
        return max(2.0, min(30.0, len(text.split()) / 4.0))

    def _store_review_memory(
        self,
        *,
        story_id: str,
        project_uid: str,
        recent_narrations: list[str],
    ) -> None:
        if self._story_context_service is None or not project_uid or not story_id:
            return
        try:
            chapter_id = self._story_context_service.ensure_chapter(project_uid, story_id, 1)
            summary = " ".join(recent_narrations[-24:])[-1600:]
            if summary.strip():
                self._story_context_service.update_rolling_summary(chapter_id, summary)
        except Exception as exc:
            _logger.debug("review_agent_memory:update_failed %s", exc)

    @staticmethod
    def _aggregate_critic_report(segment_records: list[dict[str, Any]]) -> dict[str, Any]:
        issues: list[dict[str, Any]] = []
        scores: list[float] = []
        passed = True
        for record in segment_records:
            raw = record.get("critic_report_json")
            report: dict[str, Any] = {}
            if isinstance(raw, str) and raw.strip():
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        report = parsed
                except json.JSONDecodeError:
                    report = {}
            elif isinstance(raw, dict):
                report = raw
            if report.get("passed") is False:
                passed = False
            try:
                scores.append(float(report.get("score", 1.0)))
            except (TypeError, ValueError):
                pass
            for issue in report.get("issues") or []:
                if isinstance(issue, dict):
                    issues.append(issue)
        score = round(sum(scores) / len(scores), 2) if scores else 1.0
        return {"passed": passed, "score": score, "issues": issues}

    def _run_simple_workflow(
        self,
        *,
        config: ReviewAgentRunConfig,
        story_id: str,
        project_uid: str,
        frames: list[ReviewScanFrameInput],
        project_context: dict[str, Any] | None = None,
        on_progress: ReviewAgentProgressCallback | None = None,
        cancel_check: ReviewAgentCancelCheck | None = None,
    ) -> ReviewAgentRunResult:
        if self.db_adapter is None:
            raise ValueError("ReviewAgentEngine cần db_adapter.")

        def emit(phase: str, progress: int, message: str, **detail: Any) -> None:
            if on_progress is not None:
                on_progress(phase, progress, {"phase": phase, "message": message, **detail})

        def check_cancel() -> None:
            if cancel_check is not None and cancel_check():
                raise InterruptedError("Review Agent da duoc yeu cau dung.")

        run_id = f"review_run_{uuid4().hex[:12]}"
        sorted_frames = sorted(frames, key=lambda f: f.frame_index)
        total_frames = len(sorted_frames)

        model_config = {
            "run_mode": "image_prompt",
            "prompt_id": REVIEW_AGENT_PROMPT_ID,
        }
        self.db_adapter.upsert_review_agent_run(
            run_id=run_id,
            story_id=story_id,
            project_uid=project_uid,
            mode=config.mode,
            status="running",
            model_config=model_config,
        )

        emit("build_context", 5, "Dang xay dung context...")
        context = self._build_context(
            story_id,
            project_uid=project_uid,
            project_context=project_context,
        )
        check_cancel()

        adapter = None
        if self._client is not None and self._model:
            from app_backend.adapters.ai.openai_compatible_adapter import (
                OpenAICompatibleVisionAdapter,
            )

            adapter = OpenAICompatibleVisionAdapter(client=self._client, model=self._model)
        memory = ReviewNarrativeMemory()
        vision_cache: dict[str, EvidencePacket] = {}

        frames_only = [f.frame_index for f in sorted_frames]
        scene_id = f"scene_{run_id}"
        scene_record = self.db_adapter.upsert_review_scene(
            scene_id=scene_id,
            run_id=run_id,
            story_id=story_id,
            scene_index=1,
            frame_start=frames_only[0] if frames_only else 0,
            frame_end=frames_only[-1] if frames_only else 0,
            purpose="Per-Frame Run",
            pace="medium",
            narration_density="balanced",
            scene={"run_mode": "image_prompt", "frames": frames_only},
        )

        segment_records: list[dict[str, Any]] = []
        for idx, frame in enumerate(sorted_frames):
            check_cancel()

            frame_pct = 10 + int((idx / total_frames) * 80)
            emit(
                "generate",
                frame_pct,
                f"Dang xu ly frame {frame.frame_index}/{total_frames}...",
                frame_index=frame.frame_index,
                frame_total=total_frames,
            )

            path = Path(frame.media_path)
            text: str = ""
            mime_type = self._guess_mime(path)
            image_b64 = ""
            evidence = self._empty_evidence_packet(frame=frame, reason="image_missing")
            if path.is_file():
                image_b64 = base64.b64encode(path.read_bytes()).decode("utf-8")
                if adapter is not None:
                    cache_key = frame.image_hash or str(path.resolve())
                    cached = vision_cache.get(cache_key)
                    if cached is not None:
                        evidence = cached
                    else:
                        vision_input = VisionInput(
                            image_b64=image_b64,
                            mime_type=mime_type,
                            hint_text=self._build_vision_hint(
                                context,
                                frame=frame,
                                total_frames=total_frames,
                                story_id=story_id,
                            ),
                        )
                        try:
                            evidence, _meta = adapter.extract_evidence(vision_input)
                            vision_cache[cache_key] = evidence
                        except Exception as exc:
                            _logger.warning(
                                "review_agent:vision_failed frame=%s error=%s",
                                frame.frame_index,
                                exc,
                            )
                            evidence = self._empty_evidence_packet(
                                frame=frame,
                                reason=f"vision_failed:{exc}",
                            )
            context_packet = self._context_engine.build_packet(
                evidence=evidence,
                frame_index=frame.frame_index,
                total_frames=total_frames,
                story_context=context,
                memory=memory,
            )
            context_packet_dict = context_packet.to_dict()
            evidence_dict = evidence_packet_to_dict(evidence)

            if adapter is not None and image_b64:
                writer_prompt = build_frame_writer_prompt(
                    context,
                    context_packet=context_packet_dict,
                    evidence_packet=evidence_dict,
                )
                writer_input = VisionInput(
                    image_b64=image_b64,
                    mime_type=mime_type,
                    hint_text=json.dumps(
                        {
                            "context_packet": context_packet_dict,
                            "evidence_packet": evidence_dict,
                        },
                        ensure_ascii=False,
                    ),
                )
                try:
                    text = (adapter.generate_script([writer_input], writer_prompt) or "").strip()
                except Exception as exc:
                    _logger.warning(
                        "review_agent:writer_failed frame=%s error=%s",
                        frame.frame_index,
                        exc,
                    )

            if not text:
                text = fallback_text_from_context(context_packet)

            final_check = self._final_checker.check(
                text_tts=text,
                context_packet=context_packet_dict,
                recent_narrations=memory.recent_narrations,
                opener_history=memory.opener_history,
            )
            if (
                adapter is not None
                and image_b64
                and final_check.repairable
                and not final_check.valid
            ):
                repair_prompt = build_frame_repair_prompt(
                    context,
                    context_packet=context_packet_dict,
                    evidence_packet=evidence_dict,
                    draft_text=text,
                    final_check=final_check.to_dict(),
                )
                repair_input = VisionInput(
                    image_b64=image_b64,
                    mime_type=mime_type,
                    hint_text=json.dumps(
                        {
                            "context_packet": context_packet_dict,
                            "evidence_packet": evidence_dict,
                            "draft_text": text,
                            "final_check": final_check.to_dict(),
                        },
                        ensure_ascii=False,
                    ),
                )
                try:
                    repaired = (
                        adapter.generate_script([repair_input], repair_prompt) or ""
                    ).strip()
                    repaired_check = self._final_checker.check(
                        text_tts=repaired,
                        context_packet=context_packet_dict,
                        recent_narrations=memory.recent_narrations,
                        opener_history=memory.opener_history,
                    )
                    if repaired and repaired_check.valid:
                        text = repaired
                        final_check = repaired_check
                except Exception as exc:
                    _logger.warning(
                        "review_agent:repair_failed frame=%s error=%s",
                        frame.frame_index,
                        exc,
                    )

            critic_report = final_check_to_critic_report(final_check)
            critic_report["pipeline_state"] = {
                "evidence_packet": evidence_dict,
                "context_packet": context_packet_dict,
                "composition_mode": context_packet.composition_mode,
                "risk_flags": context_packet.risk_flags,
            }
            evidence_links = self._evidence_links_for_frame(
                frame_index=frame.frame_index,
                context_packet=context_packet_dict,
            )
            segment_status = "draft" if final_check.valid else "needs_revision"

            seg = self.db_adapter.upsert_review_script_segment(
                segment_id=f"seg_{run_id}_{idx}",
                run_id=run_id,
                story_id=story_id,
                scene_id=scene_id,
                segment_index=idx + 1,
                frame_start=frame.frame_index,
                frame_end=frame.frame_index,
                text_tts=text or "",
                target_duration_sec=self._target_duration(text),
                evidence_links=evidence_links,
                status=segment_status,
                critic_report=critic_report,
            )
            segment_records.append(seg)
            memory.remember(text_tts=text or "", packet=context_packet)

            emit(
                "generate",
                frame_pct,
                f"Da xu ly xong frame {frame.frame_index}.",
                frame_index=frame.frame_index,
                frame_total=total_frames,
                frame_result={
                    "run_id": run_id,
                    "frame_index": frame.frame_index,
                    "segment_id": seg["id"],
                    "text_tts": text or "",
                    "status": segment_status,
                    "final_check": final_check.to_dict(),
                },
            )

        self.db_adapter.upsert_review_agent_run(
            run_id=run_id,
            story_id=story_id,
            project_uid=project_uid,
            mode=config.mode,
            status="completed",
            model_config=model_config,
            completed_at=self._completed_at(),
        )

        run_critic_report = self._aggregate_critic_report(segment_records)
        emit("completed", 100, "Review Agent hoan tat.")
        self._store_review_memory(
            story_id=story_id,
            project_uid=project_uid,
            recent_narrations=memory.recent_narrations,
        )
        return ReviewAgentRunResult(
            run_id=run_id,
            story_id=story_id,
            project_uid=project_uid,
            status="completed",
            frame_total=total_frames,
            scenes=[scene_record],
            script_segments=segment_records,
            critic_report=run_critic_report,
            character_links=[],
            memory_suggestions=0,
        )
