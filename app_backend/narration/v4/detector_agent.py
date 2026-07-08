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

_OCR_TYPES = {"dialogue", "narration", "system", "inner_thought", "sound_effect", "irrelevant"}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _normalize_detector_output(data: dict[str, Any]) -> dict[str, Any]:
    visible_characters = []
    for item in _as_list(data.get("visible_characters")):
        if not isinstance(item, dict):
            continue
        description = item.get("description") or item.get("desc") or item.get("action") or ""
        visible_characters.append(
            {
                "id": str(item.get("id") or "").strip(),
                "description": str(description or "").strip(),
                "gender": str(item.get("gender") or "unknown").strip() or "unknown",
            }
        )

    ocr_mapping = []
    for item in _as_list(data.get("ocr_mapping")):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        raw_type = str(item.get("type") or "").strip()
        ocr_type = raw_type if raw_type in _OCR_TYPES else ("dialogue" if text else "irrelevant")
        ocr_mapping.append(
            {
                "text": text,
                "speaker_id": str(item.get("speaker_id") or "").strip(),
                "type": ocr_type,
            }
        )

    normalized = dict(data)
    normalized["visible_characters"] = visible_characters
    normalized["visual_action"] = str(data.get("visual_action") or data.get("visual_event") or "").strip()
    normalized["sound_effects"] = [str(v).strip() for v in _as_list(data.get("sound_effects")) if str(v).strip()]
    normalized["ocr_mapping"] = ocr_mapping
    return normalized


_DETECTOR_SYSTEM_PROMPT = """\
Bạn là mắt phân tích ảnh truyện tranh chuyên nghiệp. Nhiệm vụ duy nhất của bạn là trích xuất dữ kiện sự thật vật lý từ chuỗi ảnh và OCR đã được làm sạch.
TUYỆT ĐỐI CẤM sáng tác văn xuôi, cấm viết lời kể recap, cấm tự bịa đặt các tình tiết không xuất hiện trực quan.

Đầu vào bạn nhận được bao gồm:
- OCR gốc của frame hiện tại (Bắt buộc ánh xạ).
- Danh sách nhân vật (để nhận diện ID).

=== QUY TẮC NHẬN DIỆN CHI TIẾT VÀ BÁM SÁT NGỮ CẢNH (BẮT BUỘC KHẮT KHE) ===
1. MÔ TẢ TRỰC QUAN CHI TIẾT (CẤM TẢ SƠ SÀI):
   - Mặc dù không viết văn recap, nhưng trường "visual_action" và "description" của nhân vật PHẢI ĐƯỢC MÔ TẢ CỰC KỲ CHI TIẾT VÀ CHÍNH XÁC: ngoại hình, màu sắc/chi tiết trang phục, vũ khí (nếu có), tư thế vật lý (đang quỳ, bò, đứng nghiêng, bay...), hành động trực quan (đâm kiếm, hộc máu, khóc, bóp đầu,...) và bối cảnh xung quanh (trời mưa, hang tối, các vệt sáng xanh/đỏ...).
   - Tuyệt đối cấm viết chung chung như "nhân vật đang đứng nhìn" hoặc "nhân vật bị thương". Phải tả rõ: "Thanh niên mặc đồ bảo hộ cam, nhắm chặt mắt chịu đựng đau đớn, máu chảy ròng ròng từ khóe miệng, đang gắng sức quỳ rạp dùng hai tay chống đất".

2. ĐỐI CHIẾU NHÂN VẬT CHÍNH XÁC 99%:
   - Đọc kỹ phần "DANH SÁCH NHÂN VẬT TRONG TRUYỆN" được cung cấp. So sánh chi tiết các đặc điểm nhận dạng trực quan trên ảnh (như màu tóc, kiểu tóc, trang phục bảo hộ cam, suit đen, giáp vàng...) để gán đúng ID UUID tương ứng.
   - Nếu nhân vật thực sự xuất hiện trên ảnh khớp với mô tả trong danh sách nhân vật, bạn BẮT BUỘC phải gán đúng ID UUID của họ (ví dụ: "98be811b-cb34-...").
   - Nếu nhân vật không có trong danh sách hoặc quá mơ hồ sau khi đối chiếu kỹ, hãy để trống trường "id" ("id": ""). TUYỆT ĐỐI CẤM tự bịa ra nhãn tạm như "character_0", "character_1", "character_2" hay "legacy_X".

3. ÁNH XẠ OCR VÀ SPEAKER_ID:
   - Ánh xạ chính xác từng dòng OCR với nhân vật phát ngôn bằng cách gán đúng speaker_id của nhân vật đó. Nếu là lời dẫn truyện (không có đuôi bong bóng chỉ vào ai) hoặc bảng hệ thống, gán speaker_id là "".

Trả về kết quả đầu ra theo ĐÚNG định dạng mẫu JSON sau, không bọc markdown hay phản hồi văn bản phụ:
{
  "visible_characters": [
    {
      "id": "<character_id>",
      "description": "<mô tả trang phục/hành động/tư thế trực quan chi tiết>",
      "gender": "male|female|unknown"
    }
  ],
  "visual_action": "<mô tả hành động trực quan cốt lõi và chi tiết bối cảnh đang diễn ra trong frame N>",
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
            return _normalize_detector_output(data)
        except ChatError as exc:
            logger.warning("detector.failed frame=%d err=%s", frame_n.index, exc)
            return {}
