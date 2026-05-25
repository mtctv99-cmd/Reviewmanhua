"""Stage 1: Scene Planner — groups frames into narrative beats with tempo."""

from __future__ import annotations

import logging
from typing import Any

from app_backend.services.narrator_agent.contracts import (
    NarratorEvidence,
    SceneChunk,
    Tempo,
    TempoPlanEntry,
)
from app_backend.services.narrator_agent.prompts import (
    build_scene_planner_system_prompt,
)

_logger = logging.getLogger("MKStudio.NarratorAgent.ScenePlanner")


class ScenePlanner:
    """Groups frames into scene chunks and assigns tempo per frame.

    Uses a lightweight AI call to plan scene structure, with a fast
    rule-based fallback when the AI call is unavailable.
    """

    def __init__(self, llm_adapter: Any | None = None):
        self._llm = llm_adapter

    async def plan(
        self,
        evidence_list: list[NarratorEvidence],
        cancel_check: Any | None = None,
    ) -> tuple[list[SceneChunk], list[TempoPlanEntry]]:
        """Plan scene structure from frame evidence.

        Returns (scene_chunks, tempo_plan).
        """
        if not evidence_list:
            return [], []

        # Try AI-based planning
        try:
            if self._llm is not None:
                return await self._ai_plan(evidence_list)
        except Exception as exc:
            _logger.warning("scene_planner:ai_failed %s", exc)

        # Fallback to rule-based planning
        return self._rule_based_plan(evidence_list)

    async def _ai_plan(
        self,
        evidence_list: list[NarratorEvidence],
    ) -> tuple[list[SceneChunk], list[TempoPlanEntry]]:
        """Use LLM to plan scene structure."""
        import json as _json

        system_prompt = build_scene_planner_system_prompt()
        frames_data = []
        for ev in evidence_list:
            frames_data.append(
                {
                    "frame_index": ev.frame_index,
                    "visual_event": ev.visual_event[:200],
                    "scene": ev.scene[:200],
                    "importance_score": ev.importance_score,
                    "has_ocr": len(ev.ocr_blocks) > 0,
                }
            )

        user_msg = _json.dumps(
            {"frames": frames_data, "total_frames": len(frames_data)}, ensure_ascii=False
        )
        try:
            raw = await self._llm.generate_batch(
                system_prompt, [{"role": "user", "content": user_msg}]
            )
            data = raw if isinstance(raw, dict) else {}
            raw_chunks = data.get("scene_chunks") or []
        except Exception:
            return self._rule_based_plan(evidence_list)

        chunks: list[SceneChunk] = []
        tempo_plan: list[TempoPlanEntry] = []
        seen_frames: set[int] = set()

        for i, chunk_data in enumerate(raw_chunks if isinstance(raw_chunks, list) else []):
            if not isinstance(chunk_data, dict):
                continue
            indices = chunk_data.get("frame_indices") or chunk_data.get("frames") or []
            if isinstance(indices, int):
                indices = [indices]
            indices = [int(f) for f in indices if isinstance(f, (int, float)) and f >= 0]
            valid_indices = [f for f in indices if f not in seen_frames]
            if not valid_indices:
                continue
            seen_frames.update(valid_indices)

            purpose = str(chunk_data.get("purpose") or "setup")
            valid_purposes = {
                "setup",
                "tension_rise",
                "reveal",
                "impact",
                "aftermath",
                "transition",
                "dialogue_exchange",
                "character_intro",
            }
            if purpose not in valid_purposes:
                purpose = "setup"

            tempo_val = str(chunk_data.get("tempo") or "medium")
            if tempo_val not in {"high", "medium", "low", "pause"}:
                tempo_val = "medium"
            tempo: Tempo = tempo_val  # type: ignore[assignment]

            chunks.append(
                SceneChunk(
                    chunk_id=f"chunk_{i}",
                    frame_indices=valid_indices,
                    purpose=purpose,  # type: ignore[arg-type]
                    emotion=str(chunk_data.get("emotion") or ""),
                    primary_beat_frame=int(
                        chunk_data.get("primary_beat_frame", valid_indices[len(valid_indices) // 2])
                    ),
                    narration_density=str(chunk_data.get("narration_density") or "normal"),
                    tempo=tempo,
                    core_message_vi=str(chunk_data.get("core_message_vi") or ""),
                    continuity_line=str(chunk_data.get("continuity_line") or ""),
                )
            )
            for fi in valid_indices:
                tempo_plan.append(TempoPlanEntry(frame_index=fi, tempo=tempo))

        # Fill in missing frames
        for ev in evidence_list:
            if ev.frame_index not in seen_frames:
                tempo_plan.append(TempoPlanEntry(frame_index=ev.frame_index, tempo="medium"))

        tempo_plan.sort(key=lambda t: t.frame_index)
        return chunks, tempo_plan

    @staticmethod
    def _rule_based_plan(
        evidence_list: list[NarratorEvidence],
    ) -> tuple[list[SceneChunk], list[TempoPlanEntry]]:
        """Fast rule-based scene planning without LLM.

        Groups consecutive frames of similar importance into chunks.
        """
        chunks: list[SceneChunk] = []
        tempo_plan: list[TempoPlanEntry] = []
        if not evidence_list:
            return chunks, tempo_plan

        chunk_size = max(2, min(6, len(evidence_list) // 3))
        for i in range(0, len(evidence_list), chunk_size):
            batch = evidence_list[i : i + chunk_size]
            indices = [ev.frame_index for ev in batch]
            primary_idx = indices[len(indices) // 2]
            avg_importance = sum(ev.importance_score for ev in batch) / len(batch)

            if avg_importance > 0.7:
                tempo: Tempo = "high"
                purpose = "impact"
            elif avg_importance > 0.5:
                tempo = "medium"
                purpose = "tension_rise"
            elif avg_importance > 0.3:
                tempo = "medium"
                purpose = "setup"
            else:
                tempo = "low"
                purpose = "transition"

            chunks.append(
                SceneChunk(
                    chunk_id=f"chunk_rb_{i // chunk_size}",
                    frame_indices=indices,
                    purpose=purpose,
                    primary_beat_frame=primary_idx,
                    tempo=tempo,
                )
            )
            for fi in indices:
                tempo_plan.append(TempoPlanEntry(frame_index=fi, tempo=tempo))

        return chunks, tempo_plan
