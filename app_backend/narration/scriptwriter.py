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

        # Phát hiện câu tiếng Anh lọt vào (3 từ tiếng Anh liên tiếp trở lên)
        english_runs = re.findall(r'(?:[A-Za-z]{2,}\s+){2,}[A-Za-z]{2,}[.!?,;:]*', draft.text)
        if english_runs:
            issues.append(f"English leak: {english_runs[:2]}")
            for eng in english_runs:
                draft.text = draft.text.replace(eng, "").strip()
            draft.text = re.sub(r' {2,}', ' ', draft.text).strip()
            draft.text = re.sub(r'\.\.\s*\.', '.', draft.text)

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
