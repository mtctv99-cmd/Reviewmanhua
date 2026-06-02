"""Stage 3 tests: ScenePlanner grouping (AI + rule-based fallback)."""

import asyncio
import json

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatResult
from app_backend.narration.models import FrameRef
from app_backend.narration.tools.scene_planner import DEFAULT_MAX_SCENE_FRAMES, ScenePlanner


class _FakeRouter:
    def __init__(self, *, text="", raise_exc=None, backends=("provider",)):
        self._text = text
        self._raise = raise_exc
        self._backends = list(backends)
        self.calls = 0

    def available_backends(self):
        return list(self._backends)

    def complete(self, messages, *, profile):
        self.calls += 1
        if self._raise:
            raise self._raise
        return ChatResult(text=self._text, provider="fake")


def _profile():
    return CallProfile(call_site="scene_plan", backend="provider", model="m")


def _frames(n, start=0):
    return [FrameRef(index=start + i, image_path="") for i in range(n)]


def _run(coro):
    return asyncio.run(coro)


def _payload(scenes):
    return json.dumps({"scenes": scenes}, ensure_ascii=False)


def test_empty_frames_returns_empty():
    planner = ScenePlanner(_FakeRouter(), _profile())
    assert _run(planner.plan([])) == []


def test_no_router_uses_rule_based():
    planner = ScenePlanner(None, _profile())
    scenes = _run(planner.plan(_frames(7)))
    # 7 frames -> two rule-based scenes of <=5.
    assert len(scenes) == 2
    assert all(len(s.frame_indices) <= DEFAULT_MAX_SCENE_FRAMES for s in scenes)
    assert [i for s in scenes for i in s.frame_indices] == list(range(7))


def test_ai_plan_parsed_and_sorted():
    payload = _payload(
        [
            {"frame_indices": [3, 4], "purpose": "reveal", "tempo": "high"},
            {"frame_indices": [0, 1, 2], "purpose": "setup", "tempo": "medium"},
        ]
    )
    planner = ScenePlanner(_FakeRouter(text=payload), _profile())
    scenes = _run(planner.plan(_frames(5)))
    assert [s.frame_indices for s in scenes] == [[0, 1, 2], [3, 4]]
    assert scenes[1].purpose == "reveal"


def test_ai_dropped_frames_recovered():
    # LLM only covers 0-2; frames 3,4 must still be grouped.
    payload = _payload([{"frame_indices": [0, 1, 2], "purpose": "setup", "tempo": "low"}])
    planner = ScenePlanner(_FakeRouter(text=payload), _profile())
    scenes = _run(planner.plan(_frames(5)))
    covered = sorted(i for s in scenes for i in s.frame_indices)
    assert covered == [0, 1, 2, 3, 4]


def test_oversized_ai_scene_is_split():
    payload = _payload(
        [
            {"frame_indices": [0, 1, 2, 3, 4, 5, 6], "purpose": "impact", "tempo": "high"},
        ]
    )
    planner = ScenePlanner(_FakeRouter(text=payload), _profile())
    scenes = _run(planner.plan(_frames(7)))
    assert all(len(s.frame_indices) <= DEFAULT_MAX_SCENE_FRAMES for s in scenes)
    covered = sorted(i for s in scenes for i in s.frame_indices)
    assert covered == list(range(7))


def test_ai_error_falls_back_to_rule_based():
    planner = ScenePlanner(_FakeRouter(raise_exc=ChatError("boom")), _profile())
    scenes = _run(planner.plan(_frames(3)))
    assert len(scenes) == 1
    assert scenes[0].frame_indices == [0, 1, 2]


def test_invalid_purpose_and_tempo_defaulted():
    payload = _payload(
        [
            {"frame_indices": [0, 1], "purpose": "nonsense", "tempo": "warp"},
        ]
    )
    planner = ScenePlanner(_FakeRouter(text=payload), _profile())
    scenes = _run(planner.plan(_frames(2)))
    assert scenes[0].purpose == "setup"
    assert scenes[0].tempo == "medium"


def test_no_backends_skips_ai_call():
    router = _FakeRouter(text=_payload([]), backends=())
    planner = ScenePlanner(router, _profile())
    scenes = _run(planner.plan(_frames(2)))
    assert router.calls == 0  # never tried AI without a backend
    assert scenes[0].frame_indices == [0, 1]
