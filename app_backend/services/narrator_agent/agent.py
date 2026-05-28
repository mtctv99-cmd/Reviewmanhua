"""Narrator Agent — hybrid orchestrator for TTS narration generation."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable
from uuid import uuid4

from app_backend.services.narrator_agent.context_provider import NarratorContextProvider
from app_backend.services.narrator_agent.contracts import (
    NarratorAgentConfig,
    NarratorEvidence,
    NarratorOutput,
    NarratorProgress,
    NarratorRunResult,
    SceneChunk,
)
from app_backend.services.narrator_agent.quality_critic import QualityCritic
from app_backend.services.narrator_agent.scene_planner import ScenePlanner
from app_backend.services.narrator_agent.script_writer import ScriptWriter
from app_backend.services.narrator_agent.tts_formatter import TtsFormatter

_logger = logging.getLogger("MKStudio.NarratorAgent")

NarratorProgressCallback = Callable[[NarratorProgress], None]
NarratorCancelCheck = Callable[[], bool]


class NarratorAgent:
    """Orchestrator that runs the full 4-stage narration pipeline.

    Stages:
      1. Scene Planner — groups frames, assigns tempo
      2. Script Writer — generates narration with 180-line rules
      3. Quality Critic — rule engine + AI quality scoring
      4. TTS Formatter — prosody hints

    Provider-agnostic: uses any LLM adapter implementing the
    ``generate_narration`` and ``generate_batch`` async methods.
    """

    def __init__(
        self,
        *,
        llm_adapter: Any | None = None,
        context_provider: NarratorContextProvider | None = None,
        db_adapter: Any | None = None,
    ) -> None:
        self._llm = llm_adapter
        self._context = context_provider or NarratorContextProvider()
        self._db = db_adapter

        self._scene_planner = ScenePlanner(llm_adapter)
        self._script_writer = ScriptWriter(llm_adapter)
        self._quality_critic = QualityCritic(llm_adapter)
        self._tts_formatter = TtsFormatter()

    async def run(
        self,
        *,
        evidence_list: list[NarratorEvidence],
        config: NarratorAgentConfig,
        on_progress: NarratorProgressCallback | None = None,
        cancel_check: NarratorCancelCheck | None = None,
    ) -> NarratorRunResult:
        """Execute the full 4-stage narration pipeline."""
        run_id = f"narrator_{uuid4().hex[:12]}"

        def emit(phase: str, progress: int, message: str, **detail: Any) -> None:
            if on_progress:
                on_progress(
                    NarratorProgress(
                        run_id=run_id,
                        phase=phase,
                        progress=progress,
                        message=message,
                        detail=detail,
                    )
                )

        def check_cancel() -> None:
            if cancel_check and cancel_check():
                raise asyncio.CancelledError("Narrator Agent cancelled")

        check_cancel()
        self._context.reset_working_memory()

        # Stage 1: Scene Planning
        emit("scene_plan", 5, "Đang lên kế hoạch kể chuyện...")
        check_cancel()
        scene_chunks, tempo_plan = await self._scene_planner.plan(
            evidence_list,
            cancel_check=cancel_check,
        )

        chunk_by_frame: dict[int, SceneChunk] = {}
        for chunk in scene_chunks:
            for fi in chunk.frame_indices:
                chunk_by_frame[fi] = chunk

        # Stage 2: Script Writing
        total_frames = len(evidence_list)
        narrations: list[NarratorOutput] = []

        story_context = self._context.get_story_context(config.story_id)
        characters_context = self._context.character_context_for_prompt(
            story_context.characters,
        )

        chapter_id = ""
        if config.project_uid and config.story_id and self._context._service:
            try:
                chapter_id = self._context._service.ensure_chapter(
                    config.project_uid,
                    config.story_id,
                    1,
                )
            except Exception:
                pass

        chapter_memory = self._context.get_chapter_memory(chapter_id)

        for idx, evidence in enumerate(evidence_list):
            check_cancel()
            frame_pct = 10 + int((idx / total_frames) * 60)
            emit(
                "generate",
                frame_pct,
                f"Đang viết lời frame {evidence.frame_index + 1}/{total_frames}...",
                frame_index=evidence.frame_index,
            )

            chunk = chunk_by_frame.get(evidence.frame_index)

            wm = self._context.working_memory_context()

            output = await self._script_writer.write_frame(
                evidence,
                scene_chunk=chunk,
                working_memory=wm,
                characters_context=characters_context,
                chapter_context=chapter_memory.rolling_summary,
                style=config.style,
                max_retries=config.max_retries,
            )
            narrations.append(output)

            character_locks = self._context.match_character_from_evidence(
                config.story_id,
                evidence.characters_visible,
                " ".join(
                    b.get("text", "")
                    for b in (evidence.ocr_blocks + evidence.ocr_typed)
                    if isinstance(b, dict)
                ),
            )
            self._context.record_narration(
                output.narration_text,
                output.opener,
                output.connector,
                character_locks=character_locks,
            )

        # Stage 3: Quality Critique
        emit("critic", 78, "Đang kiểm tra chất lượng...")
        check_cancel()

        if config.critic_enabled:
            recent = [out.narration_text for out in narrations[max(0, len(narrations) - 12) :]]
            critic_report = self._quality_critic.rule_check(narrations, recent_narrations=recent)
            await self._quality_critic.ai_check(narrations, scene_chunks=scene_chunks)

            if config.critic_score_threshold > 0:
                for out in narrations:
                    if out.critic_score < config.critic_score_threshold / 10.0:
                        chunk = chunk_by_frame.get(out.frame_index)
                        evidence = next(
                            (e for e in evidence_list if e.frame_index == out.frame_index), None
                        )
                        if evidence:
                            _logger.info(
                                "narrator:rewrite_trigger frame=%d score=%.1f",
                                out.frame_index,
                                out.critic_score,
                            )
                            wm = self._context.working_memory_context()
                            repaired = await self._script_writer.write_frame(
                                evidence,
                                scene_chunk=chunk,
                                working_memory=wm,
                                characters_context=characters_context,
                                chapter_context=chapter_memory.rolling_summary,
                                style=config.style,
                                max_retries=2,
                            )
                            if repaired.narration_text:
                                narrations[
                                    next(
                                        i
                                        for i, o in enumerate(narrations)
                                        if o.frame_index == out.frame_index
                                    )
                                ] = repaired
        else:
            critic_report = {"passed": True, "score": 1.0, "issues": []}

        # Stage 4: TTS Formatting
        emit("tts_format", 90, "Đang thêm prosody hints...")
        check_cancel()
        narrations = self._tts_formatter.annotate(narrations, scene_chunks=scene_chunks)

        overall_score = round(
            sum(out.critic_score for out in narrations) / max(1, len(narrations)),
            2,
        )

        emit(
            "completed",
            100,
            "Narrator Agent hoàn tất.",
            frame_total=total_frames,
            overall_score=overall_score,
        )

        return NarratorRunResult(
            run_id=run_id,
            story_id=config.story_id,
            project_uid=config.project_uid,
            frame_total=total_frames,
            narrations=narrations,
            scene_chunks=scene_chunks,
            critic_report=critic_report,
            overall_score=overall_score,
            status="completed",
        )
