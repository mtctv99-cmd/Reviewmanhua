"""Transport profile constants and detection."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

TRANSPORT_PROFILE_AUTO = "auto"
TRANSPORT_PROFILE_OPENAI = "openai_compatible"
TRANSPORT_PROFILE_GEMINI = "gemini_native"
TRANSPORT_PROFILE_OLLAMA = "ollama"
SUPPORTED_TRANSPORT_PROFILES = {
    TRANSPORT_PROFILE_AUTO,
    TRANSPORT_PROFILE_OPENAI,
    TRANSPORT_PROFILE_GEMINI,
    TRANSPORT_PROFILE_OLLAMA,
}
TRANSPORT_PROFILE_LABELS = {
    TRANSPORT_PROFILE_AUTO: "Tự nhận diện",
    TRANSPORT_PROFILE_OPENAI: "OpenAI-compatible",
    TRANSPORT_PROFILE_GEMINI: "Google Gemini",
    TRANSPORT_PROFILE_OLLAMA: "Ollama",
}


def normalize_transport_profile(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if not raw or raw in {"auto", "detect"}:
        return TRANSPORT_PROFILE_AUTO
    aliases = {
        "openai": TRANSPORT_PROFILE_OPENAI,
        "openai_compatible": TRANSPORT_PROFILE_OPENAI,
        "router": TRANSPORT_PROFILE_OPENAI,
        "generic_router": TRANSPORT_PROFILE_OPENAI,
        "gemini": TRANSPORT_PROFILE_GEMINI,
        "gemini_native": TRANSPORT_PROFILE_GEMINI,
        "google": TRANSPORT_PROFILE_GEMINI,
        "google_gemini": TRANSPORT_PROFILE_GEMINI,
        "ollama": TRANSPORT_PROFILE_OLLAMA,
    }
    mapped = aliases.get(raw, raw)
    return mapped if mapped in SUPPORTED_TRANSPORT_PROFILES else TRANSPORT_PROFILE_AUTO


def transport_profile_label(value: Any) -> str:
    normalized = normalize_transport_profile(value)
    return TRANSPORT_PROFILE_LABELS.get(normalized, "Tự nhận diện")


def infer_transport_profile(base_url: str) -> str:
    try:
        parsed = urlparse(str(base_url or "").strip())
    except Exception:
        return TRANSPORT_PROFILE_OPENAI
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").lower()
    joined = f"{host}{path}"
    if "/openai" in path:
        return TRANSPORT_PROFILE_OPENAI
    if (
        "generativelanguage.googleapis.com" in joined
        or "googleapis.com" in joined
        or "gemini" in joined
    ):
        return TRANSPORT_PROFILE_GEMINI
    if (
        "ollama" in joined
        or ":11434" in host
        or host.startswith("localhost:11434")
        or host.startswith("127.0.0.1:11434")
    ):
        return TRANSPORT_PROFILE_OLLAMA
    return TRANSPORT_PROFILE_OPENAI
