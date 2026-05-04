"""Modular story-agent runtime package.

The active batch/runtime implementation is split into focused mixins. This
package keeps `StoryAgentRuntime` import compatibility while the concrete class
continues to live in `story_agent_runtime.py` for existing routes and tests.
"""

from __future__ import annotations

from typing import Any

__all__ = ["StoryAgentRuntime"]


def __getattr__(name: str) -> Any:
    if name == "StoryAgentRuntime":
        from app_backend.services.story_agent_runtime import StoryAgentRuntime

        return StoryAgentRuntime
    raise AttributeError(name)
