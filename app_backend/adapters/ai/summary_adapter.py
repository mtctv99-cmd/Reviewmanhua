"""Summary model adapter — composes TTS-ready narration from vision output."""

from __future__ import annotations

import json
import logging
from typing import Any

from app_backend.core.ports.ai_models import (
    CaptionPacket,
    SummaryInput,
    SummaryOutput,
)
from app_backend.core.ports.ai_ports import (
    AIProviderError,
    AIResultMeta,
    SummaryModelPort,
)

from ._parsers import SUMMARY_SCHEMA_HINT
from ._utils import (
    _compose_scaffold_caption,
    _compose_tts_caption,
    _ensure_natural_lead,
    _format_context_hint_for_prompt,
    _json_ready,
    _normalize_intermediate_scaffold,
    _normalize_spaces,
)
from .client import (
    OpenAICompatibleClient,
    _extract_usage,
    _first_content,
    _parse_json_object_from_model_text,
)

LOGGER = logging.getLogger("MKStudio.SummaryAdapter")


class OpenAICompatibleSummaryAdapter(SummaryModelPort):
    def __init__(self, client: OpenAICompatibleClient, model: str, instruction_prompt: str = ""):
        self.client = client
        self.model = model
        self.instruction_prompt = (instruction_prompt or "").strip()

    def summarize(self, payload: SummaryInput) -> tuple[SummaryOutput, AIResultMeta]:
        LOGGER.info(
            "summary_summarize:start model=%s session_window=%s retrieved_docs=%s has_evidence=%s",
            self.model,
            len(payload.session_window or []),
            len(payload.retrieved_docs or []),
            payload.evidence_packet is not None,
        )
        system = (
            "Bạn là biên tập viên tường thuật truyện tranh cho TTS tiếng Việt. "
            "Chỉ dùng dữ kiện được cung cấp, không bịa, không suy diễn quá dữ kiện. "
            "BẮT BUỘC viết liền mạch theo dòng diễn biến khi có phần mô tả; ưu tiên từ nối tự "
            "nhiên (ví dụ: Ngay sau đó, Cùng lúc đó). "
            "Khi dùng speech_and_narration (văn bản trích từ ảnh), phải giữ nguyên "
            "đúng chuỗi đã được vision trả ra; nếu vision đã dịch sang tiếng Việt thì "
            "không được tự dịch lại hay sửa nghĩa. "
            "Chỉ giữ thoại bong bóng hoặc dẫn truyện; loại bỏ logo, watermark, tên "
            "thương hiệu, chữ trang trí. "
            "**Không phải lúc nào cũng cần lớp mô tả riêng:** nếu speech_and_narration đã đủ hay và đủ nhịp, "
            "caption có thể chỉ là phần trích (hoặc mô tả cực ngắn + trích); không bịa thêm đoạn reviewer dài. "
            "Format linh hoạt: hoặc <mô tả ngắn>. <văn bản trích xuất>, hoặc chỉ <văn bản trích> khi không cần mô tả. "
            "Toàn bộ caption ưu tiên quanh 75 ký tự. "
            "Không dùng cụm meta 'nhân vật chính', 'nữ chính', 'nam chính' trong caption; có thể dùng 'main' khi hợp giọng review. Hạn chế từ 'gã'; nếu không chắc thì dùng 'thanh niên'."
            "Phần <mô tả> (nếu có) tối đa 2 câu, không liệt kê khô, đọc mượt cho TTS. "
            "Nếu không có speech_and_narration thì caption chỉ gồm phần <mô tả>. "
            "Phần trích (nếu có) giữ nguyên chuỗi speech_and_narration đã được chuẩn hóa ở bước vision. "
            "Đồng thời phải tự rút ra một scaffold trung gian kiểu cũ: "
            "speaker_anchor = cách gọi ổn định nhất cho khung hiện tại; "
            "continuity_line = nhịp nối ngắn với khung trước khi thực sự cần; "
            "core_message_vi = 1 lõi nghĩa duy nhất, ngắn, sạch, tối đa khoảng 18 từ; "
            "speech_type = quote/thought/reaction/silence. "
            "Nếu context đã biết tên nhân vật, không hạ xuống các cách gọi mơ hồ như hắn/cô ta/người kia. "
            "carry_name_next phải giữ tên/nhãn ổn định nhất để dùng cho khung sau. "
            "Loại bỏ filler/từ rác như hihi, haha, hehe, ừm, hưm, a..., ah.... "
            "Nếu dài, tự bỏ ý phụ thay vì cắt lửng; không kết bằng ... hoặc …. "
            "Trả về JSON object nghiêm ngặt với đúng các key: "
            f"{json.dumps(SUMMARY_SCHEMA_HINT, ensure_ascii=False)}"
        )
        if self.instruction_prompt:
            system = f"{system}\n\nProject-specific instruction:\n{self.instruction_prompt}"
        user = {
            "vision_json": {
                "characters": payload.vision.characters,
                "actions": payload.vision.actions,
                "scene": payload.vision.scene,
                "ocr_text": payload.vision.ocr_text,
                "speech_and_narration": payload.vision.speech_and_narration,
                "detailed_scene_events": payload.vision.detailed_scene_events,
                "emotion": payload.vision.emotion,
                "objects": payload.vision.objects,
                "confidence": payload.vision.confidence,
                "uncertainty_notes": payload.vision.uncertainty_notes,
            },
            "session_window": payload.session_window,
            "chapter_rolling_summary": payload.chapter_rolling_summary,
            "retrieved_docs": payload.retrieved_docs,
            "evidence_packet": _json_ready(payload.evidence_packet),
            "context_packet": _json_ready(payload.context_packet),
            "requirements": [
                "Caption phải bám sát context truyện và dữ kiện ảnh.",
                "Trả thêm speaker_anchor / continuity_line / core_message_vi / speech_type để giữ continuity ổn định.",
                "Nếu speech_and_narration đã đủ: không ép thêm đoạn mô tả reviewer — có thể chỉ trích.",
                "Nếu context đã biết tên nhân vật: giữ nguyên ở speaker_anchor/carry_name_next; không đổi thành cách gọi mơ hồ.",
                "Phần mô tả (khi có) phải liền mạch với mạch truyện gần nhất (session_window/chapter summary/retrieved docs).",
                "Ưu tiên dùng speech_and_narration nguyên văn làm phần trích dẫn văn bản trong ảnh.",
                "Chỉ giữ thoại bong bóng hoặc dẫn truyện; không lấy logo/watermark/tên thương hiệu.",
                "continuity_line chỉ dùng khi thật sự giúp nối cảnh; nếu không cần thì để rỗng.",
                "carry_name_next phải là cách gọi ổn định nhất cho frame kế tiếp.",
                "Loại bỏ filler/từ rác kiểu hihi, haha, hehe, ừm, hưm, a..., ah....",
                "Phần mô tả cảnh (nếu cần) viết tiếng Việt tự nhiên, tối đa 2 câu.",
                "Toàn bộ caption ưu tiên quanh 75 ký tự.",
                "Nếu speech_and_narration rỗng thì chỉ trả phần mô tả, không được bịa phần trích dẫn.",
                "Caption cuối: hoặc <mô tả>. <trích>, hoặc chỉ <trích> khi mô tả không cần thiết.",
                "Nếu dài, tự bỏ ý phụ; không cắt lửng bằng ... hoặc ….",
                "Đặt needs_human_review=true khi bằng chứng yếu hoặc mơ hồ.",
            ],
        }
        body = {
            "model": self.model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            ],
            "temperature": 0.2,
        }
        raw = self.client.post_json("/chat/completions", body)
        text = _first_content(raw)
        try:
            data = _parse_json_object_from_model_text(text)
        except Exception as e:
            raise AIProviderError(
                f"Summary JSON parse failed: {e}",
                error_code="invalid_json",
                retryable=False,
            )
        model_caption = str(data.get("caption") or "").strip()
        extracted_text = str(payload.vision.speech_and_narration or payload.vision.ocr_text or "").strip()
        description_text = (
            model_caption
            or str(payload.vision.detailed_scene_events or payload.vision.scene or "").strip()
        )
        normalized_model = _normalize_spaces(model_caption)
        normalized_extracted = _normalize_spaces(extracted_text)
        if normalized_model and normalized_extracted:
            pos = normalized_model.find(normalized_extracted)
            if pos >= 0:
                description_text = normalized_model[:pos].strip(" .")
        description_text = _ensure_natural_lead(
            description_text,
            has_previous_context=bool(payload.session_window),
        )
        intermediate_scaffold = _normalize_intermediate_scaffold(payload, data)
        final_caption = (
            _compose_scaffold_caption(
                scaffold=intermediate_scaffold,
                description_text=description_text,
                extracted_text=extracted_text,
                has_previous_context=bool(payload.session_window),
            )
            or _compose_tts_caption(description_text, extracted_text)
        )
        resolved_refs: list[str] = []
        if payload.context_packet is not None:
            resolved_refs = [
                str(item.preferred_ref or "").strip()
                for item in payload.context_packet.resolved_entities
                if str(item.preferred_ref or "").strip()
            ]
        out = SummaryOutput(
            caption=final_caption or model_caption,
            reasoning_short=str(data.get("reasoning_short") or ""),
            needs_human_review=bool(data.get("needs_human_review", False)),
            caption_packet=CaptionPacket(
                panel_id=(
                    (payload.context_packet.panel_id if payload.context_packet else "")
                    or (payload.evidence_packet.panel_id if payload.evidence_packet else "")
                    or "panel"
                ),
                caption=final_caption or model_caption,
                description_part=description_text,
                quoted_part=extracted_text,
                references_used=resolved_refs,
                metadata={"intermediate_scaffold": intermediate_scaffold},
            ),
        )
        LOGGER.info(
            "summary_summarize:success model=%s caption_len=%s needs_review=%s quoted_len=%s",
            self.model,
            len(out.caption or ""),
            out.needs_human_review,
            len(extracted_text),
        )
        return out, AIResultMeta(
            provider=self.client.base_url,
            model=self.model,
            raw_response=raw,
            usage=_extract_usage(raw),
        )
