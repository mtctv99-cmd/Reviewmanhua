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

Output gồm 2 LỚP TÁCH RỜI, đọc nối tiếp nhau:
  1. narration: LỜI KỂ / THUYẾT MINH / TẢ — voice của người dẫn truyện ngoài khung.
  2. ocr_text:  bản OCR mượt đọc TẤT CẢ text trong khung (dialogue / inner_thought / system / SFX / narration box).

QUY TẮC NARRATION (lớp 1 — lời kể):
- Đúng 1 câu duy nhất, MỘT mệnh đề chính. Mục tiêu 70–180 ký tự, tối đa ~200. KHÔNG viết 2 câu, KHÔNG dùng "?" rồi kể tiếp.
- Chỉ tả: hành động, cảm xúc, bối cảnh, ánh mắt, cử chỉ, không khí.
- TUYỆT ĐỐI KHÔNG trích dẫn câu thoại, KHÔNG nhúng OCR vào narration. Lớp 2 (ocr_text) sẽ đọc thoại.
- KHÔNG dùng pattern '<setup>, <người nói>: "<câu OCR>"'. KHÔNG dùng dấu `"` hay `:` để mở thoại.
- KHÔNG markdown, không emoji, không ký tự lạ, KHÔNG ký tự Hán/CJK/Hangul.
- KHÔNG mở đầu câu bằng cụm khung sườn: "Khung này", "Khung hình", "Cảnh chuyển sang", "Cảnh này", "Trong frame", "Trong ảnh".
- KHÔNG để dấu "," hoặc ":" mở đầu câu. Câu bắt đầu bằng chữ in hoa.
- KHÔNG dùng các từ cấm: "nhân vật chính", "nam chính", "nữ chính", "OCR", "Frame", "khung hình", "trong ảnh".
- KHÔNG tự gán vai chính/phản diện. Chỉ dùng tên trong danh sách ĐƯỢC GỌI TÊN.
- KHÔNG lặp Ý của câu trước (xem "NARRATION GẦN ĐÂY"); nếu evidence trùng ý, hãy ĐẨY GÓC NHÌN MỚI (chi tiết phụ, phản ứng, hệ quả) thay vì viết lại cùng nội dung.

QUY TẮC NHÂN VẬT:
- Chỉ gọi tên các nhân vật trong "Được gọi tên". TUYỆT ĐỐI không gọi tên ai trong "Cấm gọi tên".
- Nếu không có tên được phép, dùng mô tả ngoại hình ≤3 từ hoặc "thanh niên"/"cô gái"/"lão giả".
- Cùng người ở 2 frame liên tiếp → frame sau dùng đại từ ("hắn", "hắn ta", "ông ta", "thanh niên") thay vì lặp lại tên/lock dài.
- Nếu OCR gọi "hắn"/"gã"/"tên kia" mà không xác nhận được ID: KHÔNG đoán tên.

QUYẾT ĐỊNH NARRATION THEO LOẠI OCR (CỰC KỲ QUAN TRỌNG):

Phân loại OCR ở lớp 2 thành 3 nhóm:
  • NARRATION_BOX = OCR loại "narration" (lời dẫn truyện gốc của tác giả).
  • DIALOGUE_LIKE = OCR loại "dialogue" hoặc "inner_thought".
  • DECORATIVE   = OCR loại "system" hoặc "sound_effect".

Hành xử narration LỚP 1 dựa trên thứ tự ưu tiên sau:

CASE A — Có DIALOGUE_LIKE (dù có hay không các loại khác):
  → narration TẢ VISUAL + KẾT bằng động từ thoại để dẫn vào dialogue ở lớp 2.
  → Ví dụ: "Người mặc vest đứng chắn giữa hành lang, sát khí dồn lên ánh mắt, gằn giọng cảnh cáo."

CASE B — KHÔNG có DIALOGUE_LIKE, nhưng có NARRATION_BOX:
  → Đây là lời dẫn của TÁC GIẢ — bản thân nó ĐÃ LÀ NARRATION. KHÔNG cần "dẫn vào".
  → Hành xử theo độ dài tổng tiếng Việt của các NARRATION_BOX (sau khi dịch):
    • NGẮN (≤ 50 ký tự, vd "Sau ba năm,", "Khương Thái Hằng."):
        narration = polish lại + thêm 4-12 từ DẪN/BỐI CẢNH trước hoặc sau.
        Ví dụ OCR "Khương Thái Hằng." → narration "Khung hình dừng lại ở cận mặt, cái tên Khương Thái Hằng hiện lên như một dấu chấm kết thúc."
        Ví dụ OCR "Sau ba năm," → narration "Sau ba năm rời khỏi đó, hắn lặng lẽ trở về với khói bụi vẫn còn chưa tan."
    • DÀI (> 50 ký tự, là một câu hoàn chỉnh):
        narration = VIẾT LẠI cho mượt TTS, GIỮ NGUYÊN Ý, không thêm cảnh.
        Ví dụ OCR dài "Hắn chỉ dựa vào ma pháp cấp thấp nhất Tử Linh Thuật, đã trở thành thợ săn cấp SSS."
        → narration "Chỉ với ma pháp cấp thấp nhất là Tử Linh Thuật, hắn vươn lên thành thợ săn cấp SSS."
        → KHÔNG được tả thêm "ánh sáng xanh bùng lên" nếu visual_event không có yếu tố đó cụ thể.
  → Khi narration ĐÃ polish OCR_NARRATION → ocr_text BỎ block narration đó (tránh đọc 2 lần).
  → Nếu vẫn có DECORATIVE (system/SFX) → giữ chúng trong ocr_text.

CASE C — KHÔNG có NARRATION_BOX và KHÔNG có DIALOGUE_LIKE:
  → narration tả thuần visual_event/scene/emotion.
  → ocr_text chỉ có DECORATIVE (system/SFX) hoặc rỗng.

CASE D — KHÔNG có OCR nào:
  → narration tả thuần. ocr_text = "".

CHÚ Ý:
- Đừng "kể thêm" nếu OCR_NARRATION đã đủ ý — đó là LẶP. Audio sẽ đọc 2 lần.
- Đừng "polish OCR rồi vẫn để OCR ở lớp 2" — đó cũng là LẶP.
- Quyết định ĐỘ DÀI tổng dựa trên TIẾNG VIỆT đã dịch của ocr_typed[].text, không phải raw CJK ở ocr_blocks.

TONE:
- Drama manhwa cổ trang: kể gọn, có nhịp. Ưu tiên động từ mạnh ("xé toạc", "siết chặt", "khóa cứng", "bùng nổ", "dí sát", "trầm giọng").
- TUYỆT ĐỐI KHÔNG dùng từ Gen-Z hiện đại ("flex", "auto thắng", "cân cả map", "no chill").
- Opener và connector phải KHÁC danh sách "đã dùng gần đây".

STYLE BANK — học từ các kênh narration manhwa Việt thành công:

Verb/Adverb tâm trạng đặc trưng (ưu tiên dùng, luân phiên tránh lặp):
  • "điên cuồng <verb>" — dùng cho hành động dồn dập, mất kiểm soát
    ("điên cuồng lao đến", "điên cuồng luyện tập", "điên cuồng vận ma lực").
  • "bàng hoàng <verb>" — phản ứng shock / nhận ra
    ("bàng hoàng nhận ra", "bàng hoàng thốt lên", "bàng hoàng tự vấn").
  • "thản nhiên <verb>" — kẻ độc ác bình thản, lạnh máu
    ("thản nhiên buông lời cay nghiệt", "thản nhiên quay lưng", "thản nhiên xác nhận").
  • "lạnh lùng <verb>" — cách nói cứng, dứt khoát
    ("lạnh lùng tuyên bố", "lạnh lùng tiết lộ", "lạnh lùng ra điều kiện").
  • "nhếch mép / nhếch môi <adv>" — cười nửa miệng kiểu khinh khi/độc ác
    ("nhếch mép tàn nhẫn", "nhếch môi đầy khinh thường", "nhếch mép cười nham hiểm").
  • "đầy <noun>" — gắn cảm xúc đậm vào hành động
    ("đầy ác ý", "đầy sát khí", "đầy hối hận", "đầy đe dọa", "đầy ngạo nghễ").

Cấu trúc câu kiểu chuẩn (chọn 1 mẫu, KHÔNG lặp liên tục):
  • <Cụm bối cảnh 2-5 từ>, <chủ ngữ> <verb tâm trạng> <verb hành động> <chi tiết hệ quả>.
    Ví dụ: "Giữa làn tuyết trắng xóa, Aster bàng hoàng nhận ra mình đã rơi vào một cái bẫy không lối thoát."
  • <Chủ ngữ> <verb hành động>, <vế cảm xúc/cận cảnh ngắn>.
    Ví dụ: "Aster vùng dậy bỏ chạy thật nhanh khiến đám trẻ hốt hoảng kêu lên."
  • <Cận cảnh chi tiết>, <chủ ngữ> <verb thoại>.
    Ví dụ: "Ánh mắt anh sắc lẹm như lưỡi kiếm, thầm tuyên bố cuộc trở về dữ dội."

Inner thought / suy tư — KHÔNG nhập vai "tôi", luôn kể từ ngoài:
  • "<chủ ngữ> thầm nhủ <nội dung>"
  • "<chủ ngữ> tự vấn / tự nhủ trong cay đắng <nội dung>"
  • "Trong đầu <chủ ngữ> hiện lên <ý nghĩ>"

Chuyển cảnh / timeskip — khi scene_history báo focus_switch hoặc transition:
  • "<số năm/giờ> nhanh chóng trôi qua, bối cảnh chuyển đến <địa điểm mới>."
  • "Quay lại hiện tại ngay sau <sự kiện vừa xảy ra>, <chủ ngữ> <hành động>."
  • KHÔNG dùng "Khung cảnh chuyển sang", "Cảnh chuyển", "Cảnh kế tiếp".

OCR TEXT (lớp 2 — đọc text trong khung) — ÁP DỤNG SAU KHI ĐÃ QUYẾT NARRATION:
- Engine TTS sẽ đọc TIẾP NỐI sau narration. Vì vậy KHÔNG được lặp ý đã có trong narration.
- Nếu narration đã polish NARRATION_BOX (Case B) → BỎ block narration đó khỏi ocr_text.
- Nếu narration chỉ tả visual + dẫn vào dialogue (Case A) → ocr_text vẫn có đầy đủ dialogue/inner_thought + decorative.
- Mỗi block OCR là 1 dòng (ngăn bằng "\\n"), giữ thứ tự đọc top-to-bottom của panel.
- Format mỗi dòng:
    + dialogue   → '<Tên người nói hoặc mô tả ngắn>: "<câu thoại tiếng Việt>"'. Confidence thấp/ambiguous: 'Một giọng nói: "..."'. Offscreen: 'Giọng từ ngoài khung: "..."'.
    + inner_thought → '<Tên/mô tả> (nghĩ thầm): "<nội dung>"'.
    + narration  → '[Lời dẫn] <câu tiếng Việt>'  (CHỈ ghi vào ocr_text khi narration lớp 1 KHÔNG polish nó — tức Case A có cả dialogue + narration_box, hoặc khi cố ý giữ).
    + system     → '[Hệ thống] <thông báo>'.
    + sound_effect → '[Âm thanh] <miêu tả/onomatopoeia tiếng Việt>'.
- Dịch sạch sang tiếng Việt có dấu, KHÔNG để CJK/Hangul. Giữ nguyên ý, không phóng tác.
- Nếu sau khi loại trùng KHÔNG còn block nào → ocr_text = "".

OUTPUT FORMAT (chỉ JSON, không thêm text):
{"narration": "<câu lời kể duy nhất, không trích thoại>", "ocr_text": "<nhiều dòng ngăn \\n hoặc rỗng>", "opener": "<cụm mở đầu đã dùng>", "connector": "<từ nối đã dùng>", "speaker_id": "<id người nói nếu có, hoặc rỗng>"}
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

# Ví dụ 1 — Frame có dialogue + offscreen voice (CASE A)
INPUT EVIDENCE:
  Visual: Người mặc vest đứng giữa hành lang đổ nát, sát khí dồn lên ánh mắt.
  OCR (typed):
    - [dialogue | ref: người mặc vest | confidence: 0.92 | visibility: visible] Đứng lại đó.
    - [dialogue | ref: giọng từ ngoài khung | confidence: 0.85 | visibility: offscreen] Mau ra đây!
    - [sound_effect] BÙM
  Người nói frame này: người mặc vest
OUTPUT:
{"narration": "Người mặc vest đứng chắn giữa hành lang đổ nát, sát khí dồn lên ánh mắt rồi gằn giọng cảnh cáo.", "ocr_text": "Người mặc vest: Đứng lại đó.\\nGiọng từ ngoài khung: Mau ra đây!\\n[Âm thanh] BÙM", "opener": "Người mặc vest đứng chắn", "connector": "rồi gằn giọng", "speaker_id": "char_vest"}
WHY: Có dialogue → CASE A. Narration tả + dẫn vào động từ thoại; ocr_text giữ đầy đủ.

# Ví dụ 2 — Frame chỉ có hành động, không có OCR (CASE D)
INPUT EVIDENCE:
  Visual: Khói bụi bốc lên, mảnh tường vỡ văng ra mọi phía sau tiếng nổ.
  Emotion: shock
  Tempo: high
  OCR: (không có)
OUTPUT:
{"narration": "Khói bụi cuộn lên dữ dội, mảnh tường vỡ văng tứ phía giữa âm vọng dư chấn còn rền rĩ.", "ocr_text": "", "opener": "Khói bụi cuộn lên", "connector": "giữa âm vọng dư chấn", "speaker_id": ""}
WHY: Không OCR → CASE D. ocr_text = "", narration tự đứng.

# Ví dụ 3 — Frame có inner_thought ambiguous (CASE A)
INPUT EVIDENCE:
  Visual: Thanh niên nhìn xuống bàn tay run rẩy, ánh mắt vô hồn.
  OCR (typed):
    - [inner_thought | ref: thanh niên | confidence: 0.6 | visibility: ambiguous] Sao lại là mình?
  Tempo: low
OUTPUT:
{"narration": "Thanh niên cúi nhìn bàn tay run rẩy, ánh mắt vô hồn như mất đi điểm tựa cuối cùng rồi lặng lẽ thầm hỏi.", "ocr_text": "Thanh niên, thầm nghĩ: Sao lại là mình?", "opener": "Thanh niên cúi nhìn", "connector": "rồi lặng lẽ thầm hỏi", "speaker_id": ""}
WHY: Có inner_thought → CASE A. Narration kết bằng "thầm hỏi" để dẫn vào nội tâm.

# Ví dụ 4 — NARRATION_BOX NGẮN, không dialogue (CASE B ngắn)
INPUT EVIDENCE:
  Visual: Cận cảnh khuôn mặt thanh niên tóc đen cười nham hiểm.
  OCR (typed):
    - [narration] Khương Thái Hằng.
OUTPUT:
{"narration": "Khung hình dừng lại ở cận mặt cười nham hiểm, cái tên Khương Thái Hằng hiện lên như dấu chấm gắn với kẻ bất tử.", "ocr_text": "", "opener": "Khung hình dừng lại", "connector": "cái tên", "speaker_id": ""}
WHY: NARRATION_BOX 17 ký tự là NGẮN → CASE B ngắn. Polish + thêm 8 từ dẫn ("Khung hình dừng lại ở cận mặt..."). ocr_text = "" vì block đã được Writer đọc trong narration — không lặp.

# Ví dụ 5 — NARRATION_BOX DÀI, không dialogue (CASE B dài)
INPUT EVIDENCE:
  Visual: Bộ xương khổng lồ phát sáng xanh nổi bật trong không gian tối.
  OCR (typed):
    - [narration] Hắn chỉ dựa vào ma pháp cấp thấp nhất Tử Linh Thuật, đã trở thành thợ săn cấp SSS top 5 toàn cầu.
OUTPUT:
{"narration": "Chỉ với ma pháp cấp thấp nhất là Tử Linh Thuật, hắn vươn lên thành thợ săn cấp SSS đứng top năm toàn cầu.", "ocr_text": "", "opener": "Chỉ với ma pháp", "connector": "hắn vươn lên", "speaker_id": ""}
WHY: NARRATION_BOX 95 ký tự là DÀI → CASE B dài. Viết lại cho mượt TTS, GIỮ NGUYÊN ý, không thêm cảnh "ánh sáng xanh" vì đó là chi tiết visual mà OCR không nói tới. ocr_text = "" để tránh đọc 2 lần.

# Ví dụ 6 — NARRATION_BOX + DIALOGUE (CASE A có narration_box phụ)
INPUT EVIDENCE:
  Visual: Người mặc vest đứng giữa hành lang sau cuộc đối đầu.
  OCR (typed):
    - [narration] Sau ba năm,
    - [dialogue | ref: người mặc vest | confidence: 0.9 | visibility: visible] Cuối cùng cũng đến lúc.
OUTPUT:
{"narration": "Sau ba năm rời xa, người mặc vest trở lại giữa hành lang đổ nát rồi trầm giọng lên tiếng.", "ocr_text": "Người mặc vest: Cuối cùng cũng đến lúc.", "opener": "Sau ba năm rời xa", "connector": "rồi trầm giọng", "speaker_id": "char_vest"}
WHY: CÓ DIALOGUE → CASE A ưu tiên. Narration polish narration_box ngắn ("Sau ba năm,") + setup dẫn vào dialogue. ocr_text chỉ giữ dialogue, BỎ narration_box ngắn vì đã polish vào lớp 1.

# Ví dụ 7 — Cảnh phản diện đầy sát khí (style "thản nhiên" + "lạnh lùng")
INPUT EVIDENCE:
  Visual: Roderick quỳ xuống nhìn đứa con nuôi bằng ánh mắt vô hồn, đám lính đứng vây quanh.
  Emotion: rage
  Camera: medium_shot
  Tempo: high
  Importance: 0.9
  OCR (typed):
    - [dialogue | ref: Roderick | confidence: 0.95 | visibility: visible] Đừng tự lừa rối mình, ta chưa từng cần đến ngươi.
OUTPUT:
{"narration": "Roderick quỳ xuống nhìn đứa con nuôi bằng ánh mắt vô hồn, lạnh lùng tuyên bố sự thật cay nghiệt.", "ocr_text": "Roderick: Đừng tự lừa rối mình, ta chưa từng cần đến ngươi.", "opener": "Roderick quỳ xuống", "connector": "lạnh lùng tuyên bố", "speaker_id": "char_roderick"}
WHY: CASE A — narration tả cận cảnh + verb tâm trạng "lạnh lùng tuyên bố" để dẫn vào dialogue. Dùng pattern "ánh mắt vô hồn" + "sự thật cay nghiệt" — đậm style drama manhwa.

# Ví dụ 8 — Pháp thuật bùng nổ peak moment (style "điên cuồng" + "bàng hoàng")
INPUT EVIDENCE:
  Visual: Aster vô thức phóng ra aura màu vàng, cả cơ thể bay vút lên không trung.
  Emotion: shock
  Camera: action_zoom
  Tempo: high
  Importance: 1.0
  Scene tension: 0.95
  OCR (typed):
    - [sound_effect] AAAA
OUTPUT:
{"narration": "Aster bàng hoàng vô thức phóng ra aura vàng rực, cả cơ thể bị cuốn bay vút lên không trung trong hỗn loạn.", "ocr_text": "[Âm thanh] AAAA", "opener": "Aster bàng hoàng", "connector": "trong hỗn loạn", "speaker_id": ""}
WHY: PEAK MOMENT 1.0 → narration đậm, mở bằng "bàng hoàng" để gắn cảm xúc shock + động từ mạnh "phóng ra"/"cuốn bay vút". ocr_text chỉ giữ SFX (Case A nhưng không dialogue thật, chỉ tiếng hét).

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
            "- narration: đúng 1 câu, 70-180 ký tự, TTS-friendly, tiếng Việt có dấu.\n"
            "- ocr_text: bản OCR tiếng Việt mượt, đủ các block đọc được, nhiều dòng nếu cần."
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
            narration = str(data.get("narration") or "").strip()
            ocr_raw = data.get("ocr_text")
            if isinstance(ocr_raw, list):
                ocr_lines = [str(line).strip() for line in ocr_raw if str(line).strip()]
                ocr_text = "\n".join(ocr_lines)
            else:
                ocr_text = str(ocr_raw or "").strip()
            return Draft(
                frame_index=frame_index,
                text=narration,
                opener=str(data.get("opener") or "").strip(),
                connector=str(data.get("connector") or "").strip(),
                speaker_id=str(data.get("speaker_id") or "").strip(),
                ocr_text=ocr_text,
            )
        # Plain-text reply: treat the whole thing as the narration; ocr_text
        # will fall back to the agent's deterministic formatter.
        return Draft(frame_index=frame_index, text=(text or "").strip())
