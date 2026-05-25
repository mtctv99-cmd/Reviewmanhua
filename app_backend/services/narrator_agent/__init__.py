"""Narrator Agent — hybrid orchestrator for TTS narration generation.

Public API:
    NarratorAgent — main orchestrator (4-stage pipeline)
    NarratorAgentService — service container wiring
    NarratorAgentConfig — configuration
    NarratorRunResult — output
    NarratorProgress — progress event
"""

from app_backend.services.narrator_agent.agent import NarratorAgent
from app_backend.services.narrator_agent.contracts import (
    NarratorAgentConfig,
    NarratorEvidence,
    NarratorOutput,
    NarratorProgress,
    NarratorRunResult,
    SceneChunk,
    TempoPlanEntry,
)
from app_backend.services.narrator_agent.service import NarratorAgentService

__all__ = [
    "NarratorAgent",
    "NarratorAgentConfig",
    "NarratorAgentService",
    "NarratorEvidence",
    "NarratorOutput",
    "NarratorProgress",
    "NarratorRunResult",
    "SceneChunk",
    "TempoPlanEntry",
]
