"""Critic — validates narration text before saving, with optional AI repair.

Rule-based checks:
  - Non-empty
  - Length within limits
  - No forbidden tokens/CJK/Hangul/Kana
  - No unallowed character names
  - OCR must-include is present
  - Short narration labels expanded (not read verbatim)
  - No repeated openers in recent window

Repair policy:
  - Style/length/repetition issues: repair once via AI
  - Character identity violations: repair once, then mark needs_review
  - OCR missing: repair once
  - If still invalid: keep best safe fallback and mark needs_review=True
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable
from typing import Any, Callable

from app_backend.streaming_pipeline.models import (
    CriticIssue,
    CriticReport,
    FrameContextPacket,
    NarrationContext,
)

logger = logging.getLogger(__name__)

# Tokens that must NEVER appear in final narration
_FORBIDDEN_TOKENS: list[re.Pattern] = [
    re.compile(r"\bOCR\b", re.IGNORECASE),
    re.compile(r"\bkhung hình\b", re.IGNORECASE),
    re.compile(r"\bFrame\b", re.IGNORECASE),
    re.compile(r"\btrong ảnh\b", re.IGNORECASE),
]

# CJK/Hangul/Kana character ranges
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff\u3040-\u309f\u30a0-\u30ff]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")

# Punctuation that marks sentence end
_SENTENCE_END = re.compile(r"[.!?。！？…]")

# Very short narration labels that should NOT appear verbatim
_SHORT_LABELS: list[re.Pattern] = [
    re.compile(r"^vài\s+phút\s+sau", re.IGNORECASE),
    re.compile(r"^một\s+ngày\s+sau", re.IGNORECASE),
    re.compile(r"^một\s+năm\s+sau", re.IGNORECASE),
    re.compile(r"^một\s+lúc\s+sau", re.IGNORECASE),
    re.compile(r"^\d+\s+(năm|tháng|ngày|giờ)\s+sau", re.IGNORECASE),
]

# Opener/connector diversity window
_DIVERSITY_WINDOW = 5

# Max allowed text length
_MAX_TEXT_LENGTH = 300
_MIN_TEXT_LENGTH = 10


class Critic:
    """Rule-based narration critic with optional AI repair."""

    def __init__(
        self,
        ai_repair_fn: Callable[[str, str], Awaitable[str]] | None = None,
    ) -> None:
        """Initialize critic.

        Args:
            ai_repair_fn: Optional async function that takes (original_text,
                          instruction) and returns repaired text. If None,
                          repair is skipped and issues are only reported.
        """
        self._repair_fn = ai_repair_fn

    async def review(
        self,
        frame_index: int,
        narration_text: str,
        ctx_packet: FrameContextPacket,
        narration_ctx: NarrationContext,
    ) -> CriticReport:
        """Review narration text for issues.

        Args:
            frame_index: Current frame index.
            narration_text: The narration text to review.
            ctx_packet: FrameContextPacket for context.
            narration_ctx: NarrationContext for diversity check.

        Returns:
            CriticReport with errors, repair status, and review flag.
        """
        report = CriticReport(
            frame_index=frame_index,
            original_text=narration_text,
        )
        issues: list[CriticIssue] = []

        # Extract dict once for performance
        ctx_dict = ctx_packet.to_dict()
        cd_raw = ctx_dict.get("character_decision", {})
        or_raw = ctx_dict.get("ocr_route", {})
        ocr_route_obj = or_raw if isinstance(or_raw, dict) else {}

        # Check 1: Non-empty
        if not narration_text or not narration_text.strip():
            issues.append(CriticIssue(
                field="narration_text",
                message="Narration text is empty",
                severity="error",
            ))

        # Check 2: Length limits
        text_len = len(narration_text.strip())
        max_chars_raw: object = ctx_packet.writer_constraints.get("max_chars", _MAX_TEXT_LENGTH)
        min_chars_raw: object = ctx_packet.writer_constraints.get("min_chars", _MIN_TEXT_LENGTH)
        max_chars = int(max_chars_raw) if isinstance(max_chars_raw, (int, float)) else _MAX_TEXT_LENGTH
        min_chars = int(min_chars_raw) if isinstance(min_chars_raw, (int, float)) else _MIN_TEXT_LENGTH
        if text_len > max_chars:
            issues.append(CriticIssue(
                field="narration_text",
                message=f"Too long: {text_len} chars, max {max_chars}",
                severity="warning",
            ))
        if text_len < min_chars:
            issues.append(CriticIssue(
                field="narration_text",
                message=f"Too short: {text_len} chars, min {min_chars}",
                severity="warning",
            ))

        # Check 3: Forbidden tokens
        for pattern in _FORBIDDEN_TOKENS:
            if pattern.search(narration_text):
                issues.append(CriticIssue(
                    field="narration_text",
                    message=f"Forbidden token: {pattern.pattern}",
                    severity="error",
                ))

        # Check 4: CJK/Hangul/Kana
        if _CJK_RE.search(narration_text):
            issues.append(CriticIssue(
                field="narration_text",
                message="Contains CJK characters",
                severity="error",
            ))
        if _HANGUL_RE.search(narration_text):
            issues.append(CriticIssue(
                field="narration_text",
                message="Contains Hangul characters",
                severity="error",
            ))

        # Check 5: Unallowed character names (word-boundary matching)
        forbidden_names_raw = cd_raw.get("forbidden_names", []) if isinstance(cd_raw, dict) else []
        for name in forbidden_names_raw:
            if isinstance(name, str) and re.search(
                rf"\b{re.escape(name)}\b", narration_text, re.IGNORECASE
            ):
                issues.append(CriticIssue(
                    field="narration_text",
                    message=f"Uses forbidden character name: {name}",
                    severity="error",
                ))

        # Check 6: OCR must-include
        must_include_raw = ocr_route_obj.get("must_include_ocr", []) if isinstance(ocr_route_obj, dict) else []
        for ocr_text in must_include_raw:
            if isinstance(ocr_text, str) and ocr_text.strip():
                # Check if meaning is preserved (relaxed check: at least some keywords)
                ocr_keywords = set(ocr_text.lower().split())
                narration_keywords = set(narration_text.lower().split())
                overlap = ocr_keywords & narration_keywords
                if len(overlap) < max(1, len(ocr_keywords) * 0.3):
                    issues.append(CriticIssue(
                        field="ocr_route.must_include_ocr",
                        message=f"OCR must-include missing or not preserved: {ocr_text[:60]}",
                        severity="error",
                    ))

        # Check 7: Short narration labels expanded (not read verbatim)
        if ocr_route_obj.get("route") == "narration_short_transition":
            rewrite_ocr = ocr_route_obj.get("rewrite_ocr", []) or []
            for label in rewrite_ocr:
                for pattern in _SHORT_LABELS:
                    if isinstance(label, str) and pattern.match(label):
                        # Check if text is verbatim the label
                        if narration_text.strip().lower().startswith(label.strip().lower()):
                            issues.append(CriticIssue(
                                field="narration_text",
                                message=f"Short narration label read verbatim: {label} — expand into transition",
                                severity="warning",
                            ))
                            break

        # Check 8: No repeated openers
        opener = self._detect_opener(narration_text)
        if opener and narration_ctx.recently_used_openers:
            for recent in narration_ctx.recently_used_openers[:_DIVERSITY_WINDOW]:
                if recent.lower() == opener.lower():
                    issues.append(CriticIssue(
                        field="opener",
                        message=f"Repeated opener: '{opener}'",
                        severity="warning",
                    ))
                    break

        # Check 9: No repeated connectors
        connector = self._detect_connector(narration_text)
        if connector and narration_ctx.recently_used_connectors:
            for recent in narration_ctx.recently_used_connectors[:_DIVERSITY_WINDOW]:
                if recent.lower() == connector.lower():
                    issues.append(CriticIssue(
                        field="connector",
                        message=f"Repeated connector: '{connector}'",
                        severity="warning",
                    ))
                    break

        # Set report fields
        report.errors = issues
        report.passed = not any(i.severity == "error" for i in issues)

        # Repair if there are issues and repair_fn is available
        if issues and self._repair_fn is not None:
            await self._try_repair(report, ctx_packet, narration_ctx)

        # If repair_fn is None and there are errors, mark needs_review for critical
        if self._repair_fn is None and any(e.severity == "error" for e in issues):
            report.needs_review = True

        logger.debug(
            "critic.review frame=%d passed=%s errors=%d repaired=%s needs_review=%s",
            frame_index,
            report.passed,
            len(issues),
            report.repaired,
            report.needs_review,
        )
        return report

    async def _try_repair(
        self,
        report: CriticReport,
        ctx_packet: FrameContextPacket,
        narration_ctx: NarrationContext,
    ) -> None:
        """Try to repair narration text via AI."""
        assert self._repair_fn is not None  # safety: only called when repair_fn is set
        original = report.original_text
        if not original:
            return

        # Build repair instruction
        error_messages = "; ".join(
            f"[{e.severity}] {e.message}" for e in report.errors
        )
        cd_raw = ctx_packet.to_dict().get("character_decision", {})
        or_raw = ctx_packet.to_dict().get("ocr_route", {})

        allowed: list[str] = []
        forbidden: list[str] = []
        if isinstance(cd_raw, dict):
            allowed = cd_raw.get("allowed_names", []) or []
            forbidden = cd_raw.get("forbidden_names", []) or []

        must_ocr: list[str] = []
        if isinstance(or_raw, dict):
            must_ocr = or_raw.get("must_include_ocr", []) or []

        instruction_parts = [f"Sửa narration này: {error_messages}"]
        if forbidden:
            instruction_parts.append(f"KHÔNG được dùng tên: {', '.join(forbidden)}")
        if allowed:
            instruction_parts.append(f"Được dùng tên: {', '.join(allowed)}")
        if must_ocr:
            instruction_parts.append(f"Phải giữ ý OCR: {'; '.join(must_ocr[:2])}")
        instruction_parts.append(
            "Viết 1 câu tiếng Việt 60-180 ký tự, không CJK, không markdown."
        )
        instruction = " | ".join(instruction_parts)

        try:
            repaired = await self._repair_fn(original, instruction)
            if repaired and repaired.strip() and repaired != original:
                report.repaired = True
                report.repaired_text = repaired.strip()
                # Check if repair fixed all critical issues
                has_critical = any(
                    e.severity == "error" for e in report.errors
                )
                if has_critical:
                    # Mark needs_review even after repair
                    report.needs_review = True
                return
        except Exception:
            logger.exception("critic.repair_failed frame=%d", report.frame_index)

        # If repair failed or didn't change, mark needs_review for critical issues
        if any(e.severity == "error" for e in report.errors):
            report.needs_review = True

    def _detect_opener(self, text: str) -> str:
        """Detect the opener phrase (first few words before comma)."""
        clean = text.strip()
        if not clean:
            return ""
        # Handle both ASCII and fullwidth commas
        comma = "," if "," in clean else "，" if "，" in clean else None
        if comma:
            return clean.split(comma)[0].strip()
        words = clean.split()[:4]
        return " ".join(words)

    def _detect_connector(self, text: str) -> str:
        """Detect connector words in text."""
        connector_words = {
            "và", "với", "nhưng", "song", "nên", "vì", "do", "bởi",
            "tuy", "dù", "mặc dù", "khi", "lúc", "trong khi", "sau khi",
            "trước khi", "rồi", "thì", "để", "cho", "nhờ", "tại",
        }
        clean = text.lower().strip()
        words = clean.split()
        for word in words[:6]:
            if word.strip(".,!?;:") in connector_words:
                return word.strip(".,!?;:")
        return ""
