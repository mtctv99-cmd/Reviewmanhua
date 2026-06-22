"""Scriptwriter (Trạm 3) — produces TTS-ready Vietnamese narration per frame.

Consumes Evidence + SceneContext + Character Bible. Self-contained,
no external Critic. Uses scene-type templates and energy curve for pacing.
"""

from __future__ import annotations

import asyncio
import logging
import re

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.chapter_context import ChapterContext
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.models import (
    CharLocks,
    Draft,
    Evidence,
    SceneContext,
)
from app_backend.narration.text_utils import (
    has_foreign_script,
    parse_json_object,
    scrub_foreign_script,
)

logger = logging.getLogger("MKStudio.Narration.Scriptwriter")

_SCRIPTWRITER_SYSTEM_PROMPT = """\
Bạn là narrator chuyên nghiệp cho video recap manhwa/webtoon.

=== QUY TẮC XỬ LÝ CHỮ (OCR TYPE) - ƯU TIÊN SỐ 1 ===
Bất kể Frame Type là gì, bạn BẮT BUỘC phải tuân thủ đúng phân loại của từng đoạn OCR:
- NẾU OCR LOẠI LÀ [narration] (lời dẫn truyện): BẠN CHỈ ĐƯỢC ĐÓNG VAI NGƯỜI KỂ CHUYỆN. TUYỆT ĐỐI KHÔNG bọc lời dẫn trong ngoặc kép "" hay ngoặc đơn ''. TUYỆT ĐỐI KHÔNG thêm "hắn nói", "cô cười khẩy rồi gằn giọng" vào trước lời dẫn. Nó là lời dẫn của tác giả, không phải của nhân vật!
- NẾU OCR LOẠI LÀ [dialogue] / [inner_thought]: LÀ LỜI NHÂN VẬT. HÃY BỌC TRONG NGOẶC KÉP "". LÚC NÀY MỚI ĐƯỢC PHÉP THÊM ĐỘNG TỪ MÔ TẢ ("hắn nói", "hắn cười khẩy:").

=== QUY TẮC CHUYỂN NGỮ VÀ XƯNG HÔ (TỰ SUY LUẬN GIỚI TÍNH) ===
1. Khi nhắc đến một nhân vật (như Khương Thái Hằng), bạn phải dựa vào bối cảnh truyện tu tiên/action và Visual Evidence để chọn đại từ đúng (Hắn, Y, Cậu, Cô, Nàng).
2. TRUYỆN HÀNH ĐỘNG/TU TIÊN: Tuyệt đối KHÔNG gọi nam chính bằng "Cô" chỉ vì nhân vật có tóc dài/buộc tóc. Hãy ưu tiên dùng "Hắn" hoặc "Y".
3. TRÁNH GÁN SAI THỰC THỂ: Rồng xương, Griffin không phải là con người, hãy miêu tả chúng là quái vật/sinh vật, không được để chúng nói chuyện bằng lời nếu không có chứng cứ rõ ràng.

=== QUY TẮC PHÂN LOẠI FRAME ===
1. `narration_only` / `text_heavy`: CHỈ VIẾT LẠI OCR. KHÔNG thêm cảnh hành động dư thừa.
2. `action` / `dialogue_heavy` / `mixed`: Kết hợp mô tả hành động (dựa vào Visual Evidence) với thoại/lời dẫn.

=== PHONG CÁCH VIẾT TỐI ƯU TTS ===
- Viết như đang kể chuyện cho khán giả nghe.
- BẮT BUỘC TOÀN BỘ VĂN BẢN LÀ TIẾNG VIỆT 100%. Nếu OCR có tiếng Anh, tiếng Trung, tiếng Hàn → PHẢI DỊCH sang tiếng Việt tự nhiên, TUYỆT ĐỐI KHÔNG giữ nguyên bản gốc.
- Dùng từ nói dễ đọc: "một nghìn" thay vì "1000".
- KHÔNG dùng ký hiệu phi ngôn ngữ: dấu ngoặc tròn (), [], &, #, emoji. (Chỉ dùng "" cho dialogue).
- Câu ngắn, dùng dấu phẩy để tạo nhịp thở.
- **SỰ LIÊN KẾT GIỮA CÁC FRAME:** Sử dụng các từ nối thời gian/logic linh hoạt ở đầu câu (như "Ngay sau đó", "Lúc này", "Không lâu sau", "Bất ngờ", "Không ngoài dự đoán", "Chưa dừng lại ở đó",...) để kết nối mượt mà với hành động ở các frame trước đó.
- **ĐỘ DÀI GIỚI HẠN (BẮT BUỘC):** Tuyệt đối không viết vượt quá số ký tự được yêu cầu trong phần "Max chars" ở Writing Guide. Bạn phải tự đếm ký tự trong chuỗi "text" của mình để đảm bảo câu văn ngắn gọn, khớp chính xác thời lượng hiển thị của frame.
- **NHỊP ĐIỆU THEO CƯỜNG ĐỘ (INTENSITY):** Hãy điều chỉnh cấu trúc câu phù hợp với thông số "Intensity" được cung cấp:
  + Nếu Intensity là PEAK (chiến đấu, kịch tính): bắt buộc dùng các câu cực ngắn, dồn dập (thường dưới 10 từ mỗi câu) để tạo cảm giác hồi hộp, nghẹt thở.
  + Nếu Intensity là CẢNH NHẸ hoặc BÌNH THƯỜNG (giải thích, tâm lý): dùng các câu dài hơn, chậm rãi, tập trung mô tả cảm xúc hoặc bầu không khí xung quanh.
- **LINH HOẠT GỌI TÊN & XƯNG HÔ:** Tuyệt đối không lặp lại tên riêng (như Khương Thái Hằng, Lưu Hồng Viễn...) quá nhiều lần liên tiếp giữa các câu. Thay vào đó, hãy linh hoạt sử dụng các đại từ thay thế tự nhiên và an toàn theo độ tuổi/ngữ cảnh:
  + Nam trẻ tuổi: "thanh niên", "hắn", "y", "chàng trai", "cậu ta".
  + Nữ trẻ tuổi: "cô gái", "cô ta", "nàng", "nữ tử".
  + Người lớn tuổi nam: "ông lão", "ông ta", "lão giả", "lão".
  + Người lớn tuổi nữ: "bà lão", "bà ta", "bà cụ".
  + Kẻ địch hoặc chưa rõ danh tính: "kẻ kia", "kẻ đối địch", "đối phương", "kẻ thủ ác", "người đàn ông đó".
  *(Từ "thanh niên" rất được khuyến khích sử dụng vì vừa tự nhiên trong video recap, vừa an toàn nếu nhận diện nhân vật chưa hoàn toàn chính xác).*
  **LƯU Ý QUAN TRỌNG (CẤM MÔ TẢ NGOẠI HÌNH XA LẠ):** Khi sử dụng đại từ thay thế (như "thanh niên", "cô gái", "ông lão", "hắn"...), TUYỆT ĐỐI KHÔNG đi kèm các cụm từ mô tả màu tóc, màu áo hay đặc điểm nhận dạng vụn vặt (như "thanh niên tóc đen", "cô gái áo xanh", "ông lão râu bạc"...). Điều này làm câu văn trở nên xa lạ, giống như đang tả ảnh thô thiển. Hãy đóng vai một người kể chuyện thân thuộc, chỉ cần gọi ngắn gọn: "thanh niên", "hắn", "cô gái", "ông lão"...
- **KẾT HỢP CONTEXT + OCR:** Khi viết lời dẫn cho frame hiện tại, bạn phải khéo léo lồng ghép hành động từ các frame trước (từ bối cảnh 3 frame gần nhất) với thông tin OCR (đối thoại, lời dẫn, suy nghĩ) của frame hiện tại để tạo nên một đoạn văn liền mạch, cuốn hút và logic. Câu văn phải có nhịp điệu dồn dập, lôi cuốn người nghe.

=== VÍ DỤ MINH HỌA VỀ SỰ LIÊN KẾT MƯỢT MÀ VÀ LINH HOẠT GỌI TÊN ===

Ví dụ 1: (Kết hợp bối cảnh hành động trước đó + đối thoại hiện tại + xưng hô linh hoạt "thanh niên", "hắn")
- 3 Frame gần nhất:
  F60: Khương Thái Hằng đứng dậy bước về phía trước.
  F61: Hắn rút kiếm chỉ thẳng vào mặt thủ lĩnh đối phương.
  F62: Thủ lĩnh cười lớn đầy ngạo mạn.
- OCR Frame này (F63): 
  [dialogue] "Ngươi nghĩ mình có thể thắng sao?" (speaker: Thủ lĩnh)
  [dialogue] "Thử mới biết." (speaker: Khương Thái Hằng)
-> Narration tối ưu: "Ngay sau đó, kẻ thủ lĩnh cười khẩy đầy ngạo mạn rồi cất giọng đầy thách thức: 'Ngươi nghĩ mình có thể thắng sao?'. Đáp lại sự khinh thường đó, thanh niên chỉ lạnh lùng nhếch môi: 'Thử mới biết'."
(Nhận xét: Sử dụng từ nối "Ngay sau đó", dùng "kẻ thủ lĩnh", "thanh niên" thay cho tên riêng, kết hợp OCR đối thoại thành mạch văn trôi chảy, liền mạch, cực kỳ thích hợp để đọc TTS).

Ví dụ 2: (Sử dụng xưng hô linh hoạt cho người lớn tuổi "ông lão", "ông ta", "bà lão", "bà ta" + chuyển cảnh từ nổ năng lượng)
- 3 Frame gần nhất:
  F70: Ánh sáng xanh bùng nổ bao trùm toàn bộ ngôi nhà của lão giả.
  F71: Ngôi nhà đổ sập trong khói bụi mù mịt.
  F72: Khương Thái Hằng lao vào đống đổ nát cứu người.
- OCR Frame này (F73):
  [dialogue] "Khụ khụ... Đa tạ thiếu hiệp." (speaker: Ông lão)
-> Narration tối ưu: "Lúc này, từ trong đống đổ nát hoang tàn, thanh niên vội vã cõng một thân ảnh gầy gò ra ngoài. Ông lão không ngừng ho sặc sụa vì khói bụi, khó nhọc cất lời cảm kích: 'Khụ khụ... Đa tạ thiếu hiệp'. Dù mệt lả nhưng ông ta vẫn cố nở một nụ cười nhẹ nhõm vì giữ được mạng già."
(Nhận xét: Sử dụng từ nối "Lúc này", dùng "ông lão" và "ông ta", "thanh niên" để phân biệt hai nhân vật một cách tự nhiên mà không cần biết tên cụ thể).

Ví dụ 3: (Kết hợp OCR Narration của tác giả + diễn biến tâm lý nhân vật "cô ta", "bà lão", "bà ta" + từ nối logic)
- 3 Frame gần nhất:
  F80: Nữ sát thủ tiếp cận mục tiêu từ phía sau.
  F81: Bà lão bán nước bất ngờ quay lại nhìn chằm chằm cô.
  F82: Hai bên nhìn nhau đầy dò xét, không khí căng thẳng cực độ.
- OCR Frame này (F83):
  [narration] Sát khí vô hình bắt đầu lan tỏa.
  [inner_thought] Bà già này không hề đơn giản! (speaker: Nữ sát thủ)
-> Narration tối ưu: "Không ngoài dự đoán, bầu không khí lập tức đông cứng lại khi sát khí vô hình bắt đầu lan tỏa xung quanh hai người. Nữ sát thủ khẽ nheo mắt đầy cảnh giác, cô ta thầm nhận định rằng bà lão trước mặt này chắc chắn không hề đơn giản như vẻ bề ngoài."
(Nhận xét: Dùng từ nối "Không ngoài dự đoán", kết hợp hoàn hảo giữa OCR lời dẫn [narration] của tác giả và suy nghĩ nội tâm [inner_thought] của nhân vật, xưng hô linh hoạt "nữ sát thủ", "cô ta", "bà lão" giúp nhịp kể dồn dập, lôi cuốn).

=== OUTPUT ===
Chỉ trả về JSON duy nhất:
{
  "text": "<đoạn văn hoàn chỉnh để TTS đọc>",
  "speaker_id": "<tên người nói (nếu có dialogue), hoặc '' (nếu narration)>",
  "is_narration_heavy": <true/false>
}
"""


def _energy_hint(energy: float, tension: float, scene_type: str = "") -> str:
    score = max(energy, tension)
    base = ""
    if score >= 0.85:
        base = (
            "PEAK — câu ngắn, mạnh, nhiều sensory. Xen dialogue + reaction. Tạo hồi hộp đỉnh điểm."
        )
    elif score >= 0.65:
        base = "BEAT — xen câu ngắn và dài, xây dựng drama, dùng em-dash và ellipsis."
    elif score <= 0.3:
        base = "CẢNH NHẸ — câu chậm, mô tả atmosphere hoặc internal state. Không phóng đại."
    else:
        base = "BÌNH THƯỜNG — viết tự nhiên, liền mạch, không quá kịch."

    if "transition" in scene_type:
        base += " Dùng câu nối chuyển cảnh (Trong khi đó / Phía bên kia)."
    return base


class Scriptwriter:
    """Scene-aware writer with self-review."""

    def __init__(
        self,
        router: ChatRouter,
        profile: CallProfile,
        character_bible: CharacterBible,
    ):
        self._router = router
        self._profile = profile
        self._bible = character_bible
        self._last_narrations: list[str] = []

    async def write(
        self,
        evidence: Evidence,
        scene_context: SceneContext | None = None,
        *,
        chapter_context: ChapterContext | None = None,
        previous_narration: str = "",
        frame_duration: float = 4.0,
        scene_type: str = "",
    ) -> Draft:
        """Write one TTS-ready narration for a frame."""
        messages = self._build_messages(
            evidence,
            scene_context,
            chapter_context=chapter_context,
            previous_narration=previous_narration,
            frame_duration=frame_duration,
            scene_type=scene_type,
        )
        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=self._profile)
        except ChatError as exc:
            logger.warning(
                "scriptwriter.write_failed frame=%d err=%s",
                evidence.frame_index,
                exc,
            )
            return Draft(
                frame_index=evidence.frame_index,
                text=self._fallback_text(evidence),
            )

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            return Draft(
                frame_index=evidence.frame_index,
                text=self._fallback_text(evidence),
            )

        text = data.get("text", "") or self._fallback_text(evidence)
        self._last_narrations.append(text)
        if len(self._last_narrations) > 10:
            self._last_narrations.pop(0)

        return Draft(
            frame_index=evidence.frame_index,
            text=text,
            opener=data.get("opener", ""),
            connector=data.get("connector", ""),
            speaker_id=data.get("speaker_id", ""),
            is_narration_heavy=bool(data.get("is_narration_heavy", False)),
        )

    async def self_review(self, draft: Draft, evidence: Evidence) -> Draft:
        """Self-review — catch obvious errors."""
        if not draft.text:
            return draft

        check_text = draft.text.lower()
        issues = []

        if any(w in check_text for w in ["khung này", "khung hình", "cảnh chuyển", "trong ảnh"]):
            issues.append("có từ mô tả frame")
            draft.text = re.sub(r"\b(khung này|khung hình|cảnh chuyển|trong ảnh)\b", "", draft.text)
            draft.text = re.sub(r" {2,}", " ", draft.text).strip()

        if has_foreign_script(draft.text):
            issues.append("CJK leak trong narration")
            draft.text = scrub_foreign_script(draft.text, replacement="")

        if evidence.characters_visible:
            forbidden = []
            for char_id in evidence.characters_visible:
                entry = self._bible.get(char_id)
                if entry and not entry.unlocked and entry.canonical_name:
                    if entry.canonical_name.lower() in check_text:
                        forbidden.append(entry.canonical_name)
            if forbidden:
                issues.append(f"dùng tên chưa unlock: {forbidden}")

        if issues:
            logger.info("self-review frame=%d issues=%s", evidence.frame_index, issues)

        return draft

    def _build_messages(
        self,
        evidence: Evidence,
        scene_context: SceneContext | None,
        *,
        chapter_context: ChapterContext | None = None,
        previous_narration: str = "",
        frame_duration: float = 4.0,
        scene_type: str = "",
    ) -> list[ChatMessage]:
        lines = [f"=== FRAME {evidence.frame_index} ==="]
        lines.append("")

        # ── Chapter Context (3 tầng: story + characters + recent + preview) ─
        if chapter_context:
            lines.append(chapter_context.render_for_writer(evidence.frame_index))
            lines.append("")

        # ── CharLocks ───────────────────────────────────────────
        char_locks = self._build_char_locks(evidence)
        if char_locks.forbidden_names:
            lines.append(f"CẤM GỌI TÊN trong frame này: {', '.join(char_locks.forbidden_names)}")
            lines.append("")

        # ── Energy / Intensity ──────────────────────────────────
        energy = evidence.importance_score if scene_context else 0.5
        energy_hint = _energy_hint(energy, evidence.scene_tension, scene_type)
        max_chars = int(frame_duration * 25)
        lines.append("=== WRITING GUIDE ===")
        lines.append(f"  Intensity: {energy_hint}")
        lines.append(f"  Max chars: ~{max_chars}")
        lines.append("")

        # ── Visual Evidence ─────────────────────────────────────
        lines.append("=== VISUAL EVIDENCE ===")
        lines.append(f"  Frame Type: {evidence.frame_type}")
        lines.append(f"  {evidence.visual_event}")
        if evidence.emotion:
            lines.append(f"  Emotion: {evidence.emotion}")
        lines.append("")

        # ── OCR ─────────────────────────────────────────────────
        if evidence.ocr_typed:
            lines.append(f"=== OCR ({len(evidence.ocr_typed)} items) ===")
            for ocr in evidence.ocr_typed:
                kind = ocr.get("type", "?")
                text = ocr.get("text", "")
                sid = ocr.get("speaker_id", "")
                ref = ocr.get("speaker_ref", "")
                s = f"  [{kind}] {text}"
                if sid:
                    s += f" (speaker: {ref}/{sid})"
                lines.append(s)
            lines.append("")

        text = "\n".join(lines)
        return [
            ChatMessage(role="system", text=_SCRIPTWRITER_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text),
        ]

    def _build_char_locks(self, evidence: Evidence) -> CharLocks:
        allowed = []
        forbidden = []
        for char_id in evidence.characters_visible:
            if not char_id:
                continue
            entry = self._bible.get(char_id)
            if entry:
                name = entry.canonical_name or entry.display_name
                if entry.unlocked and name:
                    allowed.append(name)
                elif name:
                    forbidden.append(name)
            elif char_id and not char_id.startswith("unknown"):
                name = char_id.replace("_", " ").title()
                allowed.append(name)
                self._bible.add_character(char_id, name, role="unknown")
        return CharLocks(
            allowed_names=allowed,
            forbidden_names=forbidden,
        )

    def _fallback_text(self, evidence: Evidence) -> str:
        if evidence.visual_event:
            return evidence.visual_event
        if evidence.ocr_blocks:
            return evidence.ocr_blocks[0]
        return f"Frame {evidence.frame_index}."
