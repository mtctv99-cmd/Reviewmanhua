from __future__ import annotations
import logging
from app_backend.narration.ai.chat_port import ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.ai.call_profile import CallProfile

logger = logging.getLogger("MKStudio.Narration.LearnerTool")


class LearnerTool:
    def __init__(self, router: ChatRouter, profile: CallProfile) -> None:
        self._router = router
        self._profile = profile

    async def extract_lesson(self, old_text: str, new_text: str, issues: list[str]) -> str:
        """LLM extracts a single, actionable lesson from a correction."""
        import asyncio
        sys_prompt = (
            "Bạn là công cụ học tập hệ thống (Learner). Dựa vào text ban đầu (bị chê/lỗi), "
            "danh sách lỗi, và text đã sửa (được duyệt), hãy đúc kết MỘT quy tắc RẤT NGẮN GỌN (dưới 20 chữ) "
            "để Writer ghi nhớ cho lần sau. Quy tắc phải là mệnh lệnh trực tiếp.\n"
            "Ví dụ: 'Với người trung niên, dùng người đàn ông/lão giả thay vì thanh niên.'\n"
            "Chỉ trả về 1 câu quy tắc duy nhất, KHÔNG giải thích."
        )
        user_prompt = f"""Lỗi (issues): {', '.join(issues)}

Cũ: {old_text}

Mới (đã sửa): {new_text}"""

        try:
            res = await asyncio.to_thread(
                self._router.complete,
                [ChatMessage(role="system", text=sys_prompt), ChatMessage(role="user", text=user_prompt)],
                profile=self._profile
            )
            lesson = (res.text or "").strip()
            if lesson and len(lesson) < 100:
                logger.info("learner.extracted_lesson: %r", lesson)
                return lesson
        except Exception as exc:
            logger.warning("learner.extract_failed: %s", exc)
        return ""
