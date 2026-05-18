from __future__ import annotations
import asyncio
import inspect
import logging
from typing import Any
from app_backend.services.hybrid_pipeline.models import FrameOutput, BatchContext, FrameContext

_logger = logging.getLogger("MKStudio.HybridPipeline.Repairer")


class Repairer:
    def __init__(self, ai_client: Any, model: str = "", temperature: float = 0.7):
        self.ai_client = ai_client
        self.model = model
        self.temperature = temperature

    async def repair_failed_frames(
        self,
        failed_frames: list[FrameOutput],
        batch_context: BatchContext,
        frame_contexts: list[FrameContext],
        max_attempts: int = 1,
    ) -> list[FrameOutput]:
        if not failed_frames:
            return []
        _logger.info(f"Repairing {len(failed_frames)} failed frames")
        repaired = []
        for frame_output in failed_frames:
            if frame_output.repair_count >= max_attempts:
                _logger.warning(f"Frame {frame_output.frame_index} exceeded max repair attempts")
                repaired.append(frame_output)
                continue
            frame_ctx = next(
                (fc for fc in frame_contexts if fc.frame_index == frame_output.frame_index), None
            )
            if not frame_ctx:
                _logger.warning(f"No context found for frame {frame_output.frame_index}")
                repaired.append(frame_output)
                continue
            try:
                new_text = await self._repair_single_frame(frame_output, frame_ctx, batch_context)
                frame_output.narration = new_text
                frame_output.repair_count += 1
                frame_output.validation_issues = []
                _logger.info(f"Frame {frame_output.frame_index} repaired successfully")
            except Exception as e:
                _logger.error(f"Failed to repair frame {frame_output.frame_index}: {e}")
            repaired.append(frame_output)
        return repaired

    async def _repair_single_frame(
        self,
        frame_output: FrameOutput,
        frame_ctx: FrameContext,
        batch_context: BatchContext,
    ) -> str:
        prompt = self._build_repair_prompt(frame_output, frame_ctx, batch_context)
        messages = [
            {"role": "system", "content": "You are a professional narration writer."},
            {"role": "user", "content": prompt},
        ]
        params = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if hasattr(self.ai_client, "chat_completion"):
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None, lambda: self.ai_client.chat_completion(**params)
            )
            return self._extract_response_text(response).strip()

        if hasattr(self.ai_client, "chat") and inspect.iscoroutinefunction(
            self.ai_client.chat.completions.create
        ):
            response = await self.ai_client.chat.completions.create(**params)
        elif hasattr(self.ai_client, "chat"):
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None, lambda: self.ai_client.chat.completions.create(**params)
            )
        else:
            raise ValueError("AI client does not support chat completions")
        return self._extract_response_text(response).strip()

    def _extract_response_text(self, response: Any) -> str:
        if isinstance(response, dict):
            choices = response.get("choices") or []
            if choices:
                message = choices[0].get("message") or {}
                return str(message.get("content") or "")
            return ""
        return str(response.choices[0].message.content or "")

    def _build_repair_prompt(
        self,
        frame_output: FrameOutput,
        frame_ctx: FrameContext,
        batch_context: BatchContext,
    ) -> str:
        issues_text = "; ".join(frame_output.validation_issues)
        required_quotes = "\n".join(f"- {quote}" for quote in frame_output.ocr_quotes)
        prompt = f"""Rewrite this Vietnamese narration to fix validation issues.

Original text:
{frame_output.narration}

Validation issues:
{issues_text}

OCR quotes that must be preserved in meaning:
{required_quotes or "- None"}

Context:
- Frame: {frame_ctx.frame_index}
- Role: {frame_ctx.frame_role}
- Main event: {frame_ctx.main_event}
- Target length: {frame_ctx.target_length[0]}-{frame_ctx.target_length[1]} chars
- Setting: {batch_context.shared_setting}
- Mood: {batch_context.shared_mood}

Requirements:
- Fix all validation issues
- Preserve every named person, place, route, object, and causal clue from the OCR quotes
- Do not shorten a long OCR quote into a vague summary
- Keep the core meaning
- Use natural Vietnamese
- Output only the rewritten text
"""
        return prompt
