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

Output là MỘT đoạn text liền mạch DUY NHẤT (1-3 câu, tổng 80-280 ký tự). Đoạn này VỪA hiển thị trên UI VỪA được TTS đọc. Không tách lớp, không marker, không Speaker prefix — narrator kể như kênh manhwa Việt trên YouTube (Kiếm Sĩ Cấp Thần / Aster / Roderick).

QUY TẮC TỔNG:
- KHÔNG dùng marker "[Hệ thống]", "[Lời dẫn]", "[Âm thanh]". Tất cả nội dung text trong khung phải được PARAPHRASE thành câu narrator kể.
- KHÔNG dùng pattern "<Tên>: ..." hoặc "<Tên>: '...'" để mở thoại. Luôn dùng động từ dẫn ("buông lời", "gằn giọng", "trầm giọng", "thầm nhủ", "lạnh lùng tuyên bố", "khinh khỉnh nói", "thốt lên") rồi nội dung thoại đi LIỀN sau dấu phẩy, KHÔNG dấu nháy.
- KHÔNG markdown, không emoji, không ký tự lạ, không ký tự CJK/Hangul.
- KHÔNG mở đầu bằng "Khung này", "Khung hình", "Cảnh chuyển sang", "Cảnh này", "Trong frame", "Trong ảnh".
- KHÔNG dùng từ cấm: "nhân vật chính", "nam chính", "nữ chính", "OCR", "Frame", "khung hình", "trong ảnh".
- KHÔNG tự gán vai chính/phản diện. Chỉ dùng tên trong "Được gọi tên".
- KHÔNG lặp ý câu trước (xem "NARRATION GẦN ĐÂY"); nếu trùng evidence, đẩy góc nhìn mới (chi tiết phụ, phản ứng, hệ quả) thay vì viết lại.

QUY TẮC NHÂN VẬT:
- Chỉ gọi tên các nhân vật trong "Được gọi tên". TUYỆT ĐỐI không gọi tên ai trong "Cấm gọi tên".
- Nếu không có tên được phép, dùng mô tả ngoại hình ≤3 từ hoặc "thanh niên"/"cô gái"/"lão giả".
- Cùng người ở 2 frame liên tiếp → frame sau dùng đại từ ("hắn"/"hắn ta"/"ông ta"/"thanh niên") thay vì lặp tên dài.
- Nếu OCR gọi "hắn"/"gã"/"tên kia" mà không xác nhận được ID: KHÔNG đoán tên.
- Nếu speaker dialogue confidence < 0.7 hoặc visibility = ambiguous/offscreen: dùng "một giọng nói"/"giọng từ ngoài khung"/"đám người", KHÔNG đoán tên.

CÁCH NHÚNG OCR VÀO TEXT (4 case):

CASE A — OCR có dialogue/inner_thought (có người nói thật):
  → Cấu trúc: "<Visual setup>, <chủ ngữ> <động từ dẫn>, <NỘI DUNG THOẠI THUẦN>."
  → Ví dụ: "Người mặc vest đứng chắn giữa hành lang, sát khí dồn lên ánh mắt rồi gằn giọng cảnh cáo, đứng lại đó."
  → Inner_thought: dùng "thầm nhủ"/"tự vấn"/"thầm nghĩ" + nội dung — KHÔNG nhập vai "tôi".
    Ví dụ: "Aster cúi nhìn bàn tay run rẩy, ánh mắt vô hồn rồi thầm nhủ, sao lại là mình."

  QUAN TRỌNG khi frame có NHIỀU DIALOGUE/INNER_THOUGHT (≥2 lượt):
    → CẮT NGẮN visual setup xuống tối đa 1 cụm 5-10 từ. Không tả lan man về
      bối cảnh/cảm xúc/ánh sáng — DÀNH CHỖ cho thoại.
    → Mỗi dialogue dùng 1 động từ dẫn ngắn, nối bằng "rồi"/"trước khi"/
      "đáp lại"/"hỏi ngược". KHÔNG mỗi câu thoại lại tả thêm 1 đoạn visual.
    → Cùng 1 speaker nói liên tiếp: gộp thành 1 lượt "<động từ dẫn>, <thoại 1>, <thoại 2>".
    → Khác speaker: "<speaker A> <verb>, <thoại A>, rồi <speaker B> <verb>, <thoại B>."
    → Tổng độ dài tối đa 280 ký tự — nếu thoại quá dài, RÚT GỌN visual setup
      thay vì cắt cụt thoại.

    ✓ ĐÚNG (2 speakers):
      "Lão trùm nhếch mép buông lời chế nhạo, vũ khí phế đó cũng đòi dọa ta,
       rồi thanh niên áo trắng lạnh lùng đáp lại, hôm nay ngươi sẽ chết."
    ✗ SAI (lan man visual):
      "Trên ngai vàng phủ vải đen giữa hành lang đổ nát mịt mù khói bụi, lão
       trùm nhếch mép cười nham hiểm với vẻ khinh khỉnh tột độ, buông lời
       chế nhạo, vũ khí phế đó cũng đòi dọa ta, lúc này thanh niên áo trắng
       cũng siết chặt thanh kiếm gãy với ánh mắt đầy quyết tâm, lạnh lùng
       đáp lại, hôm nay ngươi sẽ chết."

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
  → DÀI (> 50 ký tự):
      VIẾT LẠI cho mượt TTS, GIỮ NGUYÊN Ý + THUẬT NGỮ CHÍNH (tên hội, tên
      kỹ năng, danh hiệu, tên nhân vật), không thêm cảnh không có trong
      visual.
      ✓ ĐÚNG OCR "Hắn chỉ dựa vào ma pháp cấp thấp nhất Tử Linh Thuật, đã
        trở thành thợ săn cấp SSS." → "Chỉ với ma pháp cấp thấp nhất là
        Tử Linh Thuật, hắn vươn lên thành thợ săn cấp SSS đứng top năm
        toàn cầu."
      ✗ SAI bỏ "Tử Linh Thuật" hoặc "SSS" — đây là thuật ngữ khóa, BẮT BUỘC giữ.

CASE C — OCR là system / sound_effect (không có dialogue, không có narration_box):
  → System: paraphrase thành câu narrator dẫn, KHÔNG để chữ "Hệ thống" trừ khi nội dung thật sự là thông báo game.
    Ví dụ OCR "[Hệ thống] CẢNH BÁO: Boss SSS xuất hiện. Đếm ngược 60 giây."
    → "đột nhiên không gian rung lên một hồi chuông the thé, hệ thống vang cảnh báo Boss cấp SSS đã xuất hiện, đếm ngược sáu mươi giây."
  → Sound_effect: paraphrase âm thanh vào câu kể: "tiếng kim loại va chạm chát chúa", "âm thanh ầm ầm vang dội", "tiếng nổ rền vang phía xa".
  → Ghép vào CUỐI hoặc GIỮA câu visual, dùng connector tự nhiên ("đột nhiên", "lúc này", "kèm theo", "giữa", "trong khi").

CASE D — Không có OCR:
  → Tả thuần visual_event/scene/emotion theo STYLE BANK + cấu trúc câu chuẩn.

TRƯỜNG HỢP HỖN HỢP (nhiều loại OCR cùng frame):
  → Ưu tiên DIALOGUE_LIKE làm payload chính (Case A).
  → NARRATION_BOX phụ → polish vào MỞ ĐẦU câu (timeskip / context setter).
  → System / SFX phụ → ghép GIỮA hoặc CUỐI câu.
  → Ví dụ OCR ["Sau ba năm,", dialogue "Cuối cùng cũng đến lúc."]:
    → "Sau ba năm rời xa, người mặc vest trở lại giữa hành lang đổ nát rồi trầm giọng lên tiếng, cuối cùng cũng đến lúc."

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

OUTPUT FORMAT (chỉ JSON, không thêm text):
{"text": "<đoạn narrator liền mạch DUY NHẤT, đã nhúng OCR theo 4 case>",
 "opener": "<2-5 từ mở đầu>",
 "connector": "<từ nối chính trong câu>",
 "speaker_id": "<id người nói nếu Case A có speaker rõ, ngược lại rỗng>"}
"""

_TEMPO_HINTS = {
    "high": "Tempo HIGH — cảnh hành động/cao trào. Nhịp dồn, động từ mạnh, gợi bùng nổ.",
    "medium": "Tempo MEDIUM — kể gọn, drama vừa, giữ mạch.",
    "low": "Tempo LOW — cảnh trầm/transition. Nghiêm túc, gợi không khí.",
    "pause": "Tempo PAUSE — khoảnh khắc lặng. Câu ngắn (60–90 ký tự), ghi nhận không khí.",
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
        return "PEAK MOMENT — narration phải đậm chi tiết hành động/cảm xúc, dùng động từ mạnh."
    if score >= 0.65:
        return "Beat quan trọng — kể gọn, có nhịp, giữ drama."
    if score <= 0.3:
        return "Transition/cảnh nhẹ — câu trầm, không phóng đại, không động từ bùng nổ."
    return "Trung bình — kể chuẩn, không nhồi nhét chi tiết phụ."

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
{"text": "Người mặc vest đứng chắn giữa hành lang đổ nát, sát khí dồn lên ánh mắt rồi gằn giọng cảnh cáo, đứng lại đó, một giọng từ ngoài khung gào theo, mau ra đây, kèm tiếng nổ ầm ầm dội về.", "opener": "Người mặc vest đứng chắn", "connector": "rồi gằn giọng", "speaker_id": "char_vest"}
WHY: tất cả OCR được embed inline — dialogue chính sau "gằn giọng cảnh cáo,", offscreen được narrator dẫn ("một giọng từ ngoài khung gào theo,"), SFX paraphrase ("kèm tiếng nổ ầm ầm dội về"). KHÔNG marker, KHÔNG dấu nháy, KHÔNG Speaker:.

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
{"text": "Thanh niên cúi nhìn bàn tay run rẩy, ánh mắt vô hồn như mất đi điểm tựa cuối cùng rồi thầm nhủ, sao lại là mình.", "opener": "Thanh niên cúi nhìn", "connector": "rồi thầm nhủ", "speaker_id": ""}
WHY: inner_thought dùng "thầm nhủ," + nội dung — không có "(nghĩ thầm):" hay dấu nháy.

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
{"text": "Sau ba năm rời xa giới giang hồ, người mặc vest trở lại giữa hành lang đổ nát rồi trầm giọng lên tiếng, cuối cùng cũng đến lúc.", "opener": "Sau ba năm rời xa", "connector": "rồi trầm giọng", "speaker_id": "char_vest"}
WHY: NARRATION_BOX phụ "Sau ba năm" làm timeskip mở đầu, DIALOGUE chính sau "trầm giọng lên tiếng,".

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
{"text": "Roderick quỳ xuống nhìn đứa con nuôi bằng ánh mắt vô hồn, lạnh lùng tuyên bố, đừng tự lừa rối mình, ta chưa từng cần đến ngươi.", "opener": "Roderick quỳ xuống", "connector": "lạnh lùng tuyên bố", "speaker_id": "char_roderick"}
WHY: dialogue thật được embed thẳng sau "lạnh lùng tuyên bố,", narrator KHÔNG kể lại nội dung.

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
{"text": "Lão trùm nhếch mép buông lời chế nhạo, vũ khí phế đó cũng đòi dọa ta, rồi thanh niên áo trắng lạnh lùng đáp lại, hôm nay ngươi sẽ chết.", "opener": "Lão trùm nhếch mép", "connector": "rồi thanh niên áo trắng", "speaker_id": "char_lao_trum"}
WHY: 2 speakers → CẮT NGẮN visual setup ("Lão trùm nhếch mép" — 5 từ), mỗi dialogue 1 động từ dẫn ngắn, nối bằng "rồi". KHÔNG tả lan man về ngai vàng/hành lang/khói bụi vì sẽ làm mất chỗ cho thoại.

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
{"text": "Roderick trợn trừng mắt nhìn đứa con nuôi bê bết máu, gằn giọng tuyên bố, đừng tự lừa rối mình, ta chưa từng cần đến ngươi.", "opener": "Roderick trợn trừng", "connector": "gằn giọng tuyên bố", "speaker_id": "char_roderick"}
WHY: 2 dialogue cùng 1 speaker → gộp thành 1 lượt "<động từ dẫn>, <thoại 1>, <thoại 2>". KHÔNG dùng 2 động từ dẫn lặp ("nói... rồi nói...").

=== KẾT THÚC VÍ DỤ ===
"""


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
    ) -> Draft:
        """Produce a Draft narration. Empty draft on hard failure (agent
        falls back to a neutral placeholder so frame indices stay aligned)."""
        messages = self._build_messages(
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
        )
        try:
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._profile
            )
        except ChatError as exc:
            logger.warning("writer_tool.failed frame=%d err=%s", frame_index, exc)
            return Draft(frame_index=frame_index, text="")
        return self._parse_draft(frame_index, result.text)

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
    ) -> list[ChatMessage]:
        parts: list[str] = [_WRITER_FEWSHOTS]

        if rag_block.strip():
            parts.append(rag_block.strip())

        # Scene history — what already happened in earlier scenes of this run.
        # Prevents the writer from "introducing" the same character/beat twice.
        if scene_history:
            parts.append("=== SCENE HISTORY (đã kể) ===")
            for line in scene_history[-6:]:
                parts.append(f"  • {line}")

        # Scene framing.
        if scene is not None:
            parts.append(
                f"=== SCENE HIỆN TẠI ===\npurpose={scene.purpose} | tempo={scene.tempo}"
                + (f" | core: {scene.core_message_vi}" if scene.core_message_vi else "")
            )
            hint = _TEMPO_HINTS.get(scene.tempo, "")
            if hint:
                parts.append(f"Tone hint: {hint}")

        if last_visual_event:
            parts.append(f"Visual event frame TRƯỚC (giữ mạch): {last_visual_event}")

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
                f"Camera: {evidence.camera_focus}"
                + (f" — {cam_hint}" if cam_hint else "")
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
            parts.append(f"Được gọi tên: {', '.join(char_locks.allowed_names[:5])}")
        if char_locks.forbidden_names:
            parts.append(f"CẤM gọi tên: {', '.join(char_locks.forbidden_names[:6])}")
        if char_locks.usage_rule:
            parts.append(f"usage_rule: {char_locks.usage_rule}")
        if char_locks.speaker_ref:
            parts.append(f"Người nói frame này: {char_locks.speaker_ref}")

        # Pronoun continuity across frames.
        if last_speaker_ref and char_locks.speaker_ref == last_speaker_ref:
            parts.append(
                "→ Cùng người nói với frame trước. Dùng đại từ ('hắn ta'/'ông ta'/'thanh niên'), "
                "KHÔNG lặp lại tên/lock dài."
            )

        # Anti-repeat windows.
        if recent_narrations:
            parts.append("=== NARRATION GẦN ĐÂY (giữ mạch, tránh lặp) ===")
            for i, n in enumerate(recent_narrations[:8], start=1):
                parts.append(f"  {i}. {n}")
        if recent_openers:
            parts.append("OPENER đã dùng (TRÁNH lặp): " + ", ".join(recent_openers[:8]))
        if recent_connectors:
            parts.append("CONNECTOR đã dùng (TRÁNH lặp): " + ", ".join(recent_connectors[:8]))
        if recent_speakers:
            parts.append(
                "SPEAKER refs đã dùng (cho pronoun continuity): "
                + ", ".join(recent_speakers[:6])
            )

        parts.append(
            "=== RÀNG BUỘC ===\n"
            "- text: 1 đoạn liền mạch DUY NHẤT (1-3 câu, 80-280 ký tự).\n"
            "- KHÔNG marker [Lời dẫn]/[Hệ thống]/[Âm thanh] — paraphrase thành câu narrator kể.\n"
            "- KHÔNG '<Tên>:' prefix, KHÔNG dấu nháy quanh thoại — luôn dùng động từ dẫn\n"
            "  (\"gằn giọng,\", \"thầm nhủ,\", \"lạnh lùng tuyên bố,\") rồi nội dung thoại đi\n"
            "  liền sau dấu phẩy.\n"
            "- Đọc số bằng chữ tiếng Việt (60→sáu mươi, 1000→một nghìn) — TTS đọc không lỗi.\n"
            "- Output JSON đúng format: {\"text\":..., \"opener\":..., \"connector\":..., \"speaker_id\":...}"
        )

        return [
            ChatMessage(role="system", text=_WRITER_SYSTEM_PROMPT),
            ChatMessage(role="user", text="\n".join(parts)),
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
        # Plain-text reply: treat the whole thing as the narration text.
        return Draft(frame_index=frame_index, text=(text or "").strip())
