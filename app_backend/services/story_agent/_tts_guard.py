from __future__ import annotations

import re
from typing import Any

from app_backend.services.story_agent._text_utils import (
    _clean_narration_text,
    _cleanup_final_vietnamese,
    _safe_text,
)


class TtsGuardMixin:
    @staticmethod
    def _normalize_tts_digits(text: str) -> str:
        numbers = {
            "0": "không",
            "1": "một",
            "2": "hai",
            "3": "ba",
            "4": "bốn",
            "5": "năm",
            "6": "sáu",
            "7": "bảy",
            "8": "tám",
            "9": "chín",
            "10": "mười",
            "11": "mười một",
            "12": "mười hai",
            "13": "mười ba",
            "14": "mười bốn",
            "15": "mười lăm",
            "16": "mười sáu",
            "17": "mười bảy",
            "18": "mười tám",
            "19": "mười chín",
            "20": "hai mươi",
        }
        output = text
        for raw, replacement in sorted(
            numbers.items(), key=lambda item: len(item[0]), reverse=True
        ):
            output = re.sub(rf"\b{raw}\b", replacement, output)
        return output

    def _run_tts_guard_ai(self, text: str, risk_flags: list[str]) -> dict[str, Any] | None:
        try:
            data = self._chat_json(
                tool_name="narrator",
                system=(
                    "Bạn là TTS Guard tiếng Việt. Sửa đúng một câu để dễ đọc TTS hơn, "
                    "có thể tách tối đa hai câu nếu giúp đọc rõ hơn. "
                    "Không thêm fact, không đổi nhân vật, không kéo dài, không biến câu kể diễn biến "
                    "thành câu bình luận chung chung. Trả JSON với key text và notes."
                ),
                user_payload={
                    "text": text,
                    "risk_flags": risk_flags,
                    "rules": [
                        "Viết lại bằng tiếng Việt tự nhiên.",
                        "Không dùng chữ số/ký hiệu khó đọc.",
                        "Không thêm dữ kiện mới.",
                        "Giữ hành động/chuyển cảnh và quote cue nếu có.",
                        "Có thể tách tối đa hai câu ngắn, nhưng không làm mất nhịp diễn biến.",
                        "Tránh filler như khiến tình hình càng căng hơn.",
                    ],
                },
                temperature=0.05,
                max_tokens=300,
                allow_fallback=True,
            )
            guarded = _cleanup_final_vietnamese(data.get("text") or "")
            if guarded:
                return {
                    "text": guarded,
                    "notes": _safe_text(data.get("notes")),
                    "model": _safe_text(data.get("_model")),
                }
        except Exception as exc:
            self.logger.warning("tts_guard_ai_failed error=%s", exc)
        return None

    def _run_tts_guard(self, text: str, *, narration_packet: dict[str, Any]) -> dict[str, Any]:
        original = _safe_text(text)
        guarded = _cleanup_final_vietnamese(original)
        guarded = self._normalize_tts_digits(guarded)
        guarded = re.sub(r"[\[\]{}<>*_`~#|]", "", guarded)
        guarded = re.sub(r"\s*[/\\]\s*", " hoặc ", guarded)
        guarded = re.sub(r"\b(?:ko|k)\b", "không", guarded, flags=re.IGNORECASE)
        guarded = re.sub(r"\bđc\b", "được", guarded, flags=re.IGNORECASE)
        guarded = re.sub(r"\bvs\b", "với", guarded, flags=re.IGNORECASE)
        guarded = re.sub(r"\bbtw\b", "", guarded, flags=re.IGNORECASE)
        guarded = re.sub(r"\s{2,}", " ", guarded).strip()
        risk_flags = self._safe_string_list(narration_packet.get("tts_risk_flags"))
        if self._contains_cjk_or_hangul(guarded):
            risk_flags.append("source_script")
            guarded = _cleanup_final_vietnamese(guarded)
        if re.search(r"\d", guarded):
            risk_flags.append("digit")
        if len(guarded.split()) > 32:
            risk_flags.append("long_sentence")
        if re.search(r"[A-Za-z]{5,}", guarded):
            risk_flags.append("foreign_or_acronym")
        guarded = _clean_narration_text(guarded)
        return {
            "text": guarded,
            "changed": guarded != original,
            "flags": sorted(set(_safe_text(item) for item in risk_flags if _safe_text(item))),
            "ai_used": False,
            "ai_result": {},
        }
