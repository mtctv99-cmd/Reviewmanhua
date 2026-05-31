"""Benchmark harness for Narration Engine v3 over a real .mk project.

Runs the NarrationAgent end-to-end on the first N frames using the local
provider for every call site (fast, scriptable iteration). Copilot stays the
real-app vision tool; here the provider also does vision so the loop has no
browser dependency. Prints the final per-frame text for quality review.

Usage:
    python scripts/bench_narration_v3.py [N]
"""

from __future__ import annotations

import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Console output may be cp1252 on Windows — force UTF-8 so Vietnamese text
# round-trips cleanly when the user pipes the bench into a log file.
try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:
    pass

from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.narration.agent import AgentConfig, NarrationAgent
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_adapters import ProviderChatAdapter
from app_backend.narration.ai.chat_port import RateLimited
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import FrameRef
from app_backend.narration.tools.character_tool import CharacterTool
from app_backend.narration.tools.critic_tool import CriticTool
from app_backend.narration.tools.rag_tool import RagTool
from app_backend.narration.tools.scene_planner import ScenePlanner
from app_backend.narration.tools.vision_tool import VisionTool
from app_backend.narration.tools.writer_tool import WriterTool
from app_backend.services.project_service import ProjectService

BASE_URL = os.environ.get("MK_BENCH_BASE_URL", "http://localhost:20128/v1")
API_KEY = os.environ.get("MK_BENCH_API_KEY", "")
PROJECT = os.environ.get(
    "MK_BENCH_PROJECT",
    r"D:\OneDrive - MSFT\1. Manhwa\Luân Hồi Của Bất Tử Vương\project\1-50part2\1-50part2.mk",
)

VISION_MODEL = os.environ.get("MK_BENCH_VISION_MODEL", "kr/claude-sonnet-4.5")
TEXT_MODEL = os.environ.get("MK_BENCH_TEXT_MODEL", "kr/glm-5")
SCORE_MODEL = os.environ.get("MK_BENCH_SCORE_MODEL", "kr/claude-haiku-4.5")
PLAN_MODEL = os.environ.get("MK_BENCH_PLAN_MODEL", "kr/claude-haiku-4.5")


class _RetryingProviderAdapter(ProviderChatAdapter):
    """ProviderChatAdapter with bench-only 429 backoff.

    The shared OpenAICompatibleClient escalates http_429 immediately so the
    real app can fall back to Copilot fast; in the bench we have no Copilot
    runtime so we sleep + retry a few times before giving up.
    """

    def __init__(self, client, *, max_retries: int = 4, base_delay: float = 2.5) -> None:
        super().__init__(client)
        self._max_retries = max_retries
        self._base_delay = base_delay

    def complete(self, messages, *, profile):
        for attempt in range(1, self._max_retries + 1):
            try:
                return super().complete(messages, profile=profile)
            except RateLimited:
                if attempt >= self._max_retries:
                    raise
                delay = self._base_delay * attempt
                print(
                    f"  [bench] 429 on call_site={profile.call_site} "
                    f"attempt={attempt}/{self._max_retries} → sleep {delay:.1f}s",
                    flush=True,
                )
                time.sleep(delay)
        # Unreachable but keeps type checker happy.
        return super().complete(messages, profile=profile)


def _profiles() -> dict[str, CallProfile]:
    return {
        "scene_plan": CallProfile(call_site="scene_plan", backend="provider", model=PLAN_MODEL, temperature=0.2, max_tokens=1200),
        "vision": CallProfile(call_site="vision", backend="provider", model=VISION_MODEL, temperature=0.3, max_tokens=2000),
        "writer": CallProfile(call_site="writer", backend="provider", model=TEXT_MODEL, temperature=0.55, max_tokens=600),
        "critic": CallProfile(call_site="critic", backend="provider", model=SCORE_MODEL, temperature=0.0, max_tokens=400),
        "repair": CallProfile(call_site="repair", backend="provider", model=TEXT_MODEL, temperature=0.5, max_tokens=400),
    }


class _NullHub:
    async def publish(self, event, payload):
        return None


def _build_agent() -> NarrationAgent:
    client = OpenAICompatibleClient(base_url=BASE_URL, api_key=API_KEY)
    router = ChatRouter(provider=_RetryingProviderAdapter(client))
    p = _profiles()
    return NarrationAgent(
        scene_planner=ScenePlanner(router, p["scene_plan"]),
        vision_tool=VisionTool(router, p["vision"]),
        rag_tool=RagTool(enabled=False),
        character_tool=CharacterTool(),
        writer_tool=WriterTool(router, p["writer"]),
        critic_tool=CriticTool(router, p["critic"], p["repair"], threshold=7.0),
        event_hub=_NullHub(),
        config=AgentConfig(critic_threshold=7.0, max_critic_rounds=3, story_id=""),
        registry={},
    )


def _load_frames(n: int) -> list[FrameRef]:
    ps = ProjectService()
    try:
        ps.open_project(PROJECT)
    except TypeError:
        ps.manager.load_project(PROJECT)
    frames = ps.list_frames()[:n]
    return [
        FrameRef(index=int(f.get("index", i)), image_path=str(f.get("image") or f.get("path") or ""))
        for i, f in enumerate(frames)
    ]


async def _main(n: int) -> None:
    if not API_KEY:
        raise SystemExit(
            "MK_BENCH_API_KEY is empty — set it in the environment before running.\n"
            "PowerShell: $env:MK_BENCH_API_KEY = 'sk-...'"
        )
    frames = _load_frames(n)
    print(f"Provider: {BASE_URL}  vision/text={VISION_MODEL}  score={SCORE_MODEL}")
    print(f"Loaded {len(frames)} frames from project")
    agent = _build_agent()

    t0 = time.time()
    scores: list[float] = []
    results = await agent.run(frames)
    dt = time.time() - t0

    print("\n" + "=" * 70)
    for r in results:
        flag = " [needs_review]" if r.needs_review else ""
        scores.append(r.critic_score)
        # Show tempo + importance to verify _sync_tempo_with_vision is firing.
        tempo_label = f"{r.scene_tempo:>6}" if r.scene_tempo else "------"
        purpose_label = (r.scene_purpose or "?")[:14]
        print(
            f"[{r.frame_index:>3}] score={r.critic_score:.1f} rounds={r.rounds} "
            f"tempo={tempo_label} purpose={purpose_label:<14} "
            f"imp={r.importance_score:.2f} ten={r.scene_tension:.2f}{flag}"
        )
        print(f"      narr: {r.narration_text}")
        if r.ocr_text:
            ocr_one = r.ocr_text.replace("\n", " | ")[:120]
            print(f"      ocr : {ocr_one}")
        if r.tts_text and r.tts_text != r.narration_text:
            tts_one = r.tts_text.replace("\n", " | ")[:120]
            print(f"      tts : {tts_one}")
    print("=" * 70)
    avg = sum(scores) / len(scores) if scores else 0.0
    review = sum(1 for r in results if r.needs_review)
    # Tempo sync sanity check: count frames where tempo doesn't fit purpose.
    misaligned = [
        r for r in results
        if r.scene_purpose == "impact" and r.scene_tempo not in {"high"}
        or r.scene_purpose == "tension_rise" and r.scene_tempo not in {"high", "medium"}
        or r.scene_purpose == "reveal" and r.scene_tempo == "low"
    ]
    print(f"\nframes={len(results)}  avg_score={avg:.2f}  needs_review={review}  "
          f"tempo_misaligned={len(misaligned)}  "
          f"time={dt:.1f}s  ({dt / max(1, len(results)):.1f}s/frame)")


if __name__ == "__main__":
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 20
    asyncio.run(_main(count))
