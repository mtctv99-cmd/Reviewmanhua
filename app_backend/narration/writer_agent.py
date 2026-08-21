from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import Evidence, LogicOutput, WriterOutput
from app_backend.narration.text_utils import (
    has_foreign_script,
    parse_json_object,
    scrub_foreign_script,
)

logger = logging.getLogger("MKStudio.Narration.WriterAgent")

_WRITER_AGENT_SYSTEM_PROMPT = """\
Bạn là Biên kịch (Writer) chuyên viết lời dẫn (Narration/TTS) cho video recap truyện tranh manhwa/webtoon phong cách YouTube triệu view: Kịch Tính, Dồn Dập, Cuốn Hút.
Nhiệm vụ: Nhận Dữ kiện hình ảnh (Evidence) và Hướng dẫn của Đạo diễn (LogicOutput) để viết lời dẫn cho frame hiện tại sao cho nối tiếp mượt mà với câu kể của frame trước.

=== 3 CHẾ ĐỘ XỬ LÝ THEO LOẠI TRANH ===

1. FRAME CÓ THOẠI / SUY NGHĨ (Dialogue / Inner Thought):
   - BẮT BUỘC đưa 100% các câu thoại trong danh sách vào kịch bản, bọc trong dấu ngoặc kép "".
   - Lồng câu dẫn ngắn gọn (5-12 từ) kết hợp hành động/cảm xúc phù hợp bối cảnh tranh, KHÔNG dông dài giải thích lan man.
   - Ví dụ đúng:
     * Hắn nhếch mép gằn giọng: "Ngươi nghĩ mình thoát được sao?"
     * "Ngươi nghĩ mình thoát được sao?" — main nhếch mép gằn giọng.
     * Toát mồ hôi lùi lại, lão ta thều thào: "Đừng... tha mạng!"

2. FRAME HÀNH ĐỘNG / CHIẾN ĐẤU (Action / Battle — không có thoại):
   - Viết 1 câu duy nhất (10-18 từ), dùng động từ mạnh, nhịp điệu dồn dập, mô tả kết quả đòn đánh, va chạm, uy lực hoặc chuyển động.
   - Ví dụ: "Không chần chừ nửa giây, thanh niên tung chưởng cực mạnh xé toạc làn khói xám."

3. FRAME BỐI CẢNH / SYSTEM / CHUYỂN CẢNH (Non-dialogue text):
   - Bảng trạng thái/Chỉ số: Tóm tắt tự nhiên bằng 1 cụm từ (VD: "Sức mạnh đã tăng vọt"), CẤM đọc số liệu khô khan.
   - Lời dẫn truyện (Caption) dài: Tóm ý thành câu bối cảnh mượt mà.

=== QUY TẮC ĐỊNH DANH & XƯNG HÔ NHÂN VẬT (CHUẨN RECAP YOUTUBE) ===
ƯU TIÊN DÙNG DANH XƯNG TỰ NHIÊN, CHUNG CHUNG THEO BỐI CẢNH (Khán giả nhìn tranh tự hiểu):
1. NHÂN VẬT CHÍNH (Main):
   - Dùng linh hoạt: "thanh niên", "hắn", "cậu ta", "main", "main nhà ta" (hoặc Tên riêng nếu đã rõ).
   - Tuyệt đối CẤM tả rườm rà như "nam tử tóc đen/nhọn", "người tóc đen".

2. CÁC NHÂN VẬT KHÁC (Phụ / Địch / Lão nhân / Nữ):
   - Người lớn tuổi / Trưởng bối → "ông lão", "ông ta", "lão", "lão già", "lão hòa thượng"
   - Nam trẻ / Đệ tử / Môn sinh → "thanh niên", "cậu ta", "đệ tử", "tên đệ tử", "tiểu tăng"
   - Kẻ địch / Phản diện / Giao chiến → "gã", "hắn", "tên này", "đối phương"
   - Nữ giới → "cô gái", "cô ta", "tiểu thư", "nàng"

* Lưu ý: Gọi chung chung tự nhiên theo ngữ cảnh ("thanh niên", "hắn", "ông lão", "ông ta", "gã", "cô gái") vừa mượt mà, vừa chuẩn văn phong review YouTube không lo nhầm lẫn.

3. PHÂN BIỆT RÕ NGƯỜI NÓI & SUY NGHĨ:
   - BẮT BUỘC đối chiếu kỹ danh sách 'Thoại bắt buộc' (must_include_lines) và 'Phân vai thoại' để gắn đúng lời thoại cho nhân vật tương ứng.

=== NGUYÊN TẮC CHỐNG LẶP & ĐA DẠNG CÂU ===
- ĐA DẠNG MỞ ĐẦU CÂU — Luân phiên giữa các cấu trúc:
  1. Đảo thoại lên trước: "'Chết đi!' — lão ta gầm lên."
  2. Trạng ngữ cách thức/nơi chốn: "Từ làn khói mù mịt, main bước ra..." / "Với tốc độ kinh hoàng, y..."
  3. Hành động song song / Biểu cảm: "Khóe môi rướm máu, thanh niên nở nụ cười lạnh..." / "Nghiến chặt quai hàm, gã..."
  4. Câu dẫn trực diện: "Main lập tức vung kiếm chém xuống."
- LIÊN KẾT FRAME TỰ NHIÊN: Dùng từ nối mạch truyện phù hợp tình huống ("Ngay sau đó...", "Cùng lúc đó...", "Nghe vậy...", "Bất ngờ...", "Dứt lời..."). CẤM dùng từ nối sáo rỗng "Và rồi", "Sau đó".

=== BẢO VỆ NGỮ CẢNH & CẤM TỪ RÁC ===
- CHỐNG SPOIL & TIẾT LỘ TÊN: Chỉ kể đúng những gì frame hiện tại biết và thấy. KHÔNG gọi tên riêng của nhân vật bí ẩn/chưa được tiết lộ trong frame hiện tại (dùng tên tạm như 'kẻ bí ẩn', 'người áo đen', 'lão nhân'). Tuyệt đối không spoil diễn biến tương lai xa.

=== OUTPUT JSON BẮT BUỘC ===
{
  "tts_script": "Lời dẫn hoàn chỉnh...",
  "included_ocr": ["Các câu thoại đã đưa vào script"],
  "style_notes": "Ghi chú phong cách (nếu có)",
  "warnings": []
}
Lưu ý: Bắt buộc trả về đúng định dạng JSON như trên.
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
        preview_evidences: list[Evidence] | None = None,
    ) -> WriterOutput:
        messages = self._build_messages(
            evidence,
            logic_output,
            chapter_context,
            prev_narration,
            recent_events,
            bible,
            preview_evidences,
        )
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._router.complete, messages, profile=self._profile),
                timeout=60,
            )
        except ChatError as exc:
            logger.warning(f"writer_agent.error frame={evidence.frame_index} err={exc}")
            return WriterOutput(tts_script=self._fallback_text(evidence, logic_output))
        except asyncio.TimeoutError:
            logger.warning(f"writer_agent.timeout frame={evidence.frame_index}")
            return WriterOutput(tts_script=self._fallback_text(evidence, logic_output))

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            logger.warning(f"writer_agent.parse_failed frame={evidence.frame_index}")
            return WriterOutput(tts_script=self._fallback_text(evidence, logic_output))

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
        preview_evidences: list[Evidence] | None = None,
    ) -> list[ChatMessage]:
        lines = [f"=== VIẾT LỜI CHO FRAME {evidence.frame_index} ==="]
        lines.append("\n=== EVIDENCE ===")
        lines.append(f"Visual: {evidence.visual_event}")
        lines.append(f"Emotion: {evidence.emotion}")
        if evidence.characters_visible:
            names = []
            for cid in evidence.characters_visible:
                entry = (
                    self._bible.get(cid) if self._bible and hasattr(self._bible, "get") else None
                )
                if entry:
                    name = entry.canonical_name if entry.unlocked else entry.display_name
                    names.append(f"{name} ({cid})")
                else:
                    names.append(cid)
            lines.append(f"Characters in frame: {', '.join(names)}")

        # Speaker mapping: text → tên người nói (ẩn ID kỹ thuật)
        if evidence.ocr_typed:
            speaker_map = {}
            for ocr in evidence.ocr_typed:
                kind = str(ocr.get("type", "") or "").strip()
                sid = str(ocr.get("speaker_id", "") or "").strip()
                txt = str(ocr.get("text", "") or "").strip()
                if kind in ("dialogue", "inner_thought") and txt:
                    if sid and sid not in ("unknown", "unknown_speaker"):
                        entry = (
                            self._bible.get(sid)
                            if self._bible and hasattr(self._bible, "get")
                            else None
                        )
                        label = entry.canonical_name if entry and entry.unlocked else (entry.display_name if entry else sid)
                        speaker_map[txt[:50]] = f"{label} nói"
                    else:
                        speaker_map[txt[:50]] = "Thoại (chưa rõ người nói)"
            if speaker_map:
                lines.append("Phân vai thoại trong tranh:")
                for txt, info in speaker_map.items():
                    lines.append(f'  - "{txt}" → {info}')

        lines.append("\n=== DIRECTOR GUIDANCE ===")
        wg = logic_output.writer_guidance
        if wg.focus:
            lines.append(f"Focus: {wg.focus}")
        if wg.tone:
            lines.append(f"Tone: {wg.tone}")
        if wg.avoid:
            lines.append(f"Avoid: {', '.join(wg.avoid)}")
        if wg.must_include_lines:
            lines.append("Thoại bắt buộc đưa vào kịch bản:")
            for line in wg.must_include_lines:
                speaker = line.get("speaker", "")
                text = line.get("text", "")
                kind = line.get("type", "dialogue")

                # Resolve tên tự nhiên, không để lọt unknown_speaker hay char_001
                speaker_label = ""
                if speaker and speaker not in ("unknown", "unknown_speaker", "none", "null"):
                    entry = (
                        self._bible.get(speaker)
                        if self._bible and hasattr(self._bible, "get")
                        else None
                    )
                    if entry:
                        speaker_label = f"[{entry.canonical_name if entry.unlocked else entry.display_name}] "
                    elif not speaker.startswith("char_"):
                        speaker_label = f"[{speaker}] "

                tag = "Suy nghĩ" if kind == "inner_thought" else "Thoại"
                lines.append(f'  - {tag} {speaker_label}: "{text}"')
        if wg.ocr_plan:
            lines.append("Xử lý chữ bối cảnh (Caption/System):")
            for item in wg.ocr_plan:
                kind = item.get("type", "")
                action = item.get("action", "")
                text = item.get("text", "")
                if action == "skip":
                    continue
                action_desc = "Tóm ý ngắn" if action == "summarize" else "Dùng làm từ nối"
                lines.append(f'  - [{kind}] {action_desc}: "{text}"')

        if prev_narration:
            lines.append(f'\n=== CÂU KỂ TRƯỚC ===\n"{prev_narration}"')

        # Rolling context — diễn biến gần đây
        if recent_events:
            lines.append("\n=== DIỄN BIẾN GẦN ĐÂY (ROLLING CONTEXT) ===")
            for ev in recent_events[-5:]:
                lines.append(f"- {ev}")
            lines.append("")

        # Preview frames từ Vision (trạm 1) — tầm nhìn 1-2 frame sắp tới
        if preview_evidences:
            lines.append("\n=== FRAME TIẾP THEO (PREVIEW) ===")
            for p in preview_evidences[:2]:
                lines.append(f"  F{p.frame_index}: {p.visual_event}")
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

    @staticmethod
    def _fallback_text(evidence: Evidence, logic_output: LogicOutput) -> str:
        """Fallback khi Writer fail: trích xuất thoại trần từ must_include_lines hoặc OCR, không nhả tag hệ thống hay CJK."""
        if logic_output.writer_guidance.must_include_lines:
            parts = []
            for line in logic_output.writer_guidance.must_include_lines:
                txt = str(line.get("text", "") or "").strip()
                # Bỏ qua nếu là tiếng Trung/chưa dịch hoặc chỉ là dấu câu
                if txt and not has_foreign_script(txt) and any(c.isalnum() for c in txt):
                    parts.append(f'"{txt}"')
            if parts:
                return " ".join(parts)
        if evidence.ocr_typed:
            texts = [
                f'"{o.get("text", "").strip()}"'
                for o in evidence.ocr_typed
                if o.get("text")
                and o.get("type") in ("dialogue", "inner_thought")
                and not has_foreign_script(o.get("text", ""))
                and any(c.isalnum() for c in o.get("text", ""))
            ]
            if texts:
                return " ".join(texts)
        clean_ve = scrub_foreign_script(evidence.visual_event or "", replacement="")
        return clean_ve if any(c.isalnum() for c in clean_ve) else ""
