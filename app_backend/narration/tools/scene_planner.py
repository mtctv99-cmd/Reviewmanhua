"""ScenePlanner — groups frames into narrative scenes (<=5 frames each).

Runs BEFORE vision so each scene can be analysed in one multi-image
Copilot call. Tries one LLM planning call per batch; falls back to a
deterministic rule-based grouping when the LLM is unavailable or fails.

Hard rule: every scene has at most 5 frame_indices (Copilot MAX_ATTACHMENTS).
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import FrameRef, Scene

logger = logging.getLogger("MKStudio.Narration.ScenePlanner")

MAX_SCENE_FRAMES = 5

_VALID_PURPOSES = {
    "setup", "tension_rise", "reveal", "impact", "aftermath",
    "transition", "dialogue_exchange", "character_intro",
}
_VALID_TEMPO = {"high", "medium", "low", "pause"}

_SYSTEM_PROMPT = """\
Bạn là đạo diễn phân cảnh cho video kể chuyện manhwa/webtoon tiếng Việt.
Nhận danh sách frame (index + mô tả ngắn nếu có) và gom thành các "scene" —
mỗi scene là một nhịp kể chuyện liền mạch.

QUY TẮC:
- Mỗi scene gom các frame LIỀN KỀ (index liên tục), TỐI ĐA 5 frame.
- Frame chuyển cảnh ngắn (1-2 frame, transition rõ rệt: cảnh trống/SFX/đổi địa điểm)
  ĐỂ ĐỨNG MỘT MÌNH thay vì nhồi vào scene hành động — sai mạch tệ hơn scene ngắn.
- Cảnh cao trào (reveal/impact) tách riêng, đừng trộn với cảnh chuyển tiếp;
  nếu cao trào liền kề aftermath, KHÔNG gộp — giữ 2 scene rõ.
- Gán purpose: setup | tension_rise | reveal | impact | aftermath | transition | dialogue_exchange | character_intro.
- Gán tempo: high | medium | low | pause.
- primary_beat_frame = frame quan trọng nhất trong scene (nơi kịch tính dồn lại).
- core_message_vi: ≤ 18 từ, 1 ý duy nhất, tiếng Việt có dấu, KHÔNG kết bằng "...".
  Đây là lõi nghĩa cho writer — viết ngắn, sạch.

Chỉ trả JSON:
{"scenes":[{"frame_indices":[int],"purpose":str,"tempo":str,"emotion":str,"primary_beat_frame":int,"core_message_vi":str}]}
"""


class ScenePlanner:
    def __init__(self, router: ChatRouter | None, profile: CallProfile) -> None:
        self._router = router
        self._profile = profile

    async def plan(self, frames: list[FrameRef], hints: dict[int, str] | None = None) -> list[Scene]:
        if not frames:
            return []
        if self._router is not None and self._router.available_backends():
            try:
                scenes = await self._ai_plan(frames, hints or {})
                if scenes:
                    return self._enforce_caps(scenes, frames)
            except (ChatError, ValueError, KeyError) as exc:
                logger.warning("scene_planner.ai_failed -> rule_based: %s", exc)
        return self._rule_based(frames)

    async def _ai_plan(self, frames: list[FrameRef], hints: dict[int, str]) -> list[Scene]:
        frames_payload = [
            {"frame_index": f.index, "hint": (hints.get(f.index, "") or "")[:160]}
            for f in frames
        ]
        user = json.dumps({"frames": frames_payload, "total": len(frames)}, ensure_ascii=False)
        import asyncio
        result = await asyncio.to_thread(
            self._router.complete,
            [ChatMessage(role="system", text=_SYSTEM_PROMPT),
             ChatMessage(role="user", text=user)],
            profile=self._profile,
        )
        data = self._parse(result.text)
        raw_scenes = data.get("scenes") or []
        scenes: list[Scene] = []
        seen: set[int] = set()
        valid_indices = {f.index for f in frames}
        for i, sc in enumerate(raw_scenes if isinstance(raw_scenes, list) else []):
            if not isinstance(sc, dict):
                continue
            idxs = [int(x) for x in (sc.get("frame_indices") or [])
                    if isinstance(x, (int, float)) and int(x) in valid_indices and int(x) not in seen]
            if not idxs:
                continue
            seen.update(idxs)
            purpose = str(sc.get("purpose") or "setup")
            tempo = str(sc.get("tempo") or "medium")
            scenes.append(Scene(
                scene_id=f"scene_{i}",
                frame_indices=sorted(idxs),
                purpose=purpose if purpose in _VALID_PURPOSES else "setup",
                tempo=tempo if tempo in _VALID_TEMPO else "medium",
                emotion=str(sc.get("emotion") or ""),
                primary_beat_frame=int(sc.get("primary_beat_frame", idxs[len(idxs) // 2])),
                core_message_vi=str(sc.get("core_message_vi") or ""),
            ))
        # Any frames the LLM dropped get appended as their own rule-based scenes.
        missing = [f for f in frames if f.index not in seen]
        if missing:
            scenes.extend(self._rule_based(missing, start_id=len(scenes)))
        scenes.sort(key=lambda s: s.frame_indices[0])
        return scenes

    @staticmethod
    def _parse(text: str) -> dict:
        t = (text or "").strip()
        if t.startswith("```"):
            lines = t.split("\n")
            t = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
        try:
            obj = json.loads(t)
            return obj if isinstance(obj, dict) else {}
        except (json.JSONDecodeError, ValueError):
            start = t.find("{")
            if start >= 0:
                try:
                    return json.loads(t[start:])
                except (json.JSONDecodeError, ValueError):
                    return {}
            return {}

    def _enforce_caps(self, scenes: list[Scene], frames: list[FrameRef]) -> list[Scene]:
        """Split any scene exceeding MAX_SCENE_FRAMES into <=5 chunks."""
        out: list[Scene] = []
        for sc in scenes:
            if len(sc.frame_indices) <= MAX_SCENE_FRAMES:
                out.append(sc)
                continue
            idxs = sc.frame_indices
            for j in range(0, len(idxs), MAX_SCENE_FRAMES):
                chunk = idxs[j:j + MAX_SCENE_FRAMES]
                out.append(Scene(
                    scene_id=f"{sc.scene_id}_{j // MAX_SCENE_FRAMES}",
                    frame_indices=chunk,
                    purpose=sc.purpose,
                    tempo=sc.tempo,
                    emotion=sc.emotion,
                    primary_beat_frame=chunk[len(chunk) // 2],
                    core_message_vi=sc.core_message_vi,
                ))
        out.sort(key=lambda s: s.frame_indices[0])
        return out

    @staticmethod
    def _rule_based(frames: list[FrameRef], start_id: int = 0) -> list[Scene]:
        scenes: list[Scene] = []
        ordered = sorted(frames, key=lambda f: f.index)
        for k in range(0, len(ordered), MAX_SCENE_FRAMES):
            chunk = ordered[k:k + MAX_SCENE_FRAMES]
            idxs = [f.index for f in chunk]
            scenes.append(Scene(
                scene_id=f"scene_rb_{start_id + k // MAX_SCENE_FRAMES}",
                frame_indices=idxs,
                purpose="setup",
                tempo="medium",
                primary_beat_frame=idxs[len(idxs) // 2],
            ))
        return scenes
