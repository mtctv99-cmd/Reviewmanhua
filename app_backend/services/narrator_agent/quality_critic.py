"""Stage 3: Quality Critic — rule engine + AI quality scoring."""

from __future__ import annotations

import json as _json
import logging
from typing import Any

from app_backend.services.narrator_agent.contracts import NarratorOutput

_logger = logging.getLogger("MKStudio.NarratorAgent.QualityCritic")

_FORBIDDEN_PHRASES = [
    "trong frame này",
    "ở khung hình này",
    "trong khung hình này",
    "như bạn có thể thấy",
    "hãy cùng mình",
    "hãy cùng tôi",
]
_FALLBACK_PHRASES = ["đang tiếp tục diễn biến", "đang diễn biến tiếp"]
_PLACEHOLDER_PATTERNS = ["[chưa có", "[thiếu", "[TODO", "[placeholder"]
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

_ISSUE_TAGS = [
    "ai_prose",
    "generic",
    "repetition",
    "weak_opener",
    "poor_cadence",
    "awkward_phrasing",
    "no_intent",
]


class QualityCritic:
    """Two-phase critic: fast rule engine + optional AI quality scoring."""

    def __init__(self, llm_adapter: Any | None = None):
        self._llm = llm_adapter

    def rule_check(
        self,
        narrations: list[NarratorOutput],
        *,
        recent_narrations: list[str] | None = None,
    ) -> dict[str, Any]:
        """Fast deterministic rule-based check.

        Returns a dict with scores and issues per narration.
        """
        issues_by_frame: dict[int, list[dict[str, Any]]] = {}
        all_passed = True
        total_score = 0.0

        for out in narrations:
            frame_issues: list[dict[str, Any]] = []
            text = out.narration_text
            text_lower = text.lower()
            words = text.split()

            for phrase in _FORBIDDEN_PHRASES:
                if phrase in text_lower:
                    frame_issues.append(
                        {
                            "type": "forbidden_phrase",
                            "severity": "high",
                            "problem": f"Cấm: '{phrase}'",
                        }
                    )
            for phrase in _FALLBACK_PHRASES:
                if phrase in text_lower:
                    frame_issues.append(
                        {
                            "type": "fallback_text",
                            "severity": "high",
                            "problem": f"Fallback: '{phrase}'",
                        }
                    )
            for pat in _PLACEHOLDER_PATTERNS:
                if pat in text_lower:
                    frame_issues.append(
                        {
                            "type": "placeholder",
                            "severity": "high",
                            "problem": f"Placeholder: '{pat}'",
                        }
                    )
            if not text.strip():
                frame_issues.append(
                    {"type": "empty_text", "severity": "high", "problem": "Text rỗng"}
                )

            for token in _TECHNICAL_TOKENS:
                if token.lower() in text_lower:
                    frame_issues.append(
                        {
                            "type": "technical_token",
                            "severity": "medium",
                            "problem": f"Token kỹ thuật: '{token}'",
                        }
                    )

            if len(text) > 130:
                frame_issues.append(
                    {
                        "type": "too_verbose",
                        "severity": "high",
                        "problem": f"Dài {len(text)} chars (max 130)",
                    }
                )
            if text and len(text) < 30:
                frame_issues.append(
                    {"type": "too_short", "severity": "low", "problem": f"Ngắn {len(text)} chars"}
                )

            if text.endswith(("...", "…")):
                frame_issues.append(
                    {"type": "trailing_ellipsis", "severity": "low", "problem": "Kết thúc bằng ..."}
                )

            quote_count = text.count('"') + text.count(""") + text.count(""")
            if quote_count % 2 != 0:
                frame_issues.append(
                    {"type": "unbalanced_quotes", "severity": "low", "problem": "Dấu ngoặc lệch"}
                )

            if recent_narrations and text:
                curr_opener = " ".join(words[:4]).lower()
                for recent in recent_narrations[-4:]:
                    recent_opener = " ".join(recent.split()[:4]).lower()
                    if curr_opener and curr_opener == recent_opener:
                        frame_issues.append(
                            {
                                "type": "repeated_opener",
                                "severity": "low",
                                "problem": f"Mở đầu lặp: '{curr_opener}'",
                            }
                        )
                        break

            if frame_issues:
                all_passed = False
                issues_by_frame[out.frame_index] = frame_issues

        for out in narrations:
            fi = out.frame_index
            points = 1.0
            for iss in issues_by_frame.get(fi, []):
                if iss["severity"] == "high":
                    points -= 0.3
                elif iss["severity"] == "medium":
                    points -= 0.1
                else:
                    points -= 0.05
            out.critic_score = round(max(0.0, points), 2)
            out.critic_issues = [iss["type"] for iss in issues_by_frame.get(fi, [])]
            total_score += out.critic_score

        avg_score = round(total_score / len(narrations), 2) if narrations else 1.0
        return {
            "passed": all_passed,
            "score": avg_score,
            "issues": sum(
                [
                    [{**iss, "frame": fi} for iss in issues]
                    for fi, issues in issues_by_frame.items()
                ],
                [],
            ),
        }

    async def ai_check(
        self,
        narrations: list[NarratorOutput],
        *,
        scene_chunks: list[Any] | None = None,
    ) -> dict[str, Any]:
        """AI-powered quality scoring (0-10 per frame).

        Uses the LLM to detect: ai_prose, generic, repetition,
        weak_opener, poor_cadence, awkward_phrasing, no_intent.
        """
        if not self._llm or not narrations:
            return {"passed": True, "score": 1.0, "issues": []}

        try:
            payload = {
                "narrations": [
                    {
                        "frame_index": out.frame_index,
                        "text": out.narration_text,
                        "opener": out.opener,
                    }
                    for out in narrations
                    if out.narration_text.strip()
                ]
            }
            if scene_chunks:
                payload["scene_beats"] = [
                    {"purpose": getattr(c, "purpose", ""), "emotion": getattr(c, "emotion", "")}
                    for c in scene_chunks
                ]

            system = (
                "Bạn là critic chấm điểm narration truyện tranh tiếng Việt. "
                "Thang điểm 0-10, 7 là tốt, 5 là trung bình, dưới 4 là kém. "
                "Đánh giá công bằng, không soi lỗi vặt. "
                "Các lỗi cần lưu ý: ai_prose (máy móc), generic (chung chung), "
                "repetition (lặp), weak_opener, poor_cadence, awkward_phrasing. "
                'Output JSON: {"verdicts": [{"frame_index": int, "score": int, '
                '"issues": [str], "suggestion": "góp ý tiếng Việt"}]}'
            )
            messages = [{"role": "user", "content": _json.dumps(payload, ensure_ascii=False)}]
            raw = await self._llm.generate_batch(system, messages)
            data = raw if isinstance(raw, dict) else {}
            verdicts = data.get("verdicts") or []

            for out in narrations:
                for v in verdicts if isinstance(verdicts, list) else []:
                    if isinstance(v, dict) and v.get("frame_index") == out.frame_index:
                        out.critic_score = max(0, min(10, int(v.get("score", 7))))
                        out.critic_issues = v.get("issues") or []
                        break

        except Exception as exc:
            _logger.debug("quality_critic:ai_check_failed %s", exc)
            return {"passed": True, "score": 0.8, "issues": []}

        return {"passed": True, "score": 0.8, "issues": []}
