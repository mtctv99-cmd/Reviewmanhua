"""Compose a narration string from a structured summary dict."""

from __future__ import annotations

from typing import Any


def render_summary_to_narration(summary: dict[str, Any]) -> str:
    """Compose a Vietnamese narration line from a structured summary.

    Expected keys (all optional except ``core_message_vi``):
    - ``core_message_vi`` (required): the main idea.
    - ``speaker``: Vietnamese display name or reference lock.
    - ``speech_type``: ``quote | thought | reaction | silence | none``.
    - ``emotion``: emotion hint for verb selection.
    - ``continuity_line``: optional opener phrase.

    Returns an empty string when ``core_message_vi`` is missing.
    """
    core = (summary.get("core_message_vi") or "").strip()
    if not core:
        return ""

    speaker = (summary.get("speaker") or "").strip()
    speech_type = (summary.get("speech_type") or "").strip()
    emotion = (summary.get("emotion") or "").strip()
    continuity = (summary.get("continuity_line") or "").strip()

    def _join(*parts: str) -> str:
        chunks: list[str] = [p for p in parts if p]
        return " ".join(chunks).strip()

    if speech_type in ("silence", "none", ""):
        return _join(continuity, core)

    if speech_type == "thought":
        if speaker:
            return _join(continuity, f"{speaker} nghĩ thầm: {core}")
        return _join(continuity, f"Thầm nghĩ: {core}")

    if speech_type == "reaction":
        if speaker:
            return _join(continuity, f"{speaker} {core}")
        return _join(continuity, core)

    # speech_type == "quote" or anything dialogue-shaped
    from app_backend.streaming_pipeline.postproc.speech_verbs import (
        infer_minimal_speech_verb,
    )

    verb = infer_minimal_speech_verb(emotion)
    if speaker:
        return _join(continuity, f"{speaker} {verb}: {core}")
    return _join(continuity, f"{verb.capitalize()}: {core}")
