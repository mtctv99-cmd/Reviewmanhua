"""NarrationAgent — hybrid orchestrator for the narration engine v3.

Fixed pipeline skeleton with three LLM/heuristic decision points:

    plan scenes (1 call/batch)
    └─ for each scene:
         ├─ vision (1 multi-image call, <=5 frames)   [D1: re-vision thin frames]
         ├─ rag    (per-scene hybrid retrieve)         [D2: deeper top_k for lore scenes]
         ├─ characters (registry resolve, no LLM)
         └─ for each frame:
              ├─ writer draft
              └─ critic loop (writer<->critic until score>=threshold or max_rounds)  [D3]

Emits the SAME SSE events as the legacy pipeline so the editor live-update
contract is unchanged, and persists via project_service.save_generated_frame_text.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from app_backend.narration.visual_history import append_visual_event, load_visual_history_by_budget

from app_backend.narration.events import (
    BATCH_STAGE_CHANGED,
    FRAME_COMPLETED,
    batch_stage_changed_payload,
    frame_completed_payload,
)
from app_backend.narration.models import (
    CharLocks,
    Draft,
    Evidence,
    FrameRef,
    FrameResult,
    Scene,
)
from app_backend.narration.tools.character_tool import CharacterTool
from app_backend.narration.tools.critic_tool import CriticTool
from app_backend.narration.tools.rag_tool import RagTool
from app_backend.narration.tools.scene_director import SceneDirectorTool
from app_backend.narration.tools.scene_planner import ScenePlanner
from app_backend.narration.tools.vision_tool import VisionTool
from app_backend.narration.tools.writer_tool import WriterTool
from app_backend.story_brain.loader import load_context_pack
from app_backend.story_brain.packer import for_director as brain_for_director
from app_backend.story_brain.packer import for_scene_planner as brain_for_scene_planner
from app_backend.story_brain.packer import for_writer as brain_for_writer

logger = logging.getLogger("MKStudio.Narration.Agent")

_RECENT_WINDOW = 500  # ring-buffer size — trimmed by token budget before sending
_SCENE_HISTORY_WINDOW = 60  # past scenes kept for continuity
_SPEAKER_WINDOW = 200  # speaker refs for pronoun continuity
_WRITER_PREVIOUS_FRAMES_WINDOW = 500  # frames before current; budget trims on send
_REVIEW_SURROUNDING_WINDOW = 50  # frames around a review candidate


_COMPRESS_SYSTEM_PROMPT = """\
Bạn là trợ lý biên kịch manhwa. Nhiệm vụ của bạn là cập nhật và nén bản tóm tắt diễn biến chính của câu chuyện từ đầu chương đến hiện tại.
Đầu vào gồm:
1. Bản tóm tắt cũ (nếu có).
2. Kịch bản chi tiết của các phân cảnh mới nhất.

Hãy tạo ra một bản tóm tắt cốt truyện mới cập nhật:
- Viết bằng tiếng Việt tự nhiên, cực kỳ súc tích (tối đa 150-200 từ).
- Chỉ tập trung vào hành động, sự kiện cốt lõi, sự thay đổi trạng thái của các nhân vật chính.
- TUYỆT ĐỐI KHÔNG chứa thông tin OCR, không chứa lời thoại cụ thể, không chứa ký tự tiếng Trung/tiếng Anh không dịch.
- Không mô tả từng khung hình riêng lẻ mà gộp thành mạch truyện liền mạch.

Đầu ra là đoạn văn duy nhất, không giải thích gì thêm.
"""


@dataclass(slots=True)
class AgentConfig:
    """Tunables for the agent loop (defaults match the design doc)."""

    critic_threshold: float = 7.0
    max_critic_rounds: int = 3
    rag_top_k: int = 6
    rag_deep_top_k: int = 10
    vision_images_per_call: int = 5
    vision_revision_d1: bool = True  # D1: re-vision thin frames single-image
    story_id: str = ""


@dataclass(slots=True)
class _SceneMemory:
    """Compact summary of a finished scene used for continuity hints."""

    scene_id: str
    purpose: str
    tempo: str
    core_message: str
    frame_count: int
    last_visual_event: str = ""
    last_speaker_ref: str = ""
    characters_introduced: list[str] = field(default_factory=list)
    emotion_arc: str = ""
    key_dialogue: str = ""

    def to_line(self) -> str:
        bits = [f"{self.scene_id}", f"{self.purpose}/{self.tempo}", f"{self.frame_count}f"]
        if self.core_message:
            bits.append(f'"{self.core_message}"')
        if self.characters_introduced:
            bits.append("chars: " + ", ".join(self.characters_introduced[:4]))
        if self.emotion_arc:
            bits.append(f"emotion: {self.emotion_arc}")
        if self.key_dialogue:
            bits.append(f'key: "{self.key_dialogue[:60]}"')
        if self.last_speaker_ref:
            bits.append(f"speaker→{self.last_speaker_ref}")
        return " | ".join(bits)


@dataclass(slots=True)
class _RunState:
    """Mutable bookkeeping threaded across scenes/frames within one run.

    The agent feeds these windows back into the writer so it stays aware of:
    - recent narrations (anti-repeat at sentence level)
    - recent openers/connectors (anti-repeat at phrase level)
    - recent speakers (pronoun continuity across scenes, not just frames)
    - scene history (which beats already happened — prevents "introducing"
      the same character twice or replaying the same emotional arc)
    """

    recent_narrations: list[str] = field(default_factory=list)
    recent_openers: list[str] = field(default_factory=list)
    recent_connectors: list[str] = field(default_factory=list)
    recent_speakers: list[str] = field(default_factory=list)
    scene_history: list[_SceneMemory] = field(default_factory=list)
    last_visual_event: str = ""
    last_speaker_ref: str = ""
    last_narration_tail: str = ""
    chapter_progress_summary: str = ""
    recent_visual_events: list[str] = field(default_factory=list)

    def remember(
        self,
        draft: Draft,
        char_locks: CharLocks,
        visual_event: str = "",
        project_dir: Any = None,
        emotion: str = "",
    ) -> None:
        if draft.text:
            self.recent_narrations.append(draft.text)
            self.recent_narrations[:] = self.recent_narrations[-_RECENT_WINDOW:]
            self.last_narration_tail = _tail_sentences(draft.text)
        if draft.opener:
            self.recent_openers.append(draft.opener)
            self.recent_openers[:] = self.recent_openers[-_RECENT_WINDOW:]
        if draft.connector:
            self.recent_connectors.append(draft.connector)
            self.recent_connectors[:] = self.recent_connectors[-_RECENT_WINDOW:]
        if char_locks.speaker_ref:
            self.last_speaker_ref = char_locks.speaker_ref
            if char_locks.speaker_ref not in self.recent_speakers[-3:]:
                self.recent_speakers.append(char_locks.speaker_ref)
                self.recent_speakers[:] = self.recent_speakers[-_SPEAKER_WINDOW:]
        if visual_event:
            self.recent_visual_events.append(f"F{draft.frame_index}: {visual_event}")
            self.recent_visual_events[:] = self.recent_visual_events[-15:]
            append_visual_event(
                project_dir,
                draft.frame_index,
                visual_event,
                characters=char_locks.allowed_names if char_locks else [],
                emotion=emotion,
            )

    def remember_scene(self, scene: Scene, evidence_list: list[Evidence]) -> None:
        last_ev = evidence_list[-1] if evidence_list else None
        first_ev = evidence_list[0] if evidence_list else None

        # Tổng hợp characters từ tất cả frame trong scene (registry IDs +
        # unmatched local refs). Giúp Writer biết "Khương Thái Hằng đã được
        # giới thiệu" mà không cần đọc lại registry.
        chars_seen: list[str] = []
        for ev in evidence_list:
            for cid in ev.characters_visible or []:
                cid_s = str(cid).strip()
                if cid_s and cid_s not in chars_seen:
                    chars_seen.append(cid_s)
            for cand in ev.unmatched_candidates or []:
                if isinstance(cand, dict):
                    ref = str(cand.get("local_ref") or "").strip()
                    if ref and ref not in chars_seen:
                        chars_seen.append(ref)

        # Emotion arc: gom emotion đầu → cuối nếu khác nhau, để Writer biết
        # "scene trước đi từ rage → triumph", tránh lặp tone.
        emotion_arc = ""
        if first_ev and last_ev:
            start_e = (first_ev.emotion or "").strip()
            end_e = (last_ev.emotion or "").strip()
            if start_e and end_e and start_e != end_e:
                emotion_arc = f"{start_e}→{end_e}"
            elif start_e:
                emotion_arc = start_e

        # Key dialogue: chọn dialogue/inner_thought đầu tiên có nội dung —
        # đại diện cho điều quan trọng đã nói trong scene này.
        key_dialogue = ""
        for ev in evidence_list:
            for entry in ev.ocr_typed or []:
                if not isinstance(entry, dict):
                    continue
                if entry.get("type") not in {"dialogue", "inner_thought"}:
                    continue
                txt = str(entry.get("text") or "").strip()
                if txt:
                    key_dialogue = txt
                    break
            if key_dialogue:
                break

        memory = _SceneMemory(
            scene_id=scene.scene_id,
            purpose=scene.purpose,
            tempo=scene.tempo,
            core_message=scene.core_message_vi,
            frame_count=len(evidence_list),
            last_visual_event=last_ev.visual_event if last_ev else "",
            last_speaker_ref=self.last_speaker_ref,
            characters_introduced=chars_seen[:8],
            emotion_arc=emotion_arc,
            key_dialogue=key_dialogue,
        )
        self.scene_history.append(memory)
        self.scene_history[:] = self.scene_history[-_SCENE_HISTORY_WINDOW:]


def _tail_sentences(text: str, max_sentences: int = 2, max_chars: int = 180) -> str:
    """Return the last 1-2 sentences of a narration, for continuation hints.

    Option 2: the agent feeds this back to the Writer so frame N+1 can NOI
    tiep mach cua frame N (dung dai tu / connector) thay vi dung lai boi canh.
    Cat theo dau cau cuoi cung; gioi han do dai de prompt khong phinh.
    """
    clean = (text or "").strip()
    if not clean:
        return ""
    import re as _re

    pieces = _re.split(r"(?<=[.!?\u2026])\s+", clean)
    pieces = [p.strip() for p in pieces if p.strip()]
    if not pieces:
        return clean[-max_chars:]
    tail = " ".join(pieces[-max_sentences:]).strip()
    if len(tail) > max_chars:
        tail = tail[-max_chars:]
    return tail


def _registry_block(registry: dict[str, Any] | None) -> str:
    """Render the character registry with ROLES and appearance for better Vision recognition."""
    if not registry:
        return "(empty — chưa có nhân vật nào)"
    lines: list[str] = [
        "NOTE: Trang phục/màu áo trong descriptors có thể thay đổi theo chap; đừng xem là khóa cứng.",
        "Ưu tiên stable traits: tóc, mắt/khuôn mặt, dáng người, vũ khí, phụ kiện, aura, name tag.",
    ]
    for char_id, entry in registry.items():

        def get(k, default=""):
            if isinstance(entry, dict):
                return entry.get(k, default)
            return getattr(entry, k, default)

        name = get("display_name", "")
        # Protagonist/Antagonist info helps Vision prioritize re-identification
        role = str(get("role", "") or get("role_hint", "")).strip().lower()
        rule = get("usage_rule", "describe_only")

        descriptors = get("visual_descriptors", []) or []
        # Support appearance fields from both legacy and new schema
        appearance = str(get("appearance_summary", "") or get("appearance", "")).strip()
        desc_list = [str(d) for d in descriptors]
        if appearance:
            desc_list.append(appearance)
        desc = ", ".join(desc_list) if desc_list else "none"

        line = f"- {char_id}: {name}"
        if role:
            line += f" (ROLE: {role})"
        line += f" | rule: {rule} | descriptors: [{desc}]"
        lines.append(line)

    return "\n".join(lines)


# Default prosody knobs per scene tempo. The TTS layer (`TtsService`) reads
# ``pre_silence_ms`` and ``post_silence_ms`` to pad audio before/after each
# frame; ``rate`` and ``emphasis`` are advisory for engines that support
# them. Values tuned for Vietnamese drama narration:
#   - PAUSE moments breathe — long lead-in/lead-out so the silence "lands".
#   - HIGH tempo cuts tight — minimal padding so beats stack quickly.
#   - LOW tempo gets a gentle lead-in to set mood without dragging.
_TEMPO_PROSODY: dict[str, dict[str, Any]] = {
    "high": {"pre_silence_ms": 60, "post_silence_ms": 80, "rate": 1.05, "emphasis": "strong"},
    "medium": {"pre_silence_ms": 120, "post_silence_ms": 180, "rate": 1.0, "emphasis": "normal"},
    "low": {"pre_silence_ms": 200, "post_silence_ms": 260, "rate": 0.95, "emphasis": "soft"},
    "pause": {"pre_silence_ms": 320, "post_silence_ms": 420, "rate": 0.9, "emphasis": "soft"},
}

# Purpose → tempo mặc định nếu LLM gán lệch quá lớn so với vision evidence.
# Bảng này dùng làm "fallback nâng cấp" khi importance/tension cao bất thường
# nhưng tempo lại trầm — sai phổ biến khi scene_planner chạy trước vision.
_PURPOSE_DEFAULT_TEMPO: dict[str, str] = {
    "impact": "high",
    "tension_rise": "high",
    "reveal": "medium",
    "character_intro": "medium",
    "dialogue_exchange": "medium",
    "setup": "medium",
    "aftermath": "medium",
    "transition": "low",
}


def _sync_tempo_with_vision(scene: Scene, evidence_list: list[Evidence]) -> str:
    """Re-align ``scene.tempo`` with what Vision actually saw.

    ScenePlanner chạy TRƯỚC vision nên không biết importance/tension thực
    tế của từng frame. Khi vision trả về peak importance >= 0.8 mà tempo
    đang là "low"/"pause", writer sẽ viết hời hợt cho khoảnh khắc cao
    trào — sai về cảm xúc. Hàm này nâng/hạ tempo theo bằng chứng vision:

    - peak >= 0.85 + purpose impact/tension_rise → "high"
    - peak >= 0.80 + tempo low/pause              → "medium" (hoặc "high" nếu purpose action)
    - peak <= 0.25 + tempo high                   → "medium" (giảm bớt nếu vision yên ắng)

    Trả về tempo mới (đã ghi vào ``scene.tempo``). Nếu không cần đổi, trả
    về tempo cũ. Bookkeeping: log từng lần adjust để debug.
    """
    if not evidence_list:
        return scene.tempo
    peaks = [
        max(float(ev.importance_score or 0.0), float(ev.scene_tension or 0.0))
        for ev in evidence_list
    ]
    if not peaks:
        return scene.tempo
    peak = max(peaks)
    avg = sum(peaks) / len(peaks)
    original = scene.tempo
    new_tempo = original

    if peak >= 0.85 and scene.purpose in {"impact", "tension_rise"}:
        new_tempo = "high"
    elif peak >= 0.80 and original in {"low", "pause"}:
        # Cao trào nhưng tempo trầm → nâng lên medium (hoặc high nếu purpose action).
        new_tempo = "high" if scene.purpose in {"impact", "tension_rise"} else "medium"
    elif peak <= 0.25 and original == "high":
        # Vision yên ắng nhưng tempo high → hạ về medium để writer không quá kích động.
        new_tempo = "medium"

    if new_tempo != original:
        logger.info(
            "agent.tempo_synced scene=%s purpose=%s tempo=%s→%s peak=%.2f avg=%.2f",
            scene.scene_id,
            scene.purpose,
            original,
            new_tempo,
            peak,
            avg,
        )
        scene.tempo = new_tempo
    return scene.tempo


def _compute_prosody(scene: Scene, ev: Evidence) -> dict[str, Any]:
    """Derive per-frame prosody hints from scene tempo + frame importance.

    Peak frames (importance >= 0.85) get extra trailing silence so the line
    "rings" before the next frame; transition frames (<= 0.3) get tighter
    padding so the run does not drag. Returned dict is JSON-serialisable so
    it can sit on ``pipeline_state.prosody`` and be picked up by TtsService.
    """
    base = dict(_TEMPO_PROSODY.get(scene.tempo) or _TEMPO_PROSODY["medium"])
    importance = float(ev.importance_score or 0.0)
    tension = float(ev.scene_tension or 0.0)
    peak = max(importance, tension)

    if peak >= 0.85:
        base["post_silence_ms"] = int(base["post_silence_ms"]) + 250
        base["emphasis"] = "strong"
    elif peak <= 0.3:
        base["pre_silence_ms"] = max(40, int(base["pre_silence_ms"]) - 60)
        base["post_silence_ms"] = max(40, int(base["post_silence_ms"]) - 60)

    # Critically thin extraction → keep it short, do not "pause for effect".
    if ev.confidence and ev.confidence < 0.4:
        base["pre_silence_ms"] = min(80, int(base["pre_silence_ms"]))
        base["post_silence_ms"] = min(120, int(base["post_silence_ms"]))

    base["scene_tempo"] = scene.tempo
    base["scene_purpose"] = scene.purpose
    base["importance"] = round(importance, 3)
    base["tension"] = round(tension, 3)
    return base


class NarrationAgent:
    """Coordinates the tools across scenes/frames for one batch run."""

    def __init__(
        self,
        *,
        scene_planner: ScenePlanner,
        vision_tool: VisionTool,
        rag_tool: RagTool,
        character_tool: CharacterTool,
        writer_tool: WriterTool,
        critic_tool: CriticTool,
        learner_tool: Any,
        event_hub: Any,
        scene_director: SceneDirectorTool | None = None,
        config: AgentConfig | None = None,
        registry: dict[str, Any] | None = None,
        story_context_service: Any | None = None,
        project_dir: Any = None,
    ) -> None:
        self._planner = scene_planner
        self._vision = vision_tool
        self._director = scene_director
        self._rag = rag_tool
        self._character = character_tool
        self._writer = writer_tool
        self._critic = critic_tool
        self._learner = learner_tool
        self._event_hub = event_hub
        self._cfg = config or AgentConfig()
        self._registry = registry or {}
        self._story_context_service = story_context_service
        self._project_dir = project_dir

    async def run(
        self,
        frames: list[FrameRef],
        *,
        on_frame: Callable[[FrameResult], Awaitable[None] | None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
        job_id: str | None = None,
    ) -> list[FrameResult]:
        """Run the full hybrid loop. Returns one FrameResult per input frame,
        in input order. Frames after a cancellation are not produced."""
        if frames:
            from app_backend.narration.visual_history import truncate_visual_history
            truncate_visual_history(self._project_dir, frames[0].index)
        self._state = _RunState()
        self._state.recent_visual_events = load_visual_history_by_budget(self._project_dir, max_tokens=30000)
        
        # Nạp chapter progress summary bền vững từ file
        self._state.chapter_progress_summary = ""
        if self._project_dir:
            from pathlib import Path
            prog_file = Path(self._project_dir) / "chapter_progress.txt"
            if prog_file.exists():
                try:
                    self._state.chapter_progress_summary = prog_file.read_text(encoding="utf-8").strip()
                except Exception as exc:
                    logger.warning("agent.load_chapter_progress_failed: %s", exc)
        # Story Brain: load ContextPack cho toàn run
        self._brain_pack = (
            load_context_pack(
                self._cfg.story_id,
                self._story_context_service,
            )
            if self._story_context_service
            else None
        )
        self._brain_block_writer = brain_for_writer(self._brain_pack) if self._brain_pack else ""
        frames_by_index = {f.index: f for f in frames}
        total = len(frames)
        produced: list[FrameResult] = []
        frame_rag_blocks: dict[int, str] = {}
        completed = 0

        # Dual pipeline: chạy Scene Plan + Vision scene đầu song song
        # Vision scene đầu dùng analyze_frames (không cần Scene), Plan xong sẽ align
        max_vision_batch = max(1, min(5, int(self._cfg.vision_images_per_call or 5)))
        pre_frames = frames[:max_vision_batch]
        vision_pipeline: asyncio.Task | None = None
        plan_pipeline: asyncio.Task | None = None

        # Bắt đầu Scene Plan trong background
        await self._emit_stage(0, "plan", "start")
        plan_context = brain_for_scene_planner(self._brain_pack) if self._brain_pack else ""
        try:
            plan_coro = self._planner.plan(frames, story_context=plan_context)
        except TypeError:
            plan_coro = self._planner.plan(frames)
        plan_pipeline = asyncio.create_task(plan_coro)

        # Nếu có đủ frame, bắt đầu Vision batch đầu song song
        if pre_frames:
            vision_pipeline = asyncio.create_task(
                self._vision.analyze_frames(
                    pre_frames,
                    registry_block=_registry_block(self._registry),
                    last_visual_event="",
                    recent_characters=[],
                    recent_emotions=[],
                    recent_narrations=[],
                    recent_visual_events=self._state.recent_visual_events,
                )
            )
            logger.info("agent.dual_pipeline: plan+vision started batch=%d", len(pre_frames))

        # Đợi Scene Plan hoàn thành
        scenes = await plan_pipeline
        plan_pipeline = None
        await self._emit_stage(0, "plan", "done")

        # Merge kết quả pre-vision (nếu có) với scene đầu
        pre_evidence_map: dict[int, Evidence] = {}
        if vision_pipeline is not None:
            try:
                pre_ev_list = await vision_pipeline
                for e in pre_ev_list:
                    pre_evidence_map[e.frame_index] = e
                logger.info("agent.dual_pipeline: pre_vision done frames=%d", len(pre_ev_list))
            except Exception as exc:
                logger.warning("agent.dual_pipeline: pre_vision failed err=%s", exc)
            finally:
                vision_pipeline = None

        # Scene loop với pipeline Vision
        for scene_pos, scene in enumerate(scenes):
            if cancel_check and cancel_check():
                logger.info("agent.cancelled before scene=%s", scene.scene_id)
                break
            scene_frames = [frames_by_index[i] for i in scene.frame_indices if i in frames_by_index]
            if not scene_frames:
                continue

            # Nếu đã có pre-vision, reuse frame tốt; chỉ re-analyze frame thin/missing.
            pre_hits = {f.index: pre_evidence_map.get(f.index) for f in scene_frames}
            if any(ev is not None and not ev.is_thin() for ev in pre_hits.values()):
                await self._emit_stage(scene_pos, "vision", "start")
                block = _registry_block(self._registry)
                recent_chars = self._collect_recent_characters()
                recent_emotions = self._collect_recent_emotions()
                evidence_list = []
                for frame in scene_frames:
                    ev = pre_hits.get(frame.index)
                    if ev is not None and not ev.is_thin():
                        evidence_list.append(ev)
                    else:
                        try:
                            evidence_list.append(
                                await self._vision.analyze_single(
                                    frame,
                                    registry_block=block,
                                    last_visual_event=self._state.last_visual_event,
                                    recent_characters=recent_chars,
                                    recent_emotions=recent_emotions,
                                    recent_narrations=self._state.recent_narrations[-5:],
                                    recent_visual_events=self._state.recent_visual_events,
                                )
                            )
                        except Exception as exc:
                            logger.warning(
                                "agent.pre_vision_single_fallback frame=%d err=%s", frame.index, exc
                            )
                            evidence_list.extend(self._fallback_evidence_for_scene(scene, [frame]))
                    pre_evidence_map.pop(frame.index, None)
                _sync_tempo_with_vision(scene, evidence_list)
                logger.info(
                    "agent.dual_pipeline_partial_hit scene=%s frames=%d",
                    scene.scene_id,
                    len(scene_frames),
                )
                await self._emit_stage(scene_pos, "vision", "done")
            else:
                # Pipeline: nếu Vision scene này đã chạy background từ scene trước, await
                if vision_pipeline is not None:
                    await self._emit_stage(scene_pos, "vision", "start")
                    try:
                        evidence_list = await vision_pipeline
                        thin_count = sum(1 for e in evidence_list if e.is_thin())
                        if thin_count > 0 and thin_count / len(evidence_list) >= 0.4:
                            logger.info(
                                "agent.pipeline_vision_quality_fallback scene=%s thin=%d/%d",
                                scene.scene_id,
                                thin_count,
                                len(evidence_list),
                            )
                            evidence_list = await self._vision_for_scene(scene, scene_frames)
                        else:
                            logger.info(
                                "agent.pipeline_vision_hit scene=%s thin=%d/%d",
                                scene.scene_id,
                                thin_count,
                                len(evidence_list),
                            )
                    except Exception as exc:
                        logger.error(
                            "agent.pipeline_vision_failed scene=%s err=%s -> fallback",
                            scene.scene_id,
                            exc,
                        )
                        evidence_list = self._fallback_evidence_for_scene(scene, scene_frames)
                    finally:
                        vision_pipeline = None
                else:
                    await self._emit_stage(scene_pos, "vision", "start")
                    try:
                        evidence_list = await self._vision_for_scene(scene, scene_frames)
                    except Exception as exc:
                        logger.error(
                            "agent.vision_failed scene=%s err=%s -> fallback", scene.scene_id, exc
                        )
                        evidence_list = self._fallback_evidence_for_scene(scene, scene_frames)

            await self._emit_stage(scene_pos, "context", "start")

            # CharacterTool chạy TRƯỚC Director để Director biết naming policy
            # mà không spoil tên nhân vật chưa được reveal.
            char_locks = self._character.resolve(scene, evidence_list, self._registry)

            # Director pass: sinh DirectorPlan per-frame từ Brain + Evidence + CharLocks
            # Chạy 1 LLM call/scene trước RAG để Writer không phải tự suy luận plot.
            if self._director is not None:
                try:
                    brain_director = brain_for_director(self._brain_pack) if self._brain_pack else ""
                    director_plans = await self._director.direct(
                        scene,
                        evidence_list,
                        char_locks_map=char_locks,
                        brain_block=brain_director,
                        recent_narrations=self._state.recent_narrations,
                    )
                    for ev in evidence_list:
                        ev.director_plan = director_plans.get(ev.frame_index)
                    logger.info(
                        "agent.director_pass.done scene=%s plans=%d",
                        scene.scene_id,
                        len(director_plans),
                    )
                except Exception as exc:
                    logger.warning("agent.director_pass.failed scene=%s err=%s", scene.scene_id, exc)

            rag_block = self._rag_for_scene(scene, evidence_list)
            self._scene_rag_block = rag_block
            for ev in evidence_list:
                frame_rag_blocks[ev.frame_index] = rag_block

            await self._emit_stage(scene_pos, "write", "start")
            for frame_pos, ev in enumerate(evidence_list):
                if cancel_check and cancel_check():
                    logger.info(
                        "agent.cancelled mid-scene=%s frame=%d", scene.scene_id, ev.frame_index
                    )
                    return produced
                surr = [other for other in evidence_list if other.frame_index != ev.frame_index]
                result = await self._process_frame(
                    ev,
                    scene=scene,
                    char_locks=char_locks.get(ev.frame_index, CharLocks()),
                    is_scene_opener=(frame_pos == 0),
                    surrounding_evidence=surr,
                )
                completed += 1
                produced.append(result)
                await self._emit_frame(result, scene_pos, completed, total, job_id)
                if on_frame is not None:
                    maybe = on_frame(result)
                    if maybe is not None:
                        await maybe
                if ev.visual_event:
                    self._state.last_visual_event = ev.visual_event
            self._state.remember_scene(scene, evidence_list)

            # Cập nhật tóm tắt diễn biến cốt truyện (Rolling Context)
            if self._writer and getattr(self._writer, "_router", None):
                try:
                    scene_narrations = [
                        r.narration_text
                        for r in produced
                        if r.frame_index in scene.frame_indices and r.narration_text
                    ]
                    if scene_narrations:
                        await self._update_chapter_progress_summary(scene_narrations)
                except Exception as exc:
                    logger.warning("agent.update_chapter_progress_summary failed: %s", exc)

            # Bắt đầu Vision cho scene TIẾP THEO sau remember_scene để hints có scene vừa xong.
            if scene_pos + 1 < len(scenes):
                next_scene = scenes[scene_pos + 1]
                next_frames = [
                    frames_by_index[i] for i in next_scene.frame_indices if i in frames_by_index
                ]
                if next_frames:
                    vision_pipeline = asyncio.create_task(
                        self._vision_for_scene(next_scene, next_frames)
                    )
                    logger.info(
                        "agent.pipeline_vision_started scene=%s -> scene=%s",
                        scene.scene_id,
                        next_scene.scene_id,
                    )

        # Dọn: await vision pipeline cuối nếu chưa dùng (không ảnh hưởng, tránh task rác)
        if vision_pipeline is not None and not vision_pipeline.done():
            vision_pipeline.cancel()
            try:
                await vision_pipeline
            except (asyncio.CancelledError, Exception):
                pass

        # Review pass cuối: lấy frame có needs_review=True hoặc score thấp,
        # đưa vào Writer.review_rewrite với context rộng quanh frame để
        # đánh giá trong bối cảnh tổng thể và viết lại nếu cần.
        if not (cancel_check and cancel_check()):
            await self._review_pass(
                produced,
                frame_rag_blocks=frame_rag_blocks,
                on_frame=on_frame,
                job_id=job_id,
                total=total,
            )

        return produced

    async def _review_pass(
        self,
        produced: list[FrameResult],
        *,
        frame_rag_blocks: dict[int, str] | None = None,
        on_frame: Callable[[FrameResult], Awaitable[None] | None] | None = None,
        job_id: str | None = None,
        total: int | None = None,
    ) -> None:
        """Self-review song song: các frame cần review được xử lý đồng thời."""
        threshold = float(self._cfg.critic_threshold or 7.0)
        candidates = [
            (i, r)
            for i, r in enumerate(produced)
            if r.needs_review or (r.critic_score and r.critic_score < threshold)
        ]
        if not candidates:
            return

        logger.info(
            "agent.review_pass.start candidates=%d total=%d (parallel)", len(candidates), len(produced)
        )

        from app_backend.narration.models import Evidence
        from app_backend.narration.tools.character_tool import CharLocks

        async def _review_one(pos: int, result: FrameResult) -> None:
            start = max(0, pos - _REVIEW_SURROUNDING_WINDOW)
            end = min(len(produced), pos + _REVIEW_SURROUNDING_WINDOW + 1)
            surrounding = [produced[i].narration_text for i in range(start, end)]

            ev = Evidence(
                frame_index=result.frame_index,
                visual_event=result.visual_event or "",
                scene=result.scene_description or "",
                emotion=result.emotion or "",
                ocr_typed=list(result.ocr_raw_typed or []),
                importance_score=float(result.importance_score or 0.0),
                scene_tension=float(result.scene_tension or 0.0),
                confidence=float(result.vision_confidence or 0.0),
                characters_visible=list(result.characters_visible or []),
                unmatched_candidates=list(result.unmatched_candidates or []),
            )

            try:
                new_text = await self._writer.review_rewrite(
                    result.frame_index,
                    result.narration_text,
                    ev,
                    surrounding_narrations=surrounding,
                    char_locks=CharLocks(),
                    brain_block=self._brain_block_writer,
                    rag_block=(frame_rag_blocks or {}).get(
                        result.frame_index, self._scene_rag_block
                    ),
                )
            except Exception as exc:
                logger.warning("agent.review_pass.failed frame=%d err=%s", result.frame_index, exc)
                return

            new_text = (new_text or "").strip()
            if new_text and new_text != result.narration_text:
                logger.info(
                    "agent.review_pass.rewritten frame=%d old_len=%d new_len=%d",
                    result.frame_index,
                    len(result.narration_text),
                    len(new_text),
                )
                old_text = result.narration_text
                result.narration_text = new_text
                result.needs_review = False
                await self._emit_frame(result, 0, len(produced), total or len(produced), job_id)
                if on_frame is not None:
                    maybe = on_frame(result)
                    if maybe is not None:
                        await maybe
                # Learn lesson from this rewrite
                story_id = self._cfg.story_id or ""
                if story_id and hasattr(self._learner, "extract_lesson"):
                    try:
                        lesson_text = await self._learner.extract_lesson(
                            old_text=old_text,
                            new_text=new_text,
                            issues=result.critic_issues or [],
                        )
                        if lesson_text and self._story_context_service:
                            self._story_context_service.add_lesson(
                                story_id,
                                scope="writer",
                                trigger="review_pass",
                                rule_text=lesson_text,
                            )
                    except Exception as ex:
                        logger.warning("agent.lesson_extract_failed: %s", ex)

        await asyncio.gather(*[_review_one(pos, res) for pos, res in candidates])
        logger.info("agent.review_pass.done")

    # ------------------------------------------------------------------
    # scene-level steps
    # ------------------------------------------------------------------

    def _fallback_evidence_for_scene(
        self, scene: Scene, scene_frames: list[FrameRef]
    ) -> list[Evidence]:
        """Build minimal evidence so a vision failure never drops frames."""
        return [
            Evidence(
                frame_index=frame.index,
                visual_event=scene.core_message_vi
                or "Không đọc được hình rõ, cần kể bám mạch cảnh.",
                scene=scene.core_message_vi or scene.purpose,
                emotion=scene.emotion,
                importance_score=0.3,
                scene_tension=0.0,
                confidence=0.1,
            )
            for frame in scene_frames
        ]

    async def _vision_for_scene(self, scene: Scene, scene_frames: list[FrameRef]) -> list[Evidence]:
        block = _registry_block(self._registry)
        # Middle ground: chỉ chuyển ID + emotion arc gần nhất, không đẩy full
        # evidence — đủ để Vision re-identify mà không bias "thấy như trước".
        recent_chars = self._collect_recent_characters()
        recent_emotions = self._collect_recent_emotions()

        evidence_list = await self._vision.analyze(
            scene,
            scene_frames,
            registry_block=block,
            last_visual_event=self._state.last_visual_event,
            recent_characters=recent_chars,
            recent_emotions=recent_emotions,
            recent_narrations=self._state.recent_narrations[-20:],
            recent_visual_events=self._state.recent_visual_events,
        )
        # D1: re-vision any thin/failed frame on its own for a sharper read.
        if self._cfg.vision_revision_d1:
            by_idx = {f.index: f for f in scene_frames}
            for i, ev in enumerate(evidence_list):
                if ev.is_thin() and ev.frame_index in by_idx:
                    logger.info("agent.d1_revision frame=%d", ev.frame_index)
                    retried = await self._vision.analyze_single(
                        by_idx[ev.frame_index],
                        registry_block=block,
                        last_visual_event=self._state.last_visual_event,
                        recent_characters=recent_chars,
                        recent_emotions=recent_emotions,
                        recent_narrations=self._state.recent_narrations[-20:],
                        recent_visual_events=self._state.recent_visual_events,
                    )
                    if not retried.is_thin():
                        evidence_list[i] = retried
        # Post-process: sync scene.tempo với importance/tension thực tế từ
        # vision. Sửa bug ScenePlanner gán tempo=low cho scene importance=0.85.
        _sync_tempo_with_vision(scene, evidence_list)
        return evidence_list

    def _collect_recent_characters(self) -> list[str]:
        """Aggregate character IDs + recent visual states for Vision hint.

        Vision dùng để re-identify nhân vật quen. Trích xuất trạng thái visual
        gần nhất (quỳ, bị thương, cầm kiếm...) từ core_message/visual_event.
        """
        counts: dict[str, int] = {}
        for memory in self._state.scene_history:
            for char_id in memory.characters_introduced or []:
                cid = str(char_id).strip()
                if cid:
                    counts[cid] = counts.get(cid, 0) + 1
        if not counts:
            return []
        # Sort theo tần suất xuất hiện giảm dần, chỉ lấy top 8.
        ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]

        out: list[str] = []
        for cid, n in ordered:
            # Dò tìm visual state gần nhất của nhân vật này từ history
            entry = self._registry.get(cid) or {}
            name = str(entry.get("display_name") or entry.get("character_reference_lock") or cid).strip().lower()
            rel = entry.get("relationships") or {}
            aliases = str(rel.get("aliases", "")).strip().lower() if isinstance(rel, dict) else ""
            names_to_match = [nm for nm in [name] + [a.strip() for a in aliases.split(",")] if len(nm) > 2]

            recent_state = ""
            for memory in reversed(self._state.scene_history):
                text_to_search = f"{memory.last_visual_event} | {memory.core_message}".strip()
                if not text_to_search:
                    continue
                text_lower = text_to_search.lower()
                if any(nm in text_lower for nm in names_to_match):
                    state_cand = memory.last_visual_event or memory.core_message
                    if state_cand:
                        recent_state = state_cand[:120].strip()
                        break

            if recent_state:
                out.append(f"{cid} ({n}x, recent state: {recent_state})")
            else:
                out.append(f"{cid} ({n}x)")
        return out

    def _collect_recent_emotions(self) -> list[str]:
        """Last 4 scenes' emotion arc — gives Vision tone continuity hint."""
        out: list[str] = []
        for memory in self._state.scene_history:
            arc = (memory.emotion_arc or "").strip()
            if arc:
                out.append(arc)
        return out

    def _rag_for_scene(self, scene: Scene, evidence_list: list[Evidence]) -> str:
        if scene.skip_rag():
            return ""
        # D2: lore-heavy scenes pull a deeper context.
        top_k = self._cfg.rag_deep_top_k if scene.needs_deep_rag() else self._cfg.rag_top_k
        # Set per-scene top_k BEFORE calling retrieve so it actually applies
        # to this scene's query (not the next one's).
        self._rag._top_k = max(1, int(top_k))  # noqa: SLF001 (intentional per-scene tune)
        visual_parts = " ".join(ev.visual_event for ev in evidence_list if ev.visual_event)
        ocr_parts = " ".join(
            str(o.get("text", ""))
            for ev in evidence_list
            for o in (ev.ocr_typed or [])
            if isinstance(o, dict) and (o.get("type") or "") in {"dialogue", "system"}
        )
        char_names = " ".join(c for ev in evidence_list for c in (ev.characters_visible or []))
        query = (
            visual_parts + " " + ocr_parts + " " + char_names + " " + (scene.core_message_vi or "")
        ).strip()
        if not query:
            query = scene.purpose
        char_ids = sorted({c for ev in evidence_list for c in (ev.characters_visible or [])})
        ctx = self._rag.retrieve(
            story_id=self._cfg.story_id,
            query_text=query,
            char_ids=char_ids,
            frame_index=scene.primary_beat_frame or None,
            stage="writer",
        )
        return ctx.to_prompt_block()

    # ------------------------------------------------------------------
    # frame-level step (D3 critic loop)
    # ------------------------------------------------------------------

    async def _process_frame(
        self,
        ev: Evidence,
        *,
        scene: Scene,
        char_locks: CharLocks,
        is_scene_opener: bool = True,
        surrounding_evidence: list | None = None,
    ) -> FrameResult:
        # Raw OCR (đã phân loại từ vision) — Critic dùng để verify Writer
        # đã embed inline đầy đủ. KHÔNG ghép vào output text.
        raw_ocr_block = self._format_ocr_text(ev)

        draft = await self._writer.write(
            ev.frame_index,
            ev,
            rag_block=self._scene_rag_block,
            char_locks=char_locks,
            recent_narrations=self._state.recent_narrations[-30:],
            recent_openers=self._state.recent_openers,
            recent_connectors=self._state.recent_connectors,
            recent_speakers=self._state.recent_speakers,
            scene_history=[m.to_line() for m in self._state.scene_history],
            scene=scene,
            last_speaker_ref=self._state.last_speaker_ref,
            last_visual_event=self._state.last_visual_event,
            previous_tail=self._state.last_narration_tail,
            previous_frames=self._state.recent_narrations[-30:],
            surrounding_evidence=surrounding_evidence,
            is_scene_opener=is_scene_opener,
            brain_block=self._brain_block_writer,
            chapter_progress_summary=self._state.chapter_progress_summary,
            recent_visual_events=self._state.recent_visual_events,
        )

        prosody = _compute_prosody(scene, ev)

        if not draft.text:
            fallback = self._fallback_text(ev)
            self._state.remember(
                Draft(frame_index=ev.frame_index, text=fallback),
                char_locks,
                visual_event=ev.visual_event if ev.visual_event != "extraction_failed" else "",
                project_dir=self._project_dir,
                emotion=ev.emotion,
            )
            return self._build_frame_result(
                ev=ev,
                scene=scene,
                narration_text=fallback,
                critic_score=0.0,
                critic_issues=["writer_empty_fallback"],
                needs_review=True,
                rounds=0,
                speaker_id=draft.speaker_id,
                prosody=prosody,
            )

        # D3: writer<->critic loop, keep the best-scoring text.
        best_text = draft.text
        best_score = -1.0
        best_issues: list[str] = []
        rounds = 0
        needs_review = False
        text = draft.text
        for rounds in range(1, self._cfg.max_critic_rounds + 1):
            report = await self._critic.review(
                ev.frame_index,
                text,
                forbidden_names=char_locks.forbidden_names,
                allowed_names=char_locks.allowed_names,
                recent_openers=self._state.recent_openers,
                recent_narrations=self._state.recent_narrations,
                evidence=ev,
                ocr_text=raw_ocr_block,
                scene=scene,
                rag_block=self._scene_rag_block,
                director_plan=ev.director_plan,
            )
            if report.score > best_score:
                best_score = report.score
                best_text = text
                best_issues = list(report.issues or [])
            if report.passed:
                needs_review = False
                break
            needs_review = True
            repaired = await self._critic.repair(
                text,
                report.issues,
                forbidden_names=char_locks.forbidden_names,
                allowed_names=char_locks.allowed_names,
                evidence=ev,
                ocr_text=raw_ocr_block,
                rag_block=self._scene_rag_block,
                director_plan=ev.director_plan,
            )
            if repaired and repaired != text and rounds == 1 and self._cfg.story_id:
                # Learn from first repair if story_id exists
                story_id = self._cfg.story_id
                if story_id and hasattr(self._learner, "extract_lesson"):
                    try:
                        lesson_text = await self._learner.extract_lesson(
                            old_text=text,
                            new_text=repaired,
                            issues=report.issues or [],
                        )
                        if lesson_text and self._story_context_service:
                            self._story_context_service.add_lesson(
                                story_id,
                                scope="writer",
                                trigger="critic_repair",
                                rule_text=lesson_text,
                            )
                    except Exception:
                        pass
            if not repaired or repaired == text:
                break
            text = repaired

        final_draft = Draft(
            frame_index=ev.frame_index,
            text=best_text,
            opener=draft.opener,
            connector=draft.connector,
            speaker_id=draft.speaker_id,
        )
        self._state.remember(
            final_draft,
            char_locks,
            visual_event=ev.visual_event if ev.visual_event != "extraction_failed" else "",
            project_dir=self._project_dir,
            emotion=ev.emotion,
        )
        return self._build_frame_result(
            ev=ev,
            scene=scene,
            narration_text=best_text,
            critic_score=max(0.0, best_score),
            critic_issues=best_issues,
            needs_review=needs_review,
            rounds=rounds,
            speaker_id=draft.speaker_id,
            prosody=prosody,
        )

    @staticmethod
    def _build_frame_result(
        *,
        ev: Evidence,
        scene: Scene,
        narration_text: str,
        critic_score: float,
        critic_issues: list[str],
        needs_review: bool,
        rounds: int,
        speaker_id: str,
        prosody: dict[str, Any],
    ) -> FrameResult:
        """Assemble FrameResult with full evidence snapshot for audit."""
        return FrameResult(
            frame_index=ev.frame_index,
            narration_text=narration_text,
            critic_score=critic_score,
            critic_issues=list(critic_issues or []),
            needs_review=needs_review,
            rounds=rounds,
            speaker_id=speaker_id,
            scene_id=scene.scene_id,
            scene_purpose=scene.purpose,
            scene_tempo=scene.tempo,
            visual_event=ev.visual_event,
            scene_description=ev.scene,
            emotion=ev.emotion,
            camera_focus=ev.camera_focus,
            importance_score=float(ev.importance_score or 0.0),
            scene_tension=float(ev.scene_tension or 0.0),
            vision_confidence=float(ev.confidence or 0.0),
            ocr_raw_typed=list(ev.ocr_typed or []),
            characters_visible=list(ev.characters_visible or []),
            unmatched_candidates=list(ev.unmatched_candidates or []),
            prosody=dict(prosody or {}),
        )

    @staticmethod
    def _format_ocr_text(ev: Evidence) -> str:
        """Deterministic fallback OCR for ``text_export`` when Writer omits it."""
        lines: list[str] = []
        for entry in ev.ocr_typed or []:
            if not isinstance(entry, dict):
                continue
            kind = str(entry.get("type") or "").strip()
            if kind in {"", "irrelevant"}:
                continue
            text = str(entry.get("text") or "").strip()
            if not text:
                continue
            speaker = str(entry.get("speaker_ref") or entry.get("speaker_id") or "").strip()
            visibility = str(entry.get("speaker_visibility") or "").strip()
            try:
                confidence = float(entry.get("speaker_confidence") or 0.0)
            except (TypeError, ValueError):
                confidence = 0.0
            if kind == "dialogue":
                if visibility == "offscreen":
                    who = "Giọng từ ngoài khung"
                elif confidence < 0.7 or visibility == "ambiguous":
                    who = "Một giọng nói"
                else:
                    who = speaker or "Một giọng nói"
                lines.append(f'{who}: "{text}"')
            elif kind == "inner_thought":
                who = speaker or "Nhân vật"
                lines.append(f'{who} (nghĩ thầm): "{text}"')
            elif kind == "narration":
                lines.append(f"[Lời dẫn] {text}")
            elif kind == "system":
                lines.append(f"[Hệ thống] {text}")
            elif kind == "sound_effect":
                lines.append(f"[Âm thanh] {text}")
            else:
                lines.append(text)
        if lines:
            return "\n".join(lines)
        raw = [str(b).strip() for b in (ev.ocr_blocks or []) if str(b).strip()]
        return "\n".join(raw)

    @staticmethod
    def _fallback_text(ev: Evidence) -> str:
        """Neutral placeholder so frame indices stay aligned downstream."""
        for candidate in (ev.visual_event, ev.scene):
            s = (candidate or "").strip()
            if s and s.lower() != "extraction_failed":
                s = s.rstrip(" .!?…")
                if s:
                    return (s[0].upper() + s[1:] + ".")[:200]
        return "Một khoảnh khắc lặng trôi qua giữa biến động."

    async def _update_chapter_progress_summary(self, new_narrations: list[str]) -> None:
        """Cập nhật tóm tắt tiến trình chương bằng LLM."""
        if not self._writer or not self._writer._router:
            return

        old_summary = self._state.chapter_progress_summary or "Chưa có diễn biến trước đó."
        new_text = "\n".join(new_narrations)

        user_content = (
            f"=== BẢN TÓM TẮT CŨ ===\n{old_summary}\n\n"
            f"=== DIỄN BIẾN MỚI ===\n{new_text}\n\n"
            f"Hãy cập nhật bản tóm tắt cốt truyện mới."
        )

        try:
            from app_backend.narration.ai.chat_port import ChatMessage

            messages = [
                ChatMessage(role="system", text=_COMPRESS_SYSTEM_PROMPT),
                ChatMessage(role="user", text=user_content),
            ]
            result = await asyncio.to_thread(
                self._writer._router.complete,
                messages,
                profile=self._writer._profile,
            )
            summary = (result.text or "").strip()
            if summary:
                self._state.chapter_progress_summary = summary
                logger.info("agent.chapter_progress_summary updated: %s", summary[:120])
                if self._project_dir:
                    try:
                        from pathlib import Path
                        prog_file = Path(self._project_dir) / "chapter_progress.txt"
                        prog_file.write_text(summary, encoding="utf-8")
                    except Exception as exc:
                        logger.warning("agent.save_chapter_progress_failed: %s", exc)
        except Exception as exc:
            logger.warning("agent.compress_progress_summary failed, keeping old: %s", exc)

    # ------------------------------------------------------------------
    # SSE
    # ------------------------------------------------------------------

    async def _emit_stage(self, scene_index: int, stage: str, status: str) -> None:
        await self._publish(
            BATCH_STAGE_CHANGED,
            batch_stage_changed_payload(batch_index=scene_index, stage=stage, status=status),
        )

    async def _emit_frame(
        self, result: FrameResult, scene_index: int, completed: int, total: int, job_id: str | None
    ) -> None:
        await self._publish(
            FRAME_COMPLETED,
            frame_completed_payload(
                frame_index=result.frame_index,
                narration_text=result.narration_text,
                batch_index=scene_index,
                batch_progress=f"{completed}/{total}",
                job_id=job_id,
                critic_score=result.critic_score,
                needs_review=result.needs_review,
            ),
        )

    async def _publish(self, event: str, payload: dict) -> None:
        if self._event_hub is None:
            return
        try:
            await self._event_hub.publish(event, payload)
        except Exception:  # SSE must never break a run
            logger.exception("agent.publish_failed event=%s", event)
