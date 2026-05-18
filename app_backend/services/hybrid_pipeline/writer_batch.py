from __future__ import annotations

import asyncio
import json
import logging
import inspect
import time
from typing import Any

from app_backend.services.hybrid_pipeline.models import BatchContext, FrameContext

_logger = logging.getLogger("MKStudio.HybridPipeline.WriterBatch")


class WriterBatchProcessor:
    """Stage 3: Generate text for batch of frames in single AI call."""
    
    def __init__(self, ai_client: Any, model: str = "", temperature: float = 0.7):
        self.ai_client = ai_client
        self.model = model
        self.temperature = temperature
    
    async def generate_batch(
        self,
        batch_context: BatchContext,
        frame_contexts: list[FrameContext],
    ) -> list[str]:
        """Generate narration for all frames in batch with single AI call.
        
        Args:
            batch_context: Shared context for the batch
            frame_contexts: Individual frame contexts
            
        Returns:
            List of generated narration texts
        """
        start_time = time.time()
        _logger.info(
            f"Generating batch {batch_context.batch_start}-{batch_context.batch_end} "
            f"({len(frame_contexts)} frames)"
        )
        
        try:
            # Try batch generation first
            texts = await self._generate_batch_mega_prompt(batch_context, frame_contexts)
            
            elapsed = (time.time() - start_time) * 1000
            _logger.info(f"Batch generation completed in {elapsed:.0f}ms")
            
            return texts
            
        except Exception as e:
            _logger.warning(f"Batch generation failed: {e}, falling back to sequential")
            # Fallback to sequential generation
            return await self._generate_sequential(batch_context, frame_contexts)
    
    async def _generate_batch_mega_prompt(
        self,
        batch_context: BatchContext,
        frame_contexts: list[FrameContext],
    ) -> list[str]:
        """Generate all frames with single mega-prompt."""
        prompt = self._build_mega_prompt(batch_context, frame_contexts)
        
        # Call AI with structured output
        response = await self._call_ai(prompt, structured=True)
        
        # Parse response
        texts = self._parse_batch_response(response, len(frame_contexts))
        
        if len(texts) != len(frame_contexts):
            raise ValueError(
                f"Expected {len(frame_contexts)} texts, got {len(texts)}"
            )
        
        return texts
    
    async def _generate_sequential(
        self,
        batch_context: BatchContext,
        frame_contexts: list[FrameContext],
    ) -> list[str]:
        """Fallback: Generate frames sequentially."""
        _logger.info("Using sequential generation fallback")
        
        texts = []
        for frame_ctx in frame_contexts:
            prompt = self._build_single_frame_prompt(batch_context, frame_ctx, texts)
            response = await self._call_ai(prompt, structured=False)
            text = self._parse_single_response(response)
            texts.append(text)
        
        return texts
    
    def _build_mega_prompt(
        self,
        batch_context: BatchContext,
        frame_contexts: list[FrameContext],
    ) -> str:
        """Build mega-prompt for batch generation."""
        story_ctx = batch_context.story_context
        
        # Build character section
        char_section = ""
        if batch_context.shared_characters:
            char_lines = []
            for char in batch_context.shared_characters:
                if char in batch_context.character_memory:
                    char_lines.append(f"- {char}: {batch_context.character_memory[char]}")
                else:
                    char_lines.append(f"- {char}")
            char_section = "\n".join(char_lines)
        
        # Build previous context
        prev_section = ""
        if batch_context.previous_texts:
            prev_section = "\n".join(
                f"[{i}] {text[:100]}..."
                for i, text in enumerate(batch_context.previous_texts[-3:], 1)
            )
        
        # Build frame requirements
        frame_sections = []
        for i, frame_ctx in enumerate(frame_contexts, 1):
            frame_num = frame_ctx.frame_index
            
            parts = [
                f"## Frame {frame_num} (#{i} in batch)",
                f"Role: {frame_ctx.frame_role}",
                f"Tempo: {frame_ctx.tempo}",
                f"Main event: {frame_ctx.main_event}",
                f"Target length: {frame_ctx.target_length[0]}-{frame_ctx.target_length[1]} chars",
            ]
            
            if frame_ctx.must_include:
                parts.append(f"Must include OCR: {frame_ctx.must_include}")
            
            if frame_ctx.must_avoid:
                parts.append(f"Avoid patterns: {frame_ctx.must_avoid}")
            
            frame_sections.append("\n".join(parts))
        
        # Build full prompt
        prompt = f"""You are a professional Vietnamese narration writer for video content.

# Story Context
Setting: {batch_context.shared_setting}
Mood: {batch_context.shared_mood}
Characters:
{char_section}

Voice style: {story_ctx.get('voice_style', 'văn nói tiếng Việt, ngắn gọn, mượt mà')}

# Previous Context
{prev_section}

# Task
Generate narration for {len(frame_contexts)} frames. Each narration must:
- Be in Vietnamese spoken Vietnamese for TTS: natural, easy to read aloud, not stiff literary prose
- Match the specified role and tempo
- Include OCR quotes naturally if specified
- Preserve speaker continuity across adjacent frames
- Do not use the same pronoun for different speakers in a dialogue exchange
- When the speaker changes, use clear references like "người kia", "y", "hiền đệ", or a known name
- Separate short reaction quotes such as "Ừ", "Không sao", "Đúng vậy" as a response, not as part of the previous speaker's question
- Add a light bridge when one frame asks and the next frame answers, so separate frames sound like one continuous narration
- Avoid repetitive patterns
- Flow smoothly with previous context
- Stay within target length

# Frames to Generate
{chr(10).join(frame_sections)}

# Output Format
Return a JSON object with this structure:
{{
  "narrations": [
    {{"frame": 1, "text": "..."}},
    {{"frame": 2, "text": "..."}},
    ...
  ]
}}

Generate all {len(frame_contexts)} narrations now."""
        
        return prompt
    
    def _build_single_frame_prompt(
        self,
        batch_context: BatchContext,
        frame_ctx: FrameContext,
        previous_batch_texts: list[str],
    ) -> str:
        """Build prompt for single frame generation."""
        story_ctx = batch_context.story_context
        
        # Combine previous texts from batch context and current batch
        all_previous = batch_context.previous_texts + previous_batch_texts
        
        prev_section = ""
        if all_previous:
            prev_section = "\n".join(
                f"[{i}] {text[:100]}..."
                for i, text in enumerate(all_previous[-3:], 1)
            )
        
        prompt = f"""You are a professional Vietnamese narration writer.

# Context
Setting: {batch_context.shared_setting}
Mood: {batch_context.shared_mood}
Voice style: {story_ctx.get('voice_style', 'văn nói tiếng Việt')}

# Previous narrations
{prev_section}

# Current Frame
Frame: {frame_ctx.frame_index}
Role: {frame_ctx.frame_role}
Tempo: {frame_ctx.tempo}
Main event: {frame_ctx.main_event}
Target length: {frame_ctx.target_length[0]}-{frame_ctx.target_length[1]} chars
"""
        
        if frame_ctx.must_include:
            prompt += f"\nMust include: {frame_ctx.must_include}"
        
        if frame_ctx.must_avoid:
            prompt += f"\nAvoid patterns: {frame_ctx.must_avoid}"
        
        prompt += """

Generate the narration in Vietnamese spoken Vietnamese for TTS. Preserve speaker continuity with previous narrations. Do not reuse one pronoun for different speakers in a dialogue exchange. Separate short reaction quotes such as "Ừ", "Không sao", or "Đúng vậy" as the responder's line. Output only the narration text."""
        
        return prompt
    
    async def _call_ai(
        self,
        prompt: str,
        structured: bool = False,
    ) -> str:
        """Call AI client with prompt."""
        messages = [
            {"role": "system", "content": "You are a professional narration writer."},
            {"role": "user", "content": prompt},
        ]
        
        params: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        
        if structured:
            params["response_format"] = {"type": "json_object"}
        
        if hasattr(self.ai_client, "chat_completion"):
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None,
                lambda: self.ai_client.chat_completion(**params),
            )
            return self._extract_response_text(response)

        if hasattr(self.ai_client, "chat") and inspect.iscoroutinefunction(self.ai_client.chat.completions.create):
            response = await self.ai_client.chat.completions.create(**params)
        elif hasattr(self.ai_client, "chat"):
            loop = asyncio.get_event_loop()
            response = await loop.run_in_executor(
                None,
                lambda: self.ai_client.chat.completions.create(**params),
            )
        else:
            raise ValueError("AI client does not support chat completions")

        return self._extract_response_text(response)

    def _extract_response_text(self, response: Any) -> str:
        if isinstance(response, dict):
            choices = response.get("choices") or []
            if choices:
                message = choices[0].get("message") or {}
                return str(message.get("content") or "")
            return ""
        return str(response.choices[0].message.content or "")
    
    def _parse_batch_response(self, response: str, expected_count: int) -> list[str]:
        """Parse batch response JSON."""
        try:
            # Try to parse as JSON
            data = json.loads(response)
            
            if "narrations" in data:
                narrations = data["narrations"]
                if len(narrations) == expected_count:
                    return [n["text"] for n in narrations]
            
            raise ValueError("Invalid response structure")
            
        except json.JSONDecodeError:
            # Try to extract JSON from markdown fence
            import re
            match = re.search(r"```json\s*(.+?)\s*```", response, re.DOTALL)
            if match:
                data = json.loads(match.group(1))
                if "narrations" in data:
                    narrations = data["narrations"]
                    if len(narrations) == expected_count:
                        return [n["text"] for n in narrations]
            
            raise ValueError("Could not parse batch response")
    
    def _parse_single_response(self, response: str) -> str:
        """Parse single frame response."""
        # Remove markdown fences if present
        import re
        text = re.sub(r"```[a-z]*\s*", "", response)
        text = text.strip()
        return text

