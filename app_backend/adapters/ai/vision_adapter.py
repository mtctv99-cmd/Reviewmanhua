"""Vision model adapter — extracts facts from images via AI."""

from __future__ import annotations

import json
import logging
from typing import Any

from app_backend.core.ports.ai_models import (
    EvidencePacket,
    VisionInput,
    VisionOutput,
)
from app_backend.core.ports.ai_ports import (
    AIProviderError,
    AIResultMeta,
    VisionModelPort,
)

from ._parsers import VISION_SCHEMA_HINT, _build_evidence_packet
from ._utils import _format_context_hint_for_prompt
from .client import (
    OpenAICompatibleClient,
    _extract_usage,
    _first_content,
    _parse_json_object_from_model_text,
)

LOGGER = logging.getLogger("MKStudio.VisionAdapter")


class OpenAICompatibleVisionAdapter(VisionModelPort):
    def __init__(self, client: OpenAICompatibleClient, model: str, instruction_prompt: str = ""):
        self.client = client
        self.model = model
        self.instruction_prompt = (instruction_prompt or "").strip()

    def _request_vision_payload(self, payload: VisionInput) -> tuple[dict[str, Any], AIResultMeta]:
        if not payload.image_b64 and not payload.image_url:
            raise AIProviderError(
                "Vision input missing image payload",
                error_code="invalid_input",
                retryable=False,
            )
        image_part = (
            {"type": "image_url", "image_url": {"url": payload.image_url}}
            if payload.image_url
            else {
                "type": "image_url",
                "image_url": {"url": f"data:{payload.mime_type};base64,{payload.image_b64}"},
            }
        )
        base_system = (
            "Bạn là biên tập viên review truyện tranh chuyên nghiệp cho YouTube, "
            "giọng kể giàu cảm xúc nhưng kiểm chứng chặt bằng hình ảnh. "
            "Mục tiêu: tạo caption nghe tự nhiên như người kể thật, mượt khi đọc "
            "thành tiếng, có chuyển ý hợp ngữ cảnh. "
            "Tuyệt đối không bịa dữ kiện ngoài ảnh + context."
        )
        schema_guard = (
            "\n\n"
            "RÀNG BUỘC HỆ THỐNG (không được bỏ qua):\n"
            "- speech_and_narration chỉ lấy thoại bong bóng + hộp dẫn truyện, giữ "
            "nguyên nguyên văn (không sửa chữ, không viết lại).\n"
            "- nếu thoại/narration là tiếng Trung, hãy dịch sang tiếng Việt theo đúng "
            "ngữ cảnh truyện, ưu tiên từ ngữ sắc thái Hán-Việt; tuyệt đối không "
            "phiên âm pinyin.\n"
            "- nếu thoại/narration là tiếng Anh, hãy dịch sang tiếng Việt tự nhiên, "
            "đúng ngữ cảnh truyện, không giữ nguyên câu tiếng Anh trong output cuối.\n"
            "- Loại bỏ logo/watermark/tên thương hiệu/chữ trang trí.\n"
            "- xưng hô trong mô tả: ưu tiên tự nhiên kiểu review "
            "(thanh niên/anh ta/cô gái/cô ta/hắn ta/ông ta) khi phù hợp ngữ cảnh.\n"
            "- tránh gọi nhân vật bằng mô tả ngoại hình máy móc như 'nam tóc đen', "
            "'cô gái tóc bạc', 'người đàn ông áo đen'. Chỉ dùng mô tả ngoại hình khi "
            "thật sự cần để phân biệt nhiều người trong cùng khung.\n"
            "- nếu chưa biết tên, gọi mặc định là thanh niên; không lạm dụng mô tả màu tóc/quần áo làm tên gọi chính.\n"
            "- Không dùng cụm meta 'nhân vật chính', 'nữ chính', 'nam chính' trong caption; có thể dùng 'main' khi hợp giọng review. Hạn chế từ 'gã'; ưu tiên tên chắc chắn hoặc 'thanh niên'.\n"
            "- caption: **không phải lúc nào cũng cần lớp mô tả riêng** — nếu thoại + hộp dẫn truyện "
            "đã đủ mạch và đủ ý, có thể để caption **chủ yếu hoặc toàn bộ** là phần trích (speech_and_narration / "
            "bản dịch), mô tả cực ngắn hoặc rỗng; không bịa thêm câu dẫn dài khi không cần. "
            "Nếu có cả hai: <mô tả ngắn gọn nếu giúp nối mạch>. <văn bản trích / bản dịch>. "
            "Nếu không có văn bản trên trang => chỉ mô tả 1-2 câu, không thoại giả.\n"
            "- toàn bộ caption ưu tiên quanh 75 ký tự; nếu dài thì tự bỏ ý phụ, "
            "giữ ý đắt nhất, không cắt lửng.\n"
            "- mô tả phải ngắn: ưu tiên 1 câu, chỉ dùng 2 câu khi thật sự cần; "
            "tránh câu dài lan man.\n"
            "- phần mô tả phải liền mạch như lời bình: có chuyển ý, có trọng tâm, "
            "tránh câu cụt/khô/kiểu liệt kê.\n"
            "- tránh các mở đầu vô hồn như: 'Trong ảnh có', 'Nhân vật đang', trừ "
            "khi không còn cách diễn đạt tự nhiên hơn.\n"
            "- không kết caption bằng dấu lửng kiểu ... hoặc … trừ khi chính lời thoại trong ảnh là như vậy.\n"
            "- needs_human_review=true khi chữ mờ/thiếu bằng chứng/chủ thể hành động không chắc.\n"
            "- Chỉ trả về JSON object nghiêm ngặt với đúng các key: "
            f"{json.dumps(VISION_SCHEMA_HINT, ensure_ascii=False)}"
        )
        if self.instruction_prompt:
            system = f"{self.instruction_prompt.strip()}\n{schema_guard}"
        else:
            system = f"{base_system}{schema_guard}"
        user_parts = [
            "Phân tích ảnh và chỉ trả về JSON hợp lệ.",
            "Nếu không chắc, giảm confidence và nêu rõ uncertainty_notes.",
            "Không được bịa dữ kiện ngoài ảnh + context được cung cấp.",
            "Ưu tiên chất lượng kể chuyện cho caption nhưng vẫn tuyệt đối trung thực với bằng chứng hình ảnh.",
            "Không dùng cụm meta 'nhân vật chính', 'nữ chính', 'nam chính' trong caption; có thể dùng 'main' khi hợp giọng review. Hạn chế từ 'gã'; dùng tên chắc chắn hoặc 'thanh niên'.",
            "Nếu chữ trên trang đã kể đủ: không ép thêm lớp mô tả reviewer — ưu tiên trích đúng thoại/hộp kể.",
            "BẮT BUỘC dùng context (session_window/chapter_rolling_summary/retrieved_docs) để nối mạch kể chuyện.",
            "Viết mô tả như người kể chuyện thật: trơn, có nhịp, không liệt kê máy móc.",
            "Giữ caption ngắn gọn: ưu tiên quanh 75 ký tự; 1 câu là tốt nhất, tối đa 2 câu rất ngắn.",
            "Nếu ý quá dài, tự bỏ ý phụ thay vì cắt lửng bằng dấu ba chấm.",
            "Nếu gặp chữ Trung trong thoại/narration, hãy dịch sang tiếng Việt đúng ngữ cảnh, thiên về sắc thái Hán-Việt, không pinyin.",
            "Nếu gặp chữ Anh trong thoại/narration, hãy dịch sang tiếng Việt tự nhiên và phù hợp ngữ cảnh truyện.",
        ]
        hint = _format_context_hint_for_prompt(payload.hint_text)
        if hint:
            user_parts.append("Context JSON (phải đọc kỹ trước khi viết):")
            user_parts.append(hint)
        user = "\n".join(user_parts).strip()
        body = {
            "model": self.model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": [{"type": "text", "text": user}, image_part]},
            ],
            "temperature": 0.45,
        }
        raw = self.client.post_json("/chat/completions", body)
        text = _first_content(raw)
        try:
            data = _parse_json_object_from_model_text(text)
        except Exception as e:
            raise AIProviderError(
                f"Vision JSON parse failed: {e}",
                error_code="invalid_json",
                retryable=False,
            )
        return data, AIResultMeta(
            provider=self.client.base_url,
            model=self.model,
            raw_response=raw,
            usage=_extract_usage(raw),
        )

    def extract_evidence(self, payload: VisionInput) -> tuple[EvidencePacket, AIResultMeta]:
        data, meta = self._request_vision_payload(payload)
        hint_packet: dict[str, Any] = {}
        try:
            hint_packet = json.loads(str(payload.hint_text or "") or "{}")
        except Exception:
            hint_packet = {}
        panel_id = str(hint_packet.get("frame_id") or "panel")
        return _build_evidence_packet(data, payload, panel_id), meta

    def extract_facts(self, payload: VisionInput) -> tuple[VisionOutput, AIResultMeta]:
        LOGGER.info(
            "vision_extract:start model=%s has_image_b64=%s has_image_url=%s",
            self.model,
            bool(payload.image_b64),
            bool(payload.image_url),
        )
        data, meta = self._request_vision_payload(payload)
        hint_packet: dict[str, Any] = {}
        try:
            hint_packet = json.loads(str(payload.hint_text or "") or "{}")
        except Exception:
            hint_packet = {}
        panel_id = str(hint_packet.get("frame_id") or "panel")
        evidence_packet = _build_evidence_packet(data, payload, panel_id)
        out = VisionOutput(
            characters=[str(x) for x in (data.get("characters") or [])],
            actions=[str(x) for x in (data.get("actions") or [])],
            scene=str(data.get("scene") or ""),
            ocr_text=str(data.get("ocr_text") or ""),
            speech_and_narration=str(
                data.get("speech_and_narration") or data.get("ocr_text") or ""
            ),
            detailed_scene_events=str(data.get("detailed_scene_events") or data.get("scene") or ""),
            caption=str(data.get("caption") or ""),
            reasoning_short=str(data.get("reasoning_short") or ""),
            needs_human_review=bool(data.get("needs_human_review", False)),
            emotion=str(data.get("emotion") or ""),
            objects=[str(x) for x in (data.get("objects") or [])],
            confidence=float(data.get("confidence") or 0.0),
            uncertainty_notes=str(data.get("uncertainty_notes") or ""),
            evidence_packet=evidence_packet,
        )
        LOGGER.info(
            "vision_extract:success model=%s text_blocks=%s speech_len=%s confidence=%.3f needs_review=%s",
            self.model,
            len(evidence_packet.text_blocks),
            len(out.speech_and_narration or ""),
            out.confidence,
            out.needs_human_review,
        )
        return out, meta
