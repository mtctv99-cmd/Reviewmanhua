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

logger = logging.getLogger("MKStudio.Narration.ConsistencyCheck")

_VERIFY_SYSTEM_PROMPT = """\
Bạn là biên tập viên narration manhwa. Kiểm tra toàn bộ kịch bản chapter
và phát hiện lỗi:

1. Tên nhân vật không nhất quán (cùng người nhưng gọi khác nhau).
2. Nhân vật bị gọi tên khi chưa được giới thiệu.
3. OCR/context quan trọng bị bỏ sót.
4. Kể sai diễn biến so với context.

Đầu vào: danh sách từng frame (visual_event + narration_text)
Đầu ra JSON: {"issues": [{"frame_index": int, "type": str, "description": str}]}

Chỉ trả về lỗi THỰC SỰ nghiêm trọng. Bỏ qua lỗi nhỏ.
Nếu không có lỗi → {"issues": []}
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
            import json

            data = json.loads(result.text)
            issues = data.get("issues", []) if isinstance(data, dict) else []
            return issues if isinstance(issues, list) else []
        except (json.JSONDecodeError, TypeError):
            logger.warning("consistency_check parse failed")
            return []


def verify_narration_text(original_ocr: str, generated_text: str) -> tuple[bool, list[str]]:
    import re
    from app_backend.narration.text_utils import replace_numbers_in_text
    
    if not original_ocr:
        return True, []
        
    errors = []
    text_lower = generated_text.lower()
    
    quotes = re.findall(r'["“\'‘]([^"“”\'’]+)["”\'’]', original_ocr)
    for q in quotes:
        q_clean = q.strip()
        if not q_clean:
            continue
        if q_clean.lower() not in text_lower:
            errors.append(f"Thiếu câu thoại gốc trong ngoặc kép: \"{q_clean}\"")
            
    numbers = re.findall(r'\b\d+(?:[\.,]\d+)*\b', original_ocr)
    for num in numbers:
        num_word = replace_numbers_in_text(num).lower()
        if num not in text_lower and num_word not in text_lower:
            errors.append(f"Thiếu hoặc sai lệch số lượng/giá trị: {num} ({num_word})")
            
    if any(tag in generated_text for tag in ["[Lời dẫn]", "[Âm thanh]", "[he thong]"]):
        errors.append("Còn chứa tag hệ thống hoặc marker [Lời dẫn]/[Âm thanh]")
    if re.search(r'\[.*?\]', generated_text):
        errors.append("Còn sót ký tự ngoặc vuông [ ] của hệ thống")
        
    return len(errors) == 0, errors
