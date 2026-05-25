# Narrator Agent — Hybrid Orchestrator + Specialized Sub-Agents

**Date:** 2026-05-21
**Status:** Draft

## Overview

Replace the existing `review_agent/` module with a unified **Narrator Agent** — a Hybrid Orchestrator LLM + Specialized Sub-Agents architecture that generates TTS-optimized Vietnamese narration for manhwa/comic frames.

The agent receives frames (evidence + OCR), story context (characters, glossary, tone), and produces narration script with prosody hints optimized for text-to-speech.

## Architecture

```
FRAMES + STORY CONTEXT
        │
        ▼
┌──────────────────────────────────────┐
│         NARRATOR AGENT               │
│                                      │
│  ┌──────────────────────────────┐    │
│  │  STAGE 1: SCENE PLANNER     │    │
│  │  Groups frames → SceneChunk │    │
│  │  Assigns tempo + primary   │    │
│  └──────────┬───────────────────┘    │
│             ▼                        │
│  ┌──────────────────────────────┐    │
│  │  STAGE 2: SCRIPT WRITER     │    │
│  │  180-line rules prompt      │    │
│  │  Continuity whitelist       │    │
│  │  4 retries + anti-repeat   │    │
│  └──────────┬───────────────────┘    │
│             ▼                        │
│  ┌──────────────────────────────┐    │
│  │  STAGE 3: QUALITY CRITIC    │    │
│  │  Rule engine (mechanics)    │    │
│  │  AI critic (quality 0-10)  │    │
│  │  Rewrite trigger <6        │    │
│  └──────────┬───────────────────┘    │
│             ▼                        │
│  ┌──────────────────────────────┐    │
│  │  STAGE 4: TTS FORMATTER     │    │
│  │  Prosody hints              │    │
│  │  Silence pads               │    │
│  │  Emphasis marks             │    │
│  └──────────────────────────────┘    │
│                                      │
└──────────────────┬───────────────────┘
                   │
                   ▼
          SCRIPT[] + PROSODY
```

## Key Design Decisions

1. **Provider-agnostic**: Prompt is invariant, LLM provider is a configurable adapter (Copilot/OpenAI/Gemini/Ollama)
2. **Hybrid context**: FTS5 for exact keyword match + Vector for semantic search with reranker
3. **Agent memory**: 3 layers — Story Bible (persistent), Chapter Memory (semi-persistent), Working Memory (ephemeral)
4. **Constrained generation**: 180-line Vietnamese rules prompt ported from streaming pipeline Pool_W
5. **AI quality critic**: Scores 0-10 with 8 issue tags, triggers rewrite for score < 6

## Module Structure

```
app_backend/services/narrator_agent/
  __init__.py           # Re-exports NarratorAgent, NarratorAgentConfig
  contracts.py          # Unified dataclasses (input/output contracts)
  context_provider.py   # Hybrid FTS5+Vector context retrieval
  prompts.py            # All prompt templates
  scene_planner.py      # Stage 1: frame grouping + tempo assignment
  script_writer.py      # Stage 2: TTS narration writer
  quality_critic.py     # Stage 3: rule engine + AI quality critic
  tts_formatter.py      # Stage 4: prosody hints generation
  agent.py              # Main orchestrator
  service.py            # ServiceContainer wiring + job runner
```

## System Integration

- **API Routes**: `POST /narrator-agent/run` — legacy route kept for backward compat
- **Job Manager**: `enqueue_narrator_agent_run()` — async job with SSE progress
- **Event Hub**: Publishes `narrator.frame.updated` SSE events
- **Project**: Stores results in `project_settings.pipeline.frames[*].narration_text`
