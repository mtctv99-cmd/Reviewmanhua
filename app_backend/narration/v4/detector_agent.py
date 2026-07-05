from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import FrameRef
from app_backend.narration.text_utils import build_image_data_url, parse_json_object

logger = logging.getLogger("MKStudio.Narration.V4.Detector")

_DETECTOR_SYSTEM_PROMPT = """\
Bạn là mắt phân tích ảnh truyện tranh chuyên nghiệp. Nhiệm vụ duy nhất của bạn là trích xuất dữ kiện sự thật vật lý từ chuỗi ảnh và OCR đã được làm sạch.
TUYỆT ĐỐI CẤM sáng tác văn xuôi, cấm viết lời kể recap, cấm tự bịa đặt các tình tiết không xuất hiện trực quan.

Đầu vào bạn nhận được bao gồm:
- OCR gốc của frame hiện tại (Bắt buộc ánh xạ).
- Danh sách nhân vật (để nhận diện ID).

Trả về kết quả đầu ra theo ĐÚNG định dạng mẫu JSON sau, không bọc markdown hay phản hồi văn bản phụ:
{
  "visible_characters": [
    {
      "id": "<character_id>",
      "description": "<mô tả trang phục/hành động/tư thế trực quan>",
      "gender": "male|female|unknown"
    }
  ],
  "visual_action": "<mô tả hành động trực quan cốt lõi đang diễn ra trong frame N>",
  "sound_effects": ["<hiệu ứng âm thanh nếu có trong OCR hoặc ảnh, ví dụ: Rầm, Bốp, Vút>"],
  "ocr_mapping": [
    {
      "text": "<nội dung câu thoại gốc từ OCR>",
      "speaker_id": "<character_id của nhân vật nói hoặc '' nếu là dẫn chuyện/hệ thống/ẩn danh>",
      "type": "dialogue|narration|system|inner_thought|sound_effect|irrelevant"
    }
  ]
}
"""


class VisionDetectorAgent:
    def __init__(self, router: ChatRouter, profile: CallProfile):
        self._router = router
        self._profile = profile

    async def run(
        self,
        frame_n: FrameRef,
        prev_frames: list[FrameRef],
        character_bible_rendered: str,
        processed_ocr: str,
        chapter_context: str = "",
        *,
        profile_override: CallProfile | None = None,
    ) -> dict[str, Any]:
        """Phân tích ảnh và trích xuất dữ kiện thô (JSON Fact).

        Dùng ``profile_override`` để ghi đè profile mặc định (fallback model).
        """
        profile = profile_override or self._profile
        lines = [f"=== YÊU CẦU PHÂN TÍCH FRAME {frame_n.index} ==="]
        if processed_ocr:
            lines.append("=== VĂN BẢN OCR GỐC ĐÃ CHUẨN HÓA ===")
            lines.append(processed_ocr)
            lines.append("")
        if chapter_context:
            lines.append("=== BỐI CẢNH CHƯƠNG (MEMORY) ===")
            lines.append(chapter_context)
            lines.append("")

        lines.append(character_bible_rendered)

        text = "\n".join(lines)
        images = []
        for f in prev_frames:
            url = build_image_data_url(f.image_path)
            if url:
                images.append(url)
        url = build_image_data_url(frame_n.image_path)
        if url:
            images.append(url)

        messages = [
            ChatMessage(role="system", text=_DETECTOR_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text, image_paths=images),
        ]

        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=profile)
            data = parse_json_object(result.text)
            if not isinstance(data, dict):
                logger.warning(
                    "detector.parse_failed frame=%d model=%s image_count=%d text=%.800s",
                    frame_n.index,
                    getattr(result, "model", ""),
                    len(images),
                    result.text[:800],
                )
                return {}
            return data
        except ChatError as exc:
            logger.warning("detector.failed frame=%d err=%s", frame_n.index, exc)
            return {}
