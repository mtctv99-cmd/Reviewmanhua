"""Compatibility shim for legacy review_agent imports."""

from app_backend.services.narrator_agent import (
    NarratorAgent as ReviewAgentEngine,
    NarratorAgentConfig as ReviewAgentConfig,
    NarratorOutput as ReviewAgentOutput,
    NarratorProgress as ReviewAgentProgress,
    NarratorRunResult as ReviewAgentRunResult,
)

__all__ = [
    "ReviewAgentConfig",
    "ReviewAgentEngine",
    "ReviewAgentOutput",
    "ReviewAgentProgress",
    "ReviewAgentRunResult",
]
