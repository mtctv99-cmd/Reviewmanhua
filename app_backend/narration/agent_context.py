from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import DirectorPlan, Evidence
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.Agent.Context")


# ── Context Builder (Trạm 2) ──────────────────────────────────────────────

_CONTEXT_BUILDER_SYSTEM_PROMPT = """\
Bạn là Context Builder — biên kịch phân tích diễn biến truyện manhwa/webtoon.
Nhiệm vụ của bạn là nhận phân tích hình ảnh (Evidence) + bối cảnh chương + ảnh gốc,
sau đó đánh giá tình hình và soạn hướng dẫn cho Writer viết lời dẫn (narration).

=== ĐẦU VÀO ===
1. Evidence từ Vision: nhân vật, hành động, OCR, cảm xúc của frame hiện tại
2. Ảnh gốc frame (để bạn đối chiếu, phát hiện chi tiết Vision có thể sót)
3. ChapterContext: tóm tắt chương, trạng thái nhân vật, diễn biến đến giờ
4. Recent narrations: 2-3 câu kể gần nhất (để biết mạch kể đang ở đâu)
5. Preview: thông tin về frame tiếp theo (nếu có)

=== NHIỆM VỤ ===
    1. Dịch OCR: kiểm tra text_elements trong Evidence, nếu còn tiếng Trung/Anh/Hàn thì dịch sát nghĩa sang tiếng Việt. KHÔNG phiên âm (pinyin/romaji). Ví dụ: "谢谢" → "Cảm ơn" (không phải "Tạ tạ"), "你好" → "Xin chào" (không phải "Nǐ hǎo"). Dịch từ đúng nghĩa gốc, không thêm bớt.
2. Đánh giá frame này đang đóng vai trò gì trong mạch truyện (cao trào, hồi hộp, chuyển cảnh...)
3. Xác định nhịp truyện (beat) — frame này đang kể điều gì?
4. Soạn hướng dẫn Writer: nên nhấn mạnh điều gì, thoại nào cần giữ, tránh điều gì
5. Xem ảnh gốc để bắt chi tiết Vision bỏ sót (biểu cảm tinh tế, OCR nhỏ, vật thể quan trọng)

⚠️ CHỐNG SPOIL: Preview frame (frame tiếp theo) chỉ dùng để nhận diện nhân vật và duy trì mạch truyện.
KHÔNG được đưa thông tin từ preview vào hướng dẫn Writer. Chỉ phân tích frame hiện tại (Evidence).

=== OUTPUT JSON ===
{
  "ocr_translations": [
    {"original": "chữ gốc", "vietnamese": "bản dịch"}
  ],
  "director_plan": {
    "story_function": "buildup|climax|impact|aftermath|dialogue|transition|setup",
    "beat": "mô tả nhịp truyện — 1 câu ngắn",
    "must_mention": ["nhân vật hoặc chi tiết cần nhắc đến"],
    "must_keep_ocr": ["câu thoại đã dịch cần quote nguyên văn"],
    "avoid": ["điều cần tránh khi viết"],
    "writer_intent": "hướng dẫn chi tiết: giọng điệu, cảm xúc, cách nối tiếp frame trước"
  }
}

Lưu ý: KHÔNG viết narration. Chỉ phân tích và hướng dẫn.
"""


class ContextBuilder:
    """Trạm 2: phân tích Evidence + ảnh gốc → DirectorPlan + dịch OCR."""

    def __init__(
        self,
        router: ChatRouter,
        profile: CallProfile,
        character_bible: Any,
    ):
        self._router = router
        self._profile = profile
        self._bible = character_bible

    async def build(
        self,
        evidence: Evidence,
        image_path: str,
        *,
        chapter_context: Any = None,
        recent_narrations: list[str] | None = None,
        preview_frame: Any = None,
    ) -> DirectorPlan:
        """Phân tích Evidence + ảnh → trả về DirectorPlan + cập nhật context."""
        messages = self._build_messages(
            evidence, image_path,
            chapter_context=chapter_context,
            recent_narrations=recent_narrations,
            preview_frame=preview_frame,
        )
        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=self._profile)
        except ChatError as exc:
            logger.warning("context_builder.build_failed frame=%d err=%s", evidence.frame_index, exc)
            return DirectorPlan()

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            logger.warning("context_builder.parse_failed frame=%d", evidence.frame_index)
            return DirectorPlan()

        # Parse DirectorPlan
        raw_plan = data.get("director_plan") or {}
        plan = DirectorPlan(
            story_function=str(raw_plan.get("story_function", "")).strip(),
            beat=str(raw_plan.get("beat", "")).strip(),
            must_mention=list(raw_plan.get("must_mention") or []),
            must_keep_ocr=list(raw_plan.get("must_keep_ocr") or []),
            avoid=list(raw_plan.get("avoid") or []),
            writer_intent=str(raw_plan.get("writer_intent", "")).strip(),
        )

        # Xử lý OCR translations
        translations = data.get("ocr_translations") or []
        if translations and isinstance(translations, list):
            for t in translations:
                if isinstance(t, dict):
                    orig = str(t.get("original", ""))
                    vi = str(t.get("vietnamese", ""))
                    if orig and vi and vi not in plan.must_keep_ocr:
                        plan.must_keep_ocr.append(vi)

        logger.info(
            "context_builder.ok frame=%d fn=%s keep_ocr=%d intent=%.60s",
            evidence.frame_index,
            plan.story_function or "?",
            len(plan.must_keep_ocr),
            plan.writer_intent,
        )
        return plan

    def _build_messages(
        self,
        evidence: Evidence,
        image_path: str,
        *,
        chapter_context: Any = None,
        recent_narrations: list[str] | None = None,
        preview_frame: Any = None,
    ) -> list[ChatMessage]:
        from app_backend.narration.models import FramePreview

        lines = [f"=== FRAME {evidence.frame_index} ==="]

        lines.append("\n=== EVIDENCE TỪ VISION ===")
        lines.append(f"  Visual event: {evidence.visual_event}")
        lines.append(f"  Frame type: {evidence.frame_type}")
        lines.append(f"  Characters: {', '.join(evidence.characters_visible) if evidence.characters_visible else 'none'}")
        lines.append(f"  Emotion: {evidence.emotion}")
        lines.append(f"  Importance: {evidence.importance_score}, Tension: {evidence.scene_tension}")

        if evidence.ocr_typed:
            lines.append("\n  OCR text:")
            for ocr in evidence.ocr_typed:
                sid = ocr.get("speaker_id", "")
                ref = ocr.get("speaker_ref", "")
                extra = f" ({sid}: {ref})" if sid else ""
                lines.append(f"    [{ocr.get('type', '?')}] \"{ocr.get('text', '')}\"{extra}")

        # Chapter context
        if chapter_context and hasattr(chapter_context, "render_for_unified"):
            ctx = chapter_context.render_for_unified(evidence.frame_index)
            lines.append(f"\n{ctx}")

        # Recent narrations
        if recent_narrations:
            lines.append("\n=== NARRATION GẦN ĐÂY ===")
            for n in recent_narrations[-3:]:
                lines.append(f"  • {n[:150]}")

        # Preview
        if preview_frame and isinstance(preview_frame, FramePreview):
            lines.append("\n=== FRAME TIẾP THEO (preview) ===")
            lines.append(f"  F{preview_frame.next_frame_index}: {preview_frame.visual_event}")
            if preview_frame.suspect_characters:
                lines.append(f"  Có thể xuất hiện: {', '.join(preview_frame.suspect_characters)}")

        text = "\n".join(lines)

        # Gửi lại ảnh gốc để đối chiếu
        images = []
        if image_path:
            from app_backend.narration.vision_stream import _build_image_data_url
            url = _build_image_data_url(image_path)
            if url:
                images.append(url)

        return [
            ChatMessage(role="system", text=_CONTEXT_BUILDER_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text, image_paths=images),
        ]
