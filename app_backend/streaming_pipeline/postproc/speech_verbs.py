"""Emotion → speech verb mapping for narration leads."""

from __future__ import annotations

EMOTION_VERB_MAP: dict[str, str] = {
    "rage": "gầm lên",
    "anger": "gầm lên",
    "fury": "gầm lên",
    "fear": "run sợ nói",
    "despair": "tuyệt vọng thốt",
    "shock": "sững sờ thốt",
    "determination": "cương nghị nói",
    "mockery": "cười nhạo",
    "triumph": "hả hê nói",
    "sorrow": "nghẹn ngào",
    "calm": "lặng giọng nói",
    "neutral": "nói",
    "tension": "căng giọng nói",
}


def infer_minimal_speech_verb(emotion: str, tone_hint: str = "") -> str:
    """Pick a Vietnamese speech verb that matches the dominant emotion.

    Falls back to ``"nói"`` if neither emotion nor tone_hint match.
    """
    emotion_norm = (emotion or "").lower().strip()
    verb = EMOTION_VERB_MAP.get(emotion_norm, "")
    if verb:
        return verb

    tone_lower = (tone_hint or "").lower().strip()
    if not tone_lower:
        return "nói"
    if "nhẹ" in tone_lower or "khẽ" in tone_lower:
        return "khẽ nói"
    if "mạnh" in tone_lower or "gắt" in tone_lower or "căng" in tone_lower:
        return "căng giọng nói"
    if "hài" in tone_lower or "đùa" in tone_lower:
        return "cười nói"
    return "nói"


def build_minimal_speech_lead(
    speaker: str,
    verb: str,
    continuity_line: str = "",
) -> str:
    """Build a short ``[continuity] [speaker] [verb]:`` prefix for dialogue leads."""
    parts: list[str] = []
    cont = (continuity_line or "").strip()
    spk = (speaker or "").strip()
    vrb = (verb or "").strip() or "nói"

    if cont:
        parts.append(cont)
    if spk:
        parts.append(spk)
    parts.append(f"{vrb}:")
    return " ".join(parts).strip()
