from __future__ import annotations

import logging
import re
from typing import Any

from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.text_utils import (
    FOREIGN_SCRIPT_RE,
    has_foreign_script,
    replace_numbers_in_text,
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

        # 1. Lọc từ cấm thô
        if any(w in text.lower() for w in ["khung này", "khung hình", "cảnh chuyển", "trong ảnh"]):
            errors.append("Chứa từ mô tả khung hình")
            text = re.sub(r"\b(khung này|khung hình|cảnh chuyển|trong ảnh)\b", "", text, flags=re.IGNORECASE)
            text = re.sub(r" {2,}", " ", text).strip()

        # Chỉ loại bỏ các ký tự tiếng nước ngoài (CJK) rò rỉ, không xóa bẻ gãy các từ tiếng Việt/Latinh đứng cạnh
        if has_foreign_script(text):
            errors.append("Rò rỉ ký tự tiếng nước ngoài CJK")
            # Loại bỏ trực tiếp các ký tự thuộc bảng mã CJK
            text = FOREIGN_SCRIPT_RE.sub("", text)
            text = re.sub(r"\s+", " ", text).strip()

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

                    # Phòng chống display_name rỗng hoặc bị lưu nhầm dạng character_X
                    replacement = entry.display_name or "thanh niên"
                    if re.match(r"\b(?:character|legacy|Unknown|Armed|Bóng|Tên|Gã)\s*(?:[M\d_a-zA-Z\s]*)\b", replacement, re.IGNORECASE):
                        # Lấy danh xưng mặc định an toàn theo giới tính
                        replacement = "cô gái" if (entry.gender_hint or "").lower() == "female" else "thanh niên"

                    text = pattern.sub(replacement, text)

        # 4. Tự động thay thế rò rỉ ID nhân vật nội bộ (character_X, legacy_X hoặc raw UUIDs)
        id_pattern = re.compile(r"\b(?:character|legacy)_(\d+)\b", re.IGNORECASE)
        leaked_ids = id_pattern.findall(text)
        if leaked_ids:
            errors.append(f"Lộ ID nhân vật nội bộ: {leaked_ids}")
            # Map trực tiếp dựa vào mảng visible_characters thực tế từ Vision Detector
            # Detector xuất ra danh sách JSON: [{"id": "UUID_A"}, {"id": "UUID_B"}]
            # Ta map theo thứ tự thực tế xuất hiện của mảng này
            visible_chars = fact_json.get("visible_characters") or []
            visible_ids = []
            for c in visible_chars:
                if isinstance(c, dict) and c.get("id"):
                    cid = c.get("id")
                    if cid not in visible_ids:
                        visible_ids.append(cid)

            for match_str in id_pattern.finditer(text):
                full_match = match_str.group(0)
                idx = int(match_str.group(1))
                replacement = "nhân vật"

                # Ánh xạ chuẩn xác theo vị trí xuất hiện trong mảng của Detector
                if idx < len(visible_ids):
                    target_id = visible_ids[idx]
                    entry = self._bible.get(target_id)
                    if entry:
                        replacement = entry.canonical_name if entry.unlocked else entry.display_name

                # Phòng chống nhầm nhãn rác character_X / Unknown
                if not replacement or re.match(r"\b(?:character|legacy|Unknown|Armed|Bóng|Tên|Gã)\s*(?:[M\d_a-zA-Z\s]*)\b", str(replacement), re.IGNORECASE):
                    replacement = "nhân vật"

                pattern = re.compile(re.escape(full_match), re.IGNORECASE)
                text = pattern.sub(replacement, text)

        # Quét dọn các UUID thô nếu lọt lên kịch bản
        uuid_pattern = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)
        leaked_uuids = uuid_pattern.findall(text)
        if leaked_uuids:
            errors.append(f"Lộ UUID nhân vật: {leaked_uuids}")
            for uid in leaked_uuids:
                entry = self._bible.get(uid.strip())
                replacement = "nhân vật"
                if entry:
                    replacement = entry.canonical_name if entry.unlocked else entry.display_name

                # Phòng chống nhãn rác
                if not replacement or re.match(r"\b(?:character|legacy|Unknown|Armed|Bóng|Tên|Gã)\s*(?:[M\d_a-zA-Z\s]*)\b", str(replacement), re.IGNORECASE):
                    replacement = "nhân vật"

                pattern = re.compile(re.escape(uid), re.IGNORECASE)
                text = pattern.sub(replacement, text)

        is_ok = len(errors) == 0
        return is_ok, text, errors
