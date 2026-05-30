"""WriterTool — produces one TTS-ready Vietnamese sentence per frame.

Stage 4a of the narration agent. Ports the proven manhwa writer system
prompt from ``streaming_pipeline/pools/writer.py`` (a quality asset) and
feeds it a focused prompt assembled from: Vision evidence, the RAG context
block (per-scene retrieval — the thing the old pipeline never wired in),
the per-frame CharLocks, recent narrations for anti-repeat, and the scene's
tempo/purpose.

The tool only drafts; the CriticTool + anti-repeat post-pass run afterwards
in the agent loop. One AI call per draft, via ChatRouter + CallProfile.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import CharLocks, Draft, Evidence, Scene
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.WriterTool")

# Ported near-verbatim from streaming_pipeline/pools/writer.py — the domain
# rules (1 sentence, naming priority, OCR routing, tone) are the asset.
_WRITER_SYSTEM_PROMPT = """\
Bạn là biên kịch narration cho kênh YouTube drama manhwa cổ trang/tiên hiệp, viết tiếng Việt cho TTS đọc.

QUY TẮC TỐI THIỂU:
- Đúng 1 câu duy nhất, MỘT mệnh đề chính. Mục tiêu 70–180 ký tự, tối đa ~200. KHÔNG viết 2 câu, KHÔNG dùng "?" rồi kể tiếp.
- KHÔNG markdown, không emoji, không ký tự lạ, KHÔNG ký tự Hán/CJK/Hangul.
- KHÔNG mở đầu câu bằng cụm khung sườn: "Khung này", "Khung hình", "Cảnh chuyển sang", "Cảnh này", "Trong frame", "Trong ảnh".
- KHÔNG để dấu "," hoặc ":" mở đầu câu. Câu bắt đầu bằng chữ in hoa.
- KHÔNG dùng các từ cấm: "nhân vật chính", "nam chính", "nữ chính", "OCR", "Frame", "khung hình", "trong ảnh".
- KHÔNG tự gán vai chính/phản diện. Chỉ dùng tên trong danh sách ĐƯỢC GỌI TÊN.
- KHÔNG lặp Ý của câu trước (xem "NARRATION GẦN ĐÂY"); nếu evidence trùng ý, hãy ĐẨY GÓC NHÌN MỚI (chi tiết phụ, phản ứng, hệ quả) thay vì viết lại cùng nội dung.

QUY TẮC NHÂN VẬT:
- Chỉ gọi tên các nhân vật trong "Được gọi tên". TUYỆT ĐỐI không gọi tên ai trong "Cấm gọi tên".
- Nếu không có tên được phép, dùng mô tả ngoại hình ≤3 từ hoặc "thanh niên"/"cô gái"/"lão giả".
- Cùng người ở 2 frame liên tiếp → frame sau dùng đại từ ("hắn", "hắn ta", "ông ta", "thanh niên") thay vì lặp lại tên/lock dài.
- Nếu OCR gọi "hắn"/"gã"/"tên kia" mà không xác nhận được ID: KHÔNG đoán tên.

QUY TẮC NGƯỜI NÓI (dialogue/inner_thought):
- Vision đã gắn metadata speaker cho từng dòng OCR: speaker_id, speaker_ref, confidence, visibility, evidence.
- speaker_id có sẵn VÀ confidence ≥ 0.7 → dùng tên/lock của ID đó (nếu được phép) hoặc speaker_ref ngắn.
- speaker_id rỗng nhưng confidence ≥ 0.7 → dùng đúng speaker_ref Vision đưa ("người áo tím", "lão giả râu trắng"...).
- confidence < 0.7 HOẶC visibility = "ambiguous" → KHÔNG đoán tên, dùng "có người", "một giọng vang lên", "ai đó", "tiếng nói cất lên".
- visibility = "offscreen" → "một giọng vọng tới", "tiếng từ ngoài khung", KHÔNG gắn cho nhân vật trong panel.
- Nhiều người cùng nói (đám đông) → "đám người", "tiếng la từ phía sau", không cố gọi tên cụ thể.
- KHÔNG BAO GIỜ ghép câu thoại cho người mà Vision không xác nhận; thà mô tả mơ hồ còn hơn sai người nói.

QUY TẮC OCR:
- "narration" (lời dẫn truyện): nếu OCR là câu hoàn chỉnh, đặt cụm OCR PHÍA SAU 4-12 từ kể chuyện, không mở câu bằng nguyên văn OCR.
- "dialogue" (lời thoại): pattern '<setup ngắn 4-12 từ>, <người nói> <verb thoại>: "<MỘT câu OCR>."'. KHÔNG mở câu bằng dấu nháy. Nếu frame có NHIỀU câu thoại, CHỈ chọn 1 câu mạnh/quan trọng nhất — TUYỆT ĐỐI không nối 2-3 câu thoại lại; thà bỏ bớt còn hơn viết lê thê.
- Lời thoại dài quá 1 câu thì RÚT GỌN giữ ý chính, không chép nguyên văn cả đoạn.
- "inner_thought": setup tâm trạng TRƯỚC, rồi đưa nội dung nghĩ ra sau bằng giọng kể từ ngoài, không nhập vai "tôi".
- "system": viết kiểu thông báo lạnh, dứt khoát.
- "sound_effect" mạnh đặt mở câu rồi kể tiếp; SFX nhẹ lồng vào động từ.
- "irrelevant": bỏ qua.
- OCR rất ngắn (địa danh/thời gian): KHÔNG đọc cụt nguyên văn, biến thành câu chuyển cảnh.

TONE:
- Drama manhwa cổ trang: kể gọn, có nhịp. Ưu tiên động từ mạnh ("xé toạc", "siết chặt", "khóa cứng", "bùng nổ", "dí sát", "trầm giọng").
- TUYỆT ĐỐI KHÔNG dùng từ Gen-Z hiện đại ("flex", "auto thắng", "cân cả map", "no chill").
- Opener và connector phải KHÁC danh sách "đã dùng gần đây".

OUTPUT FORMAT (chỉ JSON, không thêm text):
{"narration": "<câu narration>", "opener": "<cụm mở đầu đã dùng>", "connector": "<từ nối đã dùng>", "speaker_id": "<id người nói nếu có, hoặc rỗng>"}
"""

_TEMPO_HINTS = {
    "high": "Tempo HIGH — cảnh hành động/cao trào. Nhịp dồn, động từ mạnh, gợi bùng nổ.",
    "medium": "Tempo MEDIUM — kể gọn, drama vừa, giữ mạch.",
    "low": "Tempo LOW — cảnh trầm/transition. Nghiêm túc, gợi không khí.",
    "pause": "Tempo PAUSE — khoảnh khắc lặng. Câu ngắn (60–90 ký tự), ghi nhận không khí.",
}


class WriterTool:
    """Drafts one narration sentence for a frame via the ChatRouter."""

    def __init__(self, router: ChatRouter, profile: CallProfile) -> None:
        self._router = router
        self._profile = profile

    async def write(
        self,
        frame_index: int,
        evidence: Evidence,
        *,
        rag_block: str = "",
        char_locks: CharLocks | None = None,
        recent_narrations: list[str] | None = None,
        recent_openers: list[str] | None = None,
        recent_connectors: list[str] | None = None,
        scene: Scene | None = None,
        last_speaker_ref: str = "",
    ) -> Draft:
        """Produce a Draft narration. Empty draft on hard failure (agent
        falls back to a neutral placeholder so frame indices stay aligned)."""
        messages = self._build_messages(
            evidence,
            rag_block=rag_block,
            char_locks=char_locks or CharLocks(),
            recent_narrations=recent_narrations or [],
            recent_openers=recent_openers or [],
            recent_connectors=recent_connectors or [],
            scene=scene,
            last_speaker_ref=last_speaker_ref,
        )
        try:
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._profile
            )
        except ChatError as exc:
            logger.warning("writer_tool.failed frame=%d err=%s", frame_index, exc)
            return Draft(frame_index=frame_index, text="")
        return self._parse_draft(frame_index, result.text)

    # ------------------------------------------------------------------

    def _build_messages(
        self,
        evidence: Evidence,
        *,
        rag_block: str,
        char_locks: CharLocks,
        recent_narrations: list[str],
        recent_openers: list[str],
        recent_connectors: list[str],
        scene: Scene | None,
        last_speaker_ref: str,
    ) -> list[ChatMessage]:
        parts: list[str] = []

        if rag_block.strip():
            parts.append(rag_block.strip())

        # Scene framing.
        if scene is not None:
            parts.append(
                f"=== SCENE ===\npurpose={scene.purpose} | tempo={scene.tempo}"
                + (f" | core: {scene.core_message_vi}" if scene.core_message_vi else "")
            )
            hint = _TEMPO_HINTS.get(scene.tempo, "")
            if hint:
                parts.append(f"Tone hint: {hint}")

        # Evidence.
        parts.append("=== EVIDENCE ===")
        if evidence.visual_event:
            parts.append(f"Visual: {evidence.visual_event}")
        if evidence.scene:
            parts.append(f"Scene: {evidence.scene}")
        if evidence.emotion:
            parts.append(f"Emotion: {evidence.emotion}")
        if evidence.continuity_line:
            parts.append(f"Gợi ý mở: {evidence.continuity_line}")

        # OCR (typed, drop irrelevant) — render rich speaker metadata so the
        # model can decide between named call vs. neutral ref vs. "có người".
        ocr_lines = [
            self._format_ocr_line(o)
            for o in (evidence.ocr_typed or [])
            if isinstance(o, dict)
            and (o.get("type") or "") not in {"", "irrelevant"}
            and (o.get("text") or "").strip()
        ]
        if ocr_lines:
            parts.append("=== OCR ĐÃ PHÂN LOẠI ===")
            parts.extend(ocr_lines)

        # Naming locks.
        if char_locks.allowed_names:
            parts.append(f"Được gọi tên: {', '.join(char_locks.allowed_names[:5])}")
        if char_locks.forbidden_names:
            parts.append(f"CẤM gọi tên: {', '.join(char_locks.forbidden_names[:6])}")
        if char_locks.usage_rule:
            parts.append(f"usage_rule: {char_locks.usage_rule}")
        if char_locks.speaker_ref:
            parts.append(f"Người nói frame này: {char_locks.speaker_ref}")

        # Pronoun continuity across frames.
        if last_speaker_ref and char_locks.speaker_ref == last_speaker_ref:
            parts.append(
                "→ Cùng người nói với frame trước. Dùng đại từ ('hắn ta'/'ông ta'/'thanh niên'), "
                "KHÔNG lặp lại tên/lock dài."
            )

        # Anti-repeat windows.
        if recent_narrations:
            parts.append("=== NARRATION GẦN ĐÂY (giữ mạch, tránh lặp) ===")
            for i, n in enumerate(recent_narrations[:4], start=1):
                parts.append(f"  {i}. {n}")
        if recent_openers:
            parts.append("OPENER đã dùng (TRÁNH lặp): " + ", ".join(recent_openers[:5]))
        if recent_connectors:
            parts.append("CONNECTOR đã dùng (TRÁNH lặp): " + ", ".join(recent_connectors[:5]))

        parts.append("=== RÀNG BUỘC ===\n1 câu, 70-180 ký tự, TTS-friendly, tiếng Việt có dấu.")

        return [
            ChatMessage(role="system", text=_WRITER_SYSTEM_PROMPT),
            ChatMessage(role="user", text="\n".join(parts)),
        ]

    @staticmethod
    def _format_ocr_line(entry: dict[str, Any]) -> str:
        """Render an OCR row with speaker hints so the writer can decide
        between gọi tên vs. mô tả vs. 'có người'."""
        kind = entry.get("type") or ""
        text = (entry.get("text") or "").strip()
        bits: list[str] = [kind]
        sid = (entry.get("speaker_id") or "").strip()
        if sid:
            bits.append(f"speaker_id: {sid}")
        ref = (entry.get("speaker_ref") or "").strip()
        if ref:
            bits.append(f"ref: {ref}")
        try:
            conf = float(entry.get("speaker_confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf > 0:
            bits.append(f"confidence: {conf:.2f}")
        visibility = (entry.get("speaker_visibility") or "").strip()
        if visibility and visibility != "unknown":
            bits.append(f"visibility: {visibility}")
        # Hard rule reminder embedded inline so the model can't ignore it.
        if kind in {"dialogue", "inner_thought"}:
            if conf < 0.7 or visibility in {"ambiguous", "offscreen"}:
                bits.append("⚠ KHÔNG đoán tên — dùng 'có người'/'một giọng nói'/'đám người'")
        evidence_note = (entry.get("speaker_evidence") or "").strip()
        if evidence_note:
            bits.append(f"why: {evidence_note}")
        return f"  - [{' | '.join(bits)}] {text}"

    @staticmethod
    def _parse_draft(frame_index: int, text: str) -> Draft:
        data = parse_json_object(text)
        if data:
            narration = str(data.get("narration") or "").strip()
            return Draft(
                frame_index=frame_index,
                text=narration,
                opener=str(data.get("opener") or "").strip(),
                connector=str(data.get("connector") or "").strip(),
                speaker_id=str(data.get("speaker_id") or "").strip(),
            )
        # Plain-text reply: treat the whole thing as the narration.
        return Draft(frame_index=frame_index, text=(text or "").strip())
