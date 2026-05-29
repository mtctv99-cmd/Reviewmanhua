"""Mine canonical character names from per-frame ``character_updates``.

The streaming pipeline writes each frame's character_updates list with
``id`` / ``name`` / ``narrator_ref_used`` fields straight from the Vision
agent. Some Vision calls already produce real proper nouns (e.g. ``Kim
Thịnh Mỹ``, ``Lưu Hồng Viễn``) but the streaming registry never picks
them up because the seeded story-arc registry uses different ID
conventions.

This module scans frames once, extracts proper-noun names heuristically,
and returns a mapping ``character_id → canonical_name`` plus a flat
``alias → canonical_name`` lookup so a post-pass can substitute generic
labels in narration text without re-running the LLM.

Heuristics for "this looks like a proper noun":
1. The string is short (≤ 5 tokens).
2. Every token (or all but one filler) starts with an uppercase letter.
3. The string does not start with a known generic Vietnamese descriptor
   such as ``người``, ``một``, ``nhóm``, ``nhân vật``, ``thanh niên``…

These rules are conservative on purpose. We never want to bless a generic
description like ``"người đàn ông râu đội khăn"`` as a real name.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

# Generic prefixes that signal "this is a description, not a name". Match
# is case-insensitive, prefix only — e.g. "người đàn ông áo đỏ" starts
# with "người " so it's filtered out, while "Kim Thịnh Mỹ" passes.
_GENERIC_PREFIXES: tuple[str, ...] = (
    "người ",
    "một ",
    "nhóm ",
    "nhân vật",
    "thanh niên",
    "thiếu",
    "trung niên",
    "lão ",
    "kẻ ",
    "đám ",
    "tên ",
    "chàng ",
    "nàng ",
    "hắn",
    "ông ",
    "bà ",
    "cô ",
    "cậu ",
    "anh ",
    "chị ",
    "em ",
    "đại ",
    "đối thủ",
    "speaker",
    "char ",
    "gã ",
)


def _looks_like_proper_noun(name: str) -> bool:
    """Return True when ``name`` is short and capitalised like a real name."""
    if not isinstance(name, str):
        return False
    stripped = name.strip()
    if not stripped:
        return False
    lower = stripped.lower()
    if any(lower.startswith(p) for p in _GENERIC_PREFIXES):
        return False
    tokens = stripped.split()
    if not (1 <= len(tokens) <= 5):
        return False
    cap_tokens = sum(1 for t in tokens if t and t[0].isupper())
    # Allow at most one connective lowercase token ("Lý gia", "Kim gia")
    return cap_tokens >= max(1, len(tokens) - 1)


def _iter_character_updates(frames: dict[str, Any]) -> Iterable[dict[str, Any]]:
    for frame in frames.values():
        if not isinstance(frame, dict):
            continue
        cu = frame.get("character_updates") or []
        if not isinstance(cu, list):
            continue
        for item in cu:
            if isinstance(item, dict):
                yield item


def mine_canonical_names(frames: dict[str, Any]) -> dict[str, str]:
    """Return ``{character_id: canonical_proper_noun}``.

    When the same id appears with multiple proper-noun candidates, the
    most frequent candidate wins; ties broken by string sort for
    determinism.
    """
    candidates: dict[str, Counter[str]] = defaultdict(Counter)
    for item in _iter_character_updates(frames):
        cid = str(item.get("id") or "").strip()
        if not cid:
            continue
        for field in ("name", "narrator_ref_used"):
            value = str(item.get(field) or "").strip()
            if _looks_like_proper_noun(value):
                candidates[cid][value] += 1

    canonical: dict[str, str] = {}
    for cid, counter in candidates.items():
        if not counter:
            continue
        # most_common returns insertion-stable order on ties; sort to be
        # explicit so two runs of the script give the same answer.
        sorted_items = sorted(counter.items(), key=lambda x: (-x[1], x[0]))
        canonical[cid] = sorted_items[0][0]
    return canonical


def build_alias_lookup(frames: dict[str, Any]) -> dict[str, str]:
    """Return ``{alias_lower: canonical_proper_noun}``.

    Alias means any ``narrator_ref_used`` description that consistently
    co-appears with the same canonical id. Useful for post-pass
    substitution: when narration says ``"người đàn ông mập"`` and that
    description was tied to ``Lưu Hồng Viễn`` in the same frame, the
    polish pass can swap it.

    The lookup keeps an alias only if it is *uniquely* tied to one
    canonical id across the whole project — otherwise we risk renaming
    two different characters to the same name.
    """
    canonical = mine_canonical_names(frames)
    if not canonical:
        return {}

    alias_to_ids: dict[str, set[str]] = defaultdict(set)
    for item in _iter_character_updates(frames):
        cid = str(item.get("id") or "").strip()
        if cid not in canonical:
            continue
        for field in ("name", "narrator_ref_used"):
            value = str(item.get(field) or "").strip().lower()
            if not value or _looks_like_proper_noun(value):
                continue
            alias_to_ids[value].add(cid)

    pronoun_blacklist = {
        "hắn", "hắn ta", "nàng", "nàng ta", "cô ta", "cô ấy", "ông ta",
        "lão ta", "gã", "thằng", "tên", "y", "thị", "cô", "ông", "bà",
        "anh", "chị", "em", "cô gái", "chàng trai",
    }

    lookup: dict[str, str] = {}
    for alias, cids in alias_to_ids.items():
        if len(cids) != 1:
            continue
        if alias in pronoun_blacklist:
            continue
        # Skip 1-token aliases shorter than 4 chars: too risky for substitution
        # (hits common pronouns we may have missed in the blacklist).
        if len(alias.split()) == 1 and len(alias) < 5:
            continue
        cid = next(iter(cids))
        lookup[alias] = canonical[cid]
    return lookup


looks_like_proper_noun = _looks_like_proper_noun


__all__ = [
    "looks_like_proper_noun",
    "mine_canonical_names",
    "build_alias_lookup",
]
