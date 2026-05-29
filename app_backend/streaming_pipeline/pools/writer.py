"""Pool_W — Writer pool worker for narration generation."""

from __future__ import annotations

import logging
from typing import Any, Callable

from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.context.story_memory import build_story_memory
from app_backend.streaming_pipeline.events import (
    FRAME_COMPLETED,
    frame_completed_payload,
)
from app_backend.streaming_pipeline.models import (
    BatchLocalContext,
    EnrichedBatch,
    EnrichedEvidence,
    FrameContextPacket,
    NarrationContext,
    PermanentContext,
)
from app_backend.streaming_pipeline.pools.base import (
    BasePoolWorker,
    PoolCallError,
    PoolPausedError,
)
from app_backend.streaming_pipeline.pools.vision import EXTRACTION_FAILED_MARKER
from app_backend.streaming_pipeline.postproc.constants import MAX_WORDS
from app_backend.streaming_pipeline.resolvers.character_resolver import CharacterResolver
from app_backend.streaming_pipeline.resolvers.critic import Critic
from app_backend.streaming_pipeline.resolvers.frame_context import FrameContextBuilder
from app_backend.streaming_pipeline.resolvers.ocr_route_resolver import OcrRouteResolver
from app_backend.streaming_pipeline.validation.anti_repeat import apply_anti_repeat_guard
from app_backend.streaming_pipeline.validation.narration import validate_narration
from app_backend.streaming_pipeline.postproc.narration_polish import polish_narration

logger = logging.getLogger(__name__)

# Number of recent openers/connectors to check for diversity
_DIVERSITY_WINDOW = 5

_WRITER_SYSTEM_PROMPT = """\
Bạn là biên kịch narration cho kênh YouTube drama manhwa cổ trang/tiên hiệp, viết tiếng Việt cho TTS đọc.

QUY TẮC TỐI THIỂU:
- Đúng 1 câu duy nhất. Mục tiêu 60–160 ký tự, không cố nhồi cảm xúc.
- KHÔNG markdown, không emoji, không ký tự lạ.
- KHÔNG bao giờ mở đầu câu bằng các cụm khung sườn: "Khung này", "Khung hình", "Cảnh chuyển sang", "Cảnh này", "Trong frame", "Trong cảnh", "Trong ảnh". Đây là prefix nội bộ — nếu thấy trong evidence, viết lại bằng động từ kể chuyện.
- KHÔNG để dấu "," hoặc ":" mở đầu câu. Câu phải bắt đầu bằng chữ in hoa.
- KHÔNG paste lại 4+ dấu chấm (....) hay nhiều dấu "…" liền nhau. Nếu OCR có "......" thì viết thành "…".
- KHÔNG dùng các từ cấm: "nhân vật chính", "nam chính", "nữ chính", "OCR", "Frame", "khung hình", "trong ảnh".
- KHÔNG tự gán vai chính/phản diện. Chỉ dùng tên trong REGISTRY.

QUY TẮC NHÂN VẬT:
- QUYẾT ĐỊNH TÊN GỌI theo thứ tự ưu tiên: manual_identity_corrections > display_name (usage_rule=can_name) > character_reference_lock > mô tả ngoại hình ≤3 từ > "thanh niên" / "cô gái" / "lão giả".
- Nếu lock dài hơn 3 từ ("thanh niên áo đỏ viền vàng"), RÚT GỌN giữ đặc điểm chính ("thanh niên áo đỏ"). Tuyệt đối không lặp cụm dài này 2+ lần trong cùng 1 câu.
- Nếu usage_rule=describe_only: KHÔNG gọi tên, chỉ mô tả ngoại hình ≤3 từ.
- Nếu usage_rule=neutral_ref: dùng lock rút gọn hoặc "thanh niên".
- Nếu visual_event/OCR gọi bằng "hắn", "tên kia", "gã" mà REGISTRY không xác nhận ID: KHÔNG đoán tên.
- Cùng người ở 2 frame liên tiếp → frame thứ 2 dùng "hắn" / "hắn ta" / "ông ta" / "thanh niên" thay vì lặp lock; frame thứ 3 dùng đại từ KHÁC frame 2.
- manual_identity_corrections thắng tuyệt đối: user sửa A→B thì BẮT BUỘC dùng B.

QUY TẮC OCR:
- "narration" (lời dẫn truyện): nếu OCR là câu hoàn chỉnh, ĐẶT cụm OCR PHÍA SAU 4-12 từ kể chuyện (setup ai/làm gì/cảm xúc), không mở câu bằng nguyên văn OCR. Nếu OCR cụt, dùng visual_event để viết tiếp tự nhiên.
- "dialogue" (lời thoại): pattern bắt buộc — '<setup ngắn 4-12 từ>, <speaker_ref> <verb thoại>: "<OCR>."'. KHÔNG mở câu bằng dấu nháy. KHÔNG ghép 2 OCR liên tiếp; nếu có 2 OCR cùng frame, chọn câu mạnh nhất hoặc gộp ý ngắn.
- "inner_thought" (bóng nét đứt / mây): setup tâm trạng TRƯỚC, rồi đưa nội dung nghĩ ra sau bằng giọng kể từ ngoài, không nhập vai "tôi".
- "system" (popup hệ thống): viết kiểu thông báo lạnh, dứt khoát.
- "sound_effect" mạnh (Ầm! Rẹt! Đùng!) đặt mở câu rồi kể tiếp; SFX nhẹ thì lồng vào động từ.
- "irrelevant": bỏ qua.
- OCR rất ngắn kiểu địa danh/thời gian/nhãn cảnh ("Đại sảnh", "Ba ngày sau"): KHÔNG đọc cụt nguyên văn, biến thành câu chuyển cảnh.

QUY TẮC OUTPUT:
- Không lặp lại OCR đã trích dẫn rồi paraphrase tiếp.
- Opener và connector phải KHÁC danh sách "đã dùng gần đây".
- Không mở đầu narration bằng chuỗi tên liên tục như "A A".
- Không copy nội dung review/context cũ sang narration hiện tại.

TONE:
- Drama manhwa cổ trang: kể gọn, có nhịp. Ưu tiên động từ mạnh ("xé toạc", "siết chặt", "khóa cứng", "bùng nổ", "dí sát", "trầm giọng").
- TUYỆT ĐỐI KHÔNG dùng từ Gen-Z hiện đại ("flex", "auto thắng", "cân cả map", "no chill", "main quest"). Đây là cảnh tiên hiệp, không phải game review.
- Tránh sến súa, tránh từ Hán-Việt nặng khi cảnh đời thường.

OUTPUT FORMAT (JSON, không thêm text khác):
{"narration": "<câu narration>", "connector": "<từ nối đã dùng>", "opener": "<từ mở đầu đã dùng>"}
"""

_REWRITE_INSTRUCTION = (
    "Câu narration trước bị trùng opener hoặc connector với các câu gần đây. "
    "Hãy viết lại với opener và connector HOÀN TOÀN KHÁC. "
    "Không lặp lại bất kỳ opener/connector nào trong danh sách đã dùng gần đây."
)


class WriterPoolWorker(BasePoolWorker):
    """Pool_W worker: generates TTS-ready narration for each frame sequentially.

    Processes enriched evidence from Pool_S, respects character reference locks,
    enforces opener/connector diversity, and publishes SSE events per frame.

    Uses resolver layers (Character Resolver, OCR Route Resolver) to produce
    structured decision packets before each AI call, then runs Critic to
    validate output before saving.
    """

    def __init__(
        self,
        copilot_client: Any,
        event_hub: EventHub,
        pool_name: str = "pool_w",
    ) -> None:
        super().__init__(copilot_client, event_hub, pool_name)
        self._character_resolver = CharacterResolver()
        self._ocr_route_resolver = OcrRouteResolver()
        self._frame_context_builder = FrameContextBuilder()
        self._critic = Critic(ai_repair_fn=self._ai_repair_narration)

    async def process_batch(
        self,
        enriched_batch: EnrichedBatch,
        permanent_ctx: PermanentContext,
        narration_ctx: NarrationContext,
        event_hub: EventHub,
        batch_index: int,
        cancel_check: Callable[[], bool] | None = None,
        job_id: str | None = None,
    ) -> tuple[NarrationContext, list[str]]:
        """Process all frames in an enriched batch sequentially.

        Args:
            enriched_batch: EnrichedBatch from Pool_S containing enriched evidence.
            permanent_ctx: PermanentContext (read-only for this pool).
            narration_ctx: NarrationContext (this pool updates it).
            event_hub: EventHub for SSE publishing.
            batch_index: Current batch index.
            cancel_check: Async callable returning True if cancelled.

        Returns:
            Tuple of (updated narration_ctx, list of narration texts).
        """
        narrations: list[str] = []
        total_frames = len(enriched_batch.enriched_evidence)

        # Synthesise a batch_local context from the enriched_evidence so
        # StoryMemory has access to "previous panels" within this batch
        # without making Pool_W reach into ContextManager. Each enriched
        # frame already carries the underlying Evidence object.
        batch_local_ctx = self._build_batch_local_from_enriched(enriched_batch)

        # Pre-compute manual identity corrections + known display names so
        # apply_anti_repeat_guard can enforce them on every frame in the
        # batch without re-deriving per call.
        manual_corrections, known_names = self._extract_naming_locks(permanent_ctx)

        for frame_idx, enriched_evidence in enumerate(enriched_batch.enriched_evidence):
            # Check for cancellation between frames
            if cancel_check is not None:
                cancelled = cancel_check()
                if cancelled:
                    logger.info(
                        "pool_w.cancelled batch=%d frame=%d/%d",
                        batch_index,
                        frame_idx,
                        total_frames,
                    )
                    break

            # When Pool_V flagged a frame as ``extraction_failed`` we
            # don't have anything to feed to Copilot — but we still
            # want a non-empty cell so the editor timeline matches the
            # frame indices and the user has a starting point. Pool_V
            # failures usually mean rate-limit or browser login lost,
            # which is fine to surface with a neutral placeholder.
            if enriched_evidence.evidence.visual_event == EXTRACTION_FAILED_MARKER:
                fallback = self._fallback_narration(enriched_evidence)
                logger.info(
                    "pool_w.skipped_extraction_failed batch=%d frame=%d fallback_chars=%d",
                    batch_index,
                    enriched_evidence.evidence.frame_index,
                    len(fallback),
                )
                narration_ctx.add_narration(fallback, "", "")
                narrations.append(fallback)
                # Still publish SSE so UI live-update sees the cell
                # change instead of staying blank.
                await event_hub.publish(
                    FRAME_COMPLETED,
                    frame_completed_payload(
                        frame_index=enriched_evidence.evidence.frame_index,
                        narration_text=fallback,
                        batch_index=batch_index,
                        batch_progress=f"{frame_idx + 1}/{total_frames}",
                        job_id=job_id,
                    ),
                )
                continue

            # Fast-path: if Pool_V already classified an OCR block as
            # ``narration`` (the panel's own caption / author voice), keep
            # it verbatim instead of asking Copilot to paraphrase it.
            # User feedback: "khi text trích xuất là dẫn truyện thì giữ
            # nguyên đi". We still publish the SSE event + thread the
            # text into NarrationContext so anti-repeat logic stays
            # consistent for downstream frames.
            verbatim = self._extract_verbatim_narration(enriched_evidence)
            if verbatim is not None:
                # Author captions are kept verbatim, but still run a light
                # surface pass so leaked ellipsis / leading punctuation
                # never reach TTS. No name substitution here — this is the
                # author's own narration voice.
                verbatim, _vstats = polish_narration(verbatim)
                narration_ctx.add_narration(verbatim, "", "")
                narrations.append(verbatim)
                logger.info(
                    "pool_w.verbatim_caption batch=%d frame=%d chars=%d",
                    batch_index,
                    enriched_evidence.evidence.frame_index,
                    len(verbatim),
                )
                await event_hub.publish(
                    FRAME_COMPLETED,
                    frame_completed_payload(
                        frame_index=enriched_evidence.evidence.frame_index,
                        narration_text=verbatim,
                        batch_index=batch_index,
                        batch_progress=f"{frame_idx + 1}/{total_frames}",
                        job_id=job_id,
                    ),
                )
                continue

            try:
                # --- Resolver layer: run before AI call ---
                char_decision = self._character_resolver.resolve(
                    enriched_evidence.evidence.frame_index,
                    enriched_evidence,
                    permanent_ctx,
                )
                ocr_route = self._ocr_route_resolver.resolve(
                    enriched_evidence.evidence.frame_index,
                    enriched_evidence,
                )
                ctx_packet = self._frame_context_builder.build(
                    enriched_evidence.evidence.frame_index,
                    enriched_evidence,
                    permanent_ctx,
                    char_decision,
                    ocr_route,
                    narration_ctx,
                )

                # --- AI call ---
                narration_text, connector, opener, speaker_id = await self._process_frame(
                    enriched_evidence,
                    permanent_ctx,
                    narration_ctx,
                    ctx_packet,
                    batch_local_ctx,
                )

                # Fallback speaker_id from OCR if writer didn't return one
                if not speaker_id:
                    frame_speakers = self._extract_frame_speaker_ids(enriched_evidence)
                    if len(frame_speakers) == 1:
                        speaker_id = next(iter(frame_speakers))

                # Resolve speaker_ref for pronoun tracking
                speaker_ref = ""
                if speaker_id:
                    entry = permanent_ctx.character_registry.get(speaker_id)
                    if entry:
                        speaker_ref = entry.character_reference_lock or entry.display_name or ""

                # --- Post-processing: anti-repeat + name memory enforcement ---
                ocr_for_guard = self._collect_ocr_for_guard(enriched_evidence)
                cleaned = apply_anti_repeat_guard(
                    narration_text,
                    previous_narrations=narration_ctx.recent_narrations,
                    ocr_text=ocr_for_guard,
                    max_words=MAX_WORDS,
                    manual_identity_corrections=manual_corrections,
                    known_names=known_names,
                )
                if cleaned:
                    narration_text = cleaned

                # --- Critic layer: validate after AI call ---
                critic_report = await self._critic.review(
                    enriched_evidence.evidence.frame_index,
                    narration_text,
                    ctx_packet,
                    narration_ctx,
                )

                # Apply critic: if repair produced new text, use it
                if critic_report.repaired and critic_report.errors:
                    logger.info(
                        "pool_w.critic_repaired frame=%d errors=%d",
                        enriched_evidence.evidence.frame_index,
                        len(critic_report.errors),
                    )

                # Use repaired text from Critic if available
                if critic_report.repaired and critic_report.repaired_text:
                    narration_text = critic_report.repaired_text
                    logger.info(
                        "pool_w.critic_repaired frame=%d original_chars=%d repaired_chars=%d",
                        enriched_evidence.evidence.frame_index,
                        len(critic_report.original_text),
                        len(narration_text),
                    )

                # --- Final surface polish (defensive) ---
                # Even after Critic, the LLM occasionally leaks a template
                # prefix, a long repeated label, or "....." from raw OCR.
                # polish_narration is the same pass used by the offline
                # rescue CLI, applied here so live runs never persist these
                # artifacts.
                narration_text = self._apply_narration_polish(
                    narration_text, permanent_ctx, char_decision
                )

                # --- Save pipeline state with debug fields ---
                self._save_pipeline_state_debug(
                    enriched_evidence.evidence.frame_index,
                    narration_text,
                    char_decision,
                    ocr_route,
                    critic_report,
                    ctx_packet,
                )

                # Update narration context after each frame
                narration_ctx.add_narration(
                    narration_text, connector, opener, speaker_id=speaker_id, speaker_ref=speaker_ref
                )
                narrations.append(narration_text)

            except PoolPausedError:
                raise
            except PoolCallError as exc:
                # Mark frame as failed, continue to next frame. Instead of
                # leaving the cell blank, write a neutral fallback so the
                # video doesn't desync with frame indices and the user
                # still has something to read/edit. Falls back to the
                # visual_event when present, else a generic line.
                logger.warning(
                    "pool_w.frame_failed batch=%d frame=%d error=%s",
                    batch_index,
                    frame_idx,
                    str(exc),
                )
                narration_text = self._fallback_narration(enriched_evidence)
                connector = ""
                opener = ""
                narration_ctx.add_narration(narration_text, connector, opener)
                narrations.append(narration_text)

            # Publish SSE event after each completed or fallback frame
            await event_hub.publish(
                FRAME_COMPLETED,
                frame_completed_payload(
                    frame_index=enriched_evidence.evidence.frame_index,
                    narration_text=narration_text,
                    batch_index=batch_index,
                    batch_progress=f"{frame_idx + 1}/{total_frames}",
                    job_id=job_id,
                ),
            )

        return narration_ctx, narrations

    async def _process_frame(
        self,
        frame_enriched: EnrichedEvidence,
        permanent_ctx: PermanentContext,
        narration_ctx: NarrationContext,
        ctx_packet: FrameContextPacket | None = None,
        batch_local_ctx: BatchLocalContext | None = None,
    ) -> tuple[str, str, str, str]:
        """Generate narration for a single frame.

        Builds messages with enriched evidence, resolved character info,
        OCR route, story memory, and recent narrations for style continuity.
        Validates output and enforces opener/connector diversity.

        Args:
            frame_enriched: Enriched evidence for this frame.
            permanent_ctx: PermanentContext with character registry.
            narration_ctx: NarrationContext with recent narrations and diversity info.
            ctx_packet: Optional pre-computed FrameContextPacket (if None,
                        falls back to legacy _build_messages without resolvers).
            batch_local_ctx: Optional batch-local context derived from the
                        EnrichedBatch so StoryMemory can show recent panels.

        Returns:
            Tuple of (narration_text, connector, opener, speaker_id).

        Raises:
            PoolCallError: If all retries are exhausted.
        """
        if ctx_packet is not None:
            messages = self._build_messages_with_packet(
                frame_enriched,
                permanent_ctx,
                narration_ctx,
                ctx_packet,
                batch_local_ctx,
            )
        else:
            messages = self._build_messages(frame_enriched, permanent_ctx, narration_ctx)

        def validate_fn(parsed: Any) -> tuple[str, str, str, str] | None:
            """Validate the writer response and check diversity."""
            narration_text, connector, opener = self._extract_narration_parts(parsed)
            speaker_id = self._extract_speaker_id_from_response(parsed)

            if not narration_text:
                return None

            # Validate narration content (forbidden tokens, length, non-empty)
            if not validate_narration(narration_text):
                return None

            # Check opener/connector diversity against last 5
            if self._is_duplicate_opener_or_connector(opener, connector, narration_ctx):
                return None

            return (narration_text, connector, opener, speaker_id)

        # Single call with at most one retry. The retry attempt receives the
        # diversity rewrite instruction directly, so we never exceed 2 calls
        # per frame regardless of which validation failed first.
        result, _was_retried = await self._call_with_retry(
            messages,
            validate_fn,
            max_retries=1,
            retry_messages_extra=[
                {
                    "role": "system",
                    "content": _REWRITE_INSTRUCTION,
                }
            ],
        )
        return result

    # ------------------------------------------------------------------
    # FrameContextPacket-based message builder
    # ------------------------------------------------------------------

    def _build_messages_with_packet(
        self,
        frame_enriched: EnrichedEvidence,
        permanent_ctx: PermanentContext,
        narration_ctx: NarrationContext,
        ctx_packet: FrameContextPacket,
        batch_local_ctx: BatchLocalContext | None = None,
    ) -> list[dict]:
        """Build messages using the pre-computed FrameContextPacket.

        Uses character_decision, ocr_route, story_memory_slice from the
        packet instead of re-deriving from raw evidence.
        """
        messages: list[dict] = [{"role": "system", "content": _WRITER_SYSTEM_PROMPT}]

        # Convert packet fields to safe dicts (typed as dict[str, object])
        cd: dict[str, object] = ctx_packet.character_decision
        ocr: dict[str, object] = ctx_packet.ocr_route
        story: dict[str, object] = ctx_packet.story_memory_slice
        evidence: dict[str, object] = ctx_packet.frame_evidence
        recent: dict[str, object] = ctx_packet.recent_context
        constraints: dict[str, object] = ctx_packet.writer_constraints

        user_parts: list[str] = []

        # --- Story memory block (Phase 3 — buildSlimStoryMemory) ---
        story_memory = build_story_memory(
            permanent_ctx=permanent_ctx,
            batch_local_ctx=batch_local_ctx,
            narration_ctx=narration_ctx,
            current_frame_index=frame_enriched.evidence.frame_index,
        )
        memory_block = story_memory.to_prompt_block().strip()
        if memory_block and memory_block != "=== STORY MEMORY ===":
            user_parts.append(memory_block)

        # --- Story arc (legacy slice for tone/profile) ---
        if story.get("story_name"):
            user_parts.append(f"=== STORY ARC ===\n{story.get('story_name')}")
        if story.get("story_profile"):
            user_parts.append(f"Story profile: {story.get('story_profile')}")
        if story.get("tone"):
            user_parts.append(f"Story tone: {story.get('tone')}")
        if story.get("manual_notes"):
            notes = story.get("manual_notes", [])
            if isinstance(notes, list) and notes:
                user_parts.append("Manual notes:\n" + "\n".join(f"  - {n}" for n in notes[:4]))
        if story.get("lore"):
            lore = story.get("lore", [])
            if isinstance(lore, list) and lore:
                user_parts.append("Lore:\n" + "\n".join(f"  - {item}" for item in lore[:4]))

        # --- Frame evidence ---
        user_parts.append("=== EVIDENCE ===")
        visual = evidence.get("visual_event", "")
        if visual:
            user_parts.append(f"Visual: {visual}")
        scene = evidence.get("scene", "")
        if scene:
            user_parts.append(f"Scene: {scene}")
        tempo = evidence.get("tempo", "medium")
        user_parts.append(f"Tempo: {tempo}")
        core_msg = evidence.get("core_message_vi", "")
        if core_msg:
            user_parts.append(f"Core message: {core_msg}")
        emotion = evidence.get("emotion", "")
        if emotion:
            user_parts.append(f"Emotion: {emotion}")

        # --- Character decision ---
        allowed_raw: object = cd.get("allowed_names", [])
        forbidden_raw: object = cd.get("forbidden_names", [])
        matched_raw: object = cd.get("matched_characters", [])
        uncertain_raw: object = cd.get("uncertain_characters", [])
        rel_raw: object = cd.get("relationship_hints", [])

        allowed_list: list[str] = [str(x) for x in (allowed_raw if isinstance(allowed_raw, list) else [])]
        forbidden_list: list[str] = [str(x) for x in (forbidden_raw if isinstance(forbidden_raw, list) else [])]
        matched_list: list[dict[str, object]] = [dict(x) for x in (matched_raw if isinstance(matched_raw, list) else []) if isinstance(x, dict)]
        uncertain_list: list[dict[str, object]] = [dict(u) for u in (uncertain_raw if isinstance(uncertain_raw, list) else []) if isinstance(u, dict)]
        rel_list: list[str] = [str(r) for r in (rel_raw if isinstance(rel_raw, list) else [])]

        if matched_list:
            user_parts.append("=== NHÂN VẬT (đã resolve) ===")
            for m in matched_list:
                name = str(m.get("canonical_name", "") or m.get("reference_lock", "") or "?")
                rule = str(m.get("usage_rule", "describe_only"))
                user_parts.append(f"  - {name} (usage={rule})")
        if uncertain_list:
            user_parts.append("=== NHÂN VẬT KHÔNG CHẮC ===")
            for u in uncertain_list:
                ref = str(u.get("safe_reference", "thanh niên"))
                reason = str(u.get("reason", ""))
                user_parts.append(f"  - Dùng '{ref}' ({reason})")
        if allowed_list:
            user_parts.append(f"Được gọi tên: {', '.join(allowed_list[:5])}")
        if forbidden_list:
            user_parts.append(f"CẤM gọi tên: {', '.join(forbidden_list[:5])}")
        if rel_list:
            user_parts.append("Quan hệ: " + " | ".join(rel_list[:3]))

        # --- OCR route ---
        route_raw: object = ocr.get("route", "")
        instr_raw: object = ocr.get("writer_instruction", "")
        must_include_raw: object = ocr.get("must_include_ocr", [])
        rewrite_raw: object = ocr.get("rewrite_ocr", [])

        route_str = str(route_raw) if isinstance(route_raw, str) else ""
        instr_str = str(instr_raw) if isinstance(instr_raw, str) else ""
        must_list: list[str] = [str(t) for t in (must_include_raw if isinstance(must_include_raw, list) else []) if isinstance(t, str) and t.strip()]
        rewrite_list: list[str] = [str(t) for t in (rewrite_raw if isinstance(rewrite_raw, list) else []) if isinstance(t, str) and t.strip()]

        if route_str:
            user_parts.append(f"=== OCR ROUTE: {route_str} ===")
        if instr_str:
            user_parts.append(f"Xử lý OCR: {instr_str}")
        for ocr_text in must_list:
            user_parts.append(f"OCR cần giữ: '{ocr_text}'")
        for ocr_text in rewrite_list:
            user_parts.append(f"OCR cần rewrite: '{ocr_text}'")

        # --- Recent context ---
        prev_narr_raw: object = recent.get("previous_narrations", [])
        arc_raw: object = recent.get("chapter_arc_summary", "")

        prev_list: list[str] = [str(n) for n in (prev_narr_raw if isinstance(prev_narr_raw, list) else []) if isinstance(n, str)]
        arc_str = str(arc_raw) if isinstance(arc_raw, str) else ""

        if prev_list:
            user_parts.append("=== NARRATION GẦN ĐÂY ===")
            for i, n in enumerate(prev_list[:4]):
                user_parts.append(f"  {i+1}. {n}")
        if arc_str:
            user_parts.append(f"=== CỐT TRUYỆN ===\n{arc_str}")

        # --- Last speaker tracking (for pronoun substitution) ---
        if narration_ctx.last_speaker_id:
            speaker_block = (
                f"=== LAST_SPEAKER ===\n"
                f"id={narration_ctx.last_speaker_id}, "
                f"ref='{narration_ctx.last_speaker_ref}', "
                f"consecutive_same_speaker={narration_ctx.consecutive_same_speaker}"
            )
            user_parts.append(speaker_block)
            current_speakers = self._extract_frame_speaker_ids(frame_enriched)
            if narration_ctx.last_speaker_id in current_speakers:
                if narration_ctx.consecutive_same_speaker == 0:
                    user_parts.append(
                        "→ Cùng speaker với frame trước. Frame này dùng đại từ "
                        "('hắn ta' / 'ông ta' / 'thanh niên' / 'gã'), KHÔNG lặp lại lock dài."
                    )
                else:
                    user_parts.append(
                        "→ Đã gọi đại từ ở frame trước. Frame này đổi sang đại từ KHÁC "
                        "(vd trước 'hắn ta' → giờ 'thanh niên')."
                    )
            elif current_speakers:
                user_parts.append(
                    "→ KHÁC speaker (speaker_switch). Dùng lock NGẮN ≤3 từ để phân biệt rõ với người trước."
                )

        # --- Constraints ---
        min_c_raw: object = constraints.get("min_chars", 60)
        max_c_raw: object = constraints.get("max_chars", 180)
        min_c_val = int(min_c_raw) if isinstance(min_c_raw, (int, float)) else 60
        max_c_val = int(max_c_raw) if isinstance(max_c_raw, (int, float)) else 180
        user_parts.append(f"=== RÀNG BUỘC ===\nĐộ dài: {min_c_val}-{max_c_val} ký tự, 1 câu, TTS-friendly.")

        messages.append({"role": "user", "content": "\n".join(user_parts)})
        return messages

    # ------------------------------------------------------------------
    # Helper context builders for post-processing
    # ------------------------------------------------------------------

    def _build_batch_local_from_enriched(
        self, enriched_batch: EnrichedBatch
    ) -> BatchLocalContext:
        """Synthesise a BatchLocalContext from an EnrichedBatch.

        StoryMemory uses BatchLocalContext.evidence_buffer to surface
        "previous panel" hints to the prompt. Pool_W doesn't own that
        context directly, so we materialise one from the enriched
        evidence we're about to process.
        """
        ctx = BatchLocalContext.empty()
        for enriched in enriched_batch.enriched_evidence:
            ev = enriched.evidence
            if ev.visual_event == EXTRACTION_FAILED_MARKER:
                continue
            ctx.evidence_buffer.append(ev)
            ctx.last_visual_event = ev.visual_event
            ctx.running_scene = ev.scene
        return ctx

    def _extract_naming_locks(
        self, permanent_ctx: PermanentContext
    ) -> tuple[dict[str, str], list[str]]:
        """Pull manual identity corrections + known display names from registry.

        ``manual_identity_corrections`` is currently sourced from the
        ``relationships.aliases`` field on each registry entry — when the
        user adds an alias like "old_name → canonical" via Reference Studio
        it lands there. Returns an empty dict if the registry is empty.
        ``known_names`` includes display_name and character_reference_lock
        so anti-repeat fuzzy matching can repair OCR drifts.
        """
        manual_corrections: dict[str, str] = {}
        known_names: list[str] = []
        for entry in permanent_ctx.character_registry.values():
            if entry.display_name:
                known_names.append(entry.display_name)
            if entry.character_reference_lock and entry.character_reference_lock not in known_names:
                known_names.append(entry.character_reference_lock)

            aliases_raw = (entry.relationships or {}).get("aliases", "")
            if not aliases_raw:
                continue
            target = entry.display_name or entry.character_reference_lock
            if not target:
                continue
            for alias in str(aliases_raw).split(","):
                alias = alias.strip()
                if alias and alias.lower() != target.lower():
                    manual_corrections[alias] = target
        return manual_corrections, known_names

    def _collect_ocr_for_guard(self, enriched: EnrichedEvidence) -> str:
        """Collect OCR text Pool_W is supposed to surface for anti-repeat guard."""
        parts: list[str] = []
        for item in enriched.evidence.ocr_typed or []:
            if not isinstance(item, dict):
                continue
            kind = (item.get("type") or "").strip()
            if kind in ("", "irrelevant"):
                continue
            text = (item.get("text") or "").strip()
            if text:
                parts.append(text)
        if not parts:
            parts = [str(b).strip() for b in (enriched.evidence.ocr_blocks or []) if str(b).strip()]
        return " ".join(parts).strip()

    def _extract_verbatim_narration(self, enriched: EnrichedEvidence) -> str | None:
        """Return the panel's own caption text verbatim if available.

        Fast-path is intentionally narrow: only skip the Writer when
        Pool_V tags an OCR block as ``narration`` AND the text reads as
        a self-contained sentence (ends with proper punctuation, not
        mid-clause). Otherwise we fall through to the normal Writer
        flow so it can polish a fragment caption (the Writer prompt is
        instructed to keep the caption verbatim and prepend any extra
        narration it adds).

        Returns ``None`` to defer to the Writer.
        """
        from app_backend.streaming_pipeline.validation.narration import (
            MAX_NARRATION_LENGTH,
        )

        narration_blocks: list[str] = []
        for item in enriched.evidence.ocr_typed or []:
            if not isinstance(item, dict):
                continue
            if (item.get("type") or "") != "narration":
                continue
            text = (item.get("text") or "").strip()
            if not text:
                continue
            narration_blocks.append(text)

        if not narration_blocks:
            return None

        merged = " ".join(narration_blocks).strip()
        if not merged:
            return None

        # Only treat as a complete caption when the text ends in a
        # sentence-final punctuation mark. Mid-clause fragments (ending
        # with ``,`` or ``…`` or no punctuation) get handed to the
        # Writer so it can finish the thought instead of shipping a
        # truncated caption.
        if not merged.endswith((".", "!", "?", "。", "！", "？", "”", '"')):
            return None

        # Caption already long enough to stand alone — surface it
        # verbatim. Anything short the Writer will likely want to wrap
        # with extra context, so let it through too.
        if len(merged) < 30:
            return None
        if len(merged) > MAX_NARRATION_LENGTH:
            merged = merged[: MAX_NARRATION_LENGTH - 1].rstrip() + "…"
        return merged

    def _apply_narration_polish(
        self,
        narration_text: str,
        permanent_ctx: PermanentContext,
        char_decision: Any,
    ) -> str:
        """Run the shared narration_polish pass on live writer output.

        Builds the long-label dedupe pool from the registry reference
        locks and picks a focus display name only from a ``can_name``
        match (never a describe_only entry, to avoid inventing names).
        """
        if not narration_text:
            return narration_text

        label_pool: list[str] = []
        seen: set[str] = set()
        registry = getattr(permanent_ctx, "character_registry", None) or {}
        for entry in registry.values():
            lock = (getattr(entry, "character_reference_lock", "") or "").strip()
            if lock and len(lock.split()) >= 3 and lock.lower() not in seen:
                seen.add(lock.lower())
                label_pool.append(lock)

        focus_name = ""
        matched = getattr(char_decision, "matched_characters", None) or []
        can_name_hits = [
            m for m in matched
            if getattr(m, "usage_rule", "") == "can_name"
            and (getattr(m, "canonical_name", "") or "").strip()
        ]
        if len(can_name_hits) == 1:
            focus_name = can_name_hits[0].canonical_name.strip()

        polished, stats = polish_narration(
            narration_text,
            focus_display_name=focus_name,
            label_pool=label_pool,
        )
        if stats.flags:
            logger.info(
                "pool_w.narration_polished flags=%s", ",".join(stats.flags)
            )
        return polished or narration_text

    def _fallback_narration(self, enriched: EnrichedEvidence) -> str:
        """Build a safe placeholder when Pool_W exhausts retries.

        Empty cells in the editor are confusing — the user can't tell if
        the frame was skipped intentionally or if the run silently lost
        it. We synthesise a short Vietnamese sentence from the available
        evidence so the timeline stays in sync and the user can edit
        from a starting point.
        """
        ev = enriched.evidence
        scene = (ev.scene or "").strip()
        visual = (ev.visual_event or "").strip()
        # Avoid leaking template prefixes like "Khung này " or
        # "Cảnh chuyển sang " into the user-visible narration; the
        # placeholder should read as a complete Vietnamese sentence.
        if visual and visual.lower() not in {"extraction_failed", ""}:
            sentence = visual.rstrip(" .!?…")
            if sentence:
                if not sentence[0].isupper():
                    sentence = sentence[0].upper() + sentence[1:]
                return f"{sentence}."[:200]
        if scene:
            sentence = scene.rstrip(" .!?…")
            if sentence:
                if not sentence[0].isupper():
                    sentence = sentence[0].upper() + sentence[1:]
                return f"{sentence}."[:200]
        return "Một khoảnh khắc lặng trôi qua giữa biến động."

    # ------------------------------------------------------------------
    # Pipeline state debug logging
    # ------------------------------------------------------------------

    def _save_pipeline_state_debug(
        self,
        frame_index: int,
        narration_text: str,
        char_decision: Any,
        ocr_route: Any,
        critic_report: Any,
        ctx_packet: FrameContextPacket | None = None,
    ) -> None:
        """Log per-frame debug fields for observability.

        Persists character_decision, ocr_route, and critic_report so
        the orchestrator or UI can inspect them. Currently logs at
        debug level; the SSE event carries the same data for UI.
        """
        logger.debug(
            "pool_w.state_debug frame=%d narration_chars=%d "
            "char_matched=%d char_uncertain=%d ocr_route=%s critic_passed=%s critic_errors=%d",
            frame_index,
            len(narration_text),
            len(char_decision.matched_characters) if hasattr(char_decision, "matched_characters") else 0,
            len(char_decision.uncertain_characters) if hasattr(char_decision, "uncertain_characters") else 0,
            getattr(ocr_route, "route", "unknown"),
            getattr(critic_report, "passed", False),
            len(getattr(critic_report, "errors", [])),
        )

    # ------------------------------------------------------------------
    # AI repair function for Critic
    # ------------------------------------------------------------------

    async def _ai_repair_narration(self, original_text: str, instruction: str) -> str:
        """Call AI to repair narration text.

        Args:
            original_text: The narration text that needs repair.
            instruction: What to fix (errors found by Critic).

        Returns:
            Repaired text, or original if repair failed.
        """
        repair_messages = [
            {
                "role": "system",
                "content": (
                    "Bạn là editor chuyên sửa narration cho TTS. "
                    "Sửa câu dưới đây theo hướng dẫn. "
                    "Chỉ trả về câu đã sửa, không thêm text khác, không dùng markdown, "
                    "không giải thích. Viết tiếng Việt, 1 câu duy nhất."
                ),
            },
            {
                "role": "user",
                "content": f"Hướng dẫn sửa: {instruction}\n\nCâu gốc:\n{original_text}",
            },
        ]

        try:
            result, _was_retried = await self._call_with_retry(
                repair_messages,
                validate_fn=lambda parsed: (
                    str(parsed).strip() if isinstance(parsed, str) else (
                        (parsed.get("narration") or "").strip() if isinstance(parsed, dict) else str(parsed).strip()
                    )
                ) or None,
                max_retries=0,
            )
            if result and isinstance(result, str) and result.strip():
                return result.strip()
            if isinstance(result, dict) and result.get("narration"):
                return result["narration"].strip()
        except Exception:
            logger.exception("writer.ai_repair_failed")

        return original_text

    def _build_messages(
        self,
        frame_enriched: EnrichedEvidence,
        permanent_ctx: PermanentContext,
        narration_ctx: NarrationContext,
    ) -> list[dict]:
        """Build the message list for the writer copilot call."""
        # System prompt
        messages: list[dict] = [{"role": "system", "content": _WRITER_SYSTEM_PROMPT}]

        # Build character info respecting reference_lock and usage_rule
        character_info = self._build_character_info(
            frame_enriched.evidence.characters_visible,
            permanent_ctx,
        )

        # Build user message with all context
        user_content_parts: list[str] = []

        # Tone hint — push concrete instructions based on tempo so the
        # writer doesn't fall back to "kể nghiêm túc" for every frame.
        # Pool_S sets tempo per frame; if it failed, EnrichedBatch defaults
        # to "medium" and we just nudge towards energetic narration.
        tempo_value = (frame_enriched.tempo or "medium").lower()
        tone_hint = {
            "high": (
                "Tempo HIGH — cảnh hành động/cao trào. Câu phải có nhịp dồn, "
                "động từ mạnh, gợi cảm giác bùng nổ. CHO PHÉP 1–2 cụm "
                "Gen-Z/đời thường ('cân cả map', 'flex sức mạnh', 'auto "
                "thắng', 'gáy banh nóc', 'sốc tận óc', 'cực gắt', 'cháy lắm', "
                "'one-hit', 'no chill'). Đặt phía trước hoặc giữa câu, không "
                "kết câu bằng cụm Gen-Z."
            ),
            "medium": (
                "Tempo MEDIUM — kể chuyện gọn, drama vừa. Có thể chèn 1 cụm "
                "Gen-Z/đời thường nếu hợp cảnh; ưu tiên động từ mạnh để "
                "giữ mạch."
            ),
            "low": (
                "Tempo LOW — cảnh trầm/transition. Viết nghiêm túc, gợi "
                "không khí, KHÔNG dùng Gen-Z."
            ),
            "pause": (
                "Tempo PAUSE — khoảnh khắc lặng giữa các nhịp. Câu ngắn "
                "(60–90 ký tự), chỉ ghi nhận không khí hoặc chi tiết hình "
                "ảnh. KHÔNG dùng Gen-Z, không kể hành động dài. Vẫn phải "
                "viết — không trả câu rỗng."
            ),
        }.get(tempo_value, "")

        # Enriched evidence
        user_content_parts.append("=== EVIDENCE CHO FRAME NÀY ===")
        user_content_parts.append(f"Visual event: {frame_enriched.evidence.visual_event}")
        user_content_parts.append(f"Scene: {frame_enriched.evidence.scene}")
        user_content_parts.append(f"Tempo: {tempo_value}")
        if tone_hint:
            user_content_parts.append(f"Tone hint: {tone_hint}")

        # OCR — prefer Pool_V's per-block typing (``evidence.ocr_typed``)
        # because it survives even when Pool_S falls back to unenriched
        # output. Fall back to Pool_S's ``ocr_classification`` only if
        # Vision didn't classify, and to the raw ``ocr_blocks`` only as a
        # last resort. ``irrelevant`` blocks are dropped so the writer
        # doesn't waste tokens on shop signs / posters.
        ocr_lines: list[str] = []
        typed_from_vision = [
            item
            for item in (frame_enriched.evidence.ocr_typed or [])
            if isinstance(item, dict)
            and (item.get("type") or "") not in {"", "irrelevant"}
            and (item.get("text") or "").strip()
        ]
        if typed_from_vision:
            for item in typed_from_vision:
                speaker = (item.get("speaker_id") or "").strip()
                tag = item["type"]
                speaker_suffix = f" — speaker: {speaker}" if speaker else ""
                ocr_lines.append(f"  - [{tag}{speaker_suffix}] {item['text'].strip()}")
            user_content_parts.append("=== OCR ĐÃ PHÂN LOẠI ===")
            user_content_parts.extend(ocr_lines)
        elif frame_enriched.ocr_classification:
            ocr_text = ", ".join(
                f"{item.get('text', '')} ({item.get('type', 'unknown')})"
                for item in frame_enriched.ocr_classification
            )
            user_content_parts.append(f"OCR: {ocr_text}")
        elif frame_enriched.evidence.ocr_blocks:
            user_content_parts.append(
                "OCR blocks (chưa phân loại): " + ", ".join(frame_enriched.evidence.ocr_blocks)
            )

        # Character info
        if character_info:
            user_content_parts.append("\n=== NGUỒN DỮ LIỆU GỌI NHÂN VẬT ===")
            user_content_parts.append(character_info)
            user_content_parts.append(
                "Luật chốt tên gọi: ưu tiên character_reference_lock; chỉ dùng display_name khi usage_rule=can_name; "
                "speaker_id trong OCR chỉ là bằng chứng phụ nếu khớp ID trong REGISTRY; nếu mâu thuẫn hoặc thiếu chắc chắn thì gọi 'thanh niên'."
            )

        if permanent_ctx.story_profile or permanent_ctx.story_memory or permanent_ctx.story_lore:
            user_content_parts.append("\n=== STORY MEMORY CỦA BỘ TRUYỆN (hard context) ===")
            if permanent_ctx.story_name:
                user_content_parts.append(f"Story arc: {permanent_ctx.story_name}")
            if permanent_ctx.story_profile:
                user_content_parts.append(permanent_ctx.story_profile)
            if permanent_ctx.story_memory:
                user_content_parts.append("Manual notes:")
                for note in permanent_ctx.story_memory[:8]:
                    user_content_parts.append(f"  - {note}")
            if permanent_ctx.story_lore:
                user_content_parts.append("Lore:")
                for lore_item in permanent_ctx.story_lore[:6]:
                    user_content_parts.append(f"  - {lore_item}")
            user_content_parts.append(
                "Luật bộ nhớ: các note/lore/character lock ở trên thắng suy đoán từ frame; "
                "nếu evidence không đủ để match nhân vật thì không tự gán tên."
            )

        # Chapter arc summary for story continuity
        if permanent_ctx.chapter_arc_summary:
            user_content_parts.append("\n=== TÓM TẮT CỐT TRUYỆN ===")
            user_content_parts.append(permanent_ctx.chapter_arc_summary)

        # Recent narrations for style continuity
        if narration_ctx.recent_narrations:
            user_content_parts.append("\n=== NARRATION GẦN ĐÂY (để giữ mạch) ===")
            for i, narr in enumerate(narration_ctx.recent_narrations[:4]):
                user_content_parts.append(f"  {i + 1}. {narr}")

            # Anti-repeat visual keywords: extract content words from the
            # last 2 narrations and tell the writer to vary phrasing. This
            # keeps consecutive frames from all opening with "lam quang"
            # / "ánh lam" / "uy áp" when the panels themselves repeat the
            # same visual cue.
            recent_keywords = self._extract_recent_keywords(narration_ctx.recent_narrations[:2])
            if recent_keywords:
                user_content_parts.append(
                    "\n=== TỪ KHOÁ VỪA DÙNG (TRÁNH LẶP NGUYÊN VĂN) ===\n"
                    + ", ".join(recent_keywords)
                )

        # Recently used openers/connectors to avoid
        if narration_ctx.recently_used_openers:
            recent_openers = narration_ctx.recently_used_openers[:_DIVERSITY_WINDOW]
            user_content_parts.append(
                f"\n=== OPENER ĐÃ DÙNG (TRÁNH LẶP) ===\n{', '.join(recent_openers)}"
            )

        if narration_ctx.recently_used_connectors:
            recent_connectors = narration_ctx.recently_used_connectors[:_DIVERSITY_WINDOW]
            user_content_parts.append(
                f"\n=== CONNECTOR ĐÃ DÙNG (TRÁNH LẶP) ===\n{', '.join(recent_connectors)}"
            )

        # Last speaker tracking (for pronoun substitution)
        if narration_ctx.last_speaker_id:
            speaker_block = (
                f"\n=== LAST_SPEAKER ===\n"
                f"id={narration_ctx.last_speaker_id}, "
                f"ref='{narration_ctx.last_speaker_ref}', "
                f"consecutive_same_speaker={narration_ctx.consecutive_same_speaker}"
            )
            user_content_parts.append(speaker_block)
            current_speakers = self._extract_frame_speaker_ids(frame_enriched)
            if narration_ctx.last_speaker_id in current_speakers:
                if narration_ctx.consecutive_same_speaker == 0:
                    user_content_parts.append(
                        "→ Cùng speaker với frame trước. Frame này dùng đại từ "
                        "('hắn ta' / 'ông ta' / 'thanh niên' / 'gã'), KHÔNG lặp lại lock dài."
                    )
                else:
                    user_content_parts.append(
                        "→ Đã gọi đại từ ở frame trước. Frame này đổi sang đại từ KHÁC "
                        "(vd trước 'hắn ta' → giờ 'thanh niên')."
                    )
            elif current_speakers:
                user_content_parts.append(
                    "→ KHÁC speaker (speaker_switch). Dùng lock NGẮN ≤3 từ để phân biệt rõ với người trước."
                )

        messages.append({"role": "user", "content": "\n".join(user_content_parts)})

        return messages

    # Stop-words / phrase fragments we deliberately DO NOT extract as
    # repeat-keywords because they're either openers, structural
    # connectives, or pronouns that always recur in narration.
    _KEYWORD_STOPWORDS: frozenset[str] = frozenset(
        {
            "và",
            "với",
            "của",
            "thì",
            "là",
            "đã",
            "đang",
            "sẽ",
            "bị",
            "được",
            "từ",
            "đến",
            "trong",
            "ngoài",
            "trên",
            "dưới",
            "khi",
            "lúc",
            "này",
            "đó",
            "ấy",
            "kia",
            "rồi",
            "mà",
            "nhưng",
            "song",
            "nên",
            "vì",
            "do",
            "cho",
            "bởi",
            "tại",
            "qua",
            "như",
            "thế",
            "lại",
            "cùng",
            "vẫn",
            "chỉ",
            "đầy",
            "một",
            "hai",
            "ba",
            "các",
            "những",
            "mọi",
            "hắn",
            "anh",
            "chị",
            "y",
            "thị",
            "cô",
            "ông",
            "bà",
            "tôi",
            "ta",
            "nó",
            "họ",
            "chúng",
            "có",
            "không",
            "đều",
            "đầy",
            "tự",
            "bất",
            "ngay",
            "khoảnh",
            "khắc",
            "thoáng",
            "chốc",
            "tức",
            "lập",
            "đột",
            "nhiên",
            "chợt",
            "chớp",
            "mắt",
            "tiếp",
            "đó",
        }
    )

    def _extract_recent_keywords(
        self, recent_narrations: list[str], max_keywords: int = 6
    ) -> list[str]:
        """Pick distinctive content words from the last few narrations.

        Used to tell the writer "you just said X / Y / Z, now phrase the
        new sentence differently". Cheap heuristic: lowercase, strip
        punctuation, drop stop-words, dedupe in order, cap at
        ``max_keywords``. Words shorter than 3 chars are dropped because
        Vietnamese function words are mostly 1–2 chars and would dominate.
        """
        seen: set[str] = set()
        out: list[str] = []
        for sentence in recent_narrations:
            if not isinstance(sentence, str):
                continue
            cleaned = (
                sentence.lower()
                .replace(",", " ")
                .replace(".", " ")
                .replace(";", " ")
                .replace(":", " ")
                .replace("!", " ")
                .replace("?", " ")
                .replace("…", " ")
                .replace("-", " ")
                .replace("—", " ")
                .replace('"', " ")
                .replace("'", " ")
            )
            for token in cleaned.split():
                if len(token) < 3:
                    continue
                if token in self._KEYWORD_STOPWORDS:
                    continue
                if token in seen:
                    continue
                seen.add(token)
                out.append(token)
                if len(out) >= max_keywords:
                    return out
        return out

    def _build_character_info(
        self,
        characters_visible: list[str],
        permanent_ctx: PermanentContext,
    ) -> str:
        """Build character reference text respecting reference_lock and usage_rule.

        - can_name: Use display_name directly
        - neutral_ref: Use character_reference_lock (neutral reference)
        - describe_only: Use visual descriptors only
        """
        if not characters_visible:
            return ""

        lines: list[str] = []
        for char_id in characters_visible:
            entry = permanent_ctx.character_registry.get(char_id)
            if not entry:
                continue

            descriptors = (
                ", ".join(entry.visual_descriptors) if entry.visual_descriptors else "không rõ"
            )
            relation_bits: list[str] = []
            for key in ("role", "aliases", "relationship_notes", "speech_style"):
                value = (entry.relationships or {}).get(key)
                if value:
                    relation_bits.append(f"{key}={value}")
            relation_text = f"; {'; '.join(relation_bits)}" if relation_bits else ""
            if entry.usage_rule == "can_name":
                ref = entry.character_reference_lock or entry.display_name
                lines.append(
                    f"- id={char_id}; lock='{ref}'; display_name='{entry.display_name}'; "
                    f"usage_rule=can_name; visual='{descriptors}'{relation_text}. "
                    "Dùng lock hoặc tên này khi nhắc đúng người."
                )
            elif entry.usage_rule == "neutral_ref":
                ref = entry.character_reference_lock or "thanh niên"
                lines.append(
                    f"- id={char_id}; lock='{ref}'; display_name='{entry.display_name}'; "
                    f"usage_rule=neutral_ref; visual='{descriptors}'{relation_text}. "
                    "Không gọi tên nếu chưa chắc; dùng lock/thanh niên."
                )
            else:  # describe_only
                lines.append(
                    f"- id={char_id}; lock=''; display_name='{entry.display_name}'; "
                    f"usage_rule=describe_only; visual='{descriptors}'{relation_text}. "
                    "KHÔNG gọi tên/vai; dùng mô tả hoặc 'thanh niên'."
                )

        return "\n".join(lines)

    def _extract_narration_parts(self, parsed: Any) -> tuple[str, str, str]:
        """Extract narration text, connector, and opener from parsed response.

        Handles both JSON dict responses and plain text responses.

        Returns:
            Tuple of (narration_text, connector, opener). Empty strings if extraction fails.
        """
        if isinstance(parsed, dict):
            narration_text = parsed.get("narration", "").strip()
            connector = parsed.get("connector", "").strip()
            opener = parsed.get("opener", "").strip()
            return (narration_text, connector, opener)

        # Plain text response — treat entire text as narration
        if isinstance(parsed, str):
            text = parsed.strip()
            if text:
                return (text, "", "")

        return ("", "", "")

    def _extract_speaker_id_from_response(self, parsed: Any) -> str:
        """Extract speaker_id from the writer JSON response."""
        if isinstance(parsed, dict):
            return (parsed.get("speaker_id") or "").strip()
        return ""

    def _extract_frame_speaker_ids(self, enriched: EnrichedEvidence) -> set[str]:
        """Get speaker IDs from OCR typed blocks for this frame."""
        speakers: set[str] = set()
        for item in enriched.evidence.ocr_typed or []:
            if not isinstance(item, dict):
                continue
            speaker = (item.get("speaker_id") or "").strip()
            if speaker:
                speakers.add(speaker)
        return speakers

    def _is_duplicate_opener_or_connector(
        self,
        opener: str,
        connector: str,
        narration_ctx: NarrationContext,
    ) -> bool:
        """Check if opener or connector duplicates any of the last 5 entries.

        Returns True if a duplicate is found (meaning rewrite is needed).
        """
        if opener:
            recent_openers = narration_ctx.recently_used_openers[:_DIVERSITY_WINDOW]
            opener_lower = opener.lower()
            for recent in recent_openers:
                if recent.lower() == opener_lower:
                    logger.debug(
                        "pool_w.duplicate_opener opener=%s recent=%s",
                        opener,
                        recent,
                    )
                    return True

        if connector:
            recent_connectors = narration_ctx.recently_used_connectors[:_DIVERSITY_WINDOW]
            connector_lower = connector.lower()
            for recent in recent_connectors:
                if recent.lower() == connector_lower:
                    logger.debug(
                        "pool_w.duplicate_connector connector=%s recent=%s",
                        connector,
                        recent,
                    )
                    return True

        return False
