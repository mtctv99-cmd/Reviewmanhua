"""Pool_S — Summary pool worker.

Processes an entire batch of evidence in a single Copilot call.
Updates permanent context (character registry, arc summary, open threads),
classifies OCR blocks, and produces a tempo plan.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.models import (
    CharacterEntry,
    EnrichedBatch,
    EnrichedEvidence,
    Evidence,
    PermanentContext,
)
from app_backend.streaming_pipeline.pools.base import BasePoolWorker, PoolCallError, PoolPausedError
from app_backend.streaming_pipeline.pools.vision import EXTRACTION_FAILED_MARKER
from app_backend.streaming_pipeline.validation.summary_response import (
    validate_summary_response,
)

logger = logging.getLogger(__name__)

# System prompt instructing the AI on Pool_S responsibilities
_SUMMARY_SYSTEM_PROMPT = """\
You are the Summary AI (Pool_S) in a manhwa narration pipeline.
You receive a batch of frame evidence and must produce a single JSON response.

Your responsibilities:
1. **Resolve unmatched characters**: For each entry in unmatched_chars, either match it \
to an existing character in the registry (by visual descriptors + role_hint + repeated frame presence) or create a new entry. \
Assign a unique id (format: "char_XXX"), set display_name, visual_descriptors, \
usage_rule (one of: can_name, neutral_ref, describe_only), and character_reference_lock \
(a short locked reference phrase the Writer must use). If role_hint is "possible_protagonist" or a candidate dominates multiple frames, preserve that identity consistently; do NOT call another character protagonist/main unless registry evidence supports it.

2. **Update existing characters**: If new visual information is available for existing \
characters, update their visual_descriptors.

3. **Classify OCR blocks**: For each frame's ocr_blocks, classify each block as one of: \
"dialogue" (attributed to a character), "narration_text", "sound_effect", or "irrelevant".

4. **Produce tempo_plan**: Generate an array with exactly one entry per frame in the batch. \
Each entry must be one of: "high", "medium", "low", "pause". Base this on action intensity, \
dialogue density, and scene transitions.

5. **Update story context**: Update chapter_arc_summary (a concise summary of the story arc \
so far) and open_threads (list of unresolved plot threads) based on what happened in this batch.

Respond with ONLY valid JSON in this exact schema:
{
  "character_registry": {
    "<char_id>": {
      "id": "<char_id>",
      "display_name": "...",
      "visual_descriptors": ["..."],
      "usage_rule": "can_name|neutral_ref|describe_only",
      "character_reference_lock": "..."
    }
  },
  "ocr_classification": [
    [{"text": "...", "type": "dialogue|narration_text|sound_effect|irrelevant"}]
  ],
  "tempo_plan": ["high|medium|low|pause", ...],
  "arc_summary": "...",
  "open_threads": ["..."]
}

The ocr_classification array must have one sub-array per frame in the batch.
The tempo_plan array must have exactly one entry per frame in the batch.
"""


class SummaryPoolWorker(BasePoolWorker):
    """Pool_S worker — processes entire batch in 1 call, updates permanent context.

    Makes a single Copilot call with all evidence from the batch plus the current
    permanent context. On success, updates character_registry, chapter_arc_summary,
    and open_threads. On failure after retry, returns the previous permanent context
    unchanged and passes unenriched evidence to Pool_W.
    """

    def __init__(
        self,
        copilot_client: Any,
        event_hub: EventHub,
        pool_name: str = "pool_s",
    ) -> None:
        super().__init__(copilot_client, event_hub, pool_name)

    async def process_batch(
        self,
        evidence_list: list[Evidence],
        unmatched_chars: list[dict],
        permanent_ctx: PermanentContext,
    ) -> tuple[PermanentContext, EnrichedBatch]:
        """Process a full batch of evidence in a single Copilot call.

        Args:
            evidence_list: List of Evidence objects from Pool_V for this batch.
            unmatched_chars: List of dicts with visual descriptors for characters
                not found in the current registry.
            permanent_ctx: Current PermanentContext (this pool updates it).

        Returns:
            Tuple of (updated_permanent_ctx, enriched_batch).
            On failure: returns (original permanent_ctx unchanged, unenriched
            EnrichedBatch with default tempo "medium").
        """
        batch_size = len(evidence_list)
        # Indices/instances of evidence that survived Pool_V — these are what
        # the model actually summarises. Placeholders for failed frames stay in
        # the original evidence_list but are excluded from the prompt and from
        # the tempo_plan length check.
        effective_indices = [
            i
            for i, e in enumerate(evidence_list)
            if e.visual_event != EXTRACTION_FAILED_MARKER
        ]
        effective_count = len(effective_indices)

        # Build the messages for the Copilot call
        messages = self._build_messages(evidence_list, unmatched_chars, permanent_ctx)

        # Define validation function for this batch. The response only needs
        # to cover the non-placeholder frames, so we validate against
        # effective_count instead of the raw batch size.
        def validate_fn(parsed: Any) -> dict | None:
            if not isinstance(parsed, dict):
                return None
            normalized = self._normalize_summary_response(
                parsed,
                effective_count,
                permanent_ctx,
            )
            if effective_count == 0:
                return normalized
            if validate_summary_response(normalized, effective_count):
                return normalized
            return None

        try:
            validated_response, was_retried = await self._call_with_retry(
                messages,
                validate_fn,
                max_retries=1,
            )

            if was_retried:
                logger.info("pool.pool_s.succeeded_on_retry batch_size=%d", batch_size)

            # Apply the response to update permanent context
            updated_ctx = self._apply_response_to_context(
                validated_response, permanent_ctx
            )

            # Build enriched batch from the response, mapping tempo/OCR back
            # onto the original evidence_list indices.
            enriched_batch = self._build_enriched_batch(
                validated_response, evidence_list, effective_indices
            )

            return (updated_ctx, enriched_batch)

        except PoolPausedError:
            raise
        except PoolCallError as exc:
            # On failure after retry: use previous permanent context unchanged,
            # pass unenriched evidence as EnrichedBatch with default tempo "medium"
            logger.warning(
                "pool.pool_s.batch_failed error=%s — using previous context unchanged",
                str(exc),
            )
            fallback_batch = self._build_fallback_batch(evidence_list)
            return (permanent_ctx, fallback_batch)

    def _build_messages(
        self,
        evidence_list: list[Evidence],
        unmatched_chars: list[dict],
        permanent_ctx: PermanentContext,
    ) -> list[dict]:
        """Build the chat messages for the Pool_S Copilot call."""
        # Serialize evidence for the prompt — skip placeholders for frames where
        # Pool_V failed extraction (visual_event == EXTRACTION_FAILED_MARKER).
        # We tag each entry with its original frame_index so the model can keep
        # tempo_plan length aligned with the batch.
        evidence_data = [
            e.to_dict()
            for e in evidence_list
            if e.visual_event != EXTRACTION_FAILED_MARKER
        ]

        # Serialize current registry
        registry_data = {
            char_id: entry.to_dict()
            for char_id, entry in permanent_ctx.character_registry.items()
        }

        user_content = json.dumps(
            {
                "evidence_batch": evidence_data,
                "unmatched_chars": unmatched_chars,
                "current_character_registry": registry_data,
                "current_arc_summary": permanent_ctx.chapter_arc_summary,
                "current_open_threads": permanent_ctx.open_threads,
                "current_scene": permanent_ctx.current_scene,
                "batch_size": len(evidence_list),
            },
            ensure_ascii=False,
        )

        return [
            {"role": "system", "content": _SUMMARY_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

    def _normalize_summary_response(
        self,
        response: dict,
        effective_count: int,
        permanent_ctx: PermanentContext,
    ) -> dict:
        normalized = dict(response)

        if not isinstance(normalized.get("character_registry"), dict):
            normalized["character_registry"] = {}

        ocr_classification = normalized.get("ocr_classification")
        if not isinstance(ocr_classification, list):
            ocr_classification = []
        normalized["ocr_classification"] = [
            frame if isinstance(frame, list) else []
            for frame in ocr_classification[:effective_count]
        ]
        while len(normalized["ocr_classification"]) < effective_count:
            normalized["ocr_classification"].append([])

        tempo_plan = normalized.get("tempo_plan")
        if not isinstance(tempo_plan, list):
            tempo_plan = []
        normalized["tempo_plan"] = [
            tempo if tempo in ("high", "medium", "low", "pause") else "medium"
            for tempo in tempo_plan[:effective_count]
        ]
        while len(normalized["tempo_plan"]) < effective_count:
            normalized["tempo_plan"].append("medium")

        if not isinstance(normalized.get("arc_summary"), str):
            normalized["arc_summary"] = permanent_ctx.chapter_arc_summary
        if not isinstance(normalized.get("open_threads"), list):
            normalized["open_threads"] = permanent_ctx.open_threads

        return normalized

    def _apply_response_to_context(
        self,
        response: dict,
        permanent_ctx: PermanentContext,
    ) -> PermanentContext:
        """Apply the validated response to update the permanent context.

        Updates:
        - character_registry: resolve unmatched, update descriptors, set reference_lock
        - chapter_arc_summary
        - open_threads
        """
        # Update character registry
        new_registry = dict(permanent_ctx.character_registry)
        raw_registry = response.get("character_registry", {})

        for char_id, char_data in raw_registry.items():
            if isinstance(char_data, dict):
                try:
                    entry = CharacterEntry(
                        id=char_data.get("id", char_id),
                        display_name=char_data.get("display_name", ""),
                        visual_descriptors=char_data.get("visual_descriptors", []),
                        usage_rule=char_data.get("usage_rule", "describe_only"),
                        character_reference_lock=char_data.get(
                            "character_reference_lock", ""
                        ),
                    )
                    # Validate usage_rule
                    if entry.usage_rule not in (
                        "can_name",
                        "neutral_ref",
                        "describe_only",
                    ):
                        entry.usage_rule = "describe_only"
                    new_registry[char_id] = entry
                except (KeyError, TypeError) as exc:
                    logger.warning(
                        "pool.pool_s.invalid_character_entry char_id=%s error=%s",
                        char_id,
                        str(exc),
                    )

        # Update arc summary
        arc_summary = response.get("arc_summary", permanent_ctx.chapter_arc_summary)
        if not isinstance(arc_summary, str):
            arc_summary = permanent_ctx.chapter_arc_summary

        # Update open threads
        open_threads = response.get("open_threads", permanent_ctx.open_threads)
        if not isinstance(open_threads, list):
            open_threads = permanent_ctx.open_threads

        # Determine current scene from the last evidence
        current_scene = permanent_ctx.current_scene

        return PermanentContext(
            character_registry=new_registry,
            chapter_arc_summary=arc_summary,
            open_threads=open_threads,
            current_scene=current_scene,
        )

    def _build_enriched_batch(
        self,
        response: dict,
        evidence_list: list[Evidence],
        effective_indices: list[int] | None = None,
    ) -> EnrichedBatch:
        """Build an EnrichedBatch from the validated response and evidence.

        ``effective_indices`` lists the positions in ``evidence_list`` that
        Pool_S actually summarised (placeholders for failed frames are
        excluded). The model's tempo_plan / ocr_classification arrays are
        indexed against that filtered list, so we map them back onto the
        original positions and assign neutral defaults to placeholder slots.
        """
        tempo_plan = response.get("tempo_plan", [])
        ocr_classification = response.get("ocr_classification", [])

        if effective_indices is None:
            effective_indices = list(range(len(evidence_list)))
        position_in_response = {
            original_idx: response_idx
            for response_idx, original_idx in enumerate(effective_indices)
        }

        enriched_evidence: list[EnrichedEvidence] = []
        for i, evidence in enumerate(evidence_list):
            response_idx = position_in_response.get(i)
            if response_idx is None:
                # Placeholder for a frame that failed Pool_V — use safe
                # defaults so downstream Pool_W can detect and skip it.
                enriched_evidence.append(
                    EnrichedEvidence(
                        evidence=evidence,
                        ocr_classification=[],
                        tempo="pause",
                    )
                )
                continue

            tempo = (
                tempo_plan[response_idx]
                if response_idx < len(tempo_plan)
                else "medium"
            )
            if tempo not in ("high", "medium", "low", "pause"):
                tempo = "medium"

            frame_ocr = (
                ocr_classification[response_idx]
                if response_idx < len(ocr_classification)
                and isinstance(ocr_classification[response_idx], list)
                else []
            )

            enriched_evidence.append(
                EnrichedEvidence(
                    evidence=evidence,
                    ocr_classification=frame_ocr,
                    tempo=tempo,
                )
            )

        return EnrichedBatch(
            batch_index=0,  # Will be set by orchestrator
            enriched_evidence=enriched_evidence,
            updated_permanent_ctx=PermanentContext.empty(),  # Stored separately
            tempo_plan=tempo_plan,
        )

    def _build_fallback_batch(
        self,
        evidence_list: list[Evidence],
    ) -> EnrichedBatch:
        """Build a fallback EnrichedBatch with default tempo when Pool_S fails.

        Uses "medium" tempo for all frames and empty OCR classification.
        """
        enriched_evidence: list[EnrichedEvidence] = []
        tempo_plan: list[str] = []

        for evidence in evidence_list:
            enriched_evidence.append(
                EnrichedEvidence(
                    evidence=evidence,
                    ocr_classification=[],
                    tempo="medium",
                )
            )
            tempo_plan.append("medium")

        return EnrichedBatch(
            batch_index=0,  # Will be set by orchestrator
            enriched_evidence=enriched_evidence,
            updated_permanent_ctx=PermanentContext.empty(),
            tempo_plan=tempo_plan,
        )
