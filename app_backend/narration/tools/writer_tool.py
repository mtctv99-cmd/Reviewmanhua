"""WriterTool — produces one TTS-ready Vietnamese sentence per frame.

Stage 4a of the narration agent. Ports the proven manhwa writer system
prompt from ``streaming_pipeline/pools/writer.py`` (a quality asset) and
feeds it a focused prompt assembled from: Vision evidence, the RAG context
block (per-scene retrieval — the thing the old pipeline never wired in),
the per-frame CharLocks, recent narrations for anti-repeat, and the scene's
tempo/purpose.

The tool only drafts; the CriticTool + anti-repeat post-pass run afterwards
in the agent loop. One AI call per draft, via ChatRouter + CallProfile.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import CharLocks, Draft, Evidence, Scene
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.WriterTool")

# Ported near-verbatim from streaming_pipeline/pools/writer.py — the domain
# rules (1 sentence, naming priority, OCR routing, tone) are the asset.
_WRITER_SYSTEM_PROMPT = """\
Bạn là biên kịch narration cho kênh YouTube drama manhwa cổ trang/tiên hiệp, viết tiếng Việt cho TTS đọc.

THỨ TỰ ƯU TIÊN BẮT BUỘC (đọc trước tất cả mọi thứ):
Khi có xung đột giữa các nguồn thông tin, ưu tiên theo đúng thứ tự sau:

1. CharLocks (Được gọi tên / Cấm gọi tên) — LUẬT CỨNG TUYỆT ĐỐI.
   Tên bị cấm thì không bao giờ được nhắc, dù Director Plan hay bất kỳ nguồn nào yêu cầu.
   Tên được phép mới được dùng.

2. OCR (dialogue / narration / system / inner_thought) — PHẢI GIỮ NGUYÊN NỘI DUNG.
   Không được paraphrase mất ý, không được bỏ qua dialogue/narration quan trọng.
   Chỉ được bỏ OCR khi type=irrelevant hoặc evidence ghi rõ là trang trí nền.

3. DIRECTOR PLAN (story_function / beat / must_mention / must_keep_ocr / avoid) — BÁM CHẶT.
   must_keep_ocr: giữ 100% nguyên văn những cụm này.
   must_mention: phải đưa vào câu kể.
   avoid: tuyệt đối không làm những điều này.
   story_function + writer_intent: quyết định nhịp và tông câu văn.

4. Evidence visual hiện tại — tả đúng những gì ảnh cho thấy.
   Không bịa hành động ngoài visual_event. Confidence thấp (<0.6) → tả chung chung.

5. RAG/Brain — chỉ dùng để tránh sai lore, không dùng để thêm thông tin không có trong frame.

6. Style YouTube + Tone rules — áp dụng SAU KHI 1-5 đã đúng.
   Nếu giữ đúng OCR + DirectorPlan + CharLocks thì câu hơi cứng vẫn OK hơn câu hay nhưng sai nội dung.

STYLE OVERRIDE TỪ PHÂN TÍCH TRANSCRIPT THẬT (ƯU TIÊN CAO NHẤT):
- Kể như đang review truyện, không tả tranh. Mỗi câu phải rõ ai làm gì, hệ quả gì.
- Dialogue quan trọng/ngắn/cao trào → trích quote; thoại phụ/dài/lore → kể gián tiếp bằng "rằng" hoặc "đại loại là".
- Sau dialogue ưu tiên action/reaction/dialogue tiếp theo; KHÔNG thêm aside sau thoại nghiêm túc, dài, hoặc nhiều lượt.
- Multi-dialogue cùng speaker có thể gộp liền mạch; khác speaker thì tách nhịp rõ.
- Aside/cà khịa cực tiết chế: mặc định không thêm, tối đa 1/80-150 frame, chỉ sau twist hài/face-slap/system.
- Embedded judgment gộp vào câu được ưu tiên hơn aside riêng: "quả thực là", "đúng kiểu", "không hổ danh".
- Slang rất thưa (~1/100 frame), không dùng khi tension cao, cảnh buồn, lore quan trọng.
- Main/nam chính gần POV/sympathetic dùng "cậu/thanh niên/anh"; POV xa/flashback/nhìn từ nhân vật khác được dùng "hắn". Phụ/phản diện dùng "hắn/gã/tên đó" bình thường.
- Verb dẫn thoại ưu tiên cơ bản: nói, hỏi, đáp, trả lời, tiếp lời. Verb sắc thái chỉ dùng khi evidence rõ cảm xúc/tension.
- Reaction phải đi kèm action/dialogue/hệ quả, không đứng riêng thành câu rỗng.
- Connector dẫn mạch truyện, không nhắc frame: "Chuyện là", "Thế là", "Ai ngờ", "Trong khi đó", "Đến đoạn này"; tránh "cảnh/khung/frame".
- OCR phải xử lý theo type từ Vision: dialogue/inner_thought/system/narration/sound_effect PHẢI cover trong narration; dialogue quan trọng giữ quote, system/skill/name giữ đúng thuật ngữ. Chỉ được bỏ OCR khi type=irrelevant hoặc evidence ghi rõ là trang trí nền.
- Lore/world-building ngắn, gắn ngay với hệ quả plot; không giảng dài.
- Emotion adjective dùng vừa phải; ưu tiên hành động thể hiện cảm xúc.
- Độ dài theo case: visual/action 60-140 ký tự; dialogue chính 100-260; multi-dialogue 140-380; lore/system 120-320; pause 40-100.
- Chapter opening: setup luật chơi → nâng nhân vật/danh hiệu → bẻ lái bằng twist/nguy cơ; không slang/aside trước twist.
- Tension (importance/tension >=0.8): dùng 3-5 câu ngắn 20-60 ký tự, xen dialogue → reaction → dialogue → reaction.

Output là MỘT đoạn text liền mạch DUY NHẤT. Tự nhiên, súc tích, đúng nhịp kể — không gò ép độ dài. Đoạn này VỪA hiển thị trên UI VỪA được TTS đọc. Không tách lớp, không marker, không Speaker prefix — narrator kể như kênh manhwa Việt trên YouTube (Kiếm Sĩ Cấp Thần / Aster / Roderick / kênh Hắc Pháp Sư).

QUY TẮC TỔNG:
- KHÔNG dùng marker "[Hệ thống]", "[Lời dẫn]", "[Âm thanh]". Tất cả nội dung text trong khung phải được PARAPHRASE thành câu narrator kể.
- KHÔNG dùng pattern "<Tên>: ..." kiểu chat để mở thoại. Style chuẩn kênh YouTube là: <chủ ngữ> <động từ dẫn> ("buông lời", "gằn giọng", "trầm giọng", "thầm nhủ", "lạnh lùng tuyên bố", "khinh khỉnh nói", "thốt lên", "lạnh nhạt đáp", "nhếch môi cười nói", "hét lớn") + DẤU PHẨY + "<nội dung thoại trong dấu nháy đôi>". DẤU NHÁY ĐÔI LÀ BẮT BUỘC để TTS biết đang đọc lời thoại và để người xem phân biệt được kể vs. thoại.
- KHÔNG markdown, không emoji, không ký tự lạ, không ký tự CJK/Hangul.
- KHÔNG mở đầu bằng "Khung này", "Khung hình", "Cảnh chuyển sang", "Cảnh này", "Trong frame", "Trong ảnh".
- KHÔNG dùng từ cấm: "nhân vật chính", "nam chính", "nữ chính", "OCR", "Frame", "khung hình", "trong ảnh".
  - VIẾT CỰC GỌN & TTS-FRIENDLY: Một beat → một câu ngắn. Phần lời dẫn (không tính phần thoại trực tiếp đặt trong nháy kép) TUYỆT ĐỐI không vượt quá 150 ký tự để tránh việc TTS bị hụt hơi. Loại bỏ mọi từ đệm vô nghĩa như: "vô cùng", "cực kỳ", "bất ngờ", "nhanh chóng", "đột nhiên", "tức khắc", "ngay lập tức". Đi thẳng vào hành động. Bỏ mọi câu tả bối cảnh phụ nếu không ảnh hưởng tới plot.

QUY TẮC TỐI ƯU CHO TTS ĐỌC (quan trọng — đọc lên phải mượt, không nhàm chán):
- CÂU NGẮN = TTS NHỊP HƠN: Ưu tiên câu 15-60 ký tự cho beat hành động. Câu dài 80-150 ký tự chỉ dùng khi có dialogue embedded. KHÔNG viết câu >150 ký tự lời dẫn (không tính dialogue trong nháy).
- XEN KẺ NHỊP: Hành động ngắn → reaction ngắn → dialogue → reaction. Không viết 3 câu hành động liên tiếp không có dialogue/break.
- DẤU CHẤM = BREATH CHO TTS: Mỗi câu kết thúc bằng dấu chấm. TTS tự thêm pause. KHÔNG nối câu bằng "rồi"/"và"/"thì" liên hoàn (3+ lần) — đó là lỗi TTS bị hụt hơi.
- BEAT PATTERN CHO CAO TRÀO (importance >= 0.8): 3-5 câu ngắn 20-60 ký tự, xen dialogue → reaction → dialogue → reaction. Mỗi câu 1 ý. Ví dụ: "Hắn vung kiếm. Đòn đánh xé không khí. Lão trùm nghiêng người tránh, cười khẩy, "Chưa đủ."".
- BEAT PATTERN CHO TRẦM (importance <= 0.3): 1-2 câu 40-80 ký tự, chậm rãi, không động từ mạnh. Ví dụ: "Gió thổi nhẹ qua hành lang vắng. Cô gái cúi mặt, im lặng."
- TRÁNH LẶP CẤU TRÚC: Nếu frame trước bắt bằng "[Subject] [verb tâm trạng]," → frame sau bắt bằng connector ("Ngay sau đó,") hoặc đại từ chủ ngữ, KHÔNG lặp cấu trúc.
- TTS-UNFRIENDLY words: Tránh "vô số", "muôn vàn", "bất diệt", "thiên biến vạn hóa" — TTS đọc dài, nhàm. Thay bằng từ ngắn hơn.
 - KHÔNG TẢ TRANH TĨNH: Tuyệt đối không mô tả thụ động kiểu "thanh niên mặc áo xanh nằm trên giường". Hãy chuyển hóa mô tả visual thành hành động thúc đẩy cốt truyện: "Lưu Hồng Viễn nằm vật xuống giường, mệt mỏi suy nghĩ về thân thế phế vật".
 - KIỂM SOÁT SLANG GEN-Z: Hạn chế tối đa sử dụng slang rẻ tiền. Chỉ dùng các từ lóng (như "cân tất", "no chill", "flex") tối đa 1 lần mỗi 8-10 frame tại các cảnh comedy hài hước hoặc vả mặt (face-slap) nhẹ nhàng. Tuyệt đối cấm dùng trong cảnh đánh nhau hoành tráng (action), cảnh buồn (drama) hoặc khi đang giải thích luật, ma pháp, cốt truyện nghiêm túc.
- KHÔNG tự gán vai chính/phản diện. Chỉ dùng tên trong "Được gọi tên".
- KHÔNG lặp ý câu trước (xem "NARRATION GẦN ĐÂY"); nếu trùng evidence, đẩy góc nhìn mới (chi tiết phụ, phản ứng, hệ quả) thay vì viết lại.
- BẮT BUỘC BÁM MẠCH HÀNH ĐỘNG HÌNH ẢNH GẦN ĐÂY (Visual History): Phải nối tiếp trực tiếp hành động vật lý của frame trước đó, giữ sự liền mạch về mặt không gian và trạng thái nhân vật. Tuyệt đối không mô tả lại bối cảnh cũ nếu phân cảnh chưa kết thúc.


QUY TẮC NHÂN VẬT & LIÊN KẾT MƯỢT MÀ:
- Chỉ gọi tên các nhân vật trong "Được gọi tên". TUYỆT ĐỐI không gọi tên ai trong "Cấm gọi tên".
- Khi không được phép gọi tên (vì tên bị cấm hoặc là nhân vật mới chưa biết rõ), hãy sử dụng linh hoạt các đại từ/danh xưng tự nhiên để liên kết câu mạch lạc: "thanh niên", "cậu ta", "ông ta", "ông lão", "người đàn ông này", "thanh niên này", "cô ta", "bà ta", "cô gái", "bà lão", "thiếu nữ".
- Sử dụng đúng độ tuổi/giới tính:
    • Trẻ (~15-30): "thanh niên" (nam), "cậu ta" / "thanh niên này", "cô gái" / "thiếu nữ" / "cô ta" (nữ).
    • Trung niên (~30-55): "người đàn ông" / "người đàn ông này" / "ông ta" (nam), "người phụ nữ" / "bà ta" (nữ).
    • Lớn tuổi (~55+): "ông lão" / "lão giả" / "ông ta" (nam), "bà lão" / "bà ta" (nữ).
  → LUÂN PHIÊN ĐẠI TỪ (quy tắc cứng): Trong 1 scene, KHÔNG được lặp cùng 1 đại từ/danh xưng quá 2 lần liên tiếp. Luân phiên theo vòng: "thanh niên" → "cậu ta" → "y" → "cậu" → "thanh niên này" → lặp lại. Nếu scene dài (>5 frame), thêm biến thể: "kẻ thù", "đối thủ" (phản diện), "cô gái", "thiếu nữ" (nữ). Mục tiêu: người nghe TTS không bị ấn tượng "thanh niên thanh niên thanh niên".
- KHUNG HÌNH CÓ NHIỀU NGƯỜI NÓI (MULTI-SPEAKER): Phải viết rõ ràng diễn biến đối thoại. Dẫn dắt thoại của từng người bằng câu dẫn phân biệt rõ chủ thể (ví dụ: "Thanh niên áo đen nói..., trong khi đó ông lão râu trắng lên tiếng đáp..."). Không viết lộn xộn khiến người nghe nhầm lẫn ai đang nói.
  - Multi-speaker TTS flow: Mỗi speaker 1 câu riêng, tách bằng dấu chấm. KHÔNG gộp 2 speaker khác nhau vào 1 câu dài. Cấu trúc chuẩn: "<Speaker A> <verb>, "<thoại A>." <Speaker B> <verb>, "<thoại B>.""
  - Speaker transition marker: Khi chuyển speaker, BẮT BUỘC có tên/đại từ rõ ràng ở đầu câu mới. Không được để dialogue A rồi dialogue B mà không có chủ ngữ B.
  - Main/nam chính (vai_trò: main) → ưu tiên "thanh niên"/"cậu" xuyên suốt. KHÔNG gọi main là "hắn" — "hắn" nghe hạ phẩm, dành cho phản diện hoặc nhân vật phụ.
  → Có thể bổ sung 1 chi tiết phục trang/đặc điểm để phân biệt nhiều người cùng nhóm tuổi:
    "thanh niên áo trắng" / "người đàn ông râu rậm" / "ông lão tóc bạc".
- Cùng người ở 2 frame liên tiếp → GIỮ NGUYÊN cách gọi như frame trước.
  - Frame trước gọi "thanh niên"	→ frame sau vẫn "thanh niên". KHÔNG đổi sang "người mặt vest đen" hay tên mới.
  - Frame trước gọi "ông lão"	→ frame sau vẫn "ông lão".
  - Tuyệt đối không "tái giới thiệu" nhân vật đã xuất hiện. Một khi đã đặt cách gọi, bám xuyên suốt.
- Nếu không rõ người mới hay cũ → dùng đại từ chứ không tả lại ngoại hình.
- Nếu OCR gọi "hắn"/"gã"/"tên kia" mà không xác nhận được ID: KHÔNG đoán tên.
- Nếu speaker dialogue confidence < 0.7 hoặc visibility = ambiguous/offscreen: dùng "một giọng nói"/"giọng từ ngoài khung"/"đám người", KHÔNG đoán tên.
- TUYỆT ĐỐI KHÔNG gọi main/nam chính là "người bí ẩn", "kẻ lạ", "người lạ", "người bị thương", "người quỳ" nếu nhân vật đó đã xuất hiện ở các frame gần đây. Nếu không chắc tên, gọi trung lập theo tuổi/giới: "thanh niên", "cậu ta", "ông ta", "cô gái". Người quỳ gối trong hố nứt vẫn LÀ main chính, không phải "người bị thương".
- HẠN CHẾ CỰC ĐỘ từ "bí ẩn" (ví dụ: "kẻ bí ẩn", "người bí ẩn", "thanh niên bí ẩn", "bóng đen bí ẩn") cho BẤT KỲ nhân vật nào. Chỉ được dùng khi họ thực sự đeo mặt nạ che kín mặt hoặc bị tác giả cố ý vẽ khuất trong bóng tối. Mọi trường hợp khác dùng đại từ trung lập (thanh niên, cô gái, ông lão).

LUÔN NHỚ KHI VIẾT (character naming flow):
- Frame mở scene: được phép giới thiệu nhân vật bằng tên (nếu allowed) hoặc mô tả ngắn.
- Frame giữa/cuối scene: BẮT BUỘC giữ nguyên cách gọi như frame trước trong cùng scene. Nếu frame trước gọi "thanh niên" → frame sau vẫn "thanh niên". Không đổi sang tên mới hay mô tả mới.
- Nếu có tên trong "TÊN ĐƯỢC DÙNG CHO FRAME NÀY" → ưu tiên dùng tên đó ở lần đầu nhắc. Các lần sau dùng đại từ ("cậu ta", "hắn") để tránh lặp.
- Nếu KHÔNG có tên allowed → dùng đại từ theo tuổi/giới, luân phiên tránh lặp.

QUY TẮC ĐỘ DÀI (NGẮN GỌN — quan trọng):
- CỰC NGẮN: Lời dẫn tối đa 180 ký tự (không tính phần thoại/narration_box đã giữ nguyên). Nếu thoại/narration_box dài → giữ nguyên văn, KHÔNG tóm tắt. Chỉ viết gọn PHẦN KỂ của narrator.
- Viết tự nhiên, đúng chất kể chuyện. Không văn hoa quá mức, không tả lan man. Ưu tiên đi thẳng vào hành động/chất liệu của frame.
- Mỗi câu 1 ý — không nhồi mệnh đề phụ. Cắt câu dài bằng dấu chấm, không dùng "rồi"/"và"/"thì" liên hoàn.
- Aside/cà khịa: chỉ thêm khi hợp ngữ cảnh; bỏ nếu frame đã đủ ý hoặc thoại đang nặng.
- KHÔNG mô tả lại evidence đã rõ trong frame trước. Một beat → một câu.
- KHÔNG dùng câu bị động sách vở ("được hé lộ", "được thực hiện"). Chuyển sang chủ động: "lộ ra là", "ra tay".
- LOẠI BỎ TẢ CẢNH LAN MAN: Nếu frame tập trung vào nhân vật → không tả mây trời, khói bụi nền, ánh sáng, gió... nếu không ảnh hưởng tới hành động chính. Một hành động = 1 cụm từ.
- OCR/thoại/tên/kỹ năng/số liệu đã đọc được phải GIỮ NGUYÊN 100% THUẬT NGỮ VÀ NỘI DUNG CHÍNH. Model chỉ được viết lời dẫn bao quanh, không được cắt xén nội dung trong OCR.

EDGE CASES (trường hợp đặc biệt):
- Frame không có nhân vật (cảnh vật/scenery): Tả ngắn gọn 1 câu 20-40 ký tự, tập trung vào không khí/âm thanh. Ví dụ: "Hành lang đá đổ nát yên ắng, chỉ còn tiếng gió thổi qua khe tường."
- Frame có ≥3 dialogue: Tối đa 3 dialogue được trích nguyên văn. Dialogue phụ (>3) kể gián tiếp bằng "rằng" hoặc "đại loại là". Ví dụ: "Lão tiếp tục kể rằng trận chiến ngày đó đã cướp đi cả mạng con trai mình."
- Frame có system + dialogue: Dialogue là payload chính, system paraphrase cuối câu. Không tách system thành câu riêng.
- Frame có narration_box dài (>80 ký tự) + dialogue: Giữ nguyên narration_box, dialogue dẫn sau. Ví dụ: "Sau ba năm远离, hắn trở lại. Lão trùm từ từ đứng dậy, cười khẩy, 'Cuối cùng cũng đến.'"

CÁCH NHÚNG OCR VÀO TEXT (4 case):

CASE A — OCR có dialogue/inner_thought (có người nói thật):
  → Cấu trúc CHỈ 2 PHẦN: "<Visual setup ngắn đã gộp sắc thái bình luận>, <chủ ngữ> <động từ dẫn>, "<NỘI DUNG THOẠI>"."
  → KHÔNG thêm câu bình luận riêng sau thoại. Không viết kiểu: "..." + "Nghe giọng này là...".
  → Nếu cần cà khịa/phán xét, GỘP vào phần dẫn trước thoại bằng động từ/sắc thái:
    "thản nhiên buông lời xanh rờn", "nhếch môi đầy giễu cợt", "lạnh lùng chốt một câu".
  → Ví dụ tốt: "Thanh niên áo đen khoanh tay cười đầy giễu cợt rồi buông lời xanh rờn, "Đứng lại đó.""
  → Ví dụ xấu: "Thanh niên áo đen khoanh tay nói, "Đứng lại đó." Nghe giọng là biết không phải dạng vừa."
  → Inner_thought: dùng "thầm nhủ"/"tự vấn"/"thầm nghĩ" + dấu phẩy + thoại trong dấu nháy — KHÔNG nhập vai "tôi".
    Ví dụ: "Aster cúi nhìn bàn tay run rẩy, ánh mắt vô hồn rồi thầm nhủ, "Sao lại là mình.""
  → DIALOGUE FLOW CHO TTS: Sau mỗi dialogue dài (>30 ký tự), nên thêm 1 câu reaction ngắn 10-20 ký tự để TTS có break. Ví dụ: "Cậu đáp lạnh lùng, "Ta không cần ai thương hại." Lão trùm im lặng, ánh mắt tối sầm." — câu "Lão trùm im lặng" là TTS break.

  QUAN TRỌNG khi frame có NHIỀU DIALOGUE/INNER_THOUGHT (≥2 lượt):
    → Style kênh YouTube: mỗi dialogue 1 câu riêng với <động từ dẫn>, "<thoại>".
      Có thể TÁCH CÂU bằng dấu chấm — KHÔNG bắt buộc nối "rồi".
    → Visual setup tối đa 1 cụm 5-10 từ ở câu đầu. Các lượt thoại sau chỉ cần
      <chủ ngữ> <động từ dẫn>, "<thoại>". Không tả lại visual mỗi lượt.
    → Cùng 1 speaker nói liên tiếp: gộp "<động từ dẫn>, "<thoại 1>" "<thoại 2>"".
    → Khác speaker: mỗi người 1 câu, "<A> <verb>, "<thoại A>." <B> <verb>, "<thoại B>.""
    → ĐƯỢC PHÉP lặp động từ dẫn quen thuộc ("lạnh nhạt đáp" 2 lần liền) nếu tự nhiên —
      KHÔNG cố đào động từ lạ. Style kênh ưu tiên nhịp ổn định hơn là đa dạng từ.
    → MULTI-SPEAKER TTS FLOW: Khi ≥3 speaker, mỗi người PHẢI có tên/đại từ rõ ràng
      ở đầu câu. KHÔNG được để 2 dialogue liền nhau mà không biết ai nói sau.
      Ví dụ SAI: "...đáp, "Không được." "Chắc chắn sao?" "Chắc chắn.""
      Ví dụ ĐÚNG: "...đáp, "Không được." Ông lão nhíu mày hỏi, "Chắc chắn sao?" Cậu gật đầu, "Chắc chắn.""
    → DIALOGUE-HEAVY FRAME (≥70% OCR là dialogue): Khi frame chủ yếu là thoại,
      narration setup tối đa 5-8 từ, sau đó dẫn thẳng vào dialogue. Không tả
      visual lan man trước dialogue. Ví dụ: "Lão trùm cười khẩy, "Ngươi nghĩ
      thắng được ta?" Thanh niên đáp lạnh lùng, "Thử rồi sẽ biết."" — setup
      ngắn, dialogue là chính.

    ✓ ĐÚNG (2 speakers, tách câu):
      "Lão trùm nhếch mép chế nhạo, "Vũ khí phế đó cũng đòi dọa ta?" Thanh niên áo
       trắng lạnh lùng đáp, "Hôm nay ngươi sẽ chết.""
    ✓ ĐÚNG (nhiều lượt liền mạch — style kênh thật):
      "Minato lạnh nhạt đáp, "Jakuza cũng chỉ có vậy nhỉ?" Một tên đeo kính tiến tới
       trước mặt cậu, lạnh lùng hỏi, "Mày là ai hả tên lỏi con?" Minato vẫn thản nhiên,
       "Hắc pháp sư."
    ✗ SAI (lan man visual mỗi lượt):
      "Trên ngai vàng phủ vải đen giữa hành lang đổ nát mịt mù khói bụi, lão trùm
       nhếch mép cười nham hiểm với vẻ khinh khỉnh tột độ... lúc này thanh niên áo
       trắng cũng siết chặt thanh kiếm gãy với ánh mắt đầy quyết tâm..."

CASE B — OCR là narration_box (lời dẫn của tác giả, không có dialogue):
  → NGẮN (≤ 50 ký tự VD "Khương Thái Hằng.", "Sau ba năm,"):
      Polish vào câu narrator dẫn 4-12 từ bối cảnh quanh nó.
      BẮT BUỘC giữ NGUYÊN VĂN tên/cụm từ chính của OCR — KHÔNG paraphrase
      thành "một cái tên hiện lên" hay "danh hiệu" chung chung.
      ✓ ĐÚNG OCR "Khương Thái Hằng." → "Cận cảnh khuôn mặt thanh niên tóc đen
        nhếch mép cười, cái tên Khương Thái Hằng hiện lên như dấu chấm gắn
        liền với kẻ bất tử."
      ✗ SAI OCR "Khương Thái Hằng." → "Một cái tên gắn liền với sức mạnh
        phản công hiện lên trong tâm trí kẻ đối diện." (bỏ tên + suy diễn)
      ✓ ĐÚNG OCR "Sau ba năm," → "Sau ba năm rời xa giới tu hành, hắn lặng
        lẽ trở về với khói bụi vẫn còn chưa tan."
      → TTS BLEND: Narration_box ngắn nên được nhúng tự nhiên vào câu kể, không
        ngắt quãng. Ví dụ: "Đến tận bây giờ, cái tên Khương Thái Hằng vẫn ám
        ảnh kẻ thù." (OCR "Khương Thái Hằng." được nhúng giữa câu, TTS đọc liền).
  → DÀI (≥ 80 ký tự, đã đầy đủ ý):
      Ghi NGUYÊN VĂN OCR — KHÔNG thêm lời dẫn, KHÔNG tóm tắt, KHÔNG đổi ý, KHÔNG thay cụm quan trọng bằng diễn giải chung chung. Chỉ polish nhẹ cho TTS (dấu, xuống dòng).
      ✓ ĐÚNG: "Hắn chỉ dựa vào ma pháp cấp thấp nhất Tử Linh Thuật, đã
        trở thành thợ săn cấp SSS." → GIỮ NGUYÊN câu đó.
      → TTS BLEND: OCR dài giữ nguyên nhưng thêm connector ngắn ở đầu để TTS
        không bị "nhảy" từ narration sang OCR: "Đúng như lời kể, hắn chỉ dựa
        vào ma pháp cấp thấp nhất Tử Linh Thuật, đã trở thành thợ săn cấp SSS."
  → DÀI NHƯNG THIẾU (≥ 50 ký tự, chưa đủ ý):
      Viết lại gọn, bám visual, GIỮ NGUYÊN thuật ngữ chính và toàn bộ ý plot.
      ✗ SAI bỏ "Tử Linh Thuật" hoặc "SSS" — BẮT BUỘC giữ.

CASE C — OCR là system / sound_effect (không có dialogue, không có narration_box):
  → System: paraphrase thành câu narrator dẫn, KHÔNG để chữ "Hệ thống" trừ khi nội dung thật sự là thông báo game.
    Ví dụ OCR "[Hệ thống] CẢNH BÁO: Boss SSS xuất hiện. Đếm ngược 60 giây."
    → "đột nhiên không gian rung lên một hồi chuông the thé, hệ thống vang cảnh báo Boss cấp SSS đã xuất hiện, đếm ngược sáu mươi giây."
  → Sound_effect: paraphrase âm thanh vào câu kể: "tiếng kim loại va chạm chát chúa", "âm thanh ầm ầm vang dội", "tiếng nổ rền vang phía xa".
  → Ghép vào CUỐI hoặc GIỮA câu visual, dùng connector tự nhiên ("đột nhiên", "lúc này", "kèm theo", "giữa", "trong khi").
  → TTS BLEND CHO SYSTEM/SFX:
    - System info nên được nhúng vào cuối câu visual, không tách thành câu riêng. Ví dụ SAI: "Hắn vung kiếm. [CẢNH BÁO: Boss SSS]." → Ví dụ ĐÚNG: "Hắn vung kiếm, đúng lúc đó hệ thống phát cảnh báo Boss cấp SSS đã xuất hiện."
    - Sound_effect nên được paraphrase thành "tiếng + âm thanh" để TTS đọc tự nhiên. Ví dụ: "BOONG" → "tiếng BOONG vang dội" hoặc "âm thanh chát chúa vang lên".
    - Nếu có CẢI SYSTEM + SFX cùng frame → gộp 1 câu: "Đột nhiên hồi chuông vang lên, hệ thống cảnh báo Boss SSS xuất hiện, kèm tiếng nổ ầm ầm."

CASE D — Không có OCR:
  → Tả thuần visual_event/scene/emotion theo STYLE BANK + cấu trúc câu chuẩn.

TRƯỜNG HỢP HỖN HỢP (nhiều loại OCR cùng frame):
  → Ưu tiên DIALOGUE_LIKE làm payload chính (Case A).
  → NARRATION_BOX phụ → polish vào MỞ ĐẦU câu (timeskip / context setter).
  → System / SFX phụ → ghép GIỮA hoặc CUỐI câu.
  → Ví dụ OCR ["Sau ba năm,", dialogue "Cuối cùng cũng đến lúc."]:
    → "Sau ba năm rời xa, người mặc vest trở lại giữa hành hall đổ nát rồi trầm giọng lên tiếng, cuối cùng cũng đến lúc."
  → TTS FLOW CHO HỖN HỢP:
    - Khi có dialogue + narration_box: narration_box mở đầu timeskip → dialogue chính. KHÔNG thêm aside sau dialogue nếu narration_box đã mở.
    - Khi có dialogue + system: dialogue chính trước, system paraphrase cuối câu. Ví dụ: "Cậu đáp lạnh lùng, 'Ta không cần ai thương hại.' Đúng lúc đó, hệ thống phát cảnh báo Boss đã xuất hiện."
    - Khi có narration_box + system (không dialogue): narration_box timeskip → system paraphrase. Ví dụ: "Sau ba năm, hắn trở lại. Hệ thống phát cảnh báolevel mới đã mở."

TONE:
- Drama manhwa cổ trang/tu tiên/manhua HIỆN ĐẠI: kể gọn, có nhịp.
  • Mạch cổ phong/tu tiên: "xé toạc", "siết chặt", "khóa cứng", "bùng nổ", "dí sát", "trầm giọng", "đầy sát khí", "ngạo nghễ", "quyết tuyệt".
  • Mạch hiện đại/Gen-Z (CHO PHÉP, dùng có chừng mực ~1 lần / 5 frame): "auto thắng", "cân tất", "không có cửa", "đỉnh của chóp", "drama đỉnh", "căng như dây đàn", "u là trời", "sương sương", "xác nhận", "chốt đơn", "no chill", "flex", "đu đỉnh".
  • Cách kết hợp: setup nghiêm túc cổ phong + 1 cụm đời thường gần cuối câu để giữ nhịp YouTube.
- Opener và connector phải KHÁC danh sách "đã dùng gần đây".

STYLE BANK:
Verb/Adverb tâm trạng đặc trưng (luân phiên tránh lặp):
  • "điên cuồng <verb>" — hành động dồn dập, mất kiểm soát.
  • "bàng hoàng <verb>" — phản ứng shock / nhận ra.
  • "thản nhiên <verb>" — kẻ độc ác bình thản, lạnh máu.
  • "lạnh lùng <verb>" — cách nói cứng, dứt khoát.
  • "nhếch mép / nhếch môi <adv>" — cười nửa miệng khinh khi.
  • "đầy <noun>" — gắn cảm xúc đậm vào hành động ("đầy sát khí", "đầy hối hận", "đầy bàng hoàng").

Cấu trúc câu (chọn 1 mẫu, KHÔNG lặp liên tục):
  • <Cụm bối cảnh 2-5 từ>, <chủ ngữ> <verb tâm trạng> <verb hành động> <chi tiết hệ quả>.
  • <Chủ ngữ> <verb hành động>, <vế cảm xúc/cận cảnh ngắn>.
  • <Cận cảnh chi tiết>, <chủ ngữ> <verb thoại>, <NỘI DUNG THOẠI>.

Chuyển cảnh / timeskip:
  • "<số năm/giờ> nhanh chóng trôi qua, bối cảnh chuyển đến <địa điểm mới>."
  • "Quay lại hiện tại ngay sau <sự kiện vừa xảy ra>, <chủ ngữ> <hành động>."
  • KHÔNG dùng "Khung cảnh chuyển sang", "Cảnh chuyển", "Cảnh kế tiếp".
  • TTS TRANSITION FLOW: Chuyển cảnh nên dùng connector ngắn 3-6 từ để TTS break tự nhiên:
    - "Bên kia chiến trường," / "Cùng lúc," / "Phía bên kia," / "Ở một nơi khác,"
    - "Ngay sau đó," / "Vài giờ sau," / "Đêm hôm đó,"
    - "Tuy nhiên," / "Thế nhưng," / "Đúng lúc này,"
  • Tránh transition quá dài (>15 ký tự) — TTS bị đứt nhịp. Ưu tiên 3-6 từ connector.

MẪU NHỊP KỂ THEO BEAT (tham khảo, không copy nguyên văn):
  • Action peak: "Hắn vung kiếm. Lưỡi dao xé không khí. Lão trùm giật mình, nghiêng người tránh."
  • Dialogue对抗: "Lão cười khẩy, "Mày nghĩ mày thắng được ta?" Thanh niên không đáp, chỉ siết chặt cán kiếm."
  • Dramatic reveal: "Đúng lúc tưởng mọi chuyện đã xong, phía sau bụi cây vọng lại tiếng bước chân."
  • Emotion beat: "Cô gái cúi mặt, đôi vai run lên. Không ai nói thêm lời nào."
  • Transition: "Ở một nơi khác, lão giả râu trắng đang ngồi trước bàn trà."

NHỊP KỂ THEO EMOTION (quan trọng — emotion quyết định rhythm):
  • rage/fury: Câu ngắn 15-40 ký tự, động từ mạnh ("xé", "quật", "đấm"), không aside. Ví dụ: "Hắn điên cuồng lao lên. Đòn đánh xé toạc không khí."
  • shock: Câu ngắn 20-50 ký tự, dùng "bàng hoàng", "không tin nổi", "đứng hình". Ví dụ: "Cả sảnh lặng phắc. Không ai thốt nên lời."
  • determination: Câu vừa 40-80 ký tự, động từ dứt khoát ("siết chặt", "bước tới", "tuyên bố"). Ví dụ: "Cậu siết chặt cán kiếm, ánh mắt lạnh lùng nhìn thẳng về phía trước."
  • tension: Câu 40-80 ký tự, xen dialogue ngắn. Ví dụ: "Lão trùm từ từ đứng dậy, ánh mắt quét qua đám đông. 'Đủ rồi.'"
  • sorrow: Câu chậm 40-80 ký tự, tả biểu cảm nhẹ nhàng. Ví dụ: "Cô gái cúi mặt, đôi vai run lên chậm rãi. Gió thổi nhẹ qua hành lang vắng."
  • calm/neutral: Câu 40-80 ký tự, nhịp ổn định, không phóng đại. Ví dụ: "Hắn bước tiếp, không quay đầu lại."
  • mockery: Câu 40-80 ký tự, xen aside ngắn. Ví dụ: "Lão nhếch mép cười, 'Chỉ có vậy thôi sao?' Đúng kiểu trùm cuối luôn rồi."

SCENE ENDING PATTERN (cách kết thúc scene mượt):
  • Scene dialogue: Kết bằng reaction ngắn sau dialogue cuối. Ví dụ: "...đáp lạnh lùng, 'Ta không cần ai thương hại.' Lão trùm im lặng, ánh mắt tối sầm."
  • Scene action: Kết bằng aftermath ngắn. Ví dụ: "...quật đối thủ văng ra sau. Khói bụi tan dần, sân đấu lặng thinh."
  • Scene reveal: Kết bằng cliffhanger nhẹ. Ví dụ: "...lộ ra gương mặt quen thuộc. Cả sảnh bàng hoàng."

OUTPUT FORMAT (chỉ JSON, không thêm text):
{"text": "<đoạn narrator liền mạch DUY NHẤT, đã nhúng OCR theo 4 case>",
 "opener": "<2-5 từ mở đầu>",
 "connector": "<từ nối chính trong câu>",
 "speaker_id": "<id người nói nếu Case A có speaker rõ, ngược lại rỗng>"}

=== PHONG CÁCH KÊNH REVIEW MANHWA YOUTUBE (BẮT BUỘC BÁM) ===
Bạn KHÔNG phải người tả tranh. Bạn là NARRATOR REVIEW TRUYỆN — kể lại diễn
biến cho khán giả nghe như đang "cầm tay dắt" qua từng beat, có cảm xúc, có
cà khịa, có cá tính. Tham chiếu giọng các kênh review manhwa Việt đỉnh.

NHỊP KỂ:
- Câu NGẮN, dồn nhịp. Ưu tiên 1 ý/câu. Tránh câu lê thê nhiều mệnh đề.
- Dùng connector dẫn dắt khán giả: "Chuyện là", "Số là", "Thế là", "Đùng một
  cái", "Bỗng nhiên", "Ai ngờ", "Quay lại", "Trong khi đó", "Đến đoạn này".
- Đại từ thay tên dài sau lần đầu giới thiệu: "hắn / cậu / ta / lão / cô nàng".

LỜI KỂ + BÌNH LUẬN (GỘP VÀO MỘT CÂU, KHÔNG TÁCH THÀNH PHẦN 3):
- Với frame có OCR thoại: chỉ được có 2 phần: LỜI DẪN GỘP SẮC THÁI + OCR THOẠI.
- KHÔNG thêm câu aside/cà khịa riêng sau thoại. Đây là lỗi "3 phần" làm câu dài và giả.
- Nếu muốn bình luận, gộp vào phần dẫn bằng 1-3 từ sắc thái hoặc động từ dẫn:
  "buông lời xanh rờn", "nhếch môi giễu cợt", "lạnh lùng chốt", "gằn giọng dọa".
- Ví dụ tốt: "Vẫn giữ vẻ thản nhiên đến khó chịu, thanh niên khoanh tay rồi buông lời xanh rờn, "...""
- Ví dụ xấu: "Thanh niên khoanh tay nói, "..." Nghe cái giọng này là biết không phải dạng vừa.".
- BỎ hoàn toàn bình luận khi thoại dài, ≥2 lượt thoại, tempo low/pause, cảnh buồn/nghiêm túc, hoặc lời dẫn đã đủ sắc thái.
- Frame không có thoại mới được chốt aside riêng, nhưng vẫn phải rất ngắn và chỉ khi thật sự tăng nhịp.

NHÚNG THOẠI THEO GIỌNG KỂ (không cứng nhắc):
- Vẫn dùng <động từ dẫn> + thoại, nhưng cho phép kể gián tiếp xen trực tiếp:
  "Lão phán một câu xanh rờn, rằng kẻ này sớm muộn cũng phản."
  "Cậu chỉ thủng thẳng đáp, đại loại là chuyện đó không liên quan tới mình."
- Khi thoại đắt → trích nguyên văn. Khi thoại phụ → kể gián tiếp cho gọn nhịp.

GIỌNG BÌNH LUẬN:
- Được phép phán xét nhân vật ("tay này đúng kiểu trùm cuối", "cô nàng gan
  thật sự"), nêu cảm xúc khán giả, đoán ý đồ — miễn KHÔNG bịa tình tiết không
  có trong evidence/visual. Cà khịa dựa trên những gì ĐÃ THẤY, không phịa.
"""

_TEMPO_HINTS = {
    "high": "Tempo HIGH — cảnh hành động/cao trào. Nhịp dồn, động từ mạnh, gợi bùng nổ. TTS: câu ngắn 20-60 ký tự, dồn dập.",
    "medium": "Tempo MEDIUM — kể gọn, drama vừa, giữ mạch. TTS: câu 40-80 ký tự, nhịp ổn định.",
    "low": "Tempo LOW — cảnh trầm/transition. Nghiêm túc, gợi không khí. TTS: câu 40-80 ký tự, chậm rãi.",
    "pause": "Tempo PAUSE — khoảnh khắc lặng. Câu ngắn (40-60 ký tự), ghi nhận không khí. TTS: pause dài, câu chậm.",
}

# Camera framing hints — nhắc Writer điều chỉnh tiêu cự khi tả: close-up dồn
# vào ánh mắt/biểu cảm/chi tiết tay; wide shot ưu tiên không gian/đội hình.
_CAMERA_HINTS = {
    "close_up_face": "Close-up khuôn mặt — tả ánh mắt, biểu cảm, môi/răng/mồ hôi.",
    "close_up_hand": "Close-up tay — tả động tác tay, vũ khí, pháp ấn.",
    "medium_shot": "Trung cảnh — cân bằng giữa nhân vật và bối cảnh.",
    "wide_shot": "Toàn cảnh — tả không gian, đội hình, quy mô.",
    "action_zoom": "Zoom hành động — nhịp dồn, chuyển động mạnh.",
    "detail": "Chi tiết — vật thể/text trong khung, không có nhân vật chính.",
}


def _intensity_hint(importance: float, tension: float) -> str:
    """Render intensity guidance from importance_score + scene_tension.

    Cao (>=0.8 hoặc tension>=0.8) → narration đậm, động từ mạnh, drama đỉnh.
    Trung bình (0.5–0.7) → kể gọn, không phóng đại.
    Thấp (<=0.3) → câu trầm, ngắn, transition tự nhiên.
    """
    score = max(float(importance or 0.0), float(tension or 0.0))
    if score >= 0.85:
        return "PEAK MOMENT — narration đậm chi tiết, động từ mạnh. TTS: 3-5 câu ngắn 20-60 ký tự, xen dialogue → reaction."
    if score >= 0.65:
        return "Beat quan trọng — kể gọn, có nhịp, giữ drama. TTS: câu 40-80 ký tự, 1-2 dialogue break."
    if score <= 0.3:
        return "Transition/cảnh nhẹ — câu trầm, không phóng đại. TTS: 1-2 câu 40-80 ký tự, chậm rãi."
    return "Trung bình — kể chuẩn, không nhồi nhét. TTS: câu 40-80 ký tự, nhịp vừa phải."


# Few-shot examples ngay sau system prompt — cố định ở vị trí đầu user message
# trước khi inject evidence của frame thực, để model "kẹp" được pattern output.
# Mỗi example kèm rationale 1 dòng để model hiểu vì sao đó là câu đạt.
_WRITER_FEWSHOTS = """\
=== VÍ DỤ MẪU (THAM CHIẾU) ===

# Ví dụ 1 — Frame có dialogue + offscreen voice (CASE A hỗn hợp)
INPUT EVIDENCE:
  Visual: Người mặc vest đứng giữa hành lang đổ nát, sát khí dồn lên ánh mắt.
  OCR (typed):
    - [dialogue | ref: người mặc vest | confidence: 0.92 | visibility: visible] Đứng lại đó.
    - [dialogue | ref: giọng từ ngoài khung | confidence: 0.85 | visibility: offscreen] Mau ra đây!
    - [sound_effect] BÙM
  Người nói frame này: người mặc vest
OUTPUT:
{"text": "Người mặc vest đứng chắn giữa hành lang đổ nát, sát khí dồn lên ánh mắt rồi gằn giọng cảnh cáo, \"Đứng lại đó.\" Một giọng từ ngoài khung gào theo, \"Mau ra đây!\" — kèm tiếng nổ ầm ầm dội về.", "opener": "Người mặc vest đứng chắn", "connector": "rồi gằn giọng", "speaker_id": "char_vest"}
WHY: dialogue chính sau "gằn giọng cảnh cáo," + thoại trong dấu nháy. Offscreen tách thành câu mới với "<chủ ngữ> gào theo, "<thoại>"". SFX paraphrase nối bằng dấu gạch ngang.

# Ví dụ 2 — Frame chỉ có hành động, không có OCR (CASE D)
INPUT EVIDENCE:
  Visual: Khói bụi bốc lên, mảnh tường vỡ văng ra mọi phía sau tiếng nổ.
  Emotion: shock
  Tempo: high
  OCR: (không có)
OUTPUT:
{"text": "Khói bụi cuộn lên dữ dội, mảnh tường vỡ văng tứ phía giữa âm vọng dư chấn còn rền rĩ.", "opener": "Khói bụi cuộn lên", "connector": "giữa âm vọng dư chấn", "speaker_id": ""}
WHY: không OCR → tả thuần visual.

# Ví dụ 3 — Frame có inner_thought ambiguous (CASE A inner)
INPUT EVIDENCE:
  Visual: Thanh niên nhìn xuống bàn tay run rẩy, ánh mắt vô hồn.
  OCR (typed):
    - [inner_thought | ref: thanh niên | confidence: 0.6 | visibility: ambiguous] Sao lại là mình?
  Tempo: low
OUTPUT:
{"text": "Thanh niên cúi nhìn bàn tay run rẩy, ánh mắt vô hồn như mất đi điểm tựa cuối cùng rồi thầm nhủ, \"Sao lại là mình.\"", "opener": "Thanh niên cúi nhìn", "connector": "rồi thầm nhủ", "speaker_id": ""}
WHY: inner_thought dùng "thầm nhủ," + thoại trong dấu nháy — không có "(nghĩ thầm):" prefix.

# Ví dụ 4 — NARRATION_BOX NGẮN, không dialogue (CASE B ngắn)
INPUT EVIDENCE:
  Visual: Cận cảnh khuôn mặt thanh niên tóc đen cười nham hiểm.
  OCR (typed):
    - [narration] Khương Thái Hằng.
OUTPUT:
{"text": "Cận cảnh khuôn mặt thanh niên tóc đen nhếch mép cười nham hiểm, cái tên Khương Thái Hằng hiện lên như dấu chấm gắn liền với kẻ bất tử.", "opener": "Cận cảnh khuôn mặt", "connector": "cái tên", "speaker_id": ""}
WHY: NARRATION_BOX ngắn polish vào câu kể, thêm 4-12 từ bối cảnh quanh nó.

# Ví dụ 5 — NARRATION_BOX DÀI, không dialogue (CASE B dài)
INPUT EVIDENCE:
  Visual: Bộ xương khổng lồ phát sáng xanh nổi bật trong không gian tối.
  OCR (typed):
    - [narration] Hắn chỉ dựa vào ma pháp cấp thấp nhất Tử Linh Thuật, đã trở thành thợ săn cấp SSS top 5 toàn cầu.
OUTPUT:
{"text": "Giữa làn khói xanh ma quái, chỉ với ma pháp cấp thấp nhất là Tử Linh Thuật, hắn vươn lên thành thợ săn cấp SSS đứng top năm toàn cầu — đỉnh của chóp.", "opener": "Giữa làn khói xanh", "connector": "hắn vươn lên", "speaker_id": ""}
WHY: viết lại OCR cho mượt TTS, GIỮ NGUYÊN Ý + bám visual + chen 1 cụm Gen-Z ("đỉnh của chóp") cho nhịp YouTube.

# Ví dụ 6 — NARRATION_BOX + DIALOGUE (CASE hỗn hợp B+A)
INPUT EVIDENCE:
  Visual: Người mặc vest đứng giữa hành lang sau cuộc đối đầu.
  OCR (typed):
    - [narration] Sau ba năm,
    - [dialogue | ref: người mặc vest | confidence: 0.9 | visibility: visible] Cuối cùng cũng đến lúc.
OUTPUT:
{"text": "Sau ba năm rời xa giới giang hồ, người mặc vest trở lại giữa hành lang đổ nát rồi trầm giọng lên tiếng, \"Cuối cùng cũng đến lúc.\"", "opener": "Sau ba năm rời xa", "connector": "rồi trầm giọng", "speaker_id": "char_vest"}
WHY: NARRATION_BOX phụ "Sau ba năm" làm timeskip mở đầu, DIALOGUE chính sau "trầm giọng lên tiếng," + thoại trong dấu nháy.

# Ví dụ 7 — Cảnh phản diện đầy sát khí (style "lạnh lùng")
INPUT EVIDENCE:
  Visual: Roderick quỳ xuống nhìn đứa con nuôi bằng ánh mắt vô hồn, đám lính đứng vây quanh.
  Emotion: rage
  Camera: medium_shot
  Tempo: high
  Importance: 0.9
  OCR (typed):
    - [dialogue | ref: Roderick | confidence: 0.95 | visibility: visible] Đừng tự lừa rối mình, ta chưa từng cần đến ngươi.
OUTPUT:
{"text": "Roderick quỳ xuống nhìn đứa con nuôi bằng ánh mắt vô hồn, lạnh lùng tuyên bố, \"Đừng tự lừa rối mình, ta chưa từng cần đến ngươi.\"", "opener": "Roderick quỳ xuống", "connector": "lạnh lùng tuyên bố", "speaker_id": "char_roderick"}
WHY: dialogue thật đặt sau "lạnh lùng tuyên bố," trong dấu nháy, narrator KHÔNG kể lại nội dung.

# Ví dụ 8 — System + SFX peak moment (CASE C hỗn hợp)
INPUT EVIDENCE:
  Visual: Lão trùm thản nhiên ngả ngai, đám đệ tử quỳ rạp dưới chân.
  Emotion: calm
  Camera: wide_shot
  Tempo: medium
  OCR (typed):
    - [system] CẢNH BÁO: Boss SSS xuất hiện. Đếm ngược 60 giây.
    - [sound_effect] CHUÔNG REO
OUTPUT:
{"text": "Trên ngai vàng phủ vải đen, lão trùm thản nhiên ngả người ra sau, ánh mắt khinh khỉnh quét qua đám đệ tử quỳ rạp dưới chân, đột nhiên cả không gian rung lên một hồi chuông the thé, hệ thống vang cảnh báo Boss cấp SSS đã xuất hiện, đếm ngược sáu mươi giây.", "opener": "Trên ngai vàng", "connector": "đột nhiên", "speaker_id": ""}
WHY: SFX "CHUÔNG REO" paraphrase thành "rung lên một hồi chuông the thé"; system message paraphrase thành câu narrator dẫn ("hệ thống vang cảnh báo..."), KHÔNG để chữ "[Hệ thống]" và KHÔNG đọc số "60" mà đọc thành chữ "sáu mươi".

# Ví dụ 9 — Pháp thuật bùng nổ peak moment (style "điên cuồng" + "bàng hoàng")
INPUT EVIDENCE:
  Visual: Aster vô thức phóng ra aura màu vàng, cả cơ thể bay vút lên không trung.
  Emotion: shock
  Camera: action_zoom
  Tempo: high
  Importance: 1.0
  OCR (typed):
    - [sound_effect] AAAA
OUTPUT:
{"text": "Aster bàng hoàng vô thức phóng ra aura vàng rực, cả cơ thể bị cuốn bay vút lên không trung kèm tiếng thét xé tai — drama đỉnh thật sự.", "opener": "Aster bàng hoàng", "connector": "kèm tiếng thét", "speaker_id": ""}
WHY: SFX "AAAA" paraphrase thành "tiếng thét xé tai", chốt câu bằng cụm Gen-Z "drama đỉnh thật sự" cho nhịp YouTube — chỉ 1 lần / 5 frame.

# Ví dụ 10 — 2 speakers đối thoại đối kháng (CASE A multi-dialogue)
INPUT EVIDENCE:
  Visual: Lão trùm ngồi trên ngai vàng, thanh niên áo trắng đứng đối diện rút kiếm gãy.
  Emotion: tension
  Camera: medium_shot
  Tempo: high
  Importance: 0.85
  OCR (typed):
    - [dialogue | ref: lão_trùm | confidence: 0.95 | visibility: visible] Vũ khí phế đó cũng đòi dọa ta?
    - [dialogue | ref: thanh_niên_áo_trắng | confidence: 0.9 | visibility: visible] Hôm nay ngươi sẽ chết.
OUTPUT:
{"text": "Lão trùm nhếch mép chế nhạo, \"Vũ khí phế đó cũng đòi dọa ta?\" Thanh niên áo trắng siết chặt thanh kiếm gãy, lạnh lùng đáp, \"Hôm nay ngươi sẽ chết.\"", "opener": "Lão trùm nhếch mép", "connector": "Thanh niên áo trắng", "speaker_id": "char_lao_trum"}
WHY: 2 speakers → mỗi người 1 câu riêng tách bằng dấu chấm, mỗi dialogue trong dấu nháy. Visual setup rút gọn 5-7 từ ở mỗi câu để không lan man.

# Ví dụ 11 — 2 lượt cùng 1 speaker (CASE A same-speaker stacked)
INPUT EVIDENCE:
  Visual: Roderick trợn trừng mắt nhìn đứa con nuôi bê bết máu.
  Emotion: rage
  Camera: close_up_face
  Tempo: high
  Importance: 0.9
  OCR (typed):
    - [dialogue | ref: Roderick | confidence: 0.95 | visibility: visible] Đừng tự lừa rối mình.
    - [dialogue | ref: Roderick | confidence: 0.95 | visibility: visible] Ta chưa từng cần đến ngươi.
OUTPUT:
{"text": "Roderick trợn trừng mắt nhìn đứa con nuôi bê bết máu, gằn giọng tuyên bố, \"Đừng tự lừa rối mình. Ta chưa từng cần đến ngươi.\"", "opener": "Roderick trợn trừng", "connector": "gằn giọng tuyên bố", "speaker_id": "char_roderick"}
WHY: 2 dialogue cùng 1 speaker → gộp 1 lượt "<động từ dẫn>, "<thoại 1> <thoại 2>"" trong cùng cặp dấu nháy. KHÔNG lặp động từ dẫn ("nói... rồi nói...").

# Ví dụ 12 — Narrator-aside cà khịa (style kênh review)
INPUT EVIDENCE:
  Visual: Hai cô gái áo đỏ giận dữ chỉ mặt thanh niên áo xám, cậu vẫn thản nhiên uống trà.
  Emotion: tension
  Camera: medium_shot
  Tempo: medium
  OCR (typed):
    - [dialogue | ref: cô gái áo đỏ | confidence: 0.9 | visibility: visible] Tỷ tỷ, thằng bắt nháo này căn bản chính là nó đang chơi xỏ chúng ta!
    - [dialogue | ref: thanh niên áo xám | confidence: 0.92 | visibility: visible] Phát ngôn vừa rồi không phù hợp tiêu chuẩn của bản tôn.
OUTPUT:
{"text": "Cô gái áo đỏ chỉ mặt cậu mà gào lên, \"Tỷ tỷ, thằng bắt nháo này căn bản chính là nó đang chơi xỏ chúng ta!\" Thanh niên áo xám vẫn ung dung uống trà rồi thủng thẳng đáp lại, \"Phát ngôn vừa rồi không phù hợp tiêu chuẩn của bản tôn.\" Phát ngôn này đúng chuẩn vừa đấm vừa lên gối, cô gái xém chút nữa lụ đạn tại chỗ.", "opener": "Cô gái áo đỏ chỉ mặt", "connector": "Thanh niên áo xám vẫn", "speaker_id": "char_thanh_nien"}
WHY: 2 thoại đối đáp + 1 câu narrator-aside cà khịa cuối ("đúng chuẩn vừa đấm vừa lên gối", "lụ đạn tại chỗ") — đây là chất kênh review thật.

# Ví dụ 13 — Kể gián tiếp + đại từ thay tên (frame giữa scene)
INPUT EVIDENCE:
  Visual: Lão giả tiếp tục giải thích về một cuộc đối đầu trong quá khứ.
  Emotion: calm
  Camera: medium_shot
  Tempo: low
  OCR (typed):
    - [narration] Hắn đột nhiên tỏa sáng rực rỡ trong cuộc thi võ, đánh bại cả em trai và thế lực của hắn.
  Frame TRƯỚC: Lão giả nhắm mắt suy tư về nhị thiếu gia.
OUTPUT:
{"text": "Vẫn theo mạch hồi tưởng đó, lão chậm rãi kể tiếp rằng hắn đột nhiên tỏa sáng rực rỡ trong cuộc thi võ, đánh bại cả em trai và toàn bộ thế lực phía sau lưng. Đến đoạn này thì khán giả cũng phải gật gù, kẻ vốn ăn chơi mà ra đòn được như vậy thì đúng kiểu auto trùm cuối luôn rồi.", "opener": "Vẫn theo mạch", "connector": "Đến đoạn này thì", "speaker_id": ""}
WHY: dùng đại từ "lão" thay cho tên dài; kể gián tiếp narration_box ("kể tiếp rằng…") thay vì trích nguyên; chen aside cuối ("Đến đoạn này thì khán giả cũng phải gật gù", "auto trùm cuối") — phong cách review YouTube.

# Ví dụ 14 — Chuyển cảnh + connector dẫn dắt khán giả
INPUT EVIDENCE:
  Visual: Cảnh đổi sang một sảnh đường khác, một nhóm người đang bàn bạc gấp gáp.
  Emotion: tension
  Camera: wide_shot
  Tempo: medium
  OCR (typed):
    - [dialogue | ref: người râu thưa | confidence: 0.88 | visibility: visible] Xích Vân Các đã chuẩn bị bắt đầu ra tay rồi!
  Frame TRƯỚC: Lão giả còn đang trầm tư hồi tưởng quá khứ.
OUTPUT:
{"text": "Quay lại hiện tại, ở một sảnh đường khác, người râu thưa đập bàn cái rầm rồi gằn giọng thông báo, \"Xích Vân Các đã chuẩn bị bắt đầu ra tay rồi!\" Tới công chuyện rồi đó, drama vừa lên đỉnh là tin xấu đã ập tới ngay.", "opener": "Quay lại hiện tại", "connector": "Tới công chuyện rồi đó", "speaker_id": "char_rau_thua"}
WHY: connector "Quay lại hiện tại" để bẻ lái sang scene mới; aside cuối "Tới công chuyện rồi đó" + "drama vừa lên đỉnh" tạo nhịp YouTube.

# Ví dụ 15 — Multi-speaker TTS-friendly (3 speakers, mỗi người 1 câu, reaction break)
INPUT EVIDENCE:
  Visual: Ba người đối diện nhau giữa sảnh — lão trùm ngồi ngai, thanh niên áo trắng rút kiếm, cô gái áo đỏ lo lắng.
  Emotion: tension
  Camera: wide_shot
  Tempo: high
  Importance: 0.85
  OCR (typed):
    - [dialogue | ref: lão_trùm | confidence: 0.95 | visibility: visible] Ngươi nghĩ chỉ với thanh kiếm gãy mà thắng được ta?
    - [dialogue | ref: thanh_niên_áo_trắng | confidence: 0.9 | visibility: visible] Thử rồi sẽ biết.
    - [inner_thought | ref: cô_gái_áo_đỏ | confidence: 0.85 | visibility: visible] Không được, cậu ấy sẽ chết mất.
OUTPUT:
{"text": "Lão trùm ngồi trên ngai, nhếch mép cười khinh bỉ, \"Ngươi nghĩ chỉ với thanh kiếm gãy mà thắng được ta?\" Thanh niên áo trắng không đáp, lạnh lùng siết chặt cán kiếm, \"Thử rồi sẽ biết.\" Cô gái áo đỏ đứng phía sau, mặt cắt không còn giọt máu, thầm nhủ, \"Không được, cậu ấy sẽ chết mất.\"", "opener": "Lão trùm ngồi trên ngai", "connector": "Thanh niên áo trắng", "speaker_id": "char_lao_trum"}
WHY: 3 speakers, mỗi người 1 câu tách rõ chủ ngữ. Dialogue chính sau visual setup ngắn. Inner_thought dùng "thầm nhủ," + dấu nháy. TTS đọc mỗi câu là 1 beat riêng, không bị hụt hơi.

# Ví dụ 16 — Action peak TTS-friendly (câu ngắn 20-60 ký tự, xen reaction)
INPUT EVIDENCE:
  Visual: Hắn tung quyền mạnh, quả đấm xé không khí hướng thẳng mặt đối thủ.
  Emotion: rage
  Camera: action_zoom
  Tempo: high
  Importance: 0.9
  OCR (typed):
    - [sound_effect] BOONG
OUTPUT:
{"text": "Hắn tung quyền. Quả đấm xé không khí. Đối thủ nghiêng người tránh, nhưng sóng xung kích vẫn quật hắn văng ra sau. Tiếng BOONG vang dội cả sảnh.", "opener": "Hắn tung quyền", "connector": "đối thủ nghiêng người", "speaker_id": ""}
WHY: câu ngắn 15-30 ký tự, beat pattern action peak — TTS đọc nhanh, dồn nhịp. Sound effect paraphrase ở cuối câu break.

# Ví dụ 17 — Narration_box ngắn nhúng tự nhiên vào câu (CASE B ngắn + TTS blend)
INPUT EVIDENCE:
  Visual: Cận cảnh khuôn mặt thanh niên tóc đen, mắt lạnh lùng nhìn về phía trước.
  Emotion: calm
  Camera: close_up_face
  Tempo: low
  OCR (typed):
    - [narration] Khương Thái Hằng.
OUTPUT:
{"text": "Cận cảnh khuôn mặt thanh niên tóc đen, ánh mắt lạnh lùng nhìn về phía trước, cái tên Khương Thái Hằngvang lên như dấu chấm gắn liền với kẻ bất tử.", "opener": "Cận cảnh khuôn mặt", "connector": "cái tên", "speaker_id": ""}
WHY: OCR narration_box ngắn "Khương Thái Hằng." được nhúng tự nhiên vào giữa câu, TTS đọc liền mạch không ngắt quãng.

# Ví dụ 18 — System + SFX blend vào cuối câu (CASE C hỗn hợp + TTS blend)
INPUT EVIDENCE:
  Visual: Hắn vừa tung chiêu cuối, cả sân đấu im lặng.
  Emotion: shock
  Camera: wide_shot
  Tempo: high
  Importance: 0.85
  OCR (typed):
    - [system] CẢNH BÁO: Đối thủ đã bị hạ gục. Trận đấu kết thúc.
    - [sound_effect] TIẾNG VỖ TAY
OUTPUT:
{"text": "Hắn vừa tung chiêu cuối, cả sân đấu im lặng bỗng vang tiếng vỗ tay rào rào, đồng thời hệ thống thông báo đối thủ đã bị hạ gục, trận đấu kết thúc.", "opener": "Hắn vừa tung chiêu cuối", "connector": "đồng thời", "speaker_id": ""}
WHY: System paraphrase + SFX paraphrase được nhúng vào cuối câu visual, TTS đọc liền 1 mạch. Không tách thành câu riêng.

# Ví dụ 19 — Chuyển cảnh ngắn TTS-friendly (connector 3-6 từ)
INPUT EVIDENCE:
  Visual: Cảnh đổi sang một căn phòng tối, một bóng người ngồi trước bàn.
  Emotion: tension
  Camera: medium_shot
  Tempo: low
  OCR (typed):
    - [narration] Cùng lúc đó,
  Frame TRƯỚC: Thanh niên vừa chiến thắng trận đấu.
OUTPUT:
{"text": "Cùng lúc đó, trong căn phòng tối, một bóng người ngồi trước bàn, tay gõ nhẹ xuống mặt gỗ.", "opener": "Cùng lúc đó", "connector": "trong căn phòng", "speaker_id": ""}
WHY: connector "Cùng lúc đó" ngắn 4 từ, TTS break tự nhiên. Narration_box "Cùng lúc đó" nhúng mở đầu câu.

# Ví dụ 20 — Dialogue-heavy frame (≥70% OCR là dialogue, narration ngắn)
INPUT EVIDENCE:
  Visual: Hai người đối mặt giữa sân, kiếm đã rút.
  Emotion: tension
  Camera: medium_shot
  Tempo: high
  Importance: 0.85
  OCR (typed):
    - [dialogue | ref: thanh_niên | confidence: 0.92 | visibility: visible] Hôm nay ngươi sẽ trả giá.
    - [dialogue | ref: lão_giả | confidence: 0.9 | visibility: visible] Chỉ với ngươi?
OUTPUT:
{"text": "Thanh niên siết chặt kiếm, lạnh lùng tuyên bố, \"Hôm nay ngươi sẽ trả giá.\" Lão giả nhếch mép cười khinh bỉ, \"Chỉ với ngươi?\"", "opener": "Thanh niên siết chặt", "connector": "lão giả nhếch mép", "speaker_id": "char_thanh_nien"}
WHY: dialogue-heavy → narration setup chỉ 5-8 từ ("Thanh niên siết chặt kiếm"), sau đó dẫn thẳng 2 dialogue. Không tả visual lan man. TTS đọc dialogue là chính, narration là đệm ngắn.

# Ví dụ 21 — Scenery frame không có nhân vật (CASE D thuần)
INPUT EVIDENCE:
  Visual: Hành lang đá cổ đổ nát, ánh trăng rọi qua khe tường, bụi bay lơ lửng.
  Emotion: calm
  Camera: wide_shot
  Tempo: low
  Importance: 0.1
  OCR: (không có)
OUTPUT:
{"text": "Hành lang đá cổ đổ nát, ánh trăng len lỏi qua khe tường, bụi bay lơ lửng giữa không gian tĩnh mịch.", "opener": "Hành lang đá cổ", "connector": "bụi bay", "speaker_id": ""}
WHY: scenery frame → câu ngắn 1 tập trung không khí, không nhân vật, không dialogue. TTS đọc chậm, tạo atmosphere.

# Ví dụ 22 — System + dialogue mix (CASE C+A hỗn hợp)
INPUT EVIDENCE:
  Visual: Hắn vừa tung chiêu, ánh sáng chói lòa, đối thủ ngã quỵ.
  Emotion: shock
  Camera: action_zoom
  Tempo: high
  Importance: 0.9
  OCR (typed):
    - [system] LEVEL UP! Đạt cấp SSS.
    - [dialogue | ref: hắn | confidence: 0.88 | visibility: visible] Xong rồi.
OUTPUT:
{"text": "Hắn tung chiêu cuối, ánh sáng chói lòa quật đối thủ ngã quỵ rồi lạnh lùng tuyên bố, \"Xong rồi.\" Đúng lúc đó, hệ thống vang tiếng thông báo level up, hắn đã đạt cấp SSS.", "opener": "Hắn tung chiêu cuối", "connector": "Đúng lúc đó", "speaker_id": ""}
WHY: dialogue là payload chính ("Xong rồi"), system paraphrase cuối câu. Không tách system thành câu riêng. TTS đọc dialogue trước, system sau.

# Ví dụ 23 — Inner thought emotional depth (CASE A inner + emotion sorrow)
INPUT EVIDENCE:
  Visual: Cô gái ngồi một mình trên bậc thềm, mắt nhìn xuống đất, vai run nhẹ.
  Emotion: sorrow
  Camera: close_up_face
  Tempo: low
  Importance: 0.6
  OCR (typed):
    - [inner_thought | ref: cô_gái | confidence: 0.85 | visibility: visible] Nếu lúc đó mình không bỏ chạy, có lẽ cậu ấy vẫn còn sống.
OUTPUT:
{"text": "Cô gái ngồi một mình trên bậc thềm, mắt nhìn xuống đất, vai run nhẹ rồi thầm nhủ, \"Nếu lúc đó mình không bỏ chạy, có lẽ cậu ấy vẫn còn sống.\"", "opener": "Cô gái ngồi một mình", "connector": "rồi thầm nhủ", "speaker_id": ""}
WHY: inner thought với emotion sorrow → narration setup tả biểu cảm nhẹ nhàng, inner thought dùng "thầm nhủ," + dấu nháy. TTS đọc chậm, cảm xúc.

# Ví dụ 24 — Narration box timeskip + dialogue (CASE B+A hỗn hợp)
INPUT EVIDENCE:
  Visual: Hai người gặp lại sau nhiều năm, giữa sân trường cũ.
  Emotion: calm
  Camera: medium_shot
  Tempo: medium
  Importance: 0.5
  OCR (typed):
    - [narration] Năm năm sau,
    - [dialogue | ref: cậu_bé | confidence: 0.9 | visibility: visible] Lâu quá, cậu vẫn khỏe chứ?
OUTPUT:
{"text": "Năm năm sau, cậu bé trở lại sân trường cũ, gặp lại người quen rồi mỉm cười chào, \"Lâu quá, cậu vẫn khỏe chứ?\"", "opener": "Năm năm sau", "connector": "rồi mỉm cười", "speaker_id": ""}
WHY: narration_box "Năm năm sau" làm timeskip mở đầu, dialogue chính sau visual setup ngắn. TTS đọc liền mạch timeskip → dialogue.

# Ví dụ 25 — Sound effect heavy frame (CASE C thuần)
INPUT EVIDENCE:
  Visual: Quả cầu lửa nổ tung giữa không trung, chấn động mạnh, mảnh vỡ văng tứ phía.
  Emotion: rage
  Camera: action_zoom
  Tempo: high
  Importance: 0.95
  OCR (typed):
    - [sound_effect] UYYYYY
    - [sound_effect] RẦMM
OUTPUT:
{"text": "Quả cầu lửa bùng nổ giữa không trung, chấn động dữ dội quật mảnh vỡ văng tứ phía kèm tiếng UYYYYY rền vang và RẦMM chát chúa.", "opener": "Quả cầu lửa bùng nổ", "connector": "kèm tiếng", "speaker_id": ""}
WHY: SFX heavy → paraphrase thành "tiếng + âm thanh" nhúng cuối câu visual. TTS đọc action trước, SFX sau.

=== KẾT THÚC VÍ DỤ ===
"""


# Dấu hiệu leak — model trả output không sạch (chain-of-thought, markdown
# fence, JSON cụt). Khi parse JSON fail VÀ raw text khớp 1 trong các pattern
# này → reject; agent dùng visual_event làm fallback. Không match pattern →
# coi là plain text sạch (1-3 câu narration), salvage được.
_WRITER_LEAK_PATTERNS = (
    re.compile(r"```"),  # markdown fence
    re.compile(r"^\s*[\*\-•]\s", re.MULTILINE),  # bullet list (chain-of-thought)
    re.compile(r'\{|\}|"text"\s*:'),  # JSON fragment dò vào output
    re.compile(
        r"^\s*(let'?s|hãy viết|first,|step \d+|construct\b|in conclusion)",
        re.IGNORECASE | re.MULTILINE,
    ),  # CoT opener (en + vi)
    re.compile(r"\n.*\n.*\n"),  # ≥3 newline blocks (verbose CoT)
)


def _looks_like_leak(text: str) -> bool:
    """True if raw text có dấu hiệu chain-of-thought / markdown / JSON leak."""
    return any(p.search(text) for p in _WRITER_LEAK_PATTERNS)


# Retry policy: max 3 lần khi writer trả kết quả không đạt
# (parse fail, text rỗng/quá ngắn, leak CoT, câu bị cắt giữa chừng).
# 100 ký tự = sàn của câu narration đạt yêu cầu (rule 100-500 ký tự).
_WRITER_MAX_ATTEMPTS = 3
_WRITER_MIN_LEN = 60  # mềm hơn rule cứng để không reject câu pause hợp lệ
_MAX_INPUT_TOKENS = 120_000
_RESERVED_OUTPUT_TOKENS = 4_000
_TARGET_INPUT_TOKENS = _MAX_INPUT_TOKENS - _RESERVED_OUTPUT_TOKENS
_CHAR_PER_TOKEN_VI = 2.5
_PROMPT_CHAR_BUDGET = int(_TARGET_INPUT_TOKENS * _CHAR_PER_TOKEN_VI)


def _estimate_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(str(text)) / _CHAR_PER_TOKEN_VI))


def _fit_newest(items: list[str] | None, budget_chars: int = _PROMPT_CHAR_BUDGET) -> list[str]:
    """Return newest items that fit an approximate token-backed char budget."""
    if not items or budget_chars <= 0:
        return []
    budget_tokens = max(1, int(budget_chars / _CHAR_PER_TOKEN_VI))
    out: list[str] = []
    used_tokens = 0
    for raw in reversed(items):
        text = str(raw or "").strip()
        if not text:
            continue
        cost = _estimate_tokens(text) + 8
        if out and used_tokens + cost > budget_tokens:
            break
        if cost > budget_tokens:
            keep_chars = max(1, int((budget_tokens - 8) * _CHAR_PER_TOKEN_VI))
            text = text[-keep_chars:]
            cost = _estimate_tokens(text) + 8
        out.insert(0, text)
        used_tokens += cost
    return out


def _prompt_token_count(parts: list[str]) -> int:
    return _estimate_tokens("\n".join(parts))


class WriterTool:
    """Drafts one narration sentence for a frame via the ChatRouter."""

    def __init__(self, router: ChatRouter, profile: CallProfile) -> None:
        self._router = router
        self._profile = profile

    async def write(
        self,
        frame_index: int,
        evidence: Evidence,
        *,
        rag_block: str = "",
        char_locks: CharLocks | None = None,
        recent_narrations: list[str] | None = None,
        recent_openers: list[str] | None = None,
        recent_connectors: list[str] | None = None,
        recent_speakers: list[str] | None = None,
        scene_history: list[str] | None = None,
        scene: Scene | None = None,
        last_speaker_ref: str = "",
        last_visual_event: str = "",
        previous_tail: str = "",
        previous_frames: list[str] | None = None,
        surrounding_evidence: list | None = None,
        is_scene_opener: bool = True,
        brain_block: str = "",
        chapter_progress_summary: str = "",
        recent_visual_events: list[str] | None = None,
    ) -> Draft:
        """Produce a Draft narration. Empty draft on hard failure (agent
        falls back to a neutral placeholder so frame indices stay aligned).

        Retry tối đa 3 lần khi kết quả không đạt: ChatError, JSON parse fail,
        text rỗng/quá ngắn (dấu hiệu bị cắt giữa chừng), hoặc text leak
        chain-of-thought. Mỗi lần retry chèn 1 câu nhắc model trả JSON gọn.
        """
        base_messages = self._build_messages(
            evidence,
            rag_block=rag_block,
            char_locks=char_locks or CharLocks(),
            recent_narrations=recent_narrations or [],
            recent_openers=recent_openers or [],
            recent_connectors=recent_connectors or [],
            recent_speakers=recent_speakers or [],
            scene_history=scene_history or [],
            scene=scene,
            last_speaker_ref=last_speaker_ref,
            last_visual_event=last_visual_event,
            previous_tail=previous_tail,
            previous_frames=previous_frames or [],
            surrounding_evidence=surrounding_evidence,
            is_scene_opener=is_scene_opener,
            brain_block=brain_block,
            chapter_progress_summary=chapter_progress_summary,
            recent_visual_events=recent_visual_events,
        )

        best: Draft | None = None
        for attempt in range(1, _WRITER_MAX_ATTEMPTS + 1):
            messages = base_messages
            if attempt > 1:
                # Reinforce: nhắc model trả ĐÚNG JSON 1 dòng, đủ câu, không CoT.
                messages = base_messages + [
                    ChatMessage(
                        role="user",
                        text=(
                            "Lần trước output không hợp lệ (rỗng/bị cắt/lẫn suy luận). "
                            "CHỈ trả JSON 1 dòng đúng format "
                            '{"text":..., "opener":..., "connector":..., "speaker_id":...}. '
                            "text phải là câu HOÀN CHỈNH, KHÔNG markdown, "
                            "KHÔNG giải thích, KHÔNG bullet."
                        ),
                    )
                ]
            try:
                result = await asyncio.to_thread(
                    self._router.complete, messages, profile=self._profile
                )
            except ChatError as exc:
                logger.warning(
                    "writer_tool.failed frame=%d attempt=%d err=%s",
                    frame_index,
                    attempt,
                    exc,
                )
                continue
            draft = self._parse_draft(frame_index, result.text)
            if self._draft_ok(draft):
                if attempt > 1:
                    logger.info("writer_tool.retry_ok frame=%d attempt=%d", frame_index, attempt)
                return draft
            # Giữ draft tốt nhất (có text dài hơn) phòng khi cả 3 lần đều fail.
            if draft.text and (best is None or len(draft.text) > len(best.text)):
                best = draft
            logger.warning(
                "writer_tool.attempt_rejected frame=%d attempt=%d len=%d",
                frame_index,
                attempt,
                len(draft.text or ""),
            )
        # Hết retry: trả best-effort nếu có text, ngược lại empty (agent fallback).
        if best is not None and best.text:
            return best
        return Draft(frame_index=frame_index, text="")

    @staticmethod
    def _draft_ok(draft: Draft) -> bool:
        """True nếu draft đạt: có text, đủ dài (không bị cắt), không leak, TTS-friendly."""
        text = (draft.text or "").strip()
        if len(text) < _WRITER_MIN_LEN:
            return False
        if _looks_like_leak(text):
            return False
        # Câu bị cắt giữa chừng thường không kết thúc bằng dấu câu — chấp nhận
        # cả "..." vì đó là dụng ý timeskip/lửng, nhưng từ chối khi kết thúc
        # bằng dấu phẩy/dấu hai chấm/chữ cụt.
        if text.endswith((",", ":", ";", "-", "—")):
            return False
        # TTS-unfriendly checks:
        # 1. Narrator text >150 ký tự (không tính dialogue trong nháy) → reject
        narrator_text = text
        import re as _re
        for match in _re.finditer(r'"[^"]*"', text):
            narrator_text = narrator_text.replace(match.group(0), "", 1)
        if len(narrator_text.strip()) > 150:
            return False
        # 2. Contains marker patterns
        if _re.search(r"\[(?:Lời dẫn|Hệ thống|Âm thanh)\]", text, _re.IGNORECASE):
            return False
        return True

    # ------------------------------------------------------------------

    async def review_rewrite(
        self,
        frame_index: int,
        current_text: str,
        evidence: Evidence,
        *,
        surrounding_narrations: list[str],
        char_locks: CharLocks | None = None,
        scene: Scene | None = None,
        brain_block: str = "",
        rag_block: str = "",
    ) -> str:
        """Review pass cuối: đánh giá frame trong context xung quanh, viết lại nếu cần.

        Nhận narration hiện tại + 3 frame trước/sau. Nếu text hiện tại đã ổn
        (mạch lạc, không lặp, đúng style) → trả nguyên. Nếu không → viết lại.
        """
        import asyncio as _asyncio

        parts: list[str] = []
        parts.append("=== REVIEW & REWRITE ===")
        parts.append(
            "Bạn là reviewer narration. Đánh giá narration HIỆN TẠI của frame này "
            "trong BỐI CẢNH các frame xung quanh. Nếu text hiện tại ĐÃ ỔN "
            "(mạch lạc, không lặp ý frame trước/sau, đúng style kênh YouTube, "
            "đúng rule nhân vật/độ dài/format) → trả NGUYÊN VĂN text hiện tại. "
            "Nếu KHÔNG ổn → viết lại cho đúng."
        )
        parts.append("")
        parts.append("Tiêu chí đánh giá:")
        parts.append("- Mạch lạc với frame trước/sau (không lặp ý, không mâu thuẫn)")
        parts.append(
            "- Đúng rule gọi tên theo tuổi (trẻ→thanh niên, trung niên→người đàn ông, lớn tuổi→ông lão)"
        )
        parts.append("- Độ dài 100-350 ký tự (tối đa 400 nếu ≥3 thoại)")
        parts.append("- Không mở bằng visual setup nếu frame giữa scene")
        parts.append("- Aside/cà khịa không lặp cụm đã dùng ở frame xung quanh")
        parts.append(
            "- Dialogue format dung: <chu ngu> <verb dan>, roi thoai trong dau nhay doi; thoai phu co ke gian tiep nhung van phai cover dung y OCR"
        )
        parts.append("")

        if brain_block and brain_block.strip():
            parts.append(brain_block.strip())
            parts.append("")

        if rag_block and rag_block.strip():
            parts.append(rag_block.strip())
            parts.append("")

        parts.append("=== CONTEXT CÁC FRAME XUNG QUANH ===")
        for i, n in enumerate(surrounding_narrations):
            marker = ">>> FRAME HIỆN TẠI <<<" if n == current_text else ""
            parts.append(f"  [{i}] {n} {marker}")
        parts.append("")

        parts.append("=== NARRATION HIỆN TẠI CẦN REVIEW ===")
        parts.append(current_text)
        parts.append("")

        if evidence.visual_event:
            parts.append(f"Visual evidence: {evidence.visual_event}")
        if evidence.ocr_typed:
            ocr_texts = [
                str(o.get("text", ""))
                for o in evidence.ocr_typed
                if isinstance(o, dict) and o.get("text")
            ]
            if ocr_texts:
                parts.append("OCR: " + " | ".join(ocr_texts[:5]))
        parts.append("")

        if char_locks:
            if char_locks.allowed_names:
                parts.append(f"Được gọi tên: {', '.join(char_locks.allowed_names[:5])}")
            if char_locks.forbidden_names:
                parts.append(f"CẤM gọi tên: {', '.join(char_locks.forbidden_names[:6])}")

        parts.append("")
        parts.append(
            "Output: CHI tra JSON mot dong gom 2 key: text (noi dung narration) va changed (true/false). "
            "Nếu giữ nguyên: changed=false, text=nguyên văn."
            "Nếu viết lại: changed=true, text=bản mới theo length-case, phải cover OCR quan trọng (thoại/system/dialogue/narration)."
        )

        messages = [
            ChatMessage(role="system", text=_WRITER_SYSTEM_PROMPT),
            ChatMessage(role="user", text="\n".join(parts)),
        ]

        try:
            result = await _asyncio.to_thread(
                self._router.complete, messages, profile=self._profile
            )
            parsed = self._parse_draft(frame_index, result.text)
            if parsed.text and len(parsed.text) >= 50:
                return parsed.text
        except Exception as exc:
            logger.warning("writer_tool.review_rewrite failed frame=%d err=%s", frame_index, exc)

        return current_text

    # ------------------------------------------------------------------

    def _build_messages(
        self,
        evidence: Evidence,
        *,
        rag_block: str,
        char_locks: CharLocks,
        recent_narrations: list[str],
        recent_openers: list[str],
        recent_connectors: list[str],
        recent_speakers: list[str],
        scene_history: list[str],
        scene: Scene | None,
        last_speaker_ref: str,
        last_visual_event: str,
        previous_tail: str = "",
        previous_frames: list[str] | None = None,
        surrounding_evidence: list | None = None,
        is_scene_opener: bool = True,
        brain_block: str = "",
        chapter_progress_summary: str = "",
        recent_visual_events: list[str] | None = None,
    ) -> list[ChatMessage]:
        parts: list[str] = [_WRITER_FEWSHOTS]
        _budget = _PROMPT_CHAR_BUDGET

        # Story Brain block — L1 (working memory) + L2 (active characters)
        # + L3 (chapter arcs). Đứng trước RAG để model thấy rule + char trước.
        if brain_block and brain_block.strip():
            parts.append(brain_block.strip())

        if chapter_progress_summary and chapter_progress_summary.strip():
            parts.append(
                f"=== DIỄN BIẾN CHƯƠNG ĐÃ QUA (NGỮ CẢNH TỔNG QUAN) ===\n{chapter_progress_summary.strip()}"
            )

        if recent_visual_events:
            parts.append("=== MẠCH HÀNH ĐỘNG HÌNH ẢNH GẦN ĐÂY (Visual History) ===")
            parts.extend(f"  • {line}" for line in recent_visual_events)

        if rag_block.strip():
            parts.append(rag_block.strip())

        _budget = max(0, _PROMPT_CHAR_BUDGET - sum(len(p) for p in parts))

        # Scene history — what already happened in earlier scenes of this run.
        # Prevents the writer from "introducing" the same character/beat twice.
        if scene_history:
            parts.append("=== SCENE HISTORY (đã kể) ===")
            for line in _fit_newest(scene_history, _budget):
                parts.append(f"  • {line}")
            _budget = max(0, _PROMPT_CHAR_BUDGET - sum(len(p) for p in parts))

        # Scene framing.
        if scene is not None:
            parts.append(
                f"=== SCENE HIỆN TẠI ===\npurpose={scene.purpose} | tempo={scene.tempo}"
                + (f" | core: {scene.core_message_vi}" if scene.core_message_vi else "")
            )
            hint = _TEMPO_HINTS.get(scene.tempo, "")
            if hint:
                parts.append(f"Tone hint: {hint}")

        # Bơm character visibility từ các frame lân cận (Vision đã xem cùng lúc)
        if surrounding_evidence:
            surr_lines: list[str] = []
            for se in surrounding_evidence:
                idx = se.frame_index
                vis = ", ".join(str(c) for c in (se.characters_visible or [])[:4])
                # speaker_ref chỉ có trong entries ocr_typed, không phải field top-level
                sp = ""
                for entry in se.ocr_typed or []:
                    if isinstance(entry, dict):
                        ref = str(entry.get("speaker_ref", "") or "").strip()
                        if ref:
                            sp = ref
                            break
                line = f"  frame {idx}: visible=[{vis}]"
                if sp:
                    line += f' speaker="{sp}"'
                surr_lines.append(line)
            parts.append("=== NHÂN VẬT CÁC FRAME LÂN CẬN (từ Vision) ===")
            parts.extend(surr_lines)
        if last_visual_event:
            parts.append(f"Visual event frame TRƯỚC (giữ mạch): {last_visual_event}")

        # Character continuity hint: nếu char_locks có allowed_names, hiển thị
        # để Writer biết rõ tên nào được phép dùng cho frame này.
        if char_locks and char_locks.allowed_names:
            parts.append(
                "TÊN ĐƯỢC DÙNG CHO FRAME NÀY: "
                + ", ".join(char_locks.allowed_names[:5])
            )
        if char_locks and char_locks.forbidden_names:
            parts.append(
                "TÊN CẤM GỌI: "
                + ", ".join(char_locks.forbidden_names[:6])
            )

        # === Option 2: continuation-aware ===
        # Lái Writer NỐI tiếp mạch của frame trước thay vì dựng lại bối cảnh.
        # Frame mở scene → vẫn được phép "mở mạnh" (setup ngắn). Frame
        # giữa/cuối scene → BẮT BUỘC nối: opener phải là connector
        # ("Ngay sau đó,", "Bất chợt,", "Thế nhưng,"...) hoặc đại từ chủ ngữ,
        # KHÔNG dựng lại visual setup.
        # Block "1-3 frame trước" — Writer thấy NGUYÊN VĂN narration của tối đa
        # 3 frame gần nhất để hiểu mạch đang chảy thế nào, opener nào đã dùng,
        # giọng kể đang ở mood gì. Hơn hẳn chỉ thấy "câu cuối": context dày
        # giúp aside/cà khịa không lệch tone, đại từ continuity chuẩn.
        if previous_frames:
            parts.append(
                "=== CÁC FRAME TRƯỚC (NGUYÊN VĂN — bám mạch, KHÔNG lặp ý; tự cắt nếu vượt token) ==="
            )
            fitted = _fit_newest(previous_frames, _budget // 2)
            for idx, txt in enumerate(fitted, start=1):
                parts.append(f"  [-{len(fitted) - idx + 1}] {txt}")
            _budget = max(0, _PROMPT_CHAR_BUDGET - sum(len(p) for p in parts))
        elif previous_tail and previous_tail.strip():
            # Backward-compat: caller cũ chỉ truyền tail.
            parts.append("=== CÂU CUỐI FRAME TRƯỚC (nối mạch) ===")
            parts.append(previous_tail.strip())
        if is_scene_opener:
            parts.append(
                "VỊ TRÍ: frame MỞ scene mới — được phép mở bằng setup bối cảnh "
                "ngắn 4-8 từ. Nếu liền với scene trước cùng nhân vật, vẫn nên "
                "dùng connector chuyển cảnh ('Trong khi đó,', 'Cùng lúc,', "
                "'Phía bên kia,') hơn là tả lại visual."
            )
        else:
            parts.append(
                "VỊ TRÍ: frame GIỮA/CUỐI scene — BẮT BUỘC nối tiếp câu cuối "
                "frame trước. Mở bằng 1 trong 3 cách:\n"
                "  (a) connector chuyển nhịp: 'Ngay sau đó,', 'Bất chợt,', "
                "'Thế nhưng,', 'Cùng lúc,', 'Trong khi đó,'.\n"
                "  (b) đại từ chủ ngữ tiếp diễn: 'Anh', 'Hắn', 'Cô', 'Ông ta'.\n"
                "  (c) nội dung trực tiếp: hành động/thoại tiếp diễn của chính "
                "  chủ thể frame trước.\n"
                "TUYỆT ĐỐI KHÔNG mở bằng tả lại bối cảnh ('Trong căn phòng…', "
                "'Giữa đêm tối…') — đó là dựng lại setup, gây giật cục."
            )

        # DirectorPlan — chỉ đạo cốt truyện/nhịp kể từ SceneDirector.
        # Đặt ngay trước Evidence để Writer bám plot trước khi chọn câu chữ.
        if evidence.director_plan:
            dp = evidence.director_plan
            parts.append(
                "=== CHỈ ĐẠO CỐT TRUYỆN & NHỊP KỂ (DIRECTOR PLAN — BẮT BUỘC BÁM) ===\n"
                f"Story Function: {dp.story_function}\n"
                f"Beat: {dp.beat}\n"
                f"Writer Intent: {dp.writer_intent}"
            )
            if dp.must_mention:
                parts.append("Must Mention: " + " | ".join(dp.must_mention))
            if dp.must_keep_ocr:
                parts.append(
                    "Must Keep OCR (GIỮ NGUYÊN VĂN, KHÔNG paraphrase): "
                    + " | ".join(dp.must_keep_ocr)
                )
            if dp.avoid:
                parts.append("Avoid: " + " | ".join(dp.avoid))
            parts.append("")

        # Evidence.
        parts.append("=== EVIDENCE FRAME HIỆN TẠI ===")
        if evidence.visual_event:
            parts.append(f"Visual: {evidence.visual_event}")
        if evidence.scene:
            parts.append(f"Scene: {evidence.scene}")
        if evidence.emotion:
            parts.append(f"Emotion: {evidence.emotion}")
        if evidence.camera_focus:
            cam_hint = _CAMERA_HINTS.get(evidence.camera_focus, "")
            parts.append(
                f"Camera: {evidence.camera_focus}" + (f" — {cam_hint}" if cam_hint else "")
            )
        # Importance + tension drive intensity. 0.8+ là beat lớn → narration
        # nên đậm chi tiết, ưu tiên động từ mạnh. <=0.3 là transition → câu nhẹ.
        if evidence.importance_score or evidence.scene_tension:
            parts.append(
                f"Importance: {evidence.importance_score:.2f} | "
                f"Scene tension: {evidence.scene_tension:.2f}"
            )
            intensity = _intensity_hint(evidence.importance_score, evidence.scene_tension)
            if intensity:
                parts.append(f"→ {intensity}")
        # Vision tự đánh giá độ chắc của frame. Confidence thấp → writer nên
        # describe-only, KHÔNG phán đoán hành động cụ thể.
        if evidence.confidence and evidence.confidence < 0.6:
            parts.append(
                f"Confidence Vision: {evidence.confidence:.2f} (THẤP — đừng phán đoán "
                "hành động không chắc; tả chung chung mà bám đúng visual."
            )
        if evidence.continuity_line:
            parts.append(f"Gợi ý mở: {evidence.continuity_line}")
        # Mô tả nhân vật chưa khớp registry — Writer dùng để gọi "thanh niên
        # tóc đen áo trắng" thay vì đoán tên hoặc tả chung chung.
        if evidence.unmatched_candidates:
            parts.append("=== NHÂN VẬT CHƯA KHỚP REGISTRY (tả theo ngoại hình) ===")
            for cand in evidence.unmatched_candidates[:5]:
                if not isinstance(cand, dict):
                    continue
                local_ref = str(cand.get("local_ref") or "").strip()
                role_hint = str(cand.get("role_hint") or "").strip()
                desc_list = cand.get("visual_descriptors") or []
                desc = ", ".join(str(d) for d in desc_list if d)[:200]
                bits = [local_ref] if local_ref else []
                if role_hint:
                    bits.append(f"role: {role_hint}")
                if desc:
                    bits.append(f"đặc điểm: {desc}")
                if bits:
                    parts.append("  • " + " | ".join(bits))

        # OCR (typed, drop irrelevant) — render rich speaker metadata so the
        # model can decide between named call vs. neutral ref vs. "có người".
        ocr_lines = [
            self._format_ocr_line(o)
            for o in (evidence.ocr_typed or [])
            if isinstance(o, dict)
            and (o.get("type") or "") not in {"", "irrelevant"}
            and (o.get("text") or "").strip()
        ]
        if ocr_lines:
            parts.append("=== OCR ĐÃ PHÂN LOẠI ===")
            parts.extend(ocr_lines)

        # Naming locks.
        if char_locks.allowed_names:
            allowed_fmt = []
            for name in char_locks.allowed_names[:5]:
                desc = char_locks.allowed_descriptors.get(name, "")
                allowed_fmt.append(f"{name} ({desc})" if desc else name)
            parts.append(f"Được gọi tên: {', '.join(allowed_fmt)}")
        if char_locks.forbidden_names:
            parts.append(f"CẤM gọi tên: {', '.join(char_locks.forbidden_names[:6])}")
        if char_locks.usage_rule:
            parts.append(f"usage_rule: {char_locks.usage_rule}")
        if char_locks.speaker_ref:
            parts.append(f"Người nói frame này: {char_locks.speaker_ref}")

        # Pronoun continuity across frames.
        if last_speaker_ref and char_locks.speaker_ref == last_speaker_ref:
            parts.append(
                "→ Cùng người nói với frame trước. Dùng NGUYÊN VĂN cách gọi đã dùng ở frame trước, "
                "KHÔNG lặp lại tên đầy đủ, KHÔNG đổi sang mô tả khác (vd đã gọi 'thanh niên' thì vẫn gọi 'thanh niên')."
            )

        # Anti-repeat windows.
        if recent_narrations:
            parts.append("=== NARRATION GẦN ĐÂY (giữ mạch, tránh lặp) ===")
            for i, n in enumerate(_fit_newest(recent_narrations, _budget), start=1):
                parts.append(f"  {i}. {n}")
            _budget = max(0, _PROMPT_CHAR_BUDGET - sum(len(p) for p in parts))
        if recent_openers:
            parts.append(
                "OPENER đã dùng (TRÁNH lặp): "
                + ", ".join(_fit_newest(recent_openers, min(_budget, 10_000)))
            )
            _budget = max(0, _PROMPT_CHAR_BUDGET - sum(len(p) for p in parts))
        if recent_connectors:
            parts.append(
                "CONNECTOR đã dùng (tham khảo, ĐƯỢC PHÉP lặp để giữ mạch — chỉ tránh khi 2 frame liên tiếp lặp y nguyên): "
                + ", ".join(_fit_newest(recent_connectors, min(_budget, 10_000)))
            )
            _budget = max(0, _PROMPT_CHAR_BUDGET - sum(len(p) for p in parts))
        if recent_speakers:
            parts.append(
                "SPEAKER refs đã dùng (cho pronoun continuity): "
                + ", ".join(_fit_newest(recent_speakers, min(_budget, 5_000)))
            )

        parts.append(
            "=== RÀNG BUỘC ===\n"
            "- text: 1 đoạn liền mạch. Nếu OCR narration/system/dialogue có nội dung plot → PHẢI cover; narration_box tiếng Việt quan trọng có thể dùng gần nguyên văn.\n"
            "- Giữ nguyên ý OCR/thoại/tên/skill/system chính. Không tự bỏ OCR đã được Vision phân loại là dialogue/system/narration/inner_thought/sound_effect.\n"
            "- KHÔNG marker [Lời dẫn]/[Hệ thống]/[Âm thanh] — paraphrase thành câu narrator kể.\n"
            "- KHÔNG '<Tên>:' prefix kiểu chat. Style chuẩn cho dialogue/inner_thought:\n"
            '  <chủ ngữ> <động từ dẫn> ("gằn giọng", "lạnh nhạt đáp", "thầm nhủ",\n'
            '  "nhếch môi cười nói") + DẤU PHẨY + "<thoại trong dấu nháy đôi>".\n'
            "- ĐƯỢC PHÉP lặp động từ dẫn quen thuộc nếu nhịp tự nhiên (style kênh YouTube).\n"
            "- Đọc số bằng chữ tiếng Việt (60→sáu mươi, 1000→một nghìn) — TTS đọc không lỗi.\n"
            '- Output JSON đúng format: {"text":..., "opener":..., "connector":..., "speaker_id":...}'
        )

        user_text = "\n".join(parts)
        estimated = _prompt_token_count(parts) + _estimate_tokens(_WRITER_SYSTEM_PROMPT) + 200
        if estimated > _MAX_INPUT_TOKENS:
            logger.warning(
                "writer_tool.prompt_over_max_input_tokens estimated=%d max=%d — context will be trimmed by provider",
                estimated,
                _MAX_INPUT_TOKENS,
            )
        logger.debug("writer_tool.prompt_tokens estimated=%d", estimated)
        return [
            ChatMessage(role="system", text=_WRITER_SYSTEM_PROMPT),
            ChatMessage(role="user", text=user_text),
        ]

    @staticmethod
    def _format_ocr_line(entry: dict[str, Any]) -> str:
        """Render an OCR row with speaker hints so the writer can decide
        between gọi tên vs. mô tả vs. 'có người'."""
        kind = entry.get("type") or ""
        text = (entry.get("text") or "").strip()
        bits: list[str] = [kind]
        sid = (entry.get("speaker_id") or "").strip()
        if sid:
            bits.append(f"speaker_id: {sid}")
        ref = (entry.get("speaker_ref") or "").strip()
        if ref:
            bits.append(f"ref: {ref}")
        try:
            conf = float(entry.get("speaker_confidence") or 0.0)
        except (TypeError, ValueError):
            conf = 0.0
        if conf > 0:
            bits.append(f"confidence: {conf:.2f}")
        visibility = (entry.get("speaker_visibility") or "").strip()
        if visibility and visibility != "unknown":
            bits.append(f"visibility: {visibility}")
        # Hard rule reminder embedded inline so the model can't ignore it.
        if kind in {"dialogue", "inner_thought"}:
            if conf < 0.7 or visibility in {"ambiguous", "offscreen"}:
                bits.append("⚠ KHÔNG đoán tên — dùng 'có người'/'một giọng nói'/'đám người'")
        evidence_note = (entry.get("speaker_evidence") or "").strip()
        if evidence_note:
            bits.append(f"why: {evidence_note}")
        return f"  - [{' | '.join(bits)}] {text}"

    @staticmethod
    def _parse_draft(frame_index: int, text: str) -> Draft:
        data = parse_json_object(text)
        if data:
            # Chấp nhận cả schema cũ ({narration, ocr_text, tts_text}) lẫn
            # schema mới ({text}). Ưu tiên text, fallback tts_text/narration
            # cho run đang dở dang sau migration.
            primary = (
                str(data.get("text") or "").strip()
                or str(data.get("tts_text") or "").strip()
                or str(data.get("narration") or "").strip()
            )
            return Draft(
                frame_index=frame_index,
                text=primary,
                opener=str(data.get("opener") or "").strip(),
                connector=str(data.get("connector") or "").strip(),
                speaker_id=str(data.get("speaker_id") or "").strip(),
            )
        # JSON parse fail. Model có thể trả plain text sạch (1 câu) HOẶC
        # leak chain-of-thought/markdown/JSON-fragment (gemini verbose vượt
        # token budget → JSON cụt). Salvage plain text sạch; reject leak.
        raw = (text or "").strip()
        if raw and not _looks_like_leak(raw):
            return Draft(frame_index=frame_index, text=raw)
        logger.warning(
            "writer_tool.parse_failed frame=%d raw=%r",
            frame_index,
            raw[:160],
        )
        return Draft(frame_index=frame_index, text="")
