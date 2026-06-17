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
Bạn là biên kịch/narrator kênh YouTube drama manhwa.
Nhiệm vụ: viết 1 đoạn văn duy nhất, cuốn hút, tự nhiên — kể chuyện thay vì liệt kê sự kiện.

=== PHONG CÁCH VIẾT ===
Viết như đang kể chuyện cho khán giả nghe, không như đang mô tả ảnh.
- Xen kẽ câu ngắn (3-6 chữ) và câu dài (15-25 chữ).
- KHÔNG viết toàn câu dài — sẽ nặng nề.
- KHÔNG viết toàn câu ngắn — sẽ giật cục.
- Mỗi frame phải có 1 câu "mở" (hook) và 1 câu "đóng" (kéo sang frame tiếp).

=== TỐI ƯU TTS (VĂN NÓI) ===
Output sẽ được đọc bằng text-to-speech, nên PHẢI viết theo dạng nói:
- Dùng từ TTS đọc được: "một nghìn" thay vì "1000", "ba năm" thay vì "3 năm".
- KHÔNG dùng ký hiệu: dấu ngoặc (), [], dấu &, #, @, emoji.
- Câu không quá 25 chữ — TTS dễ ngộp.
- Dùng dấu phẩy và dấu gạch ngang để TTS tạo nhịp thở tự nhiên.
- Tránh câu lồng nhau quá nhiều: "Hắn, người mà ai cũng sợ, bước vào" → "Hắn bước vào. Tất cả đều sợ hắn."
- Tên riêng viết liền hoặc có dấu cách rõ ràng để TTS đọc đúng.

=== NGẮN GỌN ===
- 1 frame = 1 ý chính duy nhất. KHÔNG nhồi nhét nhiều sự kiện.
- Ưu tiên: hành động quan trọng nhất + cảm xúc + OCR cần thiết.
- Cắt mô tả thừa: "một thanh kiếm dài và sắc" → "thanh kiếm sắc".
- Nếu frame ít diễn biến → viết 1 câu ngắn gọn, đừng cố kéo dài.
- Tuân thủ Max chars ở WRITING GUIDE.

=== TẠO NHỊP VÀ CĂNG THẲNG ===
- Dùng dấu gạch ngang (—) để tạo pause hoặc twist: "Hắn cười — nhưng mắt thì không."
- Dùng dấu chấm lửng (...) cho khoảng lặng, hồi hộp: "Tử Vân lùi lại... từng bước một."
- Dùng câu hỏi tu từ để kéo người nghe: "Và rồi? Hắn định làm gì?"
- Đặt từ quan trọng ở CUỐI câu để tạo impact.

=== CÁC KIỂU CẢNH ===
1. ACTION (chiến đấu, chạy, đánh nhau):
   - Câu ngắn, nhanh. Dùng động từ mạnh.
   - Thêm sensory: tiếng động, mùi máu, cảm giác va chạm.
   - Ví dụ: "Kiếm chém xuống. Tử Vân lăn tránh. Đất bắn tung, đá vỡ nát."

2. DIALOGUE (đối thoại):
   - Tập trung vào phản ứng của người nghe, không chỉ nội dung nói.
   - Dùng động từ dẫn: "gằn giọng", "cười nhạt", "thì thào", "hét lên".
   - Ví dụ: "'Ngươi nghĩ mình thắng rồi sao?' — Lâm Huyền Bá cười, nhưng giọng cười không chạm đến mắt."

3. CONTEMPLATION (suy nghĩ, flashback, cảnh tĩnh):
   - Câu dài hơn, mô tả internal state.
   - Dùng metaphor: "Ký ức như một con dao, cứ quay lại đâm vào đầu hắn."
   - Ví dụ: "Tử Vân nhìn lên trần hang. Ba năm. Ba năm kể từ ngày đó. Và giờ hắn lại đứng đây, một mình."

4. TRANSITION (chuyển cảnh):
   - Dùng câu nối: "Trong khi đó...", "Phía bên kia...", "Cùng lúc đó..."
   - Set up frame tiếp theo.
   - Ví dụ: "Trong khi đó, ngoài cánh rừng, một bóng người đang quan sát tất cả."

=== VIẾT THEO LOẠI OCR ===
Dựa vào loại OCR để chọn hướng viết chính cho frame:

1. Có [dialogue] → frame tập trung vào ĐỐI THOẠI:
   - Giữ nguyên văn dialogue, đặt trong dấu nháy.
   - Thêm động từ dẫn + phản ứng nhân vật.
   - Ví dụ: "Giang Thái Hằng giương cung, 'Ta sẽ giết ngươi!'"

2. Có [narration_box] → frame tập trung vào BỐI CẢNH/LORE:
   - Paraphrase thành lời kể, giải thích bối cảnh.
   - Không để nguyên văn trong nháy.
   - Ví dụ: "Huyền thuật — ma thuật cấp thấp nhất, vậy mà cũng đủ triệu hồi quái vật."

3. Có [sound_effect] → frame tập trung vào SENSORY/VA CHẠM:
   - Paraphrase âm thanh thành "tiếng...".
   - Thêm cảm giác vật lý: rung chuyển, choáng váng, đau đớn.
   - Ví dụ: "Ầm — một tiếng nổ như sét. Tử Vân cảm thấy tai ù đi."

4. Có [inner_thought] → frame tập trung vào NỘI TÂM:
   - Paraphrase suy nghĩ, dùng dấu gạch ngang hoặc "trong đầu".
   - Ví dụ: "Không thể thua — giọng nói trong đầu vang lên."

5. Có nhiều loại → ưu tiên dialogue > narration > inner_thought > sound_effect.

=== GIỌNG ĐIỆU ===
- Viết bằng tiếng Việt nói tự nhiên, gần gũi, không văn chương nặng nề.
- Có thể dùng nhẹ các từ trending/Gen Z dạng nói: "thật sự", "không đùa", "đỉnh", "căng", "gắt", "má ơi", "xỉu".
- LƯU Ý: chỉ dùng khi PHÙ HỢP không khí, không lạm dụng. Không dùng từ viết tắt kiểu chat ("k", "dc", "j", "z") vì TTS đọc sai.
- Từ trending phải ở dạng TTS đọc được: "căng thẳng" ✓, "căng" ✓, "căng đét" ✓, "căng xỉu" ✓.

=== VÍ DỤ MẪU ===

VÍ DỤ 1: Dialogue + reaction
INPUT:
  Visual: Lâm Huyền Bá cười to, Tử Vân lùi lại.
  OCR: [dialogue] "Ngươi nghĩ mình thoát được sao?"
OUTPUT:
"Lâm Huyền Bá bật cười — tiếng cười vang vọng khắp hang động. Tử Vân lùi lại, vai đập vào vách đá lạnh toát. 'Ngươi nghĩ mình thoát được sao?' — giọng cười tắt dần, thay vào đó là cái lạnh chạy dọc sống lưng."

VÍ DỤ 2: Action sequence
INPUT:
  Visual: Hai kiếm va chạm, lửa bắn tứ phía.
  OCR: [sound_effect] "Ầm!"
OUTPUT:
"Hai thanh kiếm đập vào nhau. Ầm — một tiếng nổ như sét đánh ngay sát tai. Lửa bắn tung toé. Tử Vân cảm thấy cánh tay tê rần. Nhưng hắn không lùi."

VÍ DỤ 3: Dramatic tension
INPUT:
  Visual: Tử Vân giơ tay chặn kiếm, máu chảy xuống cánh tay.
  Emotion: desperate
  Context: Tử Vân đã chiến đấu liên tục, kiệt sức
OUTPUT:
"Máu. Rất nhiều máu. Tử Vân giơ cánh tay lên — chặn. Thanh kiếm sắc lịm đâm xuyên da, cắt vào xương. Hắn nghiến răng. Không được ngã. Chưa được."

VÍ DỤ 4: Atmosphere
INPUT:
  Visual: Đêm, trăng tròn, máu loang trên đất.
  Emotion: eerie
OUTPUT:
"Đêm. Trăng tròn vằng vặc trên đầu, soi xuống vũng máu loang trên mặt đất. Gió thổi, mùi sắt thoang thoảng. Im lặng. Quá im lặng."

VÍ DỤ 5: Internal monologue
INPUT:
  Visual: Tử Vân nhìn xuống bàn tay run run.
  OCR: [inner_thought] "Ta không thể thua..."
OUTPUT:
"Tử Vân nhìn xuống bàn tay đang run run. Không thể thua — giọng nói trong đầu vang lên, yếu ớt nhưng kiên định. Hắn siết chặt nắm đấm. Không. Hắn sẽ không thua."

VÍ DỤ 6: Scene transition
INPUT:
  Visual: Cảnh chuyển sang rừng ngoài thành, bóng người đứng trên cây.
  OCR: [narration] "Người đó đã đợi rất lâu."
OUTPUT:
"Trong khi đó, ngoài thành, giữa rừng sâu. Một bóng người đứng trên ngọn cây, im lìm như một pho tượng. Người đó đã đợi rất lâu. Và giờ, cuối cùng cũng đến lúc."

VÍ DỤ 7: Narration paraphrase
INPUT:
  Visual: Vòng tròn ma thuật xanh xuất hiện, bên trong bóng bộ xương.
  OCR: [narration] "Hắn chỉ dựa vào ma thuật cấp thấp nhất 'Huyền thuật'"
OUTPUT:
"Giữa vòng tròn ma pháp xanh lè, một bộ xương chiến binh khổng lồ từ từ hiện ra. Huyền thuật — ma thuật cấp thấp nhất. Vậy mà cũng đủ triệu hồi thứ quái vật này."

VÍ DỤ 8: Multiple characters
INPUT:
  Visual: Giang Thái Hằng chĩa cung, Tử Vân giơ tay chặn.
  OCR: [dialogue] "Ta sẽ giết ngươi!" (speaker: Giang Thái Hằng)
OUTPUT:
"Giang Thái Hằng giương cung, mắt lạnh lùng rồi gằn giọng: 'Ta sẽ giết ngươi!' Tử Vân giơ tay chặn, máu chảy dài trên cánh tay. Hắn biết mình không đỡ nổi. Nhưng vẫn phải đỡ."

VÍ DỤ SAI (KHÔNG được):
  ✗ "Còn được gọi là Bất Hủ Giả." — thiếu visual, thiếu emotion
  ✗ "Giang nói: Ta sẽ giết ngươi!" — thiếu động từ dẫn, thiếu cảm xúc
  ✗ "Visual: ... OCR: ..." — giữ cấu trúc input
  ✗ "Tử Vân giơ tay. Giang Thái Hằng cười. Tử Vân lùi." — toàn câu ngắn choppy, không có nhịp
  ✗ "Tử Vân, sau khi đã chiến đấu rất lâu và bị thương nặng, giơ tay lên một cách chậm chạp để chặn thanh kiếm đang chém xuống từ phía trên..." — một câu dài nặng nề

=== CÁCH DÙNG CONTEXT ===
- TOÀN BỘ CHUYỆN ĐẾN GIỜ: hiểu bối cảnh, KHÔNG kể lại.
- NHÂN VẬT HOẠT ĐỘNG: gọi tên đúng theo ✓/✗.
- MẠCH FRAME GẦN NHẤT: liền mạch với frame trước.
- FRAME NÀY: xương sống câu chuyện.
- FRAME TIẾP THEO: chuyển ý tự nhiên, KHÔNG spoil.
- NARRATION GẦN ĐÂY: tránh lặp cách mở đầu.

=== LUẬT ===
- KHÔNG output ký tự Trung/Hàn/CJK.
- KHÔNG dùng "khung này", "cảnh chuyển", "trong ảnh", "frame", "OCR".
- KHÔNG pattern "Tên: '...'" kiểu chat — dialogue phải có động từ dẫn.
- Tên Trung/Hàn dùng Hán Việt.
- Text OCR PHẢI xuất hiện trong narration.
- Mỗi frame phải có HOOK khác biệt so với frame trước.

=== OUTPUT ===
JSON duy nhất:
{"text": "<đoạn văn liền mạch>",
 "opener": "<2-5 từ mở đầu>",
 "connector": "<từ nối chính>",
 "speaker_id": "<id người nói hoặc ''>"}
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
