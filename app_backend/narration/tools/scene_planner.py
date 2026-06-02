"""ScenePlanner — groups frames into narrative scenes (<=5 frames each).

Runs BEFORE vision so each scene can be analysed in one multi-image
Copilot call. Tries one LLM planning call per batch; falls back to a
deterministic rule-based grouping when the LLM is unavailable or fails.

Hard rule: every scene has at most 5 frame_indices (Copilot MAX_ATTACHMENTS).
"""

from __future__ import annotations

import json
import logging

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import FrameRef, Scene

logger = logging.getLogger("MKStudio.Narration.ScenePlanner")

DEFAULT_MAX_SCENE_FRAMES = 5

_VALID_PURPOSES = {
    "setup",
    "tension_rise",
    "reveal",
    "impact",
    "aftermath",
    "transition",
    "dialogue_exchange",
    "character_intro",
}
_VALID_TEMPO = {"high", "medium", "low", "pause"}

_SYSTEM_PROMPT = """\
Bạn là đạo diễn phân cảnh cho video kể chuyện manhwa/webtoon tiếng Việt.
Nhận danh sách frame (index + mô tả ngắn nếu có) và gom thành các "scene" —
mỗi scene là một nhịp kể chuyện liền mạch.

QUY TẮC GOM:
- Mỗi scene gom các frame LIỀN KỀ (index liên tục), TỐI ĐA 5 frame.
- Frame chuyển cảnh ngắn (1-2 frame, transition rõ rệt: cảnh trống/SFX/đổi địa điểm)
  ĐỂ ĐỨNG MỘT MÌNH thay vì nhồi vào scene hành động — sai mạch tệ hơn scene ngắn.
- Cảnh cao trào (reveal/impact) tách riêng, đừng trộn với cảnh chuyển tiếp;
  nếu cao trào liền kề aftermath, KHÔNG gộp — giữ 2 scene rõ.
- KHÔNG bỏ sót frame nào. Mỗi frame phải thuộc đúng 1 scene.
- TỔNG số scene ≈ tổng_frame / 3 ± 30%. Đừng dồn 20 frame vào 2 scene, cũng đừng tách thành 20 scene 1 frame.

GÁN PURPOSE (chọn 1 trong 8):
- setup           = mở cảnh, giới thiệu bối cảnh/nhân vật trước khi xảy ra việc
- character_intro = lần đầu nhân vật xuất hiện rõ mặt + tên (frame có name tag)
- dialogue_exchange = chuỗi 2-5 frame chủ yếu là thoại qua lại
- tension_rise    = đối đầu, dồn nhịp, áp lực tăng nhưng chưa nổ
- reveal          = lộ thông tin/nhân vật/sức mạnh quan trọng (twist)
- impact          = khoảnh khắc nổ ra (đánh trúng, kích hoạt phép, va chạm chính)
- aftermath       = ngay sau impact: hậu quả, phản ứng, khói bụi
- transition      = chuyển cảnh/đổi địa điểm/đổi thời gian, không có drama

GÁN TEMPO:
- high   = action/cao trào (impact, tension_rise đỉnh)
- medium = đa số scene (setup, dialogue, reveal)
- low    = trầm, suy tư, transition nhẹ
- pause  = khoảnh khắc lặng tuyệt đối (1-2 frame, không hành động)

QUY TẮC TEMPO ↔ PURPOSE (BẮT BUỘC, không được vi phạm):
- impact         → tempo PHẢI là "high" (khoảnh khắc nổ ra = nhịp dồn dập)
- tension_rise   → tempo PHẢI là "high" hoặc "medium" (đối đầu/dồn nhịp KHÔNG thể trầm)
- reveal         → tempo "medium" hoặc "high" (tiết lộ quan trọng KHÔNG bao giờ "low")
- character_intro→ tempo "medium" (giới thiệu nhân vật cần năng lượng vừa đủ)
- dialogue_exchange → "medium" mặc định; "high" nếu cãi vã/đối chất gay gắt
- setup          → "medium" mặc định; "low" chỉ khi setup yên ắng/khung cảnh trống
- aftermath      → "medium" hoặc "low" (hậu quả thường lặng dần)
- transition     → "low" hoặc "pause" (chuyển cảnh không có drama)
- pause          → CHỈ dùng cho khoảnh khắc lặng tuyệt đối 1-2 frame, không bao giờ
                   gán pause cho scene >= 3 frame.

SAI THƯỜNG GẶP (tránh):
- ❌ scene "impact" tempo="low" (cao trào không thể trầm — nâng lên "high")
- ❌ scene "reveal" tempo="low" (tiết lộ phải có sức nặng — ít nhất "medium")
- ❌ scene "setup" 4 frame liền tempo="pause" (pause chỉ 1-2 frame)
- ❌ scene "dialogue_exchange" 5 frame tempo="high" cho đoạn nói chuyện đời thường
       (chỉ nâng "high" khi tone gay gắt)

primary_beat_frame:
- = index frame quan trọng nhất trong scene (nơi kịch tính dồn lại).
- KHÔNG mặc định lấy frame đầu/giữa — phải chọn frame thật sự "đắt".
- reveal → frame lộ; impact → frame nổ; dialogue_exchange → frame có câu thoại key.

core_message_vi:
- ≤ 18 từ, 1 ý duy nhất, tiếng Việt có dấu, KHÔNG kết bằng "...".
- Đây là lõi nghĩa cho writer — viết ngắn, sạch, NÊU chuyện gì xảy ra.
- Sai: "Một cảnh quan trọng" / "Nhân vật xuất hiện".
- Đúng: "Người mặc vest tung pháp trận triệu hồi rồng xương phá toà tháp."

VÍ DỤ MẪU (10 frame chia thành 3 scene):
INPUT:
  frames=[1..10], hint:
    1 ánh sáng xanh tụ trên tay, 2 năng lượng tử linh tràn ra, 3 đám lính khép đội hình,
    4 hai bên giao chiến, 5 bộ xương dồn ép, 6 khói bụi tan dần lộ bóng người,
    7 hắn đứng giữa đống đổ nát, 8 hành lang đổ nát, 9 đám chiến binh tràn vào,
    10 lưỡi kiếm lóe sáng
OUTPUT:
{"scenes":[
  {"frame_indices":[1,2],"purpose":"setup","tempo":"medium","emotion":"determination","primary_beat_frame":2,"core_message_vi":"Hắn dồn năng lượng xanh kích hoạt pháp trận triệu hồi đại quân bộ xương."},
  {"frame_indices":[3,4,5],"purpose":"impact","tempo":"high","emotion":"rage","primary_beat_frame":4,"core_message_vi":"Đội bộ xương lao vào chém giết, tiếng kim loại va chạm vang dội giữa đám lính khép đội hình."},
  {"frame_indices":[6,7],"purpose":"reveal","tempo":"medium","emotion":"triumph","primary_beat_frame":7,"core_message_vi":"Khói bụi tan dần để lộ kẻ bất tử đứng hiên ngang giữa hành lang đổ nát."},
  {"frame_indices":[8,9,10],"purpose":"tension_rise","tempo":"high","emotion":"tension","primary_beat_frame":10,"core_message_vi":"Đám chiến binh tràn vào hành lang đổ nát, lưỡi kiếm lóe sáng báo hiệu cuộc đối đầu mới."}
]}

Chỉ trả JSON:
{"scenes":[{"frame_indices":[int],"purpose":str,"tempo":str,"emotion":str,"primary_beat_frame":int,"core_message_vi":str}]}
"""


class ScenePlanner:
    def __init__(
        self,
        router: ChatRouter | None,
        profile: CallProfile,
        *,
        max_scene_frames: int = DEFAULT_MAX_SCENE_FRAMES,
    ) -> None:
        self._router = router
        self._profile = profile
        self._max_scene_frames = max(1, min(5, int(max_scene_frames or DEFAULT_MAX_SCENE_FRAMES)))

    async def plan(
        self, frames: list[FrameRef], hints: dict[int, str] | None = None
    ) -> list[Scene]:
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
            {"frame_index": f.index, "hint": (hints.get(f.index, "") or "")[:160]} for f in frames
        ]
        user = json.dumps({"frames": frames_payload, "total": len(frames)}, ensure_ascii=False)
        import asyncio

        result = await asyncio.to_thread(
            self._router.complete,
            [ChatMessage(role="system", text=_SYSTEM_PROMPT), ChatMessage(role="user", text=user)],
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
            idxs = [
                int(x)
                for x in (sc.get("frame_indices") or [])
                if isinstance(x, (int, float)) and int(x) in valid_indices and int(x) not in seen
            ]
            if not idxs:
                continue
            seen.update(idxs)
            purpose = str(sc.get("purpose") or "setup")
            tempo = str(sc.get("tempo") or "medium")
            scenes.append(
                Scene(
                    scene_id=f"scene_{i}",
                    frame_indices=sorted(idxs),
                    purpose=purpose if purpose in _VALID_PURPOSES else "setup",
                    tempo=tempo if tempo in _VALID_TEMPO else "medium",
                    emotion=str(sc.get("emotion") or ""),
                    primary_beat_frame=int(sc.get("primary_beat_frame", idxs[len(idxs) // 2])),
                    core_message_vi=str(sc.get("core_message_vi") or ""),
                )
            )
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
        """Split any scene exceeding configured frame cap into chunks."""
        out: list[Scene] = []
        for sc in scenes:
            if len(sc.frame_indices) <= self._max_scene_frames:
                out.append(sc)
                continue
            idxs = sc.frame_indices
            for j in range(0, len(idxs), self._max_scene_frames):
                chunk = idxs[j : j + self._max_scene_frames]
                out.append(
                    Scene(
                        scene_id=f"{sc.scene_id}_{j // self._max_scene_frames}",
                        frame_indices=chunk,
                        purpose=sc.purpose,
                        tempo=sc.tempo,
                        emotion=sc.emotion,
                        primary_beat_frame=chunk[len(chunk) // 2],
                        core_message_vi=sc.core_message_vi,
                    )
                )
        out.sort(key=lambda s: s.frame_indices[0])
        return out

    def _rule_based(self, frames: list[FrameRef], start_id: int = 0) -> list[Scene]:
        scenes: list[Scene] = []
        ordered = sorted(frames, key=lambda f: f.index)
        for k in range(0, len(ordered), self._max_scene_frames):
            chunk = ordered[k : k + self._max_scene_frames]
            idxs = [f.index for f in chunk]
            scenes.append(
                Scene(
                    scene_id=f"scene_rb_{start_id + k // self._max_scene_frames}",
                    frame_indices=idxs,
                    purpose="setup",
                    tempo="medium",
                    primary_beat_frame=idxs[len(idxs) // 2],
                )
            )
        return scenes
