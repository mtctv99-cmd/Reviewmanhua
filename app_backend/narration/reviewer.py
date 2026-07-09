"""ScriptReviewer — biên tập và tối ưu lời kể theo cụm (Batch Review).

Duyệt lại mạch truyện, sửa lỗi lặp từ xưng hô, nhất quán đại từ hội thoại
và lọc từ cấm để lời kể TTS tự nhiên nhất.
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

logger = logging.getLogger("MKStudio.Narration.Reviewer")

# _SCRIPTWRITER_SYSTEM_PROMPT đã bị loại bỏ vì kịch bản thô hiện nay được viết trực tiếp từ model Unified.

_BATCH_REVIEW_SYSTEM_PROMPT = """\
Bạn là Biên kịch trưởng kiêm Biên tập viên cao cấp chuyên duyệt và tối ưu lời thoại/lời dẫn (Narration) cho video recap truyện tranh manhwa/webtoon bằng tiếng Việt.

Nhiệm vụ của bạn là nhận vào một danh sách các kịch bản phân cảnh (Frame Narration) thô liên tiếp (từ 10 đến 20 frame) cùng với thông tin hình ảnh thực tế (Visual Evidence) của từng frame đó để đánh giá chất lượng, sửa các lỗi lặp từ, xưng hô không nhất quán, gọi sai tên nhân vật, lọc từ cấm, và làm cho mạch kể được liên kết tự nhiên, hấp dẫn nhất.

=== CÁC NGUYÊN TẮC BIÊN TẬP VÀ SỬA LỖI (BẮT BUỘC) ===

1. LẶP TỪ XƯNG HÔ (LỖI NẶNG NHẤT):
   - Cấm lặp lại các đại từ xưng hô thay thế như "thanh niên", "ông lão", "hắn", "y", "cô gái"... ở vị trí mở đầu câu của các frame liền kề nhau.
   - Nếu frame trước đã viết: "Lúc này, thanh niên vội vã...", frame tiếp theo TUYỆT ĐỐI KHÔNG viết: "Không lâu sau, thanh niên lại...". Hãy đổi sang đại từ khác ("hắn", "y", hoặc tên riêng nhân vật nếu đã biết) hoặc đảo cấu trúc câu (ví dụ: "Không lâu sau, thanh kiếm trên tay hắn bỗng rung lên...").
   - Đảm bảo mạch văn trôi chảy và phong phú về mặt từ vựng xưng gọi.

2. NHẤT QUÁN XƯNG HÔ TRONG HỘI THOẠI:
   - Giữ đúng cách xưng hô (ví dụ: huynh - đệ, ta - ngươi, tôi - anh, sư phụ - đồ đệ) xuyên suốt cả phân cảnh hội thoại. Tuyệt đối không thay đổi đại từ xưng hô một cách vô lý giữa các frame trong cùng một cảnh nói chuyện.

3. GỌI SAI TÊN NHÂN VẬT:
   - Đối chiếu kỹ kịch bản thô với Visual Evidence (các nhân vật thực sự xuất hiện trong frame). Nếu visual ghi nhận chỉ có nhân vật A hành động nhưng kịch bản thô lại gọi nhầm tên nhân vật B (hoặc ngược lại), bạn phải sửa lại cho đúng.
   - Tuyệt đối không tự tiện đoán mò tên riêng cho nhân vật chưa mở khóa hoặc không có trong danh sách được hiển thị. Trong trường hợp đó, chỉ dùng các danh từ chung ("thanh niên", "ông lão", "nữ tử").

4. LỌC TỪ CẤM & ĐỊNH DẠNG:
   - TUYỆT ĐỐI KHÔNG dùng các cụm từ mô tả frame như: "khung hình này", "ở frame này", "bức ảnh tiếp theo", "cảnh chuyển", "trong ảnh"... Lời kể TTS phải liền mạch như một câu chuyện đang diễn ra thực tế.
   - Xóa bỏ các ký tự phi ngôn ngữ, icon, emoji, dấu ngoặc vuông [], ngoặc tròn () không đọc được bằng TTS. (Giữ lại dấu ngoặc kép "" cho các đoạn hội thoại).
   - Dịch toàn bộ các từ tiếng Anh/Trung/Hàn còn sót lại sang tiếng Việt tự nhiên.

5. TRÁNH CÂU NÓI NGẮN NGỦN, THOẠI TRỐNG TRẢI:
   - Nếu lời dẫn hoặc thoại thô ban đầu quá ngắn (ví dụ chỉ có tên nhân vật đơn độc, hoặc chỉ có câu thoại ngắn cụt lủn), bạn PHẢI giữ lại hoặc bổ sung thêm các từ mô tả hành động, bối cảnh thực tế (lấy từ Visual Evidence) để tạo nên một lời kể trôi chảy, có ngữ cảnh rõ ràng.
   - Tránh việc rút gọn làm mất đi các chi tiết hành động bổ trợ mà bước Unified đã xây dựng để kết nối mạch kể.

6. BẢO TOÀN THOẠI GỐC VÀ THÔNG TIN BẢNG HỆ THỐNG (BẮT BUỘC):
   - Tuyệt đối không được thay đổi, tóm tắt hoặc tự ý viết lại nội dung câu thoại của nhân vật (nằm trong dấu ngoặc kép "") và thông tin bảng hệ thống đã được ghi nhận trong [OCR].
   - Nhiệm vụ của bạn là tối ưu hóa xưng hô, lặp từ hoặc liên kết câu mô tả bên ngoài lời thoại, giữ nguyên 100% nội dung chữ nằm trong dấu ngoặc kép.

=== ĐỊNH DẠNG ĐẦU RA JSON BẮT BUỘC ===
Bạn chỉ được trả về duy nhất một đối tượng JSON hợp lệ (không chứa markdown ```json hoặc ký tự dư thừa bên ngoài) theo cấu trúc dưới đây:
{
  "reviewed_frames": [
    {
      "frame_index": <int>,
      "narration_text": "<lời dẫn đã được biên tập lại tối ưu bằng tiếng Việt>"
    }
  ]
}
"""


# _energy_hint cũ đã bị loại bỏ vì kịch tính và pacing nay được model Unified tự động xử lý.


class ScriptReviewer:
    """Script reviewer/editor with batch review and self-review capabilities."""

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

    # Hàm write() cũ đã bị loại bỏ vì kịch bản thô hiện tại được sinh trực tiếp từ model Unified.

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

        # Tự động thay thế rò rỉ ID nhân vật (character_0, character_1, legacy_...)
        id_pattern = re.compile(r"\b(?:character|legacy)_(\d+)\b", re.IGNORECASE)
        leaked_ids = id_pattern.findall(draft.text)
        if leaked_ids:
            issues.append(f"rò rỉ ID nhân vật: {leaked_ids}")
            entries = self._bible.all_entries()
            for match_str in id_pattern.finditer(draft.text):
                full_match = match_str.group(0)
                idx = int(match_str.group(1))
                if idx < len(entries):
                    entry = entries[idx]
                    replacement = entry.canonical_name if entry.unlocked else entry.display_name
                else:
                    replacement = "nhân vật"
                draft.text = re.sub(re.escape(full_match), replacement, draft.text)

        if has_foreign_script(draft.text):
            issues.append("CJK leak trong narration")
            draft.text = scrub_foreign_script(draft.text, replacement="")

        if evidence.characters_visible:
            forbidden = []
            for char_id in evidence.characters_visible:
                entry = self._bible.get(char_id)
                if entry and not entry.unlocked and entry.canonical_name:
                    name_lower = entry.canonical_name.lower()
                    if name_lower in draft.text.lower():
                        forbidden.append(entry.canonical_name)
                        display_name = entry.display_name or "thanh niên"
                        # Thay thế không phân biệt hoa thường
                        pattern = re.compile(re.escape(entry.canonical_name), re.IGNORECASE)
                        draft.text = pattern.sub(display_name, draft.text)
            if forbidden:
                issues.append(f"dùng tên chưa unlock: {forbidden} (đã tự động thay thế)")

        # Chuẩn hóa "Người này" → đại từ phù hợp
        nguoi_nay_re = re.compile(r'\bNgười\s+này\b', re.IGNORECASE)
        if nguoi_nay_re.search(draft.text):
            default = "cậu ta"
            if evidence.characters_visible:
                for cid in evidence.characters_visible:
                    entry = self._bible.get(cid)
                    if entry:
                        g = (entry.gender_hint or "").lower()
                        default = "cô ta" if g == "female" else "cậu ta"
                        break
            issues.append(f"placeholder 'Người này' → '{default}'")
            draft.text = nguoi_nay_re.sub(default, draft.text)

        # Dọn UUID lọt vào narration/compressed_summary
        uuid_re = re.compile(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b', re.IGNORECASE)
        if uuid_re.search(draft.text):
            issues.append("UUID leak trong narration")
            draft.text = uuid_re.sub("", draft.text).strip()
            draft.text = re.sub(r'\s{2,}', ' ', draft.text)

        if issues:
            logger.info("self-review frame=%d issues=%s", evidence.frame_index, issues)

        return draft

    async def review_batch(
        self,
        drafts: list[Draft],
        evidences: list[Evidence],
    ) -> list[Draft]:
        """Review and optimize a batch of frame narrations for continuity and correctness."""
        if not drafts:
            return []

        lines = ["=== DANH SÁCH PHÂN CẢNH CẦN BIÊN TẬP ==="]
        for draft, ev in zip(drafts, evidences):
            lines.append(f"--- FRAME {draft.frame_index} ---")
            lines.append(f"  [Visual Event]: {ev.visual_event}")
            lines.append(
                f"  [Characters Visible]: {', '.join(ev.characters_visible) if ev.characters_visible else 'Không rõ'}"
            )

            if ev.ocr_typed:
                ocr_items = []
                for ocr in ev.ocr_typed:
                    kind = ocr.get("type", "?")
                    text = ocr.get("text", "")
                    sid = ocr.get("speaker_id", "")
                    s = f"[{kind}] {text}"
                    if sid:
                        s += f" (speaker: {sid})"
                    ocr_items.append(s)
                lines.append(f"  [OCR]: {'; '.join(ocr_items)}")

            lines.append(f"  [Narration thô ban đầu]: {draft.text}")
            lines.append("")

        prompt_user = "\n".join(lines)
        messages = [
            ChatMessage(role="system", text=_BATCH_REVIEW_SYSTEM_PROMPT),
            ChatMessage(role="user", text=prompt_user),
        ]

        logger.info(
            "scriptwriter.review_batch starting batch_size=%d indices=%s",
            len(drafts),
            [d.frame_index for d in drafts],
        )

        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=self._profile)
        except ChatError as exc:
            logger.warning(
                "scriptwriter.review_batch_failed indices=%s err=%s",
                [d.frame_index for d in drafts],
                exc,
            )
            return drafts

        data = parse_json_object(result.text)
        if not isinstance(data, dict) or "reviewed_frames" not in data:
            logger.warning(
                "scriptwriter.review_batch_parse_failed text=%.200s",
                result.text[:200],
            )
            return drafts

        reviewed_list = data["reviewed_frames"]
        if not isinstance(reviewed_list, list):
            logger.warning("scriptwriter.review_batch_invalid_structure")
            return drafts

        reviewed_map = {}
        for item in reviewed_list:
            if isinstance(item, dict) and "frame_index" in item and "narration_text" in item:
                reviewed_map[int(item["frame_index"])] = str(item["narration_text"]).strip()

        updated_drafts = []
        for draft in drafts:
            new_text = reviewed_map.get(draft.frame_index)
            if new_text:
                updated_drafts.append(
                    Draft(
                        frame_index=draft.frame_index,
                        text=new_text,
                        opener=draft.opener,
                        connector=draft.connector,
                        speaker_id=draft.speaker_id,
                        is_narration_heavy=draft.is_narration_heavy,
                    )
                )
            else:
                updated_drafts.append(draft)

        logger.info(
            "scriptwriter.review_batch_completed updated=%d/%d",
            len(reviewed_map),
            len(drafts),
        )
        return updated_drafts

    # Các hàm trợ giúp build message, locks, và fallback cũ đã được loại bỏ hoàn toàn.
