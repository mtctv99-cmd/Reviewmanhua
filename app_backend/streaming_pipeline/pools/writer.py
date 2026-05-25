"""Pool_W — Writer pool worker for narration generation."""

from __future__ import annotations

import logging
from typing import Any, Callable

from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.events import (
    FRAME_COMPLETED,
    frame_completed_payload,
)
from app_backend.streaming_pipeline.models import (
    EnrichedBatch,
    EnrichedEvidence,
    NarrationContext,
    PermanentContext,
)
from app_backend.streaming_pipeline.pools.base import (
    BasePoolWorker,
    PoolCallError,
    PoolPausedError,
)
from app_backend.streaming_pipeline.pools.vision import EXTRACTION_FAILED_MARKER
from app_backend.streaming_pipeline.validation.narration import validate_narration

logger = logging.getLogger(__name__)

# Number of recent openers/connectors to check for diversity
_DIVERSITY_WINDOW = 5

_WRITER_SYSTEM_PROMPT = (
    "Bạn là biên kịch narration cho kênh YouTube drama manhwa/tiên hiệp, viết "
    "tiếng Việt cho TTS đọc.\n\n"
    "QUY TẮC TỐI THIỂU:\n"
    "- Đúng 1 câu duy nhất. Ngắn gọn — mục tiêu 60–140 ký tự, không cố nhồi.\n"
    "- KHÔNG markdown, không ký tự lạ, không emoji.\n"
    "- KHÔNG dùng các từ cấm: 'nhân vật chính', 'nam chính', 'nữ chính', 'OCR', 'Frame', 'khung hình', 'trong ảnh'.\n"
    "- Có thể dùng 'main' khi hợp văn phong review; hạn chế gọi nhân vật là 'gã', chỉ dùng khi thật sự tự nhiên.\n"
    "- KHÔNG tự gán vai chính/phản diện. Chỉ dùng tên/cách gọi trong REGISTRY; nếu không chắc ID thì gọi là 'thanh niên'.\n"
    "- QUYẾT ĐỊNH TÊN GỌI theo thứ tự ưu tiên: character_reference_lock trong REGISTRY > display_name nếu usage_rule=can_name > speaker_id từ OCR nếu khớp REGISTRY > mô tả ngoại hình ngắn > 'thanh niên'.\n"
    "- Nếu visual_event/OCR gọi một người bằng 'hắn', 'tên kia', 'gã', nhưng REGISTRY không xác nhận ID: KHÔNG đoán tên, KHÔNG đổi thành main. Dùng 'thanh niên' hoặc mô tả ngoại hình.\n"
    "- Nếu có nhiều nhân vật trong frame, bắt buộc phân biệt bằng lock/mô tả ngắn; tránh dùng đại từ mơ hồ khiến nhầm người.\n"
    "- KHÔNG SPOILER frame chưa diễn ra: chỉ mô tả những gì có trong evidence của "
    "  frame hiện tại — không ám chỉ kết cục, không nhắc nhân vật/sự kiện chưa xuất hiện.\n"
    "- Tuân thủ character_reference_lock + usage_rule khi nhắc nhân vật.\n\n"
    "QUY TẮC ANTI-LẶP:\n"
    "- Opener và connector phải KHÁC danh sách 'đã dùng gần đây' bên dưới.\n"
    "- Tên nhân vật vừa nhắc ở narration ngay trước → frame này dùng cách gọi khác "
    "  (đại từ, mô tả ngắn) thay vì lặp tên.\n\n"
    "QUY TẮC THEO LOẠI OCR (rất quan trọng):\n"
    "- 'narration' (caption / lời dẫn truyện): giữ nguyên cụm OCR gốc nếu là lời dẫn hoàn chỉnh; "
    "nếu OCR quá ngắn/cụt, dùng visual_event + scene + REGISTRY để viết tiếp thành câu chuyển cảnh tự nhiên, không đổi ý gốc.\n"
    "- 'system' (popup hệ thống / status / quest log): viết kiểu thông báo lạnh, "
    "  dứt khoát; gọi tên popup/hệ thống nếu rõ.\n"
    "- 'dialogue' (lời thoại trong bóng nói): kể GIÁN TIẾP ý thoại, KHÔNG trích "
    "  dẫn nguyên văn nếu dài. Nếu MUỐN giữ lại text OCR (lời thoại / sound "
    "  effect / system), CHÈN PHÍA TRƯỚC narration của bạn — KHÔNG ĐƯỢC chèn "
    "  phía sau (đặt sau làm câu hụt cảm xúc khi TTS đọc).\n"
    "- 'inner_thought' (bóng nét đứt / mây): mô tả tâm trạng nhân vật đang nghĩ — "
    "  giọng kể từ ngoài, không nhập vai 'tôi'.\n"
    "- 'sound_effect': lồng âm thanh vào hành động bằng từ ngắn ('cú đấm chát "
    "  chúa', 'tiếng gầm đinh tai'). Nếu giữ nguyên onomatopoeia thì đặt ở đầu "
    "  câu (vd: 'Ầm! cả tòa tháp rung chuyển...'), không kết câu bằng nó.\n"
    "- 'irrelevant': bỏ qua hoàn toàn.\n"
    "- OCR rất ngắn kiểu địa danh/thời gian/nhãn cảnh ('Đại sảnh', 'Ba ngày sau', 'Hoàng cung'): KHÔNG đọc cụt nguyên văn. Hãy biến thành câu chuyển cảnh tự nhiên dựa trên visual_event/scene, ví dụ 'Ngay sau đó, khung cảnh chuyển thẳng đến đại sảnh đang căng như dây đàn.'\n"
    "- Nếu không có ocr_typed: tập trung vào visual_event + scene.\n\n"
    "TONE — đẩy mạnh kịch tính + Gen-Z để cuốn hút (linh hoạt, không cứng):\n"
    "- Mặc định: kể chuyện gọn, có nhịp, drama nhẹ. Ưu tiên động từ mạnh "
    "  ('xé toạc', 'siết chặt', 'nuốt chửng', 'bùng nổ', 'khóa cứng', 'dí sát').\n"
    "- Mở câu bằng cụm gây tò mò khi hợp ('Đỉnh điểm', 'Trong tích tắc', 'Bất "
    "  ngờ thay', 'Chốt hạ', 'Drama bắt đầu', 'Cao trào ập tới').\n"
    "- Khi tempo='high' hoặc cảnh hành động: cho phép 1–2 cụm Gen-Z/đời thường "
    "  ('cân cả map', 'flex sức mạnh', 'auto thắng', 'gáy banh nóc', 'sốc tận "
    "  óc', 'cháy lắm', 'cực gắt', 'one-hit', 'no chill', 'main quest'). Phải "
    "  hợp cảnh, đừng spam mỗi câu.\n"
    "- Khi tempo='medium': drama nhẹ, có thể 1 cụm Gen-Z nếu hợp.\n"
    "- Khi tempo='low'/'pause': viết nghiêm túc, ưu tiên cảm xúc, KHÔNG Gen-Z.\n"
    "- Tránh sến súa kiểu cải lương, tránh từ Hán-Việt nặng nếu cảnh đời thường.\n"
    "- Ví dụ tốt: 'Main liên tung cú đấm thẳng mặt, khiến hắn ta bay màu trong một nhịp.'\n"
    "- Ví dụ tốt: 'Nghe xong lời tên kia, cả đám đông đứng hình mất năm giây.'\n"
    "- Ví dụ tốt cho OCR địa danh: 'Ngay sau đó, khung cảnh chuyển thẳng đến đại sảnh đang căng như dây đàn.'\n\n"
    "OUTPUT FORMAT (JSON, không thêm text khác):\n"
    '{"narration": "<câu narration>", "connector": "<từ nối đã dùng>", "opener": "<từ mở đầu đã dùng>"}\n'
)

_REWRITE_INSTRUCTION = (
    "Câu narration trước bị trùng opener hoặc connector với các câu gần đây. "
    "Hãy viết lại với opener và connector HOÀN TOÀN KHÁC. "
    "Không lặp lại bất kỳ opener/connector nào trong danh sách đã dùng gần đây."
)


class WriterPoolWorker(BasePoolWorker):
    """Pool_W worker: generates TTS-ready narration for each frame sequentially.

    Processes enriched evidence from Pool_S, respects character reference locks,
    enforces opener/connector diversity, and publishes SSE events per frame.
    """

    def __init__(
        self,
        copilot_client: Any,
        event_hub: EventHub,
        pool_name: str = "pool_w",
    ) -> None:
        super().__init__(copilot_client, event_hub, pool_name)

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
                narration_text, connector, opener = await self._process_frame(
                    enriched_evidence, permanent_ctx, narration_ctx
                )

                # Update narration context after each frame
                narration_ctx.add_narration(narration_text, connector, opener)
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
    ) -> tuple[str, str, str]:
        """Generate narration for a single frame.

        Builds messages with enriched evidence, character info (respecting
        reference_lock and usage_rule), and recent narrations for style continuity.
        Validates output and enforces opener/connector diversity.

        Args:
            frame_enriched: Enriched evidence for this frame.
            permanent_ctx: PermanentContext with character registry.
            narration_ctx: NarrationContext with recent narrations and diversity info.

        Returns:
            Tuple of (narration_text, connector, opener).

        Raises:
            PoolCallError: If all retries are exhausted.
        """
        messages = self._build_messages(frame_enriched, permanent_ctx, narration_ctx)

        def validate_fn(parsed: Any) -> tuple[str, str, str] | None:
            """Validate the writer response and check diversity."""
            narration_text, connector, opener = self._extract_narration_parts(parsed)

            if not narration_text:
                return None

            # Validate narration content (forbidden tokens, length, non-empty)
            if not validate_narration(narration_text):
                return None

            # Check opener/connector diversity against last 5
            if self._is_duplicate_opener_or_connector(
                opener, connector, narration_ctx
            ):
                # Return None so the base retry happens; the rewrite
                # instruction is injected via retry_messages_extra so total
                # calls stay within max_retry_per_call (1 + 1 = 2 calls max).
                return None

            return (narration_text, connector, opener)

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

    def _extract_verbatim_narration(
        self, enriched: EnrichedEvidence
    ) -> str | None:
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
        if visual and visual.lower() not in {"extraction_failed", ""}:
            return f"Khung này {visual.rstrip('.')}."[:200]
        if scene:
            return f"Cảnh chuyển sang {scene.rstrip('.')}."[:200]
        return "Một khoảnh khắc lặng trôi qua giữa biến động."

    def _build_messages(
        self,
        frame_enriched: EnrichedEvidence,
        permanent_ctx: PermanentContext,
        narration_ctx: NarrationContext,
    ) -> list[dict]:
        """Build the message list for the writer copilot call."""
        # System prompt
        messages: list[dict] = [
            {"role": "system", "content": _WRITER_SYSTEM_PROMPT}
        ]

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
                "OCR blocks (chưa phân loại): "
                + ", ".join(frame_enriched.evidence.ocr_blocks)
            )

        # Character info
        if character_info:
            user_content_parts.append("\n=== NGUỒN DỮ LIỆU GỌI NHÂN VẬT ===")
            user_content_parts.append(character_info)
            user_content_parts.append(
                "Luật chốt tên gọi: ưu tiên character_reference_lock; chỉ dùng display_name khi usage_rule=can_name; "
                "speaker_id trong OCR chỉ là bằng chứng phụ nếu khớp ID trong REGISTRY; nếu mâu thuẫn hoặc thiếu chắc chắn thì gọi 'thanh niên'."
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
            recent_keywords = self._extract_recent_keywords(
                narration_ctx.recent_narrations[:2]
            )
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

        messages.append({"role": "user", "content": "\n".join(user_content_parts)})

        return messages

    # Stop-words / phrase fragments we deliberately DO NOT extract as
    # repeat-keywords because they're either openers, structural
    # connectives, or pronouns that always recur in narration.
    _KEYWORD_STOPWORDS: frozenset[str] = frozenset(
        {
            "và", "với", "của", "thì", "là", "đã", "đang", "sẽ", "bị", "được",
            "từ", "đến", "trong", "ngoài", "trên", "dưới", "khi", "lúc", "này",
            "đó", "ấy", "kia", "rồi", "mà", "nhưng", "song", "nên", "vì", "do",
            "cho", "bởi", "tại", "qua", "như", "thế", "lại", "cùng", "vẫn",
            "chỉ", "đầy", "một", "hai", "ba", "các", "những", "mọi",
            "hắn", "anh", "chị", "y", "thị", "cô", "ông", "bà",
            "tôi", "ta", "nó", "họ", "chúng",
            "có", "không", "đều", "đầy", "tự",
            "bất", "ngay", "khoảnh", "khắc", "thoáng", "chốc", "tức",
            "lập", "đột", "nhiên", "chợt", "chớp", "mắt", "tiếp", "đó",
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

            descriptors = ", ".join(entry.visual_descriptors) if entry.visual_descriptors else "không rõ"
            if entry.usage_rule == "can_name":
                ref = entry.character_reference_lock or entry.display_name
                lines.append(
                    f"- id={char_id}; lock='{ref}'; display_name='{entry.display_name}'; "
                    f"usage_rule=can_name; visual='{descriptors}'. Dùng lock hoặc tên này khi nhắc đúng người."
                )
            elif entry.usage_rule == "neutral_ref":
                ref = entry.character_reference_lock or "thanh niên"
                lines.append(
                    f"- id={char_id}; lock='{ref}'; display_name='{entry.display_name}'; "
                    f"usage_rule=neutral_ref; visual='{descriptors}'. Không gọi tên nếu chưa chắc; dùng lock/thanh niên."
                )
            else:  # describe_only
                lines.append(
                    f"- id={char_id}; lock=''; display_name='{entry.display_name}'; "
                    f"usage_rule=describe_only; visual='{descriptors}'. KHÔNG gọi tên/vai; dùng mô tả hoặc 'thanh niên'."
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
