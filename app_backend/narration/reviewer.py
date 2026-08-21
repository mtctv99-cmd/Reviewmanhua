"""Deterministic regex guardrails and sanitizer for narration scripts.

Cleans leaked system IDs, foreign scripts (CJK), frame meta-descriptions,
locked character names, generic awkward pronouns ("Người này"), and UUIDs.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app_backend.narration.text_utils import has_foreign_script, scrub_foreign_script

logger = logging.getLogger("MKStudio.Narration.Reviewer")

# 1. Meta-Descriptions & Frame Jargon
_META_DESCRIPTIONS_RE = re.compile(
    r"\b(khung này|khung hình|khung tranh|cảnh chuyển|trong ảnh|bức ảnh này|tiếp theo|hình ảnh cho thấy|ở khung này)\b",
    re.IGNORECASE,
)

# 2. Leaked Technical / System IDs
_LEAKED_ID_RE = re.compile(
    r"\b(?:character|legacy|char|speaker)_([a-zA-Z0-9_]+)\b",
    re.IGNORECASE,
)

# 3. Awkward "Người này" & rườm rà "nam tử...", "nữ tử..."
_NGUOI_NAY_RE = re.compile(r"\bNgười\s+này\b", re.IGNORECASE)
_NAM_TU_TOC_RE = re.compile(
    r"\b(?:nam tử|thiếu niên|người đàn ông)\s+(?:tóc\s+\w+|trẻ\s+tuổi|áo\s+\w+)?\b",
    re.IGNORECASE,
)

# 4. UUIDs
_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)


def _get_entry(bible: Any, key: str) -> Any | None:
    """Helper to lookup character entry from CharacterBible object or dict."""
    if bible is None or not key:
        return None
    if hasattr(bible, "get") and callable(bible.get):
        entry = bible.get(key)
        if entry is not None:
            return entry
    if isinstance(bible, dict):
        if key in bible:
            return bible[key]
    return None


def sanitize_narration_script(
    text: str,
    bible: Any = None,
    characters_visible: list[str] | None = None,
    unlocked_characters: set[str] | None = None,
) -> str:
    """Deterministic multi-layer sanitizer for TTS narration scripts.

    1. Removes frame meta-descriptions ("khung này", "trong ảnh", etc.)
    2. Replaces leaked technical IDs (character_0, legacy_1, char_001) with character names or titles
    3. Scrubs foreign CJK/Cyrillic scripts cleanly
    4. Replaces locked character names with fallback display names / generic references
    5. Normalizes "Người này" to gender-aware pronouns ("cậu ta" / "cô ta")
    6. Strips stray UUIDs and normalizes whitespace
    """
    if not text:
        return ""

    issues: list[str] = []

    # ── 1. Frame Meta-Descriptions ───────────────────────────────────────
    if _META_DESCRIPTIONS_RE.search(text):
        issues.append("từ mô tả frame")
        text = _META_DESCRIPTIONS_RE.sub("", text)
        text = re.sub(r" {2,}", " ", text).strip()

    # ── 2. Leaked Technical / System IDs ──────────────────────────────────
    if _LEAKED_ID_RE.search(text):
        issues.append("leaked ID")
        for m in list(_LEAKED_ID_RE.finditer(text)):
            full_match = m.group(0)
            raw_id = m.group(1)

            entry = (
                _get_entry(bible, full_match)
                or _get_entry(bible, f"char_{raw_id}")
                or _get_entry(bible, f"character_{raw_id}")
                or _get_entry(bible, f"legacy_{raw_id}")
                or _get_entry(bible, raw_id)
            )

            # Check by index if bible has all_entries()
            if entry is None and raw_id.isdigit() and hasattr(bible, "all_entries"):
                try:
                    entries = bible.all_entries()
                    idx = int(raw_id)
                    if 0 <= idx < len(entries):
                        entry = entries[idx]
                except Exception:
                    pass

            replacement = "nhân vật"
            if entry is not None:
                is_unlocked = getattr(entry, "unlocked", False)
                can_name = getattr(entry, "canonical_name", "")
                if unlocked_characters and can_name in unlocked_characters:
                    is_unlocked = True

                if is_unlocked and can_name:
                    replacement = can_name
                else:
                    replacement = (
                        getattr(entry, "display_name", "")
                        or getattr(entry, "fallback_ref", "")
                        or "nhân vật"
                    )

            text = text.replace(full_match, replacement)

    # ── 3. Scrub Foreign Script (CJK, Hangul, Cyrillic) ──────────────────
    if has_foreign_script(text):
        issues.append("CJK leak")
        text = scrub_foreign_script(text, replacement="")
        # Xóa các dấu ngoặc kép rỗng, chấm lửng rỗng bị sót lại sau khi lọc CJK (ví dụ: "" "" "……" "………")
        text = re.sub(r'["“”][\s…\.,!?-]*["“”]', ' ', text)
        text = re.sub(r" {2,}", " ", text).strip()

    # ── 4. Locked Character Name Fallback ────────────────────────────────
    # Check visible characters (or all characters) to revert unrevealed names
    chars_to_check = list(characters_visible) if characters_visible else []
    if bible is not None:
        if hasattr(bible, "all_entries") and callable(bible.all_entries):
            chars_to_check.extend([e.character_id for e in bible.all_entries()])
        elif isinstance(bible, dict):
            chars_to_check.extend(list(bible.keys()))

    checked_names: set[str] = set()
    for cid in chars_to_check:
        entry = _get_entry(bible, cid)
        if entry is None:
            continue

        cname = getattr(entry, "canonical_name", "")
        if not cname or cname.lower() in checked_names:
            continue
        checked_names.add(cname.lower())

        is_unlocked = getattr(entry, "unlocked", False)
        if unlocked_characters and cname in unlocked_characters:
            is_unlocked = True

        if not is_unlocked:
            # If the locked canonical name appears in the narration text, replace it
            pattern = re.compile(r"\b" + re.escape(cname) + r"\b", re.IGNORECASE)
            if pattern.search(text):
                fallback = getattr(entry, "display_name", "")
                if not fallback or fallback.strip().lower() == cname.strip().lower():
                    fallback = getattr(entry, "fallback_ref", "")
                if not fallback or fallback.strip().lower() == cname.strip().lower():
                    role_l = str(getattr(entry, "role", "") or "").lower()
                    gender_l = str(getattr(entry, "gender_hint", "") or "").lower()
                    if "nữ" in role_l or "female" in gender_l or "cô" in role_l:
                        fallback = "cô gái"
                    elif "lão" in role_l or "elder" in role_l:
                        fallback = "ông lão"
                    else:
                        fallback = "thanh niên"

                issues.append(f"tên chưa unlock: {cname} -> {fallback}")
                text = pattern.sub(fallback, text)

    # ── 5. Gender-Aware Pronoun Normalization ("Người này") ──────────────
    if _NGUOI_NAY_RE.search(text):
        default_pronoun = "cậu ta"
        if characters_visible and bible:
            for cid in characters_visible:
                entry = _get_entry(bible, cid)
                if entry:
                    gender = str(getattr(entry, "gender_hint", "") or "").lower()
                    if gender == "female":
                        default_pronoun = "cô ta"
                        break
                    elif gender == "male":
                        default_pronoun = "cậu ta"
                        break
        issues.append(f"'Người này' -> '{default_pronoun}'")
        text = _NGUOI_NAY_RE.sub(default_pronoun, text)

    # ── 5b. Chuẩn hóa các cụm từ miêu tả rườm rà ("nam tử tóc...", "thiếu niên tóc...") ─
    if _NAM_TU_TOC_RE.search(text):
        issues.append("chuẩn hóa danh xưng rườm rà -> 'thanh niên'")
        text = _NAM_TU_TOC_RE.sub("thanh niên", text)
        text = re.sub(r" {2,}", " ", text).strip()

    # ── 6. UUID Removal & Whitespace Cleanup ─────────────────────────────
    if _UUID_RE.search(text):
        issues.append("UUID leak")
        text = _UUID_RE.sub("", text).strip()

    # Final whitespace squeeze
    text = re.sub(r"[ \t]+", " ", text).strip()
    text = re.sub(r"\n\s+", "\n", text).strip()

    if issues:
        logger.debug("sanitize_narration_script issues=%s", issues)

    return text


def self_review_text(
    text: str,
    bible: Any = None,
    characters_visible: list[str] | None = None,
    unlocked_characters: set[str] | None = None,
) -> str:
    """Backward-compatible wrapper for sanitize_narration_script."""
    return sanitize_narration_script(
        text=text,
        bible=bible,
        characters_visible=characters_visible,
        unlocked_characters=unlocked_characters,
    )
