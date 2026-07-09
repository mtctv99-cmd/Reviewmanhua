"""Consistency Check — single LLM call at end of chapter.

Verifies all narrations for:
1. Character name consistency (no forbidden names used)
2. Contextual continuity across frames
3. Missing OCR or key plot points
4. General quality issues
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.ConsistencyCheck")

_VERIFY_SYSTEM_PROMPT = """\
Bạn là biên tập viên cao cấp chuyên duyệt và sửa lỗi kịch bản dẫn truyện (Narration) cho video recap truyện tranh.
Nhiệm vụ của bạn là kiểm tra toàn bộ danh sách kịch bản của chapter và phát hiện các lỗi nghiêm trọng, đồng thời đề xuất câu sửa đổi tối ưu.

Các lỗi cần kiểm tra:
1. Gọi tên nhân vật khi chưa được mở khóa/giới thiệu trong cốt truyện (phải dùng danh từ chung như thanh niên, cô gái...).
2. Tên nhân vật không nhất quán (cùng một nhân vật nhưng các frame gọi tên khác nhau).
3. Câu kể bị lặp từ xưng hô liên tiếp ở đầu câu giữa các frame liền kề.
4. Câu kể quá dài dòng, luyên thuyên (vượt quá 200 ký tự) hoặc bỏ sót OCR/diễn biến cốt lõi của frame.
5. Câu kể chứa các từ ngữ kỹ thuật cấm (như "khung hình này", "trong ảnh", "cảnh chuyển"...).
6. **Mất liền mạch giữa các frame**: frame N không đọc như câu tiếp nối của frame N-1, bị reset mạch kể, hoặc 2 frame liên tiếp mở đầu bằng cùng một từ nối/đại từ.

Đầu vào: Danh sách từng frame dưới dạng: F[index]: [visual_event] -> "[narration_text]"
Đầu ra JSON: Bạn phải trả về duy nhất một đối tượng JSON hợp lệ có dạng:
{
  "issues": [
    {
      "frame_index": <int>,
      "type": "character_consistency|repetition|length|wordiness|other",
      "description": "<mô tả chi tiết lỗi phát hiện>",
      "suggested_text": "<câu kể mới đã được sửa lỗi, giữ NGUYÊN nội dung trong dấu ngoặc kép, dài 80-200 ký tự>"
    }
  ]
}

⚠️ QUAN TRỌNG: KHÔNG được xóa hoặc sửa nội dung trong dấu ngoặc kép "" (lời thoại, câu nói của nhân vật). Đó là thoại gốc cần giữ nguyên.
⚠️ QUAN TRỌNG: Âm thanh, tiếng động, cảm thán trong dấu ngoặc kép (vd: "Hơ... ớ...", "A Di Đà Phật", "Ha ha ha") là nội dung hợp lệ, KHÔNG xóa.
⚠️ QUAN TRỌNG: KHÔNG cắt bớt hoặc rút gọn nội dung bên trong dấu ngoặc kép "..." vì lý do "quá dài". Nếu cần rút gọn, chỉ rút gọn phần narration bên ngoài dấu ngoặc kép, GIỮ NGUYÊN nội dung trong quotes.
⚠️ QUAN TRỌNG: Chỉ được gắn cờ lỗi thực sự nghiêm trọng (tên sai, lặp từ liên tiếp, mất mạch kể, CJK leak). Không bắt lỗi "dài dòng" hay "luyên thuyên" một cách chủ quan. Nếu toàn bộ kịch bản đã tốt và nhất quán, hãy trả về {"issues": []}.
"""


class ConsistencyChecker:
    """One-pass chapter-level consistency verification."""

    def __init__(self, router: ChatRouter, profile: CallProfile):
        self._router = router
        self._profile = profile

    async def check(self, frame_narrations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Check all narrations for consistency issues.

        Args:
            frame_narrations: list of {frame_index, visual_event, narration_text, characters_visible}

        Returns:
            list of issue dicts: {frame_index, type, description, fix?}
        """
        if not frame_narrations:
            return []

        digest_lines = []
        for fn in frame_narrations:
            digest_lines.append(
                f"F{fn['frame_index']}: {fn.get('visual_event', '')[:100]} "
                f"→ \"{fn.get('narration_text', '')[:150]}\""
            )

        user_content = "=== TOÀN BỘ KỊCH BẢN CHAPTER ===\n" + "\n".join(digest_lines)
        messages = [
            ChatMessage(role="system", text=_VERIFY_SYSTEM_PROMPT),
            ChatMessage(role="user", text=user_content),
        ]

        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=self._profile)
        except ChatError as exc:
            logger.warning("consistency_check failed: %s", exc)
            return []

        try:
            data = parse_json_object(result.text)
            issues = data.get("issues", []) if isinstance(data, dict) else []
            return issues if isinstance(issues, list) else []
        except (json.JSONDecodeError, TypeError, ValueError):
            logger.warning("consistency_check parse failed")
            return []
