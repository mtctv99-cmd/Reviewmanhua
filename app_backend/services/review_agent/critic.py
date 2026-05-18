"""critic.py — Script validation with 5-error checks for frame narration."""

from __future__ import annotations

from app_backend.services.review_agent.contracts import (
    CriticIssue,
    CriticReport,
    ScriptSegment,
)

_FORBIDDEN_PHRASES = [
    "trong frame này",
    "ở khung hình này",
    "trong khung hình này",
    "như bạn có thể thấy",
    "hãy cùng mình",
    "hãy cùng tôi",
]

_FALLBACK_PHRASES = [
    "đang tiếp tục diễn biến",
    "đang diễn biến tiếp",
]

_PLACEHOLDER_PATTERNS = [
    "[chưa có",
    "[thiếu",
    "[TODO",
    "[placeholder",
]


def max_words_for_scene(frame_count: int) -> int:
    return min(max(frame_count * 20, 30), 200)


_OPENER_BLACKLIST = [
    "bỗng nhiên",
    "đột nhiên",
    "bỗng",
    "thế là",
    "vậy là",
]


class EvidenceCritic:
    @staticmethod
    def review(
        segments: list[ScriptSegment],
        resolved_names: dict[str, str] | None = None,
    ) -> CriticReport:
        issues: list[CriticIssue] = []
        all_texts = [seg.text_tts or "" for seg in segments]

        for idx, seg in enumerate(segments):
            text = seg.text_tts or ""
            text_lower = text.lower()
            words = text.split()
            prev_text = all_texts[idx - 1] if idx > 0 else ""

            # 1. FORBIDDEN PHRASES
            for p in _FORBIDDEN_PHRASES:
                if p in text_lower:
                    issues.append(
                        CriticIssue(
                            type="forbidden_phrase",
                            severity="high",
                            problem=f"Cụm cấm: '{p}'",
                            frame=seg.frames[0] if seg.frames else None,
                        )
                    )

            # 2. FALLBACK TEXT / PLACEHOLDER
            for p in _FALLBACK_PHRASES:
                if p in text_lower:
                    issues.append(
                        CriticIssue(
                            type="fallback_text",
                            severity="high",
                            problem=f"Text fallback/placeholder: '{p}'",
                            frame=seg.frames[0] if seg.frames else None,
                        )
                    )

            for p in _PLACEHOLDER_PATTERNS:
                if p in text_lower:
                    issues.append(
                        CriticIssue(
                            type="placeholder_text",
                            severity="high",
                            problem=f"Text chứa placeholder: '{p}'",
                            frame=seg.frames[0] if seg.frames else None,
                        )
                    )

            # 3. EMPTY TEXT
            if not text.strip():
                issues.append(
                    CriticIssue(
                        type="empty_text",
                        severity="high",
                        problem="Segment text rỗng",
                        frame=seg.frames[0] if seg.frames else None,
                    )
                )

            # 4. MISSING EVIDENCE
            if not seg.evidence_links and seg.frames:
                issues.append(
                    CriticIssue(
                        type="missing_evidence",
                        severity="high",
                        problem=f"Segment không có evidence links cho frame {seg.frames}",
                        frame=seg.frames[0],
                    )
                )

            # 5. TOO VERBOSE: final scene text must fit its frame span and TTS duration.
            max_words = max_words_for_scene(len(seg.frames) or 1)
            if len(words) > max_words:
                issues.append(
                    CriticIssue(
                        type="too_verbose",
                        severity="high",
                        problem=f"Dài {len(words)} từ (quá {max_words})",
                        frame=seg.frames[0] if seg.frames else None,
                    )
                )

            # 6. REPEATED OPENER (check against previous segment)
            if words and prev_text:
                prev_words = prev_text.split()
                if prev_words:
                    first_four_curr = " ".join(words[:4]).lower()
                    first_four_prev = " ".join(prev_words[:4]).lower()
                    if first_four_curr and first_four_curr == first_four_prev:
                        issues.append(
                            CriticIssue(
                                type="repeated_opener",
                                severity="medium",
                                problem=f"Mở đầu lặp: '{first_four_curr}'",
                                frame=seg.frames[0] if seg.frames else None,
                            )
                        )

            # 7. DISCONNECTED NARRATIVE (check if "tiếp theo" or connector expected but missing)
            if idx > 0 and prev_text and not text.strip().startswith(prev_text.strip()[:20]):
                prev_lower = prev_text.lower()
                conn_required = any(
                    conn in prev_lower
                    for conn in ["rồi", "sau đó", "lúc này", "tiếp theo", "trong khi"]
                )
                if conn_required and len(text) > 5:
                    conn_present = any(
                        conn in text_lower
                        for conn in [
                            "và",
                            "rồi",
                            "sau đó",
                            "lúc này",
                            "tiếp theo",
                            "trong khi",
                            "bỗng",
                        ]
                    )
                    if not conn_present and len(words) > 8:
                        issues.append(
                            CriticIssue(
                                type="weak_continuity",
                                severity="low",
                                problem="Câu không có từ nối với frame trước",
                                frame=seg.frames[0] if seg.frames else None,
                            )
                        )

        has_high = any(i.severity == "high" for i in issues)
        if has_high:
            return CriticReport(passed=False, score=0.0, issues=issues)

        score = max(
            0.0,
            1.0 - sum(1 for i in issues if i.severity == "medium") * 0.1,
        )
        passed = score >= 0.85
        return CriticReport(passed=passed, score=round(score, 2), issues=issues)
