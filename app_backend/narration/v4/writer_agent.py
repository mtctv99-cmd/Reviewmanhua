from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import FrameRef
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.V4.Writer")

_INTERNAL_CONTEXT_ID_RE = re.compile(r"\bcharacter_\d+\b", re.IGNORECASE)
_ROLE_PLACEHOLDER_RE = re.compile(r"\b(?:Unknown\s+(?:Man|Woman|Monster|Entity)|Debt\s+Collector)\s*\d*\b", re.IGNORECASE)


# Bỏ hoàn toàn nội dung hàm scrub context để Writer Agent nhận dạng chính xác ID
def _scrub_writer_context(text: str) -> str:
    return text or ""


def _normalize_writer_output(data: dict[str, Any]) -> dict[str, str]:
    narration = str(
        data.get("narration_text")
        or data.get("text")
        or data.get("caption")
        or data.get("script")
        or ""
    ).strip()
    if not narration:
        return {}
    summary = str(data.get("compressed_summary") or "").strip() or narration[:120]
    return {"narration_text": narration, "compressed_summary": summary}


_WRITER_SYSTEM_PROMPT = """\
 Bạn là Biên kịch trưởng kiêm Đạo diễn âm thanh xuất sắc chuyên viết kịch bản kịch tính tự nhiên cho video recap YouTube manhwa bằng tiếng Việt.
Nhiệm vụ: Nhận Dữ kiện thô (JSON Fact) từ Trạm 1 và bối cảnh cốt truyện để tạo ra 1 câu kịch bản lời dẫn (narration_text) cùng với 1 câu tóm tắt nén (compressed_summary) cho Frame N.

=== NGUYÊN TẮC TỐI ƯU CHẤT LƯỢNG KỊCH BẢN (BẮT BUỘC) ===

1. QUY TẮC PHÂN BỔ TÊN VÀ DANH XƯNG (QUYẾT ĐỊNH ĐỘ CHÍNH XÁC):
   - Tuyệt đối CẤM viết các nhãn ID hệ thống (ví dụ: character_0, character_1, legacy_X hoặc chuỗi UUID như 98be811b-cb34-...) vào lời dẫn kịch bản cuối cùng.
   - Đối chiếu ID nhân vật hành động từ JSON FACT với "DANH SÁCH NHÂN VẬT" trong bối cảnh:
     + Nếu nhân vật đã mở khóa (có ✓ trước tên): Gọi chính xác tên riêng (Ví dụ: "Khương Thái Hằng", "Lâm Phong").
     + Nếu nhân vật chưa mở khóa (có ✗ trước tên): Bắt buộc dùng đúng danh xưng hiển thị (Ví dụ: "thanh niên", "ông lão", "cô gái", "gã") hoặc các đại từ "hắn", "y", "cậu". Không tự bịa ra tên riêng mới.

2. TIẾT CHẾ DIỄN GIẢI - VIẾT THẬT GỌN VÀ SÚC TÍCH (TRÁNH MIÊU TẢ LAN MAN, KỂ QUÁ NHIỀU):
   - Tuyệt đối cấm miêu tả bối cảnh dài dòng, cấm giải thích rườm rà. Lời kể hành động chỉ được kéo dài từ 5 đến 12 từ.
   - Nhắm thẳng vào hành động và biểu cảm trực tiếp của nhân vật ở thời điểm hiện tại. Viết ngắn gọn và súc tích để dành thời lượng cho thoại và nhịp dồn dập.
   - Chỉ viết đúng duy nhất 1 câu ngắn gọn. Cấm tự ý bôi dài kịch bản bằng các lời bình phẩm, phân tích phong cách hay suy diễn ngoài lề.

2. XỬ LÝ TRIỆT ĐỂ THOẠI RỖNG / DẤU CÂU (TRÁNH LỖI "！？" HOẶC "，！"):
   - Nếu thoại gốc (OCR) chỉ chứa dấu câu (ví dụ: !?, ，！, ..., !!!, ???) hoặc các từ tượng thanh vô nghĩa: TUYỆT ĐỐI KHÔNG ĐƯỢC bọc ngoặc kép `""` thoại rỗng.
   - Hãy bỏ hẳn phần thoại đó đi, chỉ viết duy nhất 1 câu miêu tả hành động, phản ứng hoặc cảm xúc uất hận/đau đớn tương ứng của nhân vật (Ví dụ: "Hắn cắn răng gầm lên trong uất ức." thay vì "Hắn gào lớn: '，！'").

3. LIÊN KẾT MƯỢT MÀ & TRÁNH CỨNG NGẮC (DYNAMIC BRIDGING - CỰC KỲ QUAN TRỌNG):
   - Sử dụng các từ nối thời gian/logic linh hoạt ở đầu câu (như "Ngay sau đó", "Lúc này", "Không lâu sau", "Bất ngờ", "Không ngoài dự đoán", "Chưa dừng lại ở đó", "Chứng kiến cảnh tượng ấy", "Đáp lại lời...",...) để liên kết mượt mà với hành động ở các frame trước đó (xem LỊCH SỬ DIỄN BIẾN TOÀN BỘ CÁC FRAME TRƯỚC).
   - Tuyệt đối CẤM viết các câu độc lập rời rạc, câu văn sau phải nối tiếp diễn biến của câu trước để khi TTS đọc ghép cả chap thành một câu chuyện liền mạch cuốn hút.
   - Đa dạng hóa cách dẫn dắt vào thoại, CẤM lặp đi lặp lại một khuôn mẫu "A làm gì đó rồi gằn giọng/thốt lên: 'Thoại'". Hãy thay đổi linh hoạt:
     * Cấu trúc trực tiếp cảm xúc: "Bị dồn vào đường cùng, Khương Thái Hằng lạnh lùng: 'Ngươi nghĩ mình thoát được sao?'"
     * Cấu trúc thoại đảo lên trước: "'Cha nợ con trả, số tiền còn lại mày nhất định phải trả!' - gã áo vàng tàn nhẫn giẫm chân lên Lâm Phong gằn giọng."
     * Cấu trúc nối liền mạch: "Giữa màn mưa lạnh, hắn gầm lên đầy phẫn uất: '...'"
   - Không được dùng các cụm từ meta thô thiển như: "trong khung hình này", "lời dẫn vang lên:", "tiếng lòng cho biết:".

4. KHÔNG LẶP DANH XƯNG & CẤM LẶP CẤU TRÚC ĐẦU CÂU (PRONOUN DIVERSITY):
   - Tránh lặp đi lặp lại cụm từ "gã thanh niên", "cậu thanh niên" hay "gã đàn ông" trong nhiều frame liên tiếp.
   - Tuyệt đối CẤM mở đầu câu bằng cùng một cấu trúc trạng ngữ/danh từ xưng gọi trong 2 frame liên tiếp (Ví dụ: F1 mở đầu bằng "Trong không gian u tối...", thì F2 TUYỆT ĐỐI CẤM mở đầu bằng "Trong không gian u tối..." hoặc "Trong không gian...").
   - Nếu đã biết tên nhân vật từ Bible, ưu tiên dùng tên riêng. Nếu chưa biết tên, xoay vòng linh hoạt giữa các đại từ: "hắn", "cậu", "anh", "thanh niên", "y", hoặc lược bỏ danh xưng khi ngữ cảnh đã rõ.

5. PHONG CÁCH KỂ CHUYỆN THEO OCR:
   - OCR chỉ có Lời Dẫn [narration] hoặc [system]: CẤM bọc trong ngoặc kép. Đóng vai người kể chuyện tự nhiên.
   - TÔN TRỌNG VÀ BẢO TOÀN TEXT OCR (CỰC KỲ QUAN TRỌNG):
     + Đối với thoại [dialogue] và độc thoại [inner_thought]: Bắt buộc dịch nghĩa trọn vẹn sang tiếng Việt và bọc nguyên văn câu thoại trong ngoặc kép "". Tuyệt đối không được tóm tắt, tự ý diễn đạt lại thành lời kể gián tiếp hoặc lược bỏ nội dung câu thoại gốc.
     + Đối với văn bản hệ thống [system]: Phải ghi lại đầy đủ và chính xác tất cả thông tin, chỉ số, thông báo hiển thị trên bảng hệ thống, không được tóm tắt chung chung (ví dụ: thay vì viết "bảng hệ thống hiện thông báo lỗi", phải ghi rõ đầy đủ: "Hệ thống thông báo lỗi: dữ liệu nhân vật đã thay đổi...").
     + Đối với lời dẫn của tác giả [narration]: Phải giữ nguyên văn bản gốc của hộp dẫn truyện, không được tóm tắt hay tự ý thay đổi nội dung thông tin cốt lõi của tác giả.
   - Nếu thoại OCR là tiếng Trung/ngoại ngữ, KHÔNG dịch thành thoại trong ngoặc kép; hãy chuyển thành lời kể gián tiếp không ngoặc kép.
   - OCR có Hiệu Ứng ÂM Thanh [sound_effect]: Biến âm thanh thành mô tả cảm giác trực quan sinh động (ví dụ: "Mặt đất lập tức nứt toác phát ra tiếng ầm ầm kinh hoàng...").
   - Trend Gen Z: Có thể chèn cực kỳ tự nhiên ở cảnh phù hợp (out trình, gáy sớm, quay xe), tuyệt đối cấm lạm dụng hoặc chèn vào cảnh bi thương, nghiêm túc.

=== CÁC VÍ DỤ FEW-SHOT CHUẨN KỊCH TÍNH & LINH HOẠT ===

Ví dụ 1 (Dạng Lời Dẫn - Narration):
- Input Fact: visible_characters=[{"id": "d6bfef2b-2887-4c24-a2af-6744b981a63c"}], ocr_mapping=[{"text": "[Lời dẫn] Sau 6 tháng ác chiến, Giang Thái Hằng vẫn sống sót.", "type": "narration"}]
- Context Bible: ✗ d6bfef2b-2887-4c24-a2af-6744b981a63c: Thanh niên
- Output narration_text: Trải qua sáu tháng ác chiến liên miên tưởng chừng như không thể qua khỏi, thanh niên vẫn kiên cường sống sót bằng ý chí phi thường.
- Output compressed_summary: Thanh niên kiên cường sống sót sau sáu tháng ác chiến.

Ví dụ 2 (Dạng Thoại đảo lên trước - Tránh lặp khuôn mẫu dẫn thoại):
- Input Fact: visible_characters=[{"id": "e489f04f-6002-4b5e-aae3-ce99949f5a63", "action": "giẫm chân đòi nợ"}], ocr_mapping=[{"text": "Cha nợ con trả, số tiền còn lại mày nhất định phải trả!", "type": "dialogue"}]
- Context Bible: ✗ e489f04f-6002-4b5e-aae3-ce99949f5a63: Gã đòi nợ
- Output narration_text: "Cha nợ con trả, số tiền còn lại mày nhất định phải trả!" - gã đòi nợ tàn nhẫn giẫm mạnh chân xuống gằn giọng đe dọa.
- Output compressed_summary: Gã đòi nợ tàn nhẫn giẫm chân đòi nợ.

Ví dụ 3 (Dạng Thoại chỉ chứa dấu câu rỗng/rác - Lọc bỏ ngoặc kép rỗng):
- Input Fact: visible_characters=[{"id": "d6bfef2b-2887-4c24-a2af-6744b981a63c", "action": "quay phắt lại đầy thịnh nộ"}], ocr_mapping=[{"text": "，！", "type": "dialogue"}]
- Context Bible: ✗ d6bfef2b-2887-4c24-a2af-6744b981a63c: Thanh niên
- Output narration_text: Bị dồn tới bước đường cùng, cậu quay phắt lại, ánh mắt ngập tràn sát khí cùng sự phẫn uất tột cùng.
- Output compressed_summary: Thanh niên quay phắt lại đầy tức giận.

Ví dụ 4 (Dạng Tình huống lật kèo - Chèn trend tự nhiên):
- Input Fact: visible_characters=[{"id": "d6bfef2b-2887-4c24-a2af-6744b981a63c", "action": "áp đảo đối thủ"}], ocr_mapping=[{"text": "Sao ngươi lại mạnh thế?!", "type": "dialogue"}]
- Context Bible: ✓ d6bfef2b-2887-4c24-a2af-6744b981a63c: Khương Thái Hằng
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
            # KHÔNG scrub context nữa để giữ nguyên vẹn ID đối chiếu
            lines.append(chapter_context)
            lines.append("")

        # Inject Bible + Story Profile
        lines.append(bible_context)

        # Inject Visual History
        if visual_history:
            lines.append("=== MẠCH HÀNH ĐỘNG TRƯỚC ĐÓ (Visual History) ===")
            # KHÔNG scrub visual_history để giữ nguyên vẹn ID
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
            return _normalize_writer_output(data)
        except ChatError as exc:
            logger.warning("writer.failed frame=%d err=%s", frame_n.index, exc)
            return {}
