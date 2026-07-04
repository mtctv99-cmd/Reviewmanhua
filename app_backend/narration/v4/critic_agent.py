from __future__ import annotations

import logging
import re
from typing import Any

from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.text_utils import (
    has_foreign_script,
    replace_numbers_in_text,
    scrub_foreign_script,
)

logger = logging.getLogger("MKStudio.Narration.V4.Critic")


class DeterministicCriticAgent:
    """Quality Gate Trạm 3 — Kiểm tra gác cổng tự động bằng code Python thuần."""

    def __init__(self, character_bible: CharacterBible):
        self._bible = character_bible

    def verify_and_repair(
        self,
        narration_text: str,
        processed_ocr: str,
        fact_json: dict[str, Any],
    ) -> tuple[bool, str, list[str]]:
        """
        Kiểm tra 4 quy tắc gác cổng:
        1. Xóa từ cấm thô & CJK leak.
        2. Bảo toàn thoại gốc trong ngoặc kép.
        3. Bảo toàn số tiền/chỉ số.
        4. Tự động đè tên chưa unlock thành display_name chung.

        Trả về: (is_ok, repaired_text, list_errors)
        """
        text = narration_text.strip()
        if not text:
            return False, "", ["Thần kịch bản trống"]

        errors = []

        # Tự động loại bỏ ngoặc kép rỗng hoặc chỉ chứa dấu câu/khoảng trắng (e.g. "！？", "，！")
        original_len = len(text)
        text = re.sub(r'["\u201c\'\u2018][\s!?"\'\u2019.,;:\-—~…！？，]*["\u201d\'\u2019]', '', text)
        if len(text) < original_len:
            errors.append("Lọc bỏ ngoặc kép thoại rỗng/chỉ chứa dấu câu")
            # Dọn dẹp dấu hai chấm dư thừa ở cuối sau khi bỏ thoại rỗng
            text = re.sub(r':\s*$', '.', text)
            text = re.sub(r'\s{2,}', ' ', text).strip()

        # 1. Lọc từ cấm thô & CJK leak
        if any(w in text.lower() for w in ["khung này", "khung hình", "cảnh chuyển", "trong ảnh"]):
            errors.append("Chứa từ mô tả khung hình")
            text = re.sub(r"\b(khung này|khung hình|cảnh chuyển|trong ảnh)\b", "", text, flags=re.IGNORECASE)
            text = re.sub(r" {2,}", " ", text).strip()

        if has_foreign_script(text):
            errors.append("Rò rỉ ký tự tiếng nước ngoài CJK")
            text = scrub_foreign_script(text, replacement="")

        # 2. Kiểm tra bảo toàn thoại trong ngoặc kép từ OCR
        text_lower = text.lower()
        if processed_ocr:
            quotes = re.findall(r'["“\'‘]([^"“”\'’]+)["”\'’]', processed_ocr)
            for q in quotes:
                q_clean = q.strip()
                if q_clean and q_clean.lower() not in text_lower:
                    errors.append(f"Mất thoại gốc trong ngoặc kép: \"{q_clean}\"")

            # Kiểm tra số tiền / chỉ số
            numbers = re.findall(r'\b\d+(?:[\.,]\d+)*\b', processed_ocr)
            for num in numbers:
                num_word = replace_numbers_in_text(num).lower()
                if num not in text_lower and num_word not in text_lower:
                    errors.append(f"Thiếu hoặc sai lệch giá trị số: {num} ({num_word})")

        # 3. Kiểm tra & đè tên chưa unlock bằng display_name
        for entry in self._bible.all_entries():
            if not entry.unlocked and entry.canonical_name:
                c_name = entry.canonical_name.strip()
                if c_name and c_name.lower() in text_lower:
                    errors.append(f"Tên nhân vật chưa mở khóa bị dùng: {c_name}")
                    pattern = re.compile(re.escape(c_name), re.IGNORECASE)
                    text = pattern.sub(entry.display_name, text)

        is_ok = len(errors) == 0
        return is_ok, text, errors
