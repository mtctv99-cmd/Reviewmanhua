"""self_review_text — standalone dọn leaked ID, CJK, chưa unlock, "Người này".

Không còn ScriptReviewer (dead code — Draft dataclass không tồn tại).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app_backend.narration.text_utils import has_foreign_script, scrub_foreign_script

logger = logging.getLogger("MKStudio.Narration.Reviewer")


def self_review_text(
    text: str,
    bible: Any,
    characters_visible: list[str] | None = None,
) -> str:
    """Standalone self-review: dọn leaked ID, CJK, chưa unlock, 'Người này'."""
    if not text:
        return text

    check = text.lower()
    issues: list[str] = []

    if any(w in check for w in ["khung này", "khung hình", "cảnh chuyển", "trong ảnh"]):
        issues.append("từ mô tả frame")
        text = re.sub(r"\b(khung này|khung hình|cảnh chuyển|trong ảnh)\b", "", text)
        text = re.sub(r" {2,}", " ", text).strip()

    # ID rò rỉ (character_0, legacy_1...)
    id_pat = re.compile(r"\b(?:character|legacy)_(\d+)\b", re.IGNORECASE)
    leaked = id_pat.findall(text)
    if leaked and bible and hasattr(bible, "all_entries"):
        entries = bible.all_entries()
        for m in id_pat.finditer(text):
            full = m.group(0)
            idx = int(m.group(1))
            repl = (
                entries[idx].canonical_name
                if idx < len(entries) and entries[idx].unlocked
                else (entries[idx].display_name if idx < len(entries) else "nhân vật")
            )
            text = re.sub(re.escape(full), repl, text)

    # CJK
    if has_foreign_script(text):
        issues.append("CJK leak")
        text = scrub_foreign_script(text, replacement="")

    # Tên chưa unlock
    if characters_visible and bible and hasattr(bible, "get"):
        for cid in characters_visible:
            entry = bible.get(cid)
            if entry and not entry.unlocked and entry.canonical_name:
                nl = entry.canonical_name.lower()
                if nl in text.lower():
                    issues.append(f"tên chưa unlock: {entry.canonical_name}")
                    p = re.compile(re.escape(entry.canonical_name), re.IGNORECASE)
                    text = p.sub(entry.display_name or "thanh niên", text)

    # "Người này" → đại từ
    nn_re = re.compile(r"\bNgười\s+này\b", re.IGNORECASE)
    if nn_re.search(text):
        default = "cậu ta"
        if characters_visible and bible and hasattr(bible, "get"):
            for cid in characters_visible:
                entry = bible.get(cid)
                if entry:
                    g = (entry.gender_hint or "").lower()
                    default = "cô ta" if g == "female" else "cậu ta"
                    break
        issues.append(f"'Người này' → '{default}'")
        text = nn_re.sub(default, text)

    # UUID
    uuid_re = re.compile(
        r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE
    )
    if uuid_re.search(text):
        issues.append("UUID leak")
        text = uuid_re.sub("", text).strip()
        text = re.sub(r"\s{2,}", " ", text)

    if issues:
        logger.info("self_review_text issues=%s", issues)

    return text
