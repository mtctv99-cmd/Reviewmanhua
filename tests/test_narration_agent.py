"""Stage 5 tests: NarrationAgent hybrid loop, SSE, critic loop, cancel."""

import asyncio

from app_backend.narration.agent import AgentConfig, NarrationAgent
from app_backend.narration.events import BATCH_STAGE_CHANGED, FRAME_COMPLETED
from app_backend.narration.models import (
    CharLocks,
    CriticReport,
    Draft,
    Evidence,
    FrameRef,
    Scene,
)

# --------------------------- fakes ---------------------------


class _FakePlanner:
    def __init__(self, scenes):
        self._scenes = scenes

    async def plan(self, frames, hints=None):
        return list(self._scenes)


class _FakeVision:
    def __init__(self, evidence_map, single=None):
        self._map = evidence_map  # scene_id -> list[Evidence]
        self._single = single or {}
        self.analyze_calls = 0
        self.single_calls = 0

    async def analyze(
        self,
        scene,
        frames,
        *,
        registry_block="",
        last_visual_event="",
        recent_characters=None,
        recent_emotions=None,
        recent_narrations=None,
        **kwargs,
    ):
        self.analyze_calls += 1
        return list(self._map.get(scene.scene_id, []))

    async def analyze_frames(self, frames, **kwargs):
        out = []
        for f in frames:
            found = None
            for ev_list in self._map.values():
                for ev in ev_list:
                    if ev.frame_index == f.index:
                        found = ev
                        break
                if found:
                    break
            if found:
                out.append(found)
            else:
                out.append(Evidence(frame_index=f.index, visual_event="", confidence=0.1))
        return out

    async def analyze_single(
        self,
        frame,
        *,
        registry_block="",
        last_visual_event="",
        recent_characters=None,
        recent_emotions=None,
        recent_narrations=None,
        **kwargs,
    ):
        self.single_calls += 1
        return self._single.get(
            frame.index,
            Evidence(frame_index=frame.index, visual_event="phục hồi", confidence=0.9),
        )


class _FakeRagCtx:
    def __init__(self, block):
        self._block = block

    def to_prompt_block(self, **kw):
        return self._block


class _FakeRag:
    def __init__(self, block=""):
        self._block = block
        self._top_k = 6
        self.calls = 0

    def set_top_k(self, value: int) -> None:
        self._top_k = max(1, int(value))

    def retrieve(self, **kwargs):
        self.calls += 1
        return _FakeRagCtx(self._block)


class _FakeCharacter:
    def __init__(self, locks=None):
        self._locks = locks or {}

    def resolve(self, scene, evidence_list, registry):
        return {
            ev.frame_index: self._locks.get(ev.frame_index, CharLocks()) for ev in evidence_list
        }


class _FakeWriter:
    def __init__(self, drafts=None):
        self._drafts = drafts or {}
        self.calls = []

    async def write(self, frame_index, ev, **kwargs):
        self.calls.append((frame_index, kwargs))
        return self._drafts.get(
            frame_index, Draft(frame_index=frame_index, text=f"narration {frame_index}")
        )

    async def review_rewrite(self, frame_index, current_text, evidence, **kwargs):
        return current_text


class _FakeCritic:
    def __init__(self, reports=None):
        self._reports = reports  # callable(fi, text, call_num) or list or None
        self.review_calls = 0
        self.repair_calls = 0

    async def review(self, frame_index, text, **kwargs):
        self.review_calls += 1
        if callable(self._reports):
            return self._reports(frame_index, text, self.review_calls)
        if isinstance(self._reports, list) and self._reports:
            return self._reports.pop(0)
        return CriticReport(frame_index=frame_index, passed=True, score=9.0)

    async def repair(self, text, issues, **kwargs):
        self.repair_calls += 1
        return f"v{self.repair_calls}"


class _FakeHub:
    def __init__(self):
        self.events = []

    async def publish(self, event, payload):
        self.events.append((event, payload))


# --------------------------- helpers ---------------------------


def _ev(i, visual="cảnh", conf=0.9):
    return Evidence(frame_index=i, visual_event=visual, confidence=conf)


def _scene(indices, sid="s0", **kw):
    return Scene(scene_id=sid, frame_indices=list(indices), **kw)


def _frames(indices):
    return [FrameRef(index=i, image_path="") for i in indices]


def _agent(
    *,
    planner,
    vision,
    writer,
    critic,
    rag=None,
    character=None,
    hub=None,
    config=None,
    registry=None,
):
    return NarrationAgent(
        scene_planner=planner,
        vision_tool=vision,
        rag_tool=rag or _FakeRag(),
        character_tool=character or _FakeCharacter(),
        writer_tool=writer,
        critic_tool=critic,
        learner_tool=None,
        event_hub=hub or _FakeHub(),
        config=config,
        registry=registry,
    )


def _run(coro):
    return asyncio.run(coro)


# --------------------------- tests ---------------------------


def test_one_result_per_frame_and_sse():
    scene = _scene([0, 1, 2])
    vision = _FakeVision({"s0": [_ev(0), _ev(1), _ev(2)]})
    hub = _FakeHub()
    agent = _agent(
        planner=_FakePlanner([scene]),
        vision=vision,
        writer=_FakeWriter(),
        critic=_FakeCritic(),
        hub=hub,
    )
    results = _run(agent.run(_frames([0, 1, 2])))
    assert [r.frame_index for r in results] == [0, 1, 2]
    frame_events = [e for e in hub.events if e[0] == FRAME_COMPLETED]
    assert len(frame_events) == 3
    assert frame_events[0][1]["batch_progress"] == "1/3"
    assert any(e[0] == BATCH_STAGE_CHANGED for e in hub.events)


def test_empty_frames_returns_empty():
    agent = _agent(
        planner=_FakePlanner([]), vision=_FakeVision({}), writer=_FakeWriter(), critic=_FakeCritic()
    )
    assert _run(agent.run([])) == []


def test_critic_passes_first_round_no_repair():
    scene = _scene([0])
    critic = _FakeCritic()  # default: passed True
    agent = _agent(
        planner=_FakePlanner([scene]),
        vision=_FakeVision({"s0": [_ev(0)]}),
        writer=_FakeWriter(),
        critic=critic,
    )
    results = _run(agent.run(_frames([0])))
    assert critic.review_calls == 1
    assert critic.repair_calls == 0
    assert not results[0].needs_review
    assert results[0].rounds == 1


def test_critic_loop_hits_max_rounds():
    scene = _scene([0])
    critic = _FakeCritic(
        reports=lambda fi, t, n: CriticReport(
            frame_index=fi, passed=False, score=4.0, issues=["nhạt"]
        )
    )
    cfg = AgentConfig(max_critic_rounds=3)
    agent = _agent(
        planner=_FakePlanner([scene]),
        vision=_FakeVision({"s0": [_ev(0)]}),
        writer=_FakeWriter(),
        critic=critic,
        config=cfg,
    )
    results = _run(agent.run(_frames([0])))
    assert critic.review_calls == 3
    assert results[0].needs_review
    assert results[0].rounds == 3


def test_critic_loop_keeps_best_scoring_text():
    scene = _scene([0])
    scores = {1: 5.0, 2: 8.0, 3: 3.0}
    critic = _FakeCritic(
        reports=lambda fi, t, n: CriticReport(
            frame_index=fi, passed=False, score=scores[n], issues=["x"]
        )
    )
    cfg = AgentConfig(max_critic_rounds=3)
    writer = _FakeWriter({0: Draft(frame_index=0, text="original")})
    agent = _agent(
        planner=_FakePlanner([scene]),
        vision=_FakeVision({"s0": [_ev(0)]}),
        writer=writer,
        critic=critic,
        config=cfg,
    )
    results = _run(agent.run(_frames([0])))
    # round2 reviewed "v1" with score 8 (the best). repair#1->"v1", repair#2->"v2".
    assert results[0].narration_text == "v1"
    assert results[0].critic_score == 8.0


def test_d1_revision_on_thin_evidence():
    scene = _scene([0])
    thin = Evidence(frame_index=0, visual_event="", confidence=0.0)  # is_thin
    vision = _FakeVision(
        {"s0": [thin]}, single={0: Evidence(frame_index=0, visual_event="rõ", confidence=0.9)}
    )
    agent = _agent(
        planner=_FakePlanner([scene]), vision=vision, writer=_FakeWriter(), critic=_FakeCritic()
    )
    _run(agent.run(_frames([0])))
    assert vision.single_calls == 1


def test_d1_disabled_skips_revision():
    scene = _scene([0])
    ev = Evidence(frame_index=0, visual_event="thấy rõ", confidence=0.9)
    vision = _FakeVision({"s0": [ev]})
    cfg = AgentConfig(vision_revision_d1=False)
    agent = _agent(
        planner=_FakePlanner([scene]),
        vision=vision,
        writer=_FakeWriter(),
        critic=_FakeCritic(),
        config=cfg,
    )
    _run(agent.run(_frames([0])))
    # Vision evidence không thin nên không gọi D1 revision
    assert vision.single_calls == 0


def test_empty_writer_draft_uses_fallback():
    scene = _scene([0])
    writer = _FakeWriter({0: Draft(frame_index=0, text="")})
    critic = _FakeCritic()
    agent = _agent(
        planner=_FakePlanner([scene]),
        vision=_FakeVision({"s0": [_ev(0, visual="Kiếm khách lao tới")]}),
        writer=writer,
        critic=critic,
    )
    results = _run(agent.run(_frames([0])))
    assert results[0].narration_text.startswith("Kiếm khách lao tới")
    assert results[0].needs_review
    assert critic.review_calls == 0  # critic skipped for fallback


def test_cancel_stops_mid_run():
    scene = _scene([0, 1, 2])
    vision = _FakeVision({"s0": [_ev(0), _ev(1), _ev(2)]})
    state = {"n": 0}

    def cancel():
        state["n"] += 1
        return state["n"] >= 3  # False, False, True -> 1 frame processed

    agent = _agent(
        planner=_FakePlanner([scene]), vision=vision, writer=_FakeWriter(), critic=_FakeCritic()
    )
    results = _run(agent.run(_frames([0, 1, 2]), cancel_check=cancel))
    assert len(results) == 1


def test_on_frame_callback_invoked():
    scene = _scene([0, 1])
    seen = []
    agent = _agent(
        planner=_FakePlanner([scene]),
        vision=_FakeVision({"s0": [_ev(0), _ev(1)]}),
        writer=_FakeWriter(),
        critic=_FakeCritic(),
    )
    _run(agent.run(_frames([0, 1]), on_frame=lambda r: seen.append(r.frame_index)))
    assert seen == [0, 1]


def test_skip_rag_for_transition_scene():
    scene = _scene([0], purpose="transition")
    rag = _FakeRag(block="should-not-appear")
    agent = _agent(
        planner=_FakePlanner([scene]),
        vision=_FakeVision({"s0": [_ev(0)]}),
        writer=_FakeWriter(),
        critic=_FakeCritic(),
        rag=rag,
    )
    _run(agent.run(_frames([0])))
    assert rag.calls == 0  # transition scenes skip retrieval


def test_deep_rag_for_reveal_scene_sets_top_k():
    scene = _scene([0], purpose="reveal")
    rag = _FakeRag(block="lore")
    cfg = AgentConfig(rag_top_k=6, rag_deep_top_k=10)
    agent = _agent(
        planner=_FakePlanner([scene]),
        vision=_FakeVision({"s0": [_ev(0)]}),
        writer=_FakeWriter(),
        critic=_FakeCritic(),
        rag=rag,
        config=cfg,
    )
    _run(agent.run(_frames([0])))
    assert rag.calls == 1
    assert rag._top_k == 10


# --------------------------- tempo sync ---------------------------


def test_sync_tempo_upgrades_low_to_high_for_impact_scene():
    """ScenePlanner gán tempo=low cho scene impact với importance=0.85 → phải nâng lên high."""
    from app_backend.narration.agent import _sync_tempo_with_vision

    scene = _scene([0, 1], purpose="impact", tempo="low")
    evs = [
        Evidence(frame_index=0, importance_score=0.85, scene_tension=0.7, confidence=0.9),
        Evidence(frame_index=1, importance_score=0.8, scene_tension=0.6, confidence=0.9),
    ]
    new_tempo = _sync_tempo_with_vision(scene, evs)
    assert new_tempo == "high"
    assert scene.tempo == "high"


def test_sync_tempo_upgrades_low_to_medium_for_non_action_scene():
    """importance >= 0.80 + tempo low + purpose không action → nâng lên medium (không cần high)."""
    from app_backend.narration.agent import _sync_tempo_with_vision

    scene = _scene([0], purpose="reveal", tempo="low")
    evs = [Evidence(frame_index=0, importance_score=0.82, scene_tension=0.5, confidence=0.9)]
    new_tempo = _sync_tempo_with_vision(scene, evs)
    assert new_tempo == "medium"


def test_sync_tempo_downgrades_high_when_vision_quiet():
    """Vision yên ắng (peak <= 0.25) nhưng tempo high → hạ về medium."""
    from app_backend.narration.agent import _sync_tempo_with_vision

    scene = _scene([0, 1], purpose="setup", tempo="high")
    evs = [
        Evidence(frame_index=0, importance_score=0.2, scene_tension=0.1, confidence=0.9),
        Evidence(frame_index=1, importance_score=0.15, scene_tension=0.1, confidence=0.9),
    ]
    new_tempo = _sync_tempo_with_vision(scene, evs)
    assert new_tempo == "medium"


def test_sync_tempo_keeps_tempo_when_aligned():
    """ScenePlanner gán đúng tempo=medium cho importance trung bình → không đổi."""
    from app_backend.narration.agent import _sync_tempo_with_vision

    scene = _scene([0], purpose="dialogue_exchange", tempo="medium")
    evs = [Evidence(frame_index=0, importance_score=0.5, scene_tension=0.4, confidence=0.9)]
    assert _sync_tempo_with_vision(scene, evs) == "medium"
    assert scene.tempo == "medium"


def test_sync_tempo_handles_empty_evidence():
    """Edge case: vision không trả evidence → tempo giữ nguyên."""
    from app_backend.narration.agent import _sync_tempo_with_vision

    scene = _scene([0], purpose="setup", tempo="medium")
    assert _sync_tempo_with_vision(scene, []) == "medium"


def test_sync_tempo_runs_in_pipeline():
    """End-to-end: agent thực sự chạy sync tempo sau vision."""
    scene = _scene([0], purpose="impact", tempo="low")
    high_imp_ev = Evidence(
        frame_index=0,
        visual_event="kiếm chém xuống",
        importance_score=0.9,
        scene_tension=0.85,
        confidence=0.9,
    )
    vision = _FakeVision({"s0": [high_imp_ev]})
    writer = _FakeWriter()
    agent = _agent(
        planner=_FakePlanner([scene]), vision=vision, writer=writer, critic=_FakeCritic()
    )
    results = _run(agent.run(_frames([0])))
    # Scene tempo đã được sync trước khi writer được gọi.
    assert results[0].scene_tempo == "high"
    # Writer thấy scene với tempo đã nâng lên (kwargs["scene"].tempo).
    _, kwargs = writer.calls[0]
    assert kwargs["scene"].tempo == "high"
