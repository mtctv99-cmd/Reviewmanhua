"""Quick smoke test for tempo sync.

Goal: chạy 5 frame thật qua agent v3 và verify _sync_tempo_with_vision firing.
Khác bench_narration_v3.py: stdout flush per-call để theo dõi ngay lập tức,
catch exception per-step để biết step nào treo.

Usage:
    $env:PYTHONIOENCODING="utf-8"
    python scripts/bench_tempo_quick.py [N]
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
except Exception:
    pass

from app_backend.adapters.ai.openai_compatible_adapter import OpenAICompatibleClient
from app_backend.narration.agent import AgentConfig, NarrationAgent
from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_adapters import ProviderChatAdapter
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import FrameRef
from app_backend.narration.tools.character_tool import CharacterTool
from app_backend.narration.tools.critic_tool import CriticTool
from app_backend.narration.tools.rag_tool import RagTool
from app_backend.narration.tools.scene_planner import ScenePlanner
from app_backend.narration.tools.vision_tool import VisionTool
from app_backend.narration.tools.writer_tool import WriterTool
from app_backend.services.project_service import ProjectService

PROJECT = os.environ.get(
    "MK_BENCH_PROJECT",
    r"D:\OneDrive - MSFT\1. Manhwa\Luân Hồi Của Bất Tử Vương\project\1-50_part1\1-50.mk",
)


def _load_settings() -> dict:
    settings_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "settings.json")
    with open(settings_path, "r", encoding="utf-8") as fh:
        all_settings = json.load(fh)
    return all_settings.get("ai/settings_json", {})


def _profiles(ai: dict) -> dict[str, CallProfile]:
    cp = ai.get("narration_engine_v3", {}).get("call_profiles", {})

    def make(site: str, default_model: str, **kw) -> CallProfile:
        entry = cp.get(site, {}) if isinstance(cp.get(site), dict) else {}
        return CallProfile(
            call_site=site,
            backend="provider",
            model=str(entry.get("model") or default_model),
            temperature=float(entry.get("temperature", kw.get("temperature", 0.5))),
            max_tokens=int(entry.get("max_tokens", kw.get("max_tokens", 800))),
        )

    return {
        "scene_plan": make("scene_plan", "kr/claude-haiku-4.5", temperature=0.2, max_tokens=1200),
        "vision": make("vision", "kr/claude-sonnet-4.5", temperature=0.3, max_tokens=2000),
        "writer": make("writer", "kr/glm-5", temperature=0.55, max_tokens=600),
        "critic": make("critic", "kr/claude-haiku-4.5", temperature=0.0, max_tokens=400),
        "repair": make("repair", "kr/glm-5", temperature=0.5, max_tokens=400),
    }


class _Hub:
    async def publish(self, event, payload):
        # Print SSE events so we can SEE which stage is stuck.
        print(f"  [evt] {event}: {payload.get('stage', payload.get('frame_index', '?'))}", flush=True)


def _build_agent(ai: dict) -> NarrationAgent:
    client = OpenAICompatibleClient(
        base_url=str(ai.get("base_url") or "http://localhost:20128/v1"),
        api_key=str(ai.get("api_key") or ""),
    )
    router = ChatRouter(provider=ProviderChatAdapter(client))
    p = _profiles(ai)
    print(f"  scene_plan: {p['scene_plan'].model}", flush=True)
    print(f"  vision    : {p['vision'].model}", flush=True)
    print(f"  writer    : {p['writer'].model}", flush=True)
    print(f"  critic    : {p['critic'].model}", flush=True)
    return NarrationAgent(
        scene_planner=ScenePlanner(router, p["scene_plan"]),
        vision_tool=VisionTool(router, p["vision"]),
        rag_tool=RagTool(enabled=False),
        character_tool=CharacterTool(),
        writer_tool=WriterTool(router, p["writer"]),
        critic_tool=CriticTool(router, p["critic"], p["repair"], threshold=7.0),
        event_hub=_Hub(),
        config=AgentConfig(critic_threshold=7.0, max_critic_rounds=3, story_id=""),
        registry={},
    )


def _load_frames(n: int) -> list[FrameRef]:
    ps = ProjectService()
    ps.open_project(PROJECT)
    frames = ps.list_frames()[:n]
    return [
        FrameRef(index=int(f.get("index", i)), image_path=str(f.get("image") or f.get("path") or ""))
        for i, f in enumerate(frames)
    ]


async def _main(n: int) -> None:
    print(f"=== bench_tempo_quick: {n} frames ===", flush=True)
    ai = _load_settings()
    if not ai.get("api_key"):
        raise SystemExit("api_key empty in settings.json")
    print(f"provider: {ai.get('base_url')}", flush=True)
    frames = _load_frames(n)
    print(f"frames loaded: {len(frames)}", flush=True)
    agent = _build_agent(ai)

    t0 = time.time()
    try:
        results = await agent.run(frames)
    except Exception:
        traceback.print_exc()
        raise
    dt = time.time() - t0

    print("\n" + "=" * 80, flush=True)
    misaligned = 0
    has_marker = 0
    has_speaker_prefix = 0
    has_quote = 0
    import re as _re
    marker_re = _re.compile(r"\[(?:Lời dẫn|Hệ thống|Âm thanh)\]", _re.IGNORECASE)
    speaker_re = _re.compile(r"(?:^|[\.\!\?\n]\s*)([A-ZÀ-Ỹ][\wÀ-ỹ ]{0,40}?):\s*[\"“”]?[A-ZÀ-Ỵ“]")
    quote_re = _re.compile("[\"“][^\"“”]{2,}[\"”]")

    for r in results:
        flag = " [REVIEW]" if r.needs_review else ""
        miss = ""
        if r.scene_purpose == "impact" and r.scene_tempo != "high":
            miss = " ⚠tempo-mismatch"
            misaligned += 1
        elif r.scene_purpose == "tension_rise" and r.scene_tempo not in {"high", "medium"}:
            miss = " ⚠tempo-mismatch"
            misaligned += 1
        elif r.scene_purpose == "reveal" and r.scene_tempo == "low":
            miss = " ⚠tempo-mismatch"
            misaligned += 1

        # Check 1-text rules: marker / speaker prefix / quote pair = SAI.
        text = r.narration_text or ""
        bad_flags: list[str] = []
        if marker_re.search(text):
            bad_flags.append("MARKER")
            has_marker += 1
        if speaker_re.search(text):
            bad_flags.append("SPEAKER:")
            has_speaker_prefix += 1
        if quote_re.search(text):
            bad_flags.append("QUOTE")
            has_quote += 1
        bad = (" ❌" + "/".join(bad_flags)) if bad_flags else ""

        print(
            f"[{r.frame_index:>2}] {r.scene_id:<10} {r.scene_purpose:<14} tempo={r.scene_tempo:<6} "
            f"imp={r.importance_score:.2f} ten={r.scene_tension:.2f} score={r.critic_score:.1f}{flag}{miss}{bad}",
            flush=True,
        )
        print(f"     {text}", flush=True)
        # Audit: show ocr_raw_typed inline (debug)
        ocr_raw = getattr(r, "ocr_raw_typed", []) or []
        if ocr_raw:
            ocr_lines = []
            for entry in ocr_raw[:3]:
                if isinstance(entry, dict):
                    kind = entry.get("type") or "?"
                    txt = (entry.get("text") or "").strip()
                    if len(txt) > 200:
                        txt = txt[:200] + "…"
                    ocr_lines.append(f"{kind}={txt!r}")
            if ocr_lines:
                print(f"     [audit] {' | '.join(ocr_lines)}", flush=True)

    print("=" * 80, flush=True)
    clean_count = sum(
        1 for r in results
        if not marker_re.search(r.narration_text or "")
        and not speaker_re.search(r.narration_text or "")
        and not quote_re.search(r.narration_text or "")
    )
    print(
        f"frames={len(results)}  time={dt:.1f}s  "
        f"misaligned={misaligned}  needs_review={sum(1 for r in results if r.needs_review)}  "
        f"clean={clean_count}/{len(results)}  marker={has_marker} speaker={has_speaker_prefix} quote={has_quote}",
        flush=True,
    )


if __name__ == "__main__":
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    asyncio.run(_main(count))
