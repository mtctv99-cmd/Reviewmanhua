"""NarrationAgent — hybrid orchestrator for the narration engine v3.

Fixed pipeline skeleton with three LLM/heuristic decision points:

    plan scenes (1 call/batch)
    └─ for each scene:
         ├─ vision (1 multi-image call, <=5 frames)   [D1: re-vision thin frames]
         ├─ rag    (per-scene hybrid retrieve)         [D2: deeper top_k for lore scenes]
         ├─ characters (registry resolve, no LLM)
         └─ for each frame:
              ├─ writer draft
              └─ critic loop (writer<->critic until score>=threshold or max_rounds)  [D3]

Emits the SAME SSE events as the legacy pipeline so the editor live-update
contract is unchanged, and persists via project_service.save_generated_frame_text.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app_backend.narration.ai.chat_port import ChatError
from app_backend.narration.events import (
    BATCH_STAGE_CHANGED,
    FRAME_COMPLETED,
    batch_stage_changed_payload,
    frame_completed_payload,
)
from app_backend.narration.models import (
    CharLocks,
    Draft,
    Evidence,
    FrameRef,
    FrameResult,
    Scene,
)
from app_backend.narration.tools.character_tool import CharacterTool
from app_backend.narration.tools.critic_tool import CriticTool
from app_backend.narration.tools.rag_tool import RagTool
from app_backend.narration.tools.scene_planner import ScenePlanner
from app_backend.narration.tools.vision_tool import VisionTool
from app_backend.narration.tools.writer_tool import WriterTool

logger = logging.getLogger("MKStudio.Narration.Agent")

_RECENT_WINDOW = 6  # how many recent narrations/openers to feed the writer


@dataclass(slots=True)
class AgentConfig:
    """Tunables for the agent loop (defaults match the design doc)."""

    critic_threshold: float = 7.0
    max_critic_rounds: int = 3
    rag_top_k: int = 6
    rag_deep_top_k: int = 10
    vision_revision_d1: bool = True  # D1: re-vision thin frames single-image
    story_id: str = ""


@dataclass(slots=True)
class _RunState:
    """Mutable bookkeeping threaded across scenes/frames within one run."""

    recent_narrations: list[str] = field(default_factory=list)
    recent_openers: list[str] = field(default_factory=list)
    recent_connectors: list[str] = field(default_factory=list)
    last_visual_event: str = ""
    last_speaker_ref: str = ""

    def remember(self, draft: Draft, char_locks: CharLocks) -> None:
        if draft.text:
            self.recent_narrations.append(draft.text)
            self.recent_narrations[:] = self.recent_narrations[-_RECENT_WINDOW:]
        if draft.opener:
            self.recent_openers.append(draft.opener)
            self.recent_openers[:] = self.recent_openers[-_RECENT_WINDOW:]
        if draft.connector:
            self.recent_connectors.append(draft.connector)
            self.recent_connectors[:] = self.recent_connectors[-_RECENT_WINDOW:]
        if char_locks.speaker_ref:
            self.last_speaker_ref = char_locks.speaker_ref


def _registry_block(registry: dict[str, Any] | None) -> str:
    """Render the character registry into a compact prompt block for Vision."""
    if not registry:
        return "(empty — chưa có nhân vật nào)"
    lines: list[str] = []
    for char_id, entry in registry.items():
        get = (lambda k, d="": entry.get(k, d)) if isinstance(entry, dict) else (
            lambda k, d="": getattr(entry, k, d)
        )
        descriptors = get("visual_descriptors", []) or []
        desc = ", ".join(str(d) for d in descriptors) if descriptors else "none"
        lines.append(
            f"- {char_id}: {get('display_name', '')} | "
            f"usage_rule: {get('usage_rule', 'describe_only')} | "
            f"lock: {get('character_reference_lock', '') or '(none)'} | "
            f"descriptors: [{desc}]"
        )
    return "\n".join(lines)


class NarrationAgent:
    """Coordinates the tools across scenes/frames for one batch run."""

    def __init__(
        self,
        *,
        scene_planner: ScenePlanner,
        vision_tool: VisionTool,
        rag_tool: RagTool,
        character_tool: CharacterTool,
        writer_tool: WriterTool,
        critic_tool: CriticTool,
        event_hub: Any,
        config: AgentConfig | None = None,
        registry: dict[str, Any] | None = None,
    ) -> None:
        self._planner = scene_planner
        self._vision = vision_tool
        self._rag = rag_tool
        self._character = character_tool
        self._writer = writer_tool
        self._critic = critic_tool
        self._event_hub = event_hub
        self._cfg = config or AgentConfig()
        self._registry = registry or {}

    async def run(
        self,
        frames: list[FrameRef],
        *,
        on_frame: Callable[[FrameResult], Awaitable[None] | None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        job_id: str | None = None,
    ) -> list[FrameResult]:
        """Run the full hybrid loop. Returns one FrameResult per input frame,
        in input order. Frames after a cancellation are not produced."""
        if not frames:
            return []
        self._state = _RunState()
        frames_by_index = {f.index: f for f in frames}
        scenes = await self._planner.plan(frames)
        total = len(frames)
        produced: list[FrameResult] = []
        completed = 0

        for scene_pos, scene in enumerate(scenes):
            if cancel_check and cancel_check():
                logger.info("agent.cancelled before scene=%s", scene.scene_id)
                break
            scene_frames = [frames_by_index[i] for i in scene.frame_indices if i in frames_by_index]
            if not scene_frames:
                continue

            await self._emit_stage(scene_pos, "vision", "start")
            evidence_list = await self._vision_for_scene(scene, scene_frames)

            await self._emit_stage(scene_pos, "context", "start")
            rag_block = self._rag_for_scene(scene, evidence_list)
            self._scene_rag_block = rag_block
            char_locks = self._character.resolve(scene, evidence_list, self._registry)

            await self._emit_stage(scene_pos, "write", "start")
            for ev in evidence_list:
                if cancel_check and cancel_check():
                    logger.info("agent.cancelled mid-scene=%s frame=%d", scene.scene_id, ev.frame_index)
                    return produced
                result = await self._process_frame(
                    ev,
                    scene=scene,
                    char_locks=char_locks.get(ev.frame_index, CharLocks()),
                )
                completed += 1
                produced.append(result)
                await self._emit_frame(result, scene_pos, completed, total, job_id)
                if on_frame is not None:
                    maybe = on_frame(result)
                    if maybe is not None:
                        await maybe
                if ev.visual_event:
                    self._state.last_visual_event = ev.visual_event

        return produced

    # ------------------------------------------------------------------
    # scene-level steps
    # ------------------------------------------------------------------

    async def _vision_for_scene(
        self, scene: Scene, scene_frames: list[FrameRef]
    ) -> list[Evidence]:
        block = _registry_block(self._registry)
        evidence_list = await self._vision.analyze(
            scene, scene_frames,
            registry_block=block,
            last_visual_event=self._state.last_visual_event,
        )
        # D1: re-vision any thin/failed frame on its own for a sharper read.
        if self._cfg.vision_revision_d1:
            by_idx = {f.index: f for f in scene_frames}
            for i, ev in enumerate(evidence_list):
                if ev.is_thin() and ev.frame_index in by_idx:
                    logger.info("agent.d1_revision frame=%d", ev.frame_index)
                    retried = await self._vision.analyze_single(
                        by_idx[ev.frame_index],
                        registry_block=block,
                        last_visual_event=self._state.last_visual_event,
                    )
                    if not retried.is_thin():
                        evidence_list[i] = retried
        return evidence_list

    def _rag_for_scene(self, scene: Scene, evidence_list: list[Evidence]) -> str:
        if scene.skip_rag():
            return ""
        # D2: lore-heavy scenes pull a deeper context.
        top_k = self._cfg.rag_deep_top_k if scene.needs_deep_rag() else self._cfg.rag_top_k
        # Set per-scene top_k BEFORE calling retrieve so it actually applies
        # to this scene's query (not the next one's).
        self._rag._top_k = max(1, int(top_k))  # noqa: SLF001 (intentional per-scene tune)
        query = " ".join(
            ev.visual_event for ev in evidence_list if ev.visual_event
        ).strip() or scene.core_message_vi
        char_ids = sorted({
            c for ev in evidence_list for c in (ev.characters_visible or [])
        })
        ctx = self._rag.retrieve(
            story_id=self._cfg.story_id,
            query_text=query,
            char_ids=char_ids,
            frame_index=scene.primary_beat_frame or None,
            stage="writer",
        )
        return ctx.to_prompt_block()

    # ------------------------------------------------------------------
    # frame-level step (D3 critic loop)
    # ------------------------------------------------------------------

    async def _process_frame(
        self, ev: Evidence, *, scene: Scene, char_locks: CharLocks
    ) -> FrameResult:
        must_ocr = [
            str(o.get("text") or "").strip()
            for o in (ev.ocr_typed or [])
            if isinstance(o, dict) and o.get("type") in {"narration", "dialogue", "system"}
            and str(o.get("text") or "").strip()
        ]

        draft = await self._writer.write(
            ev.frame_index, ev,
            rag_block=self._scene_rag_block,
            char_locks=char_locks,
            recent_narrations=self._state.recent_narrations,
            recent_openers=self._state.recent_openers,
            recent_connectors=self._state.recent_connectors,
            scene=scene,
            last_speaker_ref=self._state.last_speaker_ref,
        )

        if not draft.text:
            fallback = self._fallback_text(ev)
            self._state.remember(Draft(frame_index=ev.frame_index, text=fallback), char_locks)
            return FrameResult(
                frame_index=ev.frame_index, narration_text=fallback,
                critic_score=0.0, needs_review=True, rounds=0,
                speaker_id=draft.speaker_id,
            )

        # D3: writer<->critic loop, keep the best-scoring text.
        best_text = draft.text
        best_score = -1.0
        rounds = 0
        needs_review = False
        text = draft.text
        for rounds in range(1, self._cfg.max_critic_rounds + 1):
            report = await self._critic.review(
                ev.frame_index, text,
                forbidden_names=char_locks.forbidden_names,
                must_include_ocr=must_ocr,
                recent_openers=self._state.recent_openers,
            )
            if report.score > best_score:
                best_score, best_text = report.score, text
            if report.passed:
                needs_review = False
                break
            needs_review = True
            repaired = await self._critic.repair(
                text, report.issues,
                forbidden_names=char_locks.forbidden_names,
                allowed_names=char_locks.allowed_names,
                must_include_ocr=must_ocr,
            )
            if not repaired or repaired == text:
                break
            text = repaired

        final_draft = Draft(
            frame_index=ev.frame_index, text=best_text,
            opener=draft.opener, connector=draft.connector,
            speaker_id=draft.speaker_id,
        )
        self._state.remember(final_draft, char_locks)
        return FrameResult(
            frame_index=ev.frame_index,
            narration_text=best_text,
            critic_score=max(0.0, best_score),
            needs_review=needs_review,
            rounds=rounds,
            speaker_id=draft.speaker_id,
        )

    @staticmethod
    def _fallback_text(ev: Evidence) -> str:
        """Neutral placeholder so frame indices stay aligned downstream."""
        for candidate in (ev.visual_event, ev.scene):
            s = (candidate or "").strip()
            if s and s.lower() != "extraction_failed":
                s = s.rstrip(" .!?…")
                if s:
                    return (s[0].upper() + s[1:] + ".")[:200]
        return "Một khoảnh khắc lặng trôi qua giữa biến động."

    # ------------------------------------------------------------------
    # SSE
    # ------------------------------------------------------------------

    async def _emit_stage(self, scene_index: int, stage: str, status: str) -> None:
        await self._publish(
            BATCH_STAGE_CHANGED,
            batch_stage_changed_payload(batch_index=scene_index, stage=stage, status=status),
        )

    async def _emit_frame(
        self, result: FrameResult, scene_index: int, completed: int, total: int, job_id: str | None
    ) -> None:
        await self._publish(
            FRAME_COMPLETED,
            frame_completed_payload(
                frame_index=result.frame_index,
                narration_text=result.narration_text,
                batch_index=scene_index,
                batch_progress=f"{completed}/{total}",
                job_id=job_id,
                critic_score=result.critic_score,
                needs_review=result.needs_review,
            ),
        )

    async def _publish(self, event: str, payload: dict) -> None:
        if self._event_hub is None:
            return
        try:
            await self._event_hub.publish(event, payload)
        except Exception:  # SSE must never break a run
            logger.exception("agent.publish_failed event=%s", event)
