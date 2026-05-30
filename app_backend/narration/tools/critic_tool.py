"""CriticTool — two-layer narration review for the agent loop.

Stage 4a. Layer 1 is the proven rule check ported from
``streaming_pipeline/resolvers/critic.py`` (CJK/Hangul, forbidden tokens,
length, OCR must-include, repeated opener). If the text clears the hard
rules, layer 2 asks the model for a 0-10 quality score so the agent can
loop writer<->critic until ``score >= threshold`` or ``max_rounds``.

``repair`` does a single targeted fix call. The agent decides whether to
loop again (decision D3).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import CriticReport
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.CriticTool")

_FORBIDDEN_TOKENS = [
    re.compile(r"\bOCR\b", re.IGNORECASE),
    re.compile(r"\bkhung hình\b", re.IGNORECASE),
    re.compile(r"\bFrame\b", re.IGNORECASE),
    re.compile(r"\btrong ảnh\b", re.IGNORECASE),
    re.compile(r"nhân vật chính", re.IGNORECASE),
    re.compile(r"n(?:am|ữ) chính", re.IGNORECASE),
]
_CJK_RE = re.compile(r"[一-鿿㐀-䶿豈-﫿぀-ゟ゠-ヿ]")
_HANGUL_RE = re.compile(r"[가-힯ᄀ-ᇿ㄰-㆏]")

_MAX_LEN = 300
_MIN_LEN = 10
_DIVERSITY_WINDOW = 5

_SCORE_SYSTEM_PROMPT = """\
Bạn là biên tập viên chấm điểm narration tiếng Việt cho video kể chuyện manhwa.
Chấm câu narration theo thang 0-10. Bám theo rubric:
  9-10 = TTS-perfect: đúng 1 câu drama gọn, mở mạnh, bám sát evidence, không lặp ý câu trước.
  7-8  = ổn để chạy: đúng 1 câu, đủ ý, có thể opener hơi nhạt hoặc 1 chỗ kể máy móc.
  5-6  = cần sửa: 2 mệnh đề rời, hơi sến/Gen-Z, trùng ý câu gần nhất, hoặc quote thoại lê thê.
  3-4  = lỗi nặng: lạc evidence, đoán speaker không có trong panel, dài/cụt/khó đọc TTS.
  0-2  = không dùng được: CJK, mở bằng dấu, "Trong ảnh/Khung này...", suy diễn sai người nói.
Tối đa 3 issues, mỗi issue ≤ 12 từ, chỉ điểm vấn đề cụ thể (KHÔNG khen).
Chỉ trả JSON: {"score": <float 0-10>, "issues": ["<vấn đề ngắn>", ...]}
"""

_REPAIR_SYSTEM_PROMPT = """\
Bạn là editor sửa narration cho TTS tiếng Việt drama manhwa.
Sửa câu theo các lỗi được liệt kê, GIỮ NGUYÊN người nói/cách gọi nếu hướng dẫn
yêu cầu (ví dụ "có người"/"một giọng nói") — không tự đoán tên nhân vật.
Giữ ý chính, cắt ý phụ thay vì cắt lửng. Không thêm câu mới, không đổi sự kiện.
Chỉ trả về 1 câu tiếng Việt đã sửa, 70-200 ký tự, không markdown,
không giải thích, không CJK/Hangul.
"""


class CriticTool:
    """Rule check + AI score, with a one-shot repair call."""

    def __init__(
        self,
        router: ChatRouter,
        score_profile: CallProfile,
        repair_profile: CallProfile,
        *,
        threshold: float = 7.0,
    ) -> None:
        self._router = router
        self._score_profile = score_profile
        self._repair_profile = repair_profile
        self._threshold = threshold

    async def review(
        self,
        frame_index: int,
        text: str,
        *,
        max_chars: int = _MAX_LEN,
        min_chars: int = _MIN_LEN,
        forbidden_names: list[str] | None = None,
        must_include_ocr: list[str] | None = None,
        recent_openers: list[str] | None = None,
    ) -> CriticReport:
        hard_issues, soft_issues = self._rule_check(
            text,
            max_chars=max_chars,
            min_chars=min_chars,
            forbidden_names=forbidden_names or [],
            must_include_ocr=must_include_ocr or [],
            recent_openers=recent_openers or [],
        )
        if hard_issues:
            # Hard violations (CJK, forbidden token/name, length): don't spend a
            # scoring call. score=0, must be fixed.
            return CriticReport(
                frame_index=frame_index,
                passed=False,
                score=0.0,
                issues=hard_issues,
                needs_review=True,
            )

        # Soft issues (opener repeat, OCR coverage) are ADVISORY — the writer is
        # told to rewrite narration, so a keyword miss is often a false positive.
        # Let the AI score judge the text and surface the notes instead of
        # forcing a 0.0 that drags a genuinely good line into needs_review.
        score, ai_issues = await self._ai_score(text)
        passed = score >= self._threshold
        return CriticReport(
            frame_index=frame_index,
            passed=passed,
            score=score,
            issues=soft_issues + ai_issues,
            needs_review=not passed,
        )

    async def repair(
        self,
        text: str,
        issues: list[str],
        *,
        forbidden_names: list[str] | None = None,
        allowed_names: list[str] | None = None,
        must_include_ocr: list[str] | None = None,
    ) -> str:
        """One targeted fix call. Returns original text on failure."""
        instruction_parts = [f"Lỗi cần sửa: {'; '.join(issues)}"] if issues else []
        if forbidden_names:
            instruction_parts.append(f"KHÔNG dùng tên: {', '.join(forbidden_names)}")
        if allowed_names:
            instruction_parts.append(f"Được dùng tên: {', '.join(allowed_names)}")
        if must_include_ocr:
            instruction_parts.append(f"Phải giữ ý: {'; '.join(must_include_ocr[:2])}")
        instruction_parts.append("Viết 1 câu tiếng Việt 70-200 ký tự, không CJK, không markdown.")
        instruction = " | ".join(instruction_parts)

        messages = [
            ChatMessage(role="system", text=_REPAIR_SYSTEM_PROMPT),
            ChatMessage(role="user", text=f"Hướng dẫn: {instruction}\n\nCâu gốc:\n{text}"),
        ]
        try:
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._repair_profile
            )
        except ChatError as exc:
            logger.warning("critic_tool.repair_failed err=%s", exc)
            return text
        repaired = self._extract_repaired(result.text)
        return repaired or text

    # ------------------------------------------------------------------

    def _rule_check(
        self,
        text: str,
        *,
        max_chars: int,
        min_chars: int,
        forbidden_names: list[str],
        must_include_ocr: list[str],
        recent_openers: list[str],
    ) -> tuple[list[str], list[str]]:
        """Return ``(hard_issues, soft_issues)``.

        Hard = must-fix violations that should force a repair (empty, length,
        forbidden token/name, foreign script). Soft = advisory notes (opener
        repeat, OCR coverage) that the writer is allowed to override, so they
        never force a 0.0 — the AI score judges the text instead.
        """
        hard: list[str] = []
        soft: list[str] = []
        clean = (text or "").strip()
        if not clean:
            return (["Narration rỗng"], soft)

        if len(clean) > max_chars:
            hard.append(f"Quá dài: {len(clean)} ký tự (max {max_chars})")
        if len(clean) < min_chars:
            hard.append(f"Quá ngắn: {len(clean)} ký tự (min {min_chars})")

        for pat in _FORBIDDEN_TOKENS:
            if pat.search(clean):
                hard.append(f"Từ cấm: {pat.pattern}")
        if _CJK_RE.search(clean):
            hard.append("Chứa ký tự CJK")
        if _HANGUL_RE.search(clean):
            hard.append("Chứa ký tự Hangul")

        for name in forbidden_names:
            if name and re.search(rf"\b{re.escape(name)}\b", clean, re.IGNORECASE):
                hard.append(f"Dùng tên bị cấm: {name}")

        for ocr in must_include_ocr:
            if not ocr or not ocr.strip():
                continue
            # Advisory only: the writer is told to SHORTEN long dialogue and
            # paraphrase narration, so demanding keyword overlap fights its own
            # prompt. Flag (soft) only when a SHORT/critical OCR line (<=12
            # words) is dropped entirely; long OCR is expected to be condensed.
            ocr_kw = set(ocr.lower().split())
            if len(ocr_kw) > 12:
                continue
            narr_kw = set(clean.lower().split())
            if not (ocr_kw & narr_kw):
                soft.append(f"Có thể bỏ sót ý OCR: {ocr[:50]}")

        opener = self._detect_opener(clean)
        if opener:
            for recent in recent_openers[:_DIVERSITY_WINDOW]:
                if recent.lower() == opener.lower():
                    soft.append(f"Lặp opener: '{opener}'")
                    break
        return (hard, soft)

    async def _ai_score(self, text: str) -> tuple[float, list[str]]:
        messages = [
            ChatMessage(role="system", text=_SCORE_SYSTEM_PROMPT),
            ChatMessage(role="user", text=f"Narration:\n{text}"),
        ]
        try:
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._score_profile
            )
        except ChatError as exc:
            # Scoring unavailable: pass the text through (rules already cleared).
            logger.warning("critic_tool.score_failed err=%s -> pass-through", exc)
            return (self._threshold, [])
        data = parse_json_object(result.text)
        # Distinguish "model scored low" from "couldn't parse a score". A valid
        # numeric score is trusted; anything unparseable falls through to the
        # threshold (rule checks already cleared) rather than failing a good
        # line with a phantom 0.0.
        raw_score = data.get("score") if data else None
        if raw_score is None:
            logger.warning("critic_tool.score_unparsed -> pass-through")
            return (self._threshold, [])
        score = self._coerce_score(raw_score)
        issues_raw = data.get("issues")
        issues = [str(i).strip() for i in issues_raw if str(i).strip()] if isinstance(issues_raw, list) else []
        return (score, issues)

    @staticmethod
    def _coerce_score(value: Any) -> float:
        try:
            return max(0.0, min(10.0, float(value)))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _detect_opener(text: str) -> str:
        clean = text.strip()
        comma = "," if "," in clean else ("，" if "，" in clean else None)
        if comma:
            return clean.split(comma)[0].strip()
        return " ".join(clean.split()[:4])

    @staticmethod
    def _extract_repaired(text: str) -> str:
        data = parse_json_object(text)
        if data and data.get("narration"):
            return str(data["narration"]).strip()
        return (text or "").strip()
