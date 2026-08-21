"""CallProfile — per-call AI configuration.

Every distinct LLM call site in the narration engine (vision, summary,
writer, critic, repair, scene_plan) resolves to a CallProfile that
decides which backend, model, temperature and fallback chain to use.
This is the data structure behind "AI settings per individual call".
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Known call sites in the narration engine. Free-form strings are allowed
# too, but these are the ones the engine emits by default.
CALL_SITES = {
    "scene_plan",
    "vision",
    "summary",
    "logic",
    "writer",
    "critic",
    "repair",
}

# Backend identifiers a CallProfile may target.
BACKEND_COPILOT = "copilot"
BACKEND_PROVIDER = "provider"
BACKEND_AUTO = "auto"


@dataclass(slots=True)
class CallProfile:
    """Resolved configuration for one LLM call site."""

    call_site: str
    backend: str = BACKEND_AUTO  # copilot | provider | auto
    model: str = ""
    temperature: float = 0.4
    max_tokens: int = 80000
    provider_id: str = ""  # id provider trong list, rỗng = default
    provider_name: str = ""  # tên provider trong list, rỗng = default
    # Ordered fallback backends tried when the primary fails/rate-limits.
    fallback: list[str] = field(default_factory=list)
    # Fallback models tried when the primary model fails (after retries).
    # If set, the pipeline switches to the first model in this list
    # instead of retrying the same model.
    fallback_models: list[str] = field(default_factory=list)
    # Fallback providers tried when the primary provider fails.
    # Each entry is a provider id/name from the providers list in settings.
    fallback_providers: list[str] = field(default_factory=list)

    def chain(self) -> list[str]:
        """Primary backend followed by provider fallback and backend fallbacks, de-duplicated."""
        primary = self.backend or BACKEND_AUTO
        if primary == BACKEND_AUTO:
            ordered = [BACKEND_PROVIDER, BACKEND_COPILOT]
        else:
            ordered = [primary]
        for fb_prov in self.fallback_providers:
            if fb_prov:
                prov_key = fb_prov if fb_prov.startswith("provider:") else f"provider:{fb_prov}"
                if prov_key not in ordered:
                    ordered.append(prov_key)
        for fb in self.fallback:
            if fb and fb not in ordered:
                ordered.append(fb)
        return ordered
