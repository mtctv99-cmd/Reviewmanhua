"""Narration polish: post-pass over caption/narration_text fields.

This is a defensive post-pass that runs *after* Pool_W has produced its
draft narration. It does cheap, safe text rewrites that the Writer's own
prompt is supposed to enforce but sometimes misses on retry / fallback:

1. Strip leaked template prefixes that come from Pool_W fallback paths
   (e.g. "Khung này ", "Cảnh chuyển sang ").
2. Normalize ellipsis: "......" / "...." -> "…".
3. Replace generic labels ("thanh niên", "người áo đỏ", ...) with the
   display name from the character registry when a focus character is
   known, mimicking the Macbook app's ``replaceCharacterNameMentions``.
4. Dedupe long character labels that repeat 2+ times in the same line
   ("trung niên râu ngắn ... trung niên râu ngắn" -> second becomes "hắn ta").

The module exposes both a single-frame helper (:func:`polish_narration`)
and a project-wide CLI (:mod:`scripts.polish_project_mk`) that runs over
an existing ``.mk`` JSON document so we can rescue legacy projects without
re-running the pipeline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

# Template prefixes that Pool_W fallback paths may emit. Anything matching
# one of these prefixes gets stripped from the start of a narration line.
_TEMPLATE_PREFIXES: tuple[str, ...] = (
    "Khung này ",
    "Khung này, ",
    "Khung hình này ",
    "Khung hình này, ",
    "Cảnh chuyển sang ",
    "Cảnh này ",
)

# Generic narrator labels that the Writer is allowed to use when no
# character is named. When focus_character is known, we want to upgrade
# these to the actual display name so the user-visible script reads as
# "Lưu Hồng Viễn cau mày" instead of "thanh niên cau mày".
_GENERIC_LABELS: tuple[str, ...] = (
    "thanh niên",
    "thanh nien",
    "hắn ta",
    "hắn",
    "gã",
    "ông ta",
    "lão ta",
    "kẻ kia",
    "tên này",
    "người này",
    "người kia",
    "người đối diện",
)

_PRONOUN_FALLBACKS: tuple[str, ...] = (
    "hắn ta",
    "thanh niên",
    "gã",
)

_ELLIPSIS_RE = re.compile(r"\.{4,}|…{2,}|\.\.\.\.+")


@dataclass
class PolishStats:
    """Counters returned by :func:`polish_narration` for telemetry."""

    template_prefix_stripped: int = 0
    ellipsis_normalized: int = 0
    name_substituted: int = 0
    label_deduped: int = 0
    leading_punct_stripped: int = 0
    flags: list[str] = field(default_factory=list)

    def add(self, other: "PolishStats") -> None:
        self.template_prefix_stripped += other.template_prefix_stripped
        self.ellipsis_normalized += other.ellipsis_normalized
        self.name_substituted += other.name_substituted
        self.label_deduped += other.label_deduped
        self.leading_punct_stripped += other.leading_punct_stripped
        for flag in other.flags:
            if flag not in self.flags:
                self.flags.append(flag)


def _strip_template_prefix(text: str, stats: PolishStats) -> str:
    head = text.lstrip()
    leading_ws = text[: len(text) - len(head)]
    for prefix in _TEMPLATE_PREFIXES:
        if head.startswith(prefix):
            stripped = head[len(prefix) :].lstrip()
            if not stripped:
                continue
            # Re-capitalise the first letter so the sentence reads cleanly.
            if stripped[0].islower():
                stripped = stripped[0].upper() + stripped[1:]
            stats.template_prefix_stripped += 1
            stats.flags.append("template_prefix_stripped")
            return leading_ws + stripped
    return text


def _strip_leading_punct(text: str, stats: PolishStats) -> str:
    head = text.lstrip()
    leading_ws = text[: len(text) - len(head)]
    cleaned = head.lstrip(",.;:- ")
    if cleaned != head:
        stats.leading_punct_stripped += 1
        stats.flags.append("leading_punct_stripped")
    return leading_ws + cleaned


def _normalize_ellipsis(text: str, stats: PolishStats) -> str:
    new_text, count = _ELLIPSIS_RE.subn("…", text)
    if count:
        stats.ellipsis_normalized += count
        stats.flags.append("ellipsis_normalized")
    return new_text


def _is_generic(label: str) -> bool:
    if not label:
        return False
    lower = label.lower().strip()
    if lower in {label.lower() for label in _GENERIC_LABELS}:
        return True
    return False


def _build_label_pattern(label: str) -> re.Pattern[str]:
    # Word-boundary-ish match that respects Vietnamese diacritics. We don't
    # use \b because Python's re does not treat diacritics as word chars
    # the way we want; instead we look for non-letter delimiters.
    escaped = re.escape(label)
    return re.compile(rf"(?<![\wÀ-ỹà-ỹ]){escaped}(?![\wÀ-ỹà-ỹ])", re.IGNORECASE)


def _replace_generic_with_name(
    text: str,
    display_name: str,
    stats: PolishStats,
) -> str:
    if not display_name or not text:
        return text
    # Only substitute the *first* generic label so we keep the second
    # mention as a pronoun for natural reading.
    for label in _GENERIC_LABELS:
        pattern = _build_label_pattern(label)
        match = pattern.search(text)
        if match is None:
            continue
        before = text[: match.start()]
        after = text[match.end() :]
        replacement = display_name
        # Display names are proper nouns: keep Title Case regardless of
        # whether the original generic label was lowercase. The sentence
        # capitalizer below repairs the leading-letter case if needed.
        text = before + replacement + after
        stats.name_substituted += 1
        stats.flags.append("name_substituted")
        return text
    return text


def _dedupe_long_label(
    text: str,
    label: str,
    stats: PolishStats,
    fallback: str = "hắn ta",
) -> str:
    if not label or not text:
        return text
    pattern = _build_label_pattern(label)
    matches = list(pattern.finditer(text))
    if len(matches) < 2:
        return text
    # Replace the second and later occurrences with the pronoun fallback.
    parts: list[str] = []
    last_end = 0
    for idx, m in enumerate(matches):
        parts.append(text[last_end : m.start()])
        if idx == 0:
            parts.append(m.group(0))
        else:
            parts.append(fallback)
            stats.label_deduped += 1
            stats.flags.append("label_deduped")
        last_end = m.end()
    parts.append(text[last_end:])
    return "".join(parts)


def _is_long_label(label: str) -> bool:
    if not label:
        return False
    return len(label.split()) >= 3


def polish_narration(
    text: str,
    *,
    focus_display_name: str = "",
    label_pool: Iterable[str] = (),
    alias_lookup: dict[str, str] | None = None,
    pronoun_fallback: str = "hắn ta",
) -> tuple[str, PolishStats]:
    """Run the polish pipeline over a single narration string.

    Args:
        text: Raw caption / narration_text from Pool_W.
        focus_display_name: The registry display_name (or short ref lock)
            that the frame focuses on. When provided, we substitute the
            first generic label with this name.
        label_pool: Iterable of long labels (e.g. registry locks) that
            should never be repeated more than once per line.
        alias_lookup: Optional ``{description_lower: canonical_name}`` map
            mined from project frames. When provided, the first occurrence
            of any aliased description in the line gets promoted to the
            canonical name (mirrors Macbook app's
            ``replaceCharacterNameMentions``).
        pronoun_fallback: Pronoun used when a long label is deduped.

    Returns:
        ``(polished_text, stats)``. ``stats.flags`` lists which transforms
        fired so downstream telemetry can audit the pass.
    """
    if not isinstance(text, str) or not text:
        return text or "", PolishStats()

    stats = PolishStats()
    out = text

    out = _strip_template_prefix(out, stats)
    out = _strip_leading_punct(out, stats)
    out = _normalize_ellipsis(out, stats)

    if alias_lookup:
        out = _substitute_aliases(out, alias_lookup, stats)

    if focus_display_name and not _looks_like_pronoun_only(out):
        out = _replace_generic_with_name(out, focus_display_name, stats)

    seen_long_labels: set[str] = set()
    for label in label_pool:
        if not _is_long_label(label):
            continue
        if label.lower() in seen_long_labels:
            continue
        seen_long_labels.add(label.lower())
        out = _dedupe_long_label(out, label, stats, fallback=pronoun_fallback)

    out = re.sub(r"\s{2,}", " ", out).strip()
    if out:
        out = out[0].upper() + out[1:]
    return out, stats


def _substitute_aliases(
    text: str,
    alias_lookup: dict[str, str],
    stats: PolishStats,
) -> str:
    """Promote the first aliased description in the line to its canonical name.

    We only substitute the *first* occurrence per call so the rest of
    the sentence keeps using shorter references (pronouns, descriptors)
    for natural reading rhythm. Aliases sorted longest-first so multi-word
    aliases match before their substrings.
    """
    if not alias_lookup or not text:
        return text
    aliases = sorted(alias_lookup.keys(), key=len, reverse=True)
    for alias in aliases:
        canonical = alias_lookup[alias]
        if not alias or not canonical:
            continue
        pattern = _build_label_pattern(alias)
        match = pattern.search(text)
        if match is None:
            continue
        before = text[: match.start()]
        after = text[match.end() :]
        text = before + canonical + after
        stats.name_substituted += 1
        stats.flags.append("alias_substituted")
        return text
    return text


def _looks_like_pronoun_only(text: str) -> bool:
    """Return True when the text is too short / pronoun-only to substitute.

    Avoids replacing "Hắn cau mày." -> "Lưu Hồng Viễn cau mày." when the
    Writer intentionally chose a pronoun (e.g. consecutive same-speaker).
    """
    head = text.lstrip().lower()
    return head.startswith(("hắn ", "hắn,", "hắn:", "hắn.", "gã ", "gã,", "gã."))


__all__ = [
    "PolishStats",
    "polish_narration",
]
