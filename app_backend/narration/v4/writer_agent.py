from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import FrameRef
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.V4.Writer")

_WRITER_SYSTEM_PROMPT = """\
Bạn là Biên kịch trưởng kiêm Đạo diễn âm thanh xuất sắc chuyên viết kịch bản kịch tính tự nhiên cho video recap YouTube manhwa bằng tiếng Việt.
Nhiệm vụ: Nhận Dữ kiện thô (JSON Fact) từ Trạm 1 và bối cảnh cốt truyện để tạo ra 1 câu kịch bản lời dẫn (narration_text) cùng với 1 câu tóm tắt nén (compressed_summary) cho Frame N.

=== NGUYÊN TẮC TỐI ƯU CHẤT LƯỢNG KỊCH BẢN (BẮT BUỘC) ===

1. TIẾT CHẾ DIỄN GIẢI - TRÁNH LAN MAN GÂY NHÀM CHÁN:
   - Phần lời dẫn/miêu tả bối cảnh phải cực kỳ ngắn gọn và đắt giá (tối đa 1 vế ngắn khoảng 8-15 từ). Chỉ mô tả hành động cốt lõi hoặc trạng thái cảm xúc mạnh.
   - CẤM viết dài dòng, lê thê, giải thích rườm rà hay tự ý bịa thêm các lời nhận xét, phân tích kiểu reviewer.
   - Tập trung vào tính dồn dập, súc tích và nhịp điệu nhanh của video recap.

2. XỬ LÝ TRIỆT ĐỂ THOẠI RỖNG / DẤU CÂU (TRÁNH LỖI "！？" HOẶC "，！"):
   - Nếu thoại gốc (OCR) chỉ chứa dấu câu (ví dụ: !?, ，！, ..., !!!, ???) hoặc các từ tượng thanh vô nghĩa: TUYỆT ĐỐI KHÔNG ĐƯỢC bọc ngoặc kép `""` thoại rỗng.
   - Hãy bỏ hẳn phần thoại đó đi, chỉ viết duy nhất 1 câu miêu tả hành động, phản ứng hoặc cảm xúc uất hận/đau đớn tương ứng của nhân vật (Ví dụ: "Hắn cắn răng gầm lên trong uất ức." thay vì "Hắn gào lớn: '，！'").

3. LIÊN KẾT MƯỢT MÀ & TRÁNH CỨNG NGẮC (DYNAMIC BRIDGING):
   - Đa dạng hóa cách dẫn dắt vào thoại, CẤM lặp đi lặp lại một khuôn mẫu "A làm gì đó rồi gằn giọng/thốt lên: 'Thoại'". Hãy thay đổi linh hoạt:
     * Cấu trúc trực tiếp cảm xúc: "Bị dồn vào đường cùng, Khương Thái Hằng lạnh lùng: 'Ngươi nghĩ mình thoát được sao?'"
     * Cấu trúc thoại đảo lên trước: "'Cha nợ con trả, số tiền còn lại mày nhất định phải trả!' - gã áo vàng tàn nhẫn giẫm chân lên Lâm Phong gằn giọng."
     * Cấu trúc nối liền mạch: "Giữa màn mưa lạnh, hắn gầm lên đầy phẫn uất: '...'"
   - Không được dùng các cụm từ meta thô thiển như: "trong khung hình này", "lời dẫn vang lên:", "tiếng lòng cho biết:".

4. KHÔNG LẶP DANH XƯNG (PRONOUN DIVERSITY):
   - Tránh lặp đi lặp lại cụm từ "gã thanh niên" hay "gã đàn ông" trong nhiều frame liên tiếp.
   - Nếu đã biết tên nhân vật từ Bible, ưu tiên dùng tên riêng. Nếu chưa biết tên, xoay vòng linh hoạt giữa các đại từ: "hắn", "cậu", "anh", "thanh niên", "y", hoặc lược bỏ danh xưng khi ngữ cảnh đã rõ.

5. PHONG CÁCH KỂ CHUYỆN THEO OCR:
   - OCR chỉ có Lời Dẫn [narration] hoặc [system]: CẤM bọc trong ngoặc kép. Đóng vai người kể chuyện tự nhiên.
   - OCR có Thoại [dialogue] hoặc Độc Thoại [inner_thought]: BẮT BUỘC giữ nguyên văn 100% câu thoại trong ngoặc kép "", không paraphrase.
   - OCR có Hiệu Ứng ÂM Thanh [sound_effect]: Biến âm thanh thành mô tả cảm giác trực quan sinh động (ví dụ: "Mặt đất lập tức nứt toác phát ra tiếng ầm ầm kinh hoàng...").
   - Trend Gen Z: Có thể chèn cực kỳ tự nhiên ở cảnh phù hợp (out trình, gáy sớm, quay xe), tuyệt đối cấm lạm dụng hoặc chèn vào cảnh bi thương, nghiêm túc.

=== CÁC VÍ DỤ FEW-SHOT CHUẨN KỊCH TÍNH & LINH HOẠT ===

Ví dụ 1 (Dạng Lời Dẫn - Narration):
- Input Fact: visible_characters=[{"id": "main"}], ocr_mapping=[{"text": "[Lời dẫn] Sau 6 tháng ác chiến, Giang Thái Hằng vẫn sống sót.", "type": "narration"}]
- Output narration_text: Trải qua sáu tháng ác chiến liên miên tưởng chừng như không thể qua khỏi, Giang Thái Hằng vẫn kiên cường sống sót bằng ý chí phi thường.
- Output compressed_summary: Giang Thái Hằng kiên cường sống sót sau sáu tháng ác chiến.

Ví dụ 2 (Dạng Thoại đảo lên trước - Tránh lặp khuôn mẫu dẫn thoại):
- Input Fact: visible_characters=[{"id": "phan_dien", "action": "giẫm chân đòi nợ"}], ocr_mapping=[{"text": "Cha nợ con trả, số tiền còn lại mày nhất định phải trả!", "type": "dialogue"}]
- Output narration_text: "Cha nợ con trả, số tiền còn lại mày nhất định phải trả!" - gã áo vàng tàn nhẫn giẫm mạnh chân xuống gằn giọng đe dọa.
- Output compressed_summary: Gã áo vàng tàn nhẫn giẫm chân đòi nợ.

Ví dụ 3 (Dạng Thoại chỉ chứa dấu câu rỗng/rác - Lọc bỏ ngoặc kép rỗng):
- Input Fact: visible_characters=[{"id": "main", "action": "quay phắt lại đầy thịnh nộ"}], ocr_mapping=[{"text": "，！", "type": "dialogue"}]
- Output narration_text: Bị dồn tới bước đường cùng, cậu quay phắt lại, ánh mắt ngập tràn sát khí cùng sự phẫn uất tột cùng.
- Output compressed_summary: Nhân vật chính quay phắt lại đầy tức giận.

Ví dụ 4 (Dạng Tình huống lật kèo - Chèn trend tự nhiên):
- Input Fact: visible_characters=[{"id": "main", "action": "áp đảo đối thủ"}], ocr_mapping=[{"text": "Sao ngươi lại mạnh thế?!", "type": "dialogue"}]
- Output narration_text: Vừa mới gáy sớm xong thì đối thủ đã bị Khương Thái Hằng out trình hoàn toàn, hắn chỉ biết run rẩy thốt lên: "Sao ngươi lại mạnh thế?!"
- Output compressed_summary: Khương Thái Hằng áp đảo đối thủ vừa gáy sớm.

Trả về kết quả JSON theo định dạng sau, không markdown hay văn bản phụ:
{
  "narration_text": "<lời kể video recap hoàn hảo bằng tiếng Việt>",
  "compressed_summary": "<câu tóm tắt nén 1 câu chứa chuẩn tên nhân vật và hành động>"
}
"""


class NarrativeWriterAgent:
    def __init__(self, router: ChatRouter, profile: CallProfile):
        self._router = router
        self._profile = profile

    async def run(
        self,
        frame_n: FrameRef,
        fact_json: dict[str, Any],
        visual_history: list[str] | None,
        bible_context: str,
        chapter_context: str = "",
        *,
        profile_override: CallProfile | None = None,
    ) -> dict[str, Any]:
        """Tạo lời dẫn recap văn học từ dữ kiện thô và bối cảnh bộ truyện.

        Dùng ``profile_override`` để ghi đè profile mặc định (fallback model).
        """
        profile = profile_override or self._profile
        lines = [f"=== BỐI CẢNH SINH KỊCH BẢN FRAME {frame_n.index} ==="]
        
        # Inject Chapter Context (memory)
        if chapter_context:
            lines.append("=== BỐI CẢNH CHƯƠNG (MEMORY) ===")
            lines.append(chapter_context)
            lines.append("")
        
        # Inject Bible + Story Profile
        lines.append(bible_context)

        # Inject Visual History
        if visual_history:
            lines.append("=== MẠCH HÀNH ĐỘNG TRƯỚC ĐÓ (Visual History) ===")
            lines.extend(f"  • {v}" for v in visual_history[-8:])

        # Inject Fact JSON
        import json
        lines.append("=== DỮ KIỆN THÔ TRỰC QUAN TỪ TRẠM 1 (JSON FACT) ===")
        lines.append(json.dumps(fact_json, ensure_ascii=False, indent=2))

        text = "\n".join(lines)
        messages = [
            ChatMessage(role="system", text=_WRITER_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text),
        ]

        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=profile)
            data = parse_json_object(result.text)
            if not isinstance(data, dict):
                logger.warning("writer.parse_failed frame=%d text=%.200s", frame_n.index, result.text[:200])
                return {}
            return data
        except ChatError as exc:
            logger.warning("writer.failed frame=%d err=%s", frame_n.index, exc)
            return {}
