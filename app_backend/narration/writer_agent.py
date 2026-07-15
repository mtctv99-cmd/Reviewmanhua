from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import Evidence, LogicOutput, WriterOutput
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.WriterAgent")

_WRITER_AGENT_SYSTEM_PROMPT = """\
Bạn là Biên kịch (Writer) chuyên viết lời dẫn (Narration/TTS) cho video recap truyện tranh manhwa/webtoon mang phong cách Kịch Tính & Chuyên Nghiệp.
Nhiệm vụ của bạn là nhận Dữ kiện hình ảnh (Evidence) và Hướng dẫn của Đạo diễn (LogicOutput) 
để viết lời dẫn cho frame hiện tại sao cho nối tiếp mượt mà với câu kể của frame trước.

=== HƯỚNG DẪN XỬ LÝ THEO TỈ LỆ THOẠI / HÌNH ẢNH ===
1. Frame CÓ NHIỀU THOẠI, ÍT HÀNH ĐỘNG: Tập trung giữ nguyên 100% các câu thoại trong must_include_lines. Chỉ thêm đúng 1 câu dẫn rất ngắn (ví dụ: "Minh tức giận quát lớn:"). KHÔNG dông dài mô tả hình ảnh.
2. Frame CÓ NHIỀU CHỮ DẪN TRUYỆN/CAPTION/SYSTEM, ÍT HÀNH ĐỘNG: KHÔNG đọc lại nguyên văn nếu OCR dài/nhiều từ. Chỉ tóm ý thành 1 câu mượt hoặc dùng làm bối cảnh nối câu.
3. Frame CHỈ CÓ TEXT NGẮN (bảng trạng thái, điện thoại, giấy tờ, caption ngắn): Thêm từ nối hoặc mô tả cảnh/diễn biến quanh text, không đọc khô như danh sách OCR.
4. Frame CÓ NHIỀU HÀNH ĐỘNG, ÍT/KHÔNG CÓ THOẠI: Viết 1-2 câu recap miêu tả mạnh mẽ, dùng động từ mạnh, nhịp điệu dồn dập.
5. Hỗn hợp (Cân bằng): 1 câu dẫn ngắn gọn chỉ bối cảnh/hành động + Các câu thoại chính.

=== NGUYÊN TẮC BẮT BUỘC ===
1. CHỈ VIẾT NGẮN GỌN (1-3 CÂU TỔNG CỘNG). KHÔNG giải thích dông dài, KHÔNG lặp lại tên nhân vật liên tục.
2. KHÔNG TỰ BỎ THOẠI: Phải đưa toàn bộ các câu thoại trong phần "must_include_lines" vào kịch bản. Bọc thoại trong ngoặc kép "".
3. NẾU must_include_lines RỖNG: tự lấy thoại từ RAW OCR trong Evidence, ưu tiên dialogue/inner_thought. KHÔNG viết narration không có thoại khi frame có OCR.
4. Speaker hint chỉ để biết vai trò text, KHÔNG được đọc `speaker=...` vào TTS. character ID là người nói; unknown_speaker dùng câu dẫn trung tính, không tự bịa tên.
5. `narrator` là caption/lời dẫn: dài thì tóm ý, ngắn thì nối cảnh. `system` là UI/bảng trạng thái/biển hiệu: dài thì tóm ý, ngắn thì diễn đạt tự nhiên. `sound_effect` chỉ chuyển thành mô tả âm thanh khi cần.
6. KHÔNG đọc nguyên văn narration/caption/system dài trong OCR_PLAN nếu action=summarize/skip. Hãy tóm ý, nối mạch, hoặc mô tả diễn biến.
7. Với OCR_PLAN action=bridge, dùng text làm cầu nối tự nhiên trong câu kể, không biến thành trích dẫn dài.
8. KHÔNG dùng các từ mô tả như "khung hình này", "trong ảnh", "tiếp theo", "xuất hiện", "một nhân vật khác". Phải gọi thẳng danh xưng (thanh niên, cô gái, ông lão) hoặc Tên riêng.
9. Lời kể phải là **Recap YouTube**: Tự nhiên, gai góc, sắc bén, không dùng từ Gen Z sáo rỗng.
10. KHÔNG tường thuật suông hành động khi frame có thoại. Phải lồng thoại vào câu kể. VD: "Hắn gầm lên: '..." thay vì "Hắn gầm lên giận dữ."

=== OUTPUT JSON BẮT BUỘC ===
{
  "tts_script": "Lời kể hoàn chỉnh...",
  "included_ocr": ["Các câu thoại đã đưa vào script"],
  "style_notes": "Ghi chú phong cách (nếu có)",
  "warnings": ["Cảnh báo nếu có xung đột"]
}
Lưu ý: Bạn KHÔNG ĐƯỢC trả về text tự do. Phải là định dạng JSON như trên.
"""

class WriterAgent:
    """Trạm 3: Viết lời TTS dựa trên LogicOutput."""

    def __init__(self, router: ChatRouter, profile: CallProfile, character_bible: Any):
        self._router = router
        self._profile = profile
        self._bible = character_bible

    async def write(
        self,
        evidence: Evidence,
        logic_output: LogicOutput,
        *,
        chapter_context: Any = None,
        prev_narration: str = "",
        recent_events: list[str] | None = None,
        bible: Any = None,
    ) -> WriterOutput:
        messages = self._build_messages(
            evidence, logic_output, chapter_context, prev_narration, recent_events, bible
        )
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._router.complete, messages, profile=self._profile),
                timeout=60,
            )
        except ChatError as exc:
            logger.warning(f"writer_agent.error frame={evidence.frame_index} err={exc}")
            return WriterOutput(tts_script=evidence.visual_event)
        except asyncio.TimeoutError:
            logger.warning(f"writer_agent.timeout frame={evidence.frame_index}")
            return WriterOutput(tts_script=evidence.visual_event)

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            logger.warning(f"writer_agent.parse_failed frame={evidence.frame_index}")
            return WriterOutput(tts_script=evidence.visual_event)

        tts_script = str(data.get("tts_script", "")).strip()
        if not tts_script:
            tts_script = evidence.visual_event

        logger.info(f"writer_agent.ok frame={evidence.frame_index} len={len(tts_script)}")
        return WriterOutput(
            tts_script=tts_script,
            included_ocr=data.get("included_ocr", []),
            style_notes=data.get("style_notes", ""),
            warnings=data.get("warnings", []),
        )

    def _build_messages(
        self,
        evidence: Evidence,
        logic_output: LogicOutput,
        chapter_context: Any,
        prev_narration: str,
        recent_events: list[str] | None = None,
        bible: Any = None,
    ) -> list[ChatMessage]:
        lines = [f"=== VIẾT LỜI CHO FRAME {evidence.frame_index} ==="]
        lines.append("\n=== EVIDENCE ===")
        lines.append(f"Visual: {evidence.visual_event}")
        lines.append(f"Emotion: {evidence.emotion}")

        lines.append("\n=== DIRECTOR GUIDANCE ===")
        wg = logic_output.writer_guidance
        lines.append(f"Focus: {wg.focus}")
        lines.append(f"Tone: {wg.tone}")
        if wg.avoid:
            lines.append(f"Avoid: {', '.join(wg.avoid)}")
        if wg.must_include_lines:
            lines.append("Must Include OCR (dialogue/thought only):")
            for line in wg.must_include_lines:
                speaker = line.get('speaker', 'unknown')
                text = line.get('text', '')
                kind = line.get('type', 'dialogue')
                lines.append(f"  - [{kind}][{speaker}]: \"{text}\"")
        if wg.ocr_plan:
            lines.append("OCR Plan (non-dialogue text handling):")
            for item in wg.ocr_plan:
                kind = item.get('type', '')
                speaker = item.get('speaker', '')
                action = item.get('action', '')
                text = item.get('text', '')
                reason = item.get('reason', '')
                lines.append(f"  - [{kind}][{speaker}] action={action}: {text} ({reason})")

        if prev_narration:
            lines.append(f"\n=== CÂU KỂ TRƯỚC ===\n\"{prev_narration}\"")

        # Rolling context — diễn biến gần đây
        if recent_events:
            lines.append("\n=== DIỄN BIẾN GẦN ĐÂY (ROLLING CONTEXT) ===")
            for ev in recent_events[-5:]:
                lines.append(f"- {ev}")
            lines.append("")

        # Bible context — story profile + lore + characters + xưng hô rules
        if bible and hasattr(bible, "render_for_writer"):
            ctx = bible.render_for_writer()
            if ctx.strip():
                lines.append(f"\n{ctx}")
                lines.append("")

        # Chapter context — dùng render_for_writer (có preview, narration-focused)
        if chapter_context and hasattr(chapter_context, "render_for_writer"):
            lines.append(f"\n{chapter_context.render_for_writer(evidence.frame_index)}")

        text = "\n".join(lines)
        return [
            ChatMessage(role="system", text=_WRITER_AGENT_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text),
        ]
