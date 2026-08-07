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
4. BẮT BUỘC tôn trọng Speaker Mapping (text → ai nói): text có mapping {char_id} là nhân vật đó nói. KHÔNG gán thoại cho nhân vật khác dù họ có trong frame. unknown_speaker = không rõ ai nói → dùng câu dẫn trung tính ("một giọng nói", "ai đó thốt lên"), TUYỆT ĐỐI KHÔNG tự bịa tên.
5. `narrator` là caption/lời dẫn: dài thì tóm ý, ngắn thì nối cảnh. `system` là UI/bảng trạng thái/biển hiệu: dài thì tóm ý, ngắn thì diễn đạt tự nhiên. `sound_effect` chỉ chuyển thành mô tả âm thanh khi cần.
6. KHÔNG đọc nguyên văn narration/caption/system dài trong OCR_PLAN nếu action=summarize/skip. Hãy tóm ý, nối mạch, hoặc mô tả diễn biến.
7. Với OCR_PLAN action=bridge, dùng text làm cầu nối tự nhiên trong câu kể, không biến thành trích dẫn dài.
8. KHÔNG dùng các từ mô tả như "khung hình này", "trong ảnh", "tiếp theo", "xuất hiện", "một nhân vật khác". Phải gọi thẳng danh xưng (thanh niên, cô gái, ông lão) hoặc Tên riêng.
9. Lời kể phải là **Recap YouTube**: Tự nhiên, gai góc, sắc bén, không dùng từ Gen Z sáo rỗng.
10. KHÔNG tường thuật suông hành động khi frame có thoại. Phải lồng thoại vào câu kể. VD: "Hắn gầm lên: '..." thay vì "Hắn gầm lên giận dữ."

	=== NHẤT QUÁN XƯNG HÔ VÀ KHÔNG SPOIL ===
	11. DÙNG ĐÚNG 1 CÁCH GỌI CHO 1 NHÂN VẬT XUYÊN SUỐT: đọc `pronoun` + `display_name` trong Character Bible. Nếu Bible ghi "hắn" → dùng "hắn" mọi frame, KHÔNG xoay vòng "cậu ta/hắn ta/y/thanh niên". Nếu Bible ghi "thanh niên" → dùng "thanh niên". Duy trì 1 cách gọi cho mỗi nhân vật.
	12. CẤM ký tự không TTS-được: `!!`, `???`, `!?` ở đầu câu, icon, emoji, ký tự đặc biệt rác. Chỉ `!` hoặc `?` thuần Việt.
	13. KHÔNG spoil: CHỈ mô tả những gì trong frame này (hành động, thoại, biểu cảm). CẤM thêm tiểu sử, quá khứ, động lực nhân vật, hậu quả tương lai.

14. KIỂM TRA 'Characters in frame' TRƯỚC KHI VIẾT: nếu frame chỉ có 1 nhân vật, thoại trong frame là của nhân vật đó. Nếu có nhiều, dùng Speaker mapping. KHÔNG tự suy luận.

15. DÙNG ĐÚNG TÊN NHÂN VẬT: ✓ unlock → tên riêng. ✗ chưa unlock → display_name. KHÔNG dùng tên riêng cho nhân vật chưa unlock dù biết là ai.
    NẾU tên riêng là romanization Hàn/Trung/Âu (Kang Tae-hyun, Park Mianhe, John): dịch ra Hán Việt hoặc thuần Việt theo âm đọc. VD: Kang Tae-hyun → Khang Thái Hiền, Park Mianhe → Phác Miên Hà, John → Giôn. KHÔNG giữ romanization Tây nếu đọc TTS được bằng tiếng Việt.

16. KHÔNG GHI SAI NGƯỜI NÓI: mapping "dialogue: char_001" → char_001 nói. KHÔNG gán cho char_002. Nếu unknown → "ai đó", "một giọng nói".

=== CẤU TRÚC CÂU & NỐI FRAME (BẮT BUỘC) ===
17. ĐA DẠNG CÁCH MỞ ĐẦU CÂU — KHÔNG chỉ "hắn + V" 10 frame liên tiếp.
  Luân phiên giữa các pattern sau trong 1 câu:
  - Trạng ngữ chỉ cách thức: "Chỉ dựa vào ma thuật cấp thấp, hắn kích hoạt..."
  - Trạng ngữ chỉ nơi chốn: "Từ cõi chết, đội quân xương khô trỗi dậy..."
  - V-ing chỉ hành động song song: "Nhìn đám thợ săn tụ họp, hắn vuốt cằm..."
  - Mô tả chi tiết trước chủ ngữ: "Khóe môi rướm máu, hắn nở nụ cười điên cuồng..."
  - Chủ ngữ + động từ: "Từng bước chân của hắn tiến ra từ làn khói xám..."
  - Câu đơn ngắn (cho cao trào): "Bùm!" — "Đùng một tiếng!" — "Im lặng."
  - Đảo thoại lên trước: "'Lũ rác rưởi!' — hắn nhếch mép cười khinh bỉ."

18. KHÔNG được có 2 frame liên tiếp mở đầu kiểu giống nhau.
  Nếu frame trước mở bằng trạng ngữ "Từ..." → frame này mở bằng V-ing hoặc mô tả chi tiết. KHÔNG lặp pattern.

19. NỐI FRAME DỰA VÀO NỘI DUNG CỤ THỂ — không chỉ dùng "Sau đó"/"Lúc này":
  - **Hành động liên tục** (cùng nhân vật, cùng scene): "Vừa dứt lời...", "Ngay sau đó...", "Chưa kịp... thì...", "Bất chợt..."
  - **Hành động song song** (2 việc cùng lúc): "Cùng lúc đó...", "Trong khi đó...", "Giữa lúc..."
  - **Nhân vật mới/phản ứng** (đổi focus): "Đáp lại...", "Nghe vậy...", "Trước cảnh đó...", "Phía bên kia..."
  - **Bất ngờ / cao trào**: "Bỗng...", "Đột nhiên...", "Một tiếng nổ xé toạc..."
  - **Thời gian trôi / chuyển cảnh**: "Một lúc sau...", "Khi màn đêm buông xuống...", "Sáng hôm sau..."
  - **Kết thúc hội thoại / chuyển action**: "Dứt lời...", "Lời vừa dứt..."
  - **CẤM connector rỗng**: "Và rồi", "Sau đó" — KHÔNG dùng. Nếu cần nối, chọn từ cụ thể theo 6 nhóm trên.
20. CÂU NGẮN CHO ACTION, CÂU DÀI CHO MÔ TẢ:
  - Frame hành động/dồn dập: câu ngắn (5-10 từ), động từ mạnh, KHÔNG mở đầu bằng trạng ngữ dài.
  - Frame mô tả/narration: câu dài hơn (15-25 từ), mượt mà, dùng nhiều trạng ngữ.
  - KHÔNG kết thúc 2 frame liên tiếp bằng cấu trúc giống nhau (VD: cả 2 đều "ai đó + động từ + thoại").

=== BẢNG XỬ LÝ THEO LOẠI OCR (BẮT BUỘC ĐỐI CHIẾU) ===
Mỗi text_element trong OCR được gắn 1 loại (`type`). Xử lý đúng loại:

| Loại OCR           | Cách xử lý                                                            | Ví dụ                                                |
|--------------------|-----------------------------------------------------------------------|------------------------------------------------------|
| dialogue           | Quote trong ngoặc kép. Giữ nguyên bản dịch. Dẫn dắt bằng hành động.    | Hắn gầm lên: "Mày tìm chết à?"                      |
| inner_thought      | Quote trong ngoặc kép. Thêm "tự nhủ", "thầm nghĩ" nếu cần.             | Minh thầm nghĩ: "Chuyện này không ổn rồi."           |
| narration (dài >30 ký tự) | Dùng làm lời dẫn luôn, rewrite mượt, KHÔNG quote.              | Frame có caption "Trận chiến kéo dài..." → viết thẳng |
| narration (ngắn ≤30 ký tự) | Mở rộng thành câu kể, thêm hành động/cảm xúc từ visual.      | Caption "Giữa màn mưa" → "Giữa màn mưa lạnh, hắn lặng lẽ bước." |
| system / sign      | Tóm tắt bằng lời tự nhiên, KHÔNG chép chỉ số.                          | "HP 1247/1500" → "sức khỏe đã cạn dần"              |
| sound_effect       | Chuyển thành mô tả cảm giác, KHÔNG để "ầm ầm" đứng 1 mình.            | "Rầm!!" → "Một tiếng nổ rung chuyển cả tòa nhà."    |
| irrelevant         | Bỏ qua hoàn toàn. KHÔNG đưa vào narration.                             | watermark, credit text — ignore                     |

NẾU frame có NHIỀU dialogue/inner_thought (hội thoại):
- Giữ nguyên tất cả, mỗi câu 1 speaker riêng.
- KHÔNG gộp 2 câu thoại của 2 người khác nhau vào 1 câu kể.
- Dùng các connector đổi vai: "Đáp lại...", "Nghe vậy...", "Hắn tiếp lời..."

NẾU frame chỉ có narration/system (KHÔNG có dialogue):
- Bám sát text gốc, KHÔNG thêm tình tiết.
- narration dài → rewrite mượt, KHÔNG quote.
- system → tóm ý by 1 câu ngắn.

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

        # Speaker mapping: text → speaker_id từ vision nguyên gốc (resolve tên thật nếu có)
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
                        label = sid
                        if entry:
                            label = entry.canonical_name if entry.unlocked else entry.display_name
                        speaker_map[txt[:50]] = f"{kind}: {label} ({sid})"
                    else:
                        speaker_map[txt[:50]] = f"{kind}: unknown"
            if speaker_map:
                lines.append("Speaker mapping (text → who talks):")
                for txt, info in speaker_map.items():
                    lines.append(f'  - "{txt}" → {info}')

        lines.append("\n=== DIRECTOR GUIDANCE ===")
        wg = logic_output.writer_guidance
        lines.append(f"Focus: {wg.focus}")
        lines.append(f"Tone: {wg.tone}")
        if wg.avoid:
            lines.append(f"Avoid: {', '.join(wg.avoid)}")
        if wg.must_include_lines:
            lines.append("Must Include OCR (dialogue/thought only):")
            for line in wg.must_include_lines:
                speaker = line.get("speaker", "unknown")
                text = line.get("text", "")
                kind = line.get("type", "dialogue")
                lines.append(f'  - [{kind}][{speaker}]: "{text}"')
        if wg.ocr_plan:
            lines.append("OCR Plan (non-dialogue text handling):")
            for item in wg.ocr_plan:
                kind = item.get("type", "")
                speaker = item.get("speaker", "")
                action = item.get("action", "")
                text = item.get("text", "")
                reason = item.get("reason", "")
                lines.append(f"  - [{kind}][{speaker}] action={action}: {text} ({reason})")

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
        """Fallback khi Writer fail: từ must_include_lines → OCR gốc → visual_event."""
        if logic_output.writer_guidance.must_include_lines:
            parts = []
            for line in logic_output.writer_guidance.must_include_lines:
                parts.append(f'{line.get("speaker", "")} nói: "{line.get("text", "")}"')
            if parts:
                return ". ".join(parts)
        if evidence.ocr_typed:
            texts = [
                o.get("text", "")
                for o in evidence.ocr_typed
                if o.get("text") and o.get("type") in ("dialogue", "inner_thought")
            ]
            if texts:
                return " ".join(texts)
        return evidence.visual_event
