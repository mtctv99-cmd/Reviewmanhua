"""Stage 4: TTS Formatter — generates prosody hints for text-to-speech."""

from __future__ import annotations

import logging
from typing import Any

from app_backend.services.narrator_agent.contracts import NarratorOutput, SceneChunk, Tempo

_logger = logging.getLogger("MKStudio.NarratorAgent.TtsFormatter")


class TtsFormatter:
    """Generates TTS prosody hints from narration text + scene context.

    Pure rule-based — no AI call needed. Outputs rate, pitch, silence
    pads, and emphasis marks consumed by TtsService.
    """

    @staticmethod
    def annotate(
        narrations: list[NarratorOutput],
        *,
        scene_chunks: list[SceneChunk] | None = None,
    ) -> list[NarratorOutput]:
        """Add prosody hints to each narration output."""
        chunk_by_frame: dict[int, SceneChunk] = {}
        if scene_chunks:
            for chunk in scene_chunks:
                for fi in chunk.frame_indices:
                    chunk_by_frame[fi] = chunk

        for out in narrations:
            chunk = chunk_by_frame.get(out.frame_index)
            tempo = chunk.tempo if chunk else "medium"
            out.prosody = TtsFormatter._prosody_for(out.narration_text, tempo)
        return narrations

    @staticmethod
    def _prosody_for(text: str, tempo: Tempo) -> dict[str, Any]:
        """Generate prosody hints for a single narration text."""
        words = text.split()
        char_count = len(text)

        rate_map = {"high": "fast", "medium": "normal", "low": "slow", "pause": "slow"}
        pitch_map = {"high": "normal", "medium": "normal", "low": "low", "pause": "low"}

        pre_silence = {"high": 0, "medium": 300, "low": 500, "pause": 700}.get(tempo, 300)
        post_silence = {"high": 50, "medium": 200, "low": 400, "pause": 500}.get(tempo, 200)

        emphasis: list[str] = []
        if char_count < 40:
            emphasis = words[-3:] if len(words) >= 3 else words
        elif char_count > 80:
            emphasis = [w for w in words if len(w) > 5 and w.isalpha()][:5]

        return {
            "rate": rate_map.get(tempo, "normal"),
            "pitch": pitch_map.get(tempo, "normal"),
            "pre_silence_ms": pre_silence,
            "post_silence_ms": post_silence,
            "emphasis": emphasis,
            "word_count": len(words),
            "char_count": char_count,
        }
