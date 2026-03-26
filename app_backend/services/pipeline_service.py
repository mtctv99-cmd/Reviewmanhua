from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from app_backend.adapters.ai.openai_compatible_adapter import (
    OpenAICompatibleClient,
    OpenAICompatibleEmbeddingAdapter,
)
from app_backend.core.settings import Settings
from app_backend.core.story_context_service import StoryContextService
from app_backend.services.story_agent_runtime import StoryAgentRuntime


class PipelineService:
    def __init__(self, project_service: Any):
        self.logger = logging.getLogger("MKStudio.PipelineService")
        self.project_service = project_service
        self._pipeline_instance: StoryAgentRuntime | None = None
        self._last_config_hash: str | None = None

    def _get_config_hash(self, runtime: dict) -> str:
        return hashlib.md5(json.dumps(runtime, sort_keys=True).encode("utf-8")).hexdigest()

    def get_pipeline(self) -> StoryAgentRuntime:
        runtime = Settings.resolve_ai_runtime()
        config_hash = self._get_config_hash(runtime)
        if self._pipeline_instance and self._last_config_hash == config_hash:
            return self._pipeline_instance

        self.logger.info(
            "Initializing StoryAgentRuntime preset=%s provider=%s",
            runtime["preset"],
            runtime["provider"],
        )
        client = OpenAICompatibleClient(
            base_url=runtime["base_url"],
            api_key=runtime["api_key"],
        )
        embedding_model = None
        embedding_name = str(runtime["models"].get("embedding") or "").strip()
        if embedding_name:
            embedding_model = OpenAICompatibleEmbeddingAdapter(client=client, model=embedding_name)

        self._pipeline_instance = StoryAgentRuntime(
            project_manager=self.project_service.manager,
            story_context_service=StoryContextService.get_instance(),
            client=client,
            runtime_config=runtime,
            embedding_model=embedding_model,
        )
        self._last_config_hash = config_hash
        return self._pipeline_instance

    async def run_frame(self, frame_index: int, force: bool = False, on_progress=None):
        pipeline = self.get_pipeline()
        import asyncio

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: pipeline.run_frame(frame_index=frame_index, force=force, progress_callback=on_progress),
        )

    async def run_batch(self, force: bool = False, on_progress=None):
        pipeline = self.get_pipeline()
        import asyncio

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: pipeline.run_batch(force=force, progress_callback=on_progress),
        )
