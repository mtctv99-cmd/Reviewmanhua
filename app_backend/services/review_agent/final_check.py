from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app_backend.services.review_agent.context_engine import first_words

_CJK_OR_HANGUL_RE = re.compile(r"[\u3400-\u9fff\uac00-\ud7af]")
_SENTENCE_SPLIT_RE = re.compile(r"[.!?]+")

_TECHNICAL_TOKENS = [
    "OCR",
    "Frame",
    "[F",
    "khung hình",
    "trong ảnh",
    "text",
    "nhân vật chính",
    "nam chính",
    "nữ chính",
]


@dataclass(slots=True)
class ReviewFinalCheckResult:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    repairable: bool = False
    quality_score: float = 1.0
    needs_human_review: bool = False
    checks_passed: list[str] = field(default_factory=list)
    checks_failed: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ReviewFinalChecker:
    def check(
        self,
        *,
        text_tts: str,
        context_packet: dict[str, Any],
        recent_narrations: list[str] | None = None,
        opener_history: list[str] | None = None,
    ) -> ReviewFinalCheckResult:
        text = _normalize_text(text_tts)
        lower = text.lower()
        errors: list[str] = []
        warnings: list[str] = []
        passed: list[str] = []
        failed: list[str] = []

        def fail(code: str, *, error: bool = True) -> None:
            target = errors if error else warnings
            target.append(code)
            failed.append(code)

        def ok(code: str) -> None:
            passed.append(code)

        if not text:
            fail("text_tts_empty")
        else:
            ok("not_empty")

        if _CJK_OR_HANGUL_RE.search(text):
            fail("contains_cjk_or_hangul")
        else:
            ok("language_script")

        for token in _TECHNICAL_TOKENS:
            if token.lower() in lower:
                fail(f"technical_token:{token}")
        if not any(code.startswith("technical_token:") for code in errors):
            ok("no_technical_tokens")

        shape = context_packet.get("target_text_shape") or {}
        max_chars = int(shape.get("max_chars") or 220)
        if len(text) > max_chars:
            fail(f"exceeds_max_chars:{len(text)}>{max_chars}")
        else:
            ok("within_max_chars")

        hard_limit = 260
        if len(text) > hard_limit:
            fail(f"exceeds_hard_limit:{len(text)}>{hard_limit}")
        else:
            ok("within_hard_limit")

        must_avoid = [str(item) for item in context_packet.get("must_avoid") or [] if str(item)]
        for item in must_avoid:
            if _contains_phrase(lower, item.lower()):
                fail(f"must_avoid:{item}")
        if not any(code.startswith("must_avoid:") for code in errors):
            ok("must_avoid")

        if text.endswith(("...", "…")):
            fail("trailing_ellipsis", error=False)
        else:
            ok("no_trailing_ellipsis")

        sentence_count = _sentence_count(text)
        frame_role = str(context_packet.get("frame_role") or "")
        tempo = str(context_packet.get("tempo") or "")
        max_sentences = int(shape.get("max_sentences") or (2 if tempo != "short" else 1))
        if tempo != "emphasis" and frame_role != "dialogue" and sentence_count > max_sentences:
            fail(f"too_many_sentences:{sentence_count}>{max_sentences}", error=False)
        else:
            ok("sentence_count")

        quote_count = text.count('"') + text.count("“") + text.count("”")
        if quote_count % 2 != 0:
            fail("unbalanced_quotes", error=False)
        else:
            ok("balanced_quotes")

        opening = first_words(text, 4).lower()
        recent_openers = {_normalize_text(item).lower() for item in (opener_history or [])[-6:]}
        if opening and opening in recent_openers:
            fail(f"repeated_opener:{opening}", error=False)
        else:
            ok("opener_not_repeated")

        recent_text = " ".join(recent_narrations or []).lower()
        connector_hits = sum(
            1
            for connector in ["ngay sau đó", "lúc này", "trong khi đó", "bỗng nhiên"]
            if connector in lower and recent_text.count(connector) >= 2
        )
        if connector_hits:
            fail("connector_overuse", error=False)
        else:
            ok("connector_variety")

        non_repairable = {"text_tts_empty", "contains_cjk_or_hangul"}
        repairable = bool(errors or warnings) and not any(code in non_repairable for code in errors)
        quality_score = self._quality_score(errors=errors, warnings=warnings)

        return ReviewFinalCheckResult(
            valid=not errors,
            errors=errors,
            warnings=warnings,
            repairable=repairable,
            quality_score=quality_score,
            needs_human_review=bool(errors) or quality_score < 0.75,
            checks_passed=passed,
            checks_failed=failed,
        )

    @staticmethod
    def _quality_score(*, errors: list[str], warnings: list[str]) -> float:
        score = 1.0 - (0.2 * len(errors)) - (0.08 * len(warnings))
        return round(max(0.0, min(1.0, score)), 2)


def final_check_to_critic_report(result: ReviewFinalCheckResult) -> dict[str, Any]:
    issues = []
    for code in result.errors:
        issues.append(
            {
                "type": _issue_type(code),
                "severity": "high",
                "problem": code,
                "fix_instruction": "Viết lại câu ngắn, bám ContextPacket và bỏ phần vi phạm.",
            }
        )
    for code in result.warnings:
        issues.append(
            {
                "type": _issue_type(code),
                "severity": "medium",
                "problem": code,
                "fix_instruction": "Làm câu tự nhiên hơn và tránh lặp nhịp.",
            }
        )
    return {
        "passed": result.valid and result.quality_score >= 0.75,
        "score": result.quality_score,
        "issues": issues,
        "final_check": result.to_dict(),
    }


def _issue_type(code: str) -> str:
    return code.split(":", 1)[0].split(">", 1)[0]


def _contains_phrase(text_lower: str, phrase_lower: str) -> bool:
    phrase = _normalize_text(phrase_lower)
    if not phrase:
        return False
    if not any(ch.isalnum() for ch in phrase):
        return phrase in text_lower
    pattern = rf"(?<!\w){re.escape(phrase)}(?!\w)"
    return re.search(pattern, text_lower, flags=re.IGNORECASE) is not None


def _sentence_count(text: str) -> int:
    if not text:
        return 0
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(text) if p.strip()]
    return max(1, len(parts))


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()
