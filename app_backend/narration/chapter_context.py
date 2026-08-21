"""ChapterContext & SlidingCompactor — 4-Tầng Bộ Nhớ Phân Tầng Chống Tràn Context (Tier 2).

4 Cấp độ Ký ức (Hierarchical Story Memory):
- Cấp 1 (GlobalMemory): Bối cảnh thế giới, CharacterBible, forbidden terms, style guide.
- Cấp 2 (ChapterMemory): Tiến trình chapter, chapter goal, rolling_summary (<5000 chars), milestones.
- Cấp 3 (SceneMemory): Cửa sổ trượt 10 frame gần nhất, recent_narrations, compressed_scene_history.
- Cấp 4 (PageFrameMemory): Dữ kiện chi tiết của từng frame, evidence, plan, writer guidance, OCR lines.

SlidingCompactor:
- Nén trượt ký ức lũy kế, đảm bảo tổng prompt tokens luôn < 4000 tokens và rolling_summary <= 5000 chars.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app_backend.narration.models import (
    ChapterMemory,
    FrameEvidence,
    FrameSummary,
    GlobalMemory,
    PageFrameMemory,
    SceneContext,
    SceneMemory,
)

if TYPE_CHECKING:
    from app_backend.narration.character_bible import CharacterBible

logger = logging.getLogger("MKStudio.Narration.ChapterContext")

_MAX_LONG_TERM_CHARS = 5000
_WRITER_CHAPTER_CHARS = 1000
_WRITER_HISTORY_CHARS = 1500
_WRITER_CURRENT_CHARS = 500
_WRITER_RECENT_NARRATIONS = 3
_WRITER_NARRATION_CHARS = 120


# ── SlidingCompactor (Tier 2 Story Memory) ──────────────────────────────────


class SlidingCompactor:
    """Thuật toán nén trượt ký ức lũy kế (Sliding Compaction).

    Đảm bảo:
    1. rolling_summary <= 5000 ký tự (mặc định MAX_CHARS = 5000).
    2. Tổng tokens ước tính luôn < 4000 tokens per call (ngay cả trên 500-1000 frames).
    3. Tỉa bớt (prune) các dòng cũ nhất khi vượt ngưỡng, giữ lại các cột mốc quan trọng (Milestones / High Importance).
    """

    MAX_CHARS_DEFAULT: int = 5000
    MAX_TOKENS_DEFAULT: int = 3800  # Ngưỡng an toàn tuyệt đối < 4000 tokens

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Ước lượng token count cho văn bản tiếng Việt & Markdown.

        Tiếng Việt có dấu và từ ghép thường mất khoảng 1 token cho mỗi 3.2 - 3.5 ký tự.
        """
        if not text:
            return 0
        char_tokens = len(text) / 3.2
        word_tokens = len(text.split()) * 0.25
        return max(1, int(char_tokens + word_tokens))

    @classmethod
    def compact(
        cls,
        rolling_summary: str,
        new_events: list[str] | str,
        *,
        max_chars: int = MAX_CHARS_DEFAULT,
        max_tokens: int = MAX_TOKENS_DEFAULT,
        milestones: list[str] | None = None,
    ) -> str:
        """Nén trượt rolling summary và các sự kiện mới thành chuỗi tóm tắt tuân thủ budget."""
        lines: list[str] = []
        if rolling_summary:
            lines.extend([line for line in rolling_summary.split("\n") if line.strip()])

        if isinstance(new_events, list):
            lines.extend([e.strip() for e in new_events if e and e.strip()])
        elif isinstance(new_events, str) and new_events.strip():
            lines.extend([line for line in new_events.split("\n") if line.strip()])

        if not lines:
            return ""

        pruned_lines = cls.prune_history(
            lines,
            max_chars=max_chars,
            max_tokens=max_tokens,
            pinned_milestones=milestones,
        )
        return "\n".join(pruned_lines)

    @classmethod
    def prune_history(
        cls,
        lines: list[str],
        *,
        max_chars: int = MAX_CHARS_DEFAULT,
        max_tokens: int = MAX_TOKENS_DEFAULT,
        pinned_milestones: list[str] | None = None,
    ) -> list[str]:
        """Tỉa bớt các dòng cũ nhất từ đầu danh sách để thỏa mãn budget ký tự và tokens."""
        if not lines:
            return []

        active_lines = list(lines)
        pinned_set = set(pinned_milestones or [])

        def _within_budget(test_lines: list[str]) -> bool:
            joined = "\n".join(test_lines)
            if len(joined) > max_chars:
                return False
            if cls.estimate_tokens(joined) > max_tokens:
                return False
            return True

        if _within_budget(active_lines):
            return active_lines

        # Tỉa từ cũ nhất (đầu list) đến mới nhất
        while len(active_lines) > 1 and not _within_budget(active_lines):
            cand = active_lines[0]
            is_pinned = any(m in cand for m in pinned_set)
            if is_pinned and len(active_lines) > len(pinned_set):
                # Giữ lại milestone nếu còn các dòng khác để tỉa
                active_lines.pop(1 if len(active_lines) > 1 else 0)
            else:
                active_lines.pop(0)

        # Trường hợp 1 dòng đơn lẻ vẫn vượt quá max_chars
        if len(active_lines) == 1 and not _within_budget(active_lines):
            single = active_lines[0]
            active_lines = [single[-max_chars:]]

        return active_lines


# ── FrameStore ──────────────────────────────────────────────────────────────


@dataclass
class FrameStore:
    """Lưu FrameSummary cho TẤT CẢ frames trong chapter."""

    _summaries: dict[int, FrameSummary] = field(default_factory=dict)

    def add(self, frame_index: int, summary: FrameSummary) -> None:
        self._summaries[frame_index] = summary

    def get(self, frame_index: int) -> FrameSummary | None:
        return self._summaries.get(frame_index)

    def all_sorted(self) -> list[FrameSummary]:
        return [self._summaries[k] for k in sorted(self._summaries)]

    def render_recent(self, n: int = 2, max_chars: int = 500) -> str:
        """Render N frame gần nhất, tối đa max_chars ký tự."""
        indices = sorted(self._summaries.keys())[-n:]
        if not indices:
            return "  (chưa có dữ liệu frame trước)"

        lines = []
        for idx in indices:
            s = self._summaries[idx]
            line = f"  F{idx}: {s.visual_event}"
            if s.dialogue:
                diag = "; ".join(d[:60] for d in s.dialogue[:2])
                line += f' — "{diag}"'
            if s.emotion:
                line += f" [{s.emotion}]"
            lines.append(line)

        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars] + "..."
        return text

    def render_frame(self, frame_index: int, max_chars: int = 500) -> str:
        """Render 1 frame cụ thể."""
        s = self._summaries.get(frame_index)
        if not s:
            return f"  (chưa có dữ liệu frame {frame_index})"

        lines = [f"  Hành động: {s.visual_event}"]
        if s.characters:
            lines.append(f"  Nhân vật: {', '.join(s.characters)}")
        if s.actions:
            lines.append("  Hành động chi tiết:")
            for a in s.actions[:3]:
                lines.append(f"    • {a}")
        if s.dialogue:
            lines.append("  OCR text:")
            for d in s.dialogue[:3]:
                lines.append(f'    • "{d}"')
        if s.emotion:
            lines.append(f"  Cảm xúc: {s.emotion}")
        return "\n".join(lines)

    def render_all_token_budget(self, max_chars: int = 1000) -> str:
        """Render TẤT CẢ summaries nhưng giới hạn token.
        Ưu tiên frame gần nhất, skip frame cũ nếu quá token."""
        items = self.all_sorted()
        if not items:
            return "(chưa có dữ liệu)"

        budget = max_chars
        parts: list[str] = []

        # Render từ mới nhất → cũ nhất
        for s in reversed(items):
            line = f"F{s.frame_index}: {s.visual_event}"
            if s.dialogue:
                line += f' "{s.dialogue[0][:50]}"'
            line += f" [{s.emotion}]"

            if len("\n".join(parts)) + len(line) + 1 > budget:
                break
            parts.append(line)

        parts.reverse()
        return "\n".join(parts)


# ── ChapterContext (4-Level Living Memory) ──────────────────────────────────


@dataclass
class ChapterContext:
    """Bộ nhớ sống 4 cấp độ — update sau mỗi frame/scene, inject vào mọi AI call.

    4 Cấp độ Ký ức:
    - Cấp 1 (GlobalMemory): Bối cảnh thế giới, CharacterBible, forbidden terms, style guide.
    - Cấp 2 (ChapterMemory): Tiến trình chapter, chapter goal, rolling_summary (<5000 chars), milestones.
    - Cấp 3 (SceneMemory): Cửa sổ trượt 10 frame gần nhất, recent_narrations, compressed_scene_history.
    - Cấp 4 (PageFrameMemory): Dữ kiện chi tiết của từng frame, evidence, plan, writer guidance, OCR lines.
    """

    story_id: str = ""
    chapter_summary: str = ""
    character_states: dict[str, str] = field(default_factory=dict)
    key_events: list[str] = field(default_factory=list)
    emotional_arc: list[str] = field(default_factory=list)
    narrations: list[str] = field(default_factory=list)
    scene_summaries: list[str] = field(default_factory=list)

    frame_store: FrameStore = field(default_factory=FrameStore)
    _bible: CharacterBible | None = None
    _total_frames: int = 0

    # ── 4-Tier Memory Components ──
    global_memory: GlobalMemory = field(default_factory=GlobalMemory)
    chapter_memory: ChapterMemory = field(default_factory=ChapterMemory)
    scene_memory: SceneMemory = field(default_factory=SceneMemory)
    page_memories: dict[int, PageFrameMemory] = field(default_factory=dict)
    compactor: SlidingCompactor = field(default_factory=SlidingCompactor)

    def __post_init__(self) -> None:
        if self.story_id and not self.global_memory.story_id:
            self.global_memory.story_id = self.story_id
        if self.chapter_summary and not self.chapter_memory.rolling_summary:
            self.chapter_memory.rolling_summary = self.chapter_summary

    # ── 4-Tier Lifecycle & Accessors ────────────────────────────

    def set_global_memory(self, gm: GlobalMemory) -> None:
        """Thiết lập Global Memory (Cấp 1)."""
        self.global_memory = gm
        if gm.story_id:
            self.story_id = gm.story_id

    def get_global_memory(self) -> GlobalMemory:
        """Truy xuất Global Memory (Cấp 1)."""
        return self.global_memory

    def update_chapter_memory(
        self,
        chapter_index: int | None = None,
        chapter_goal: str | None = None,
        new_events: list[str] | str | None = None,
        milestone: str | None = None,
        character_states: dict[str, Any] | None = None,
    ) -> ChapterMemory:
        """Cập nhật Chapter Memory (Cấp 2) và tự động nén trượt."""
        if chapter_index is not None:
            self.chapter_memory.chapter_index = chapter_index
        if chapter_goal is not None:
            self.chapter_memory.chapter_goal = chapter_goal
        if milestone and milestone not in self.chapter_memory.key_milestones:
            self.chapter_memory.key_milestones.append(milestone)
        if character_states:
            self.chapter_memory.character_states.update(character_states)

        if new_events:
            self.chapter_memory.rolling_summary = self.compactor.compact(
                self.chapter_memory.rolling_summary,
                new_events,
                milestones=self.chapter_memory.key_milestones,
            )
            self.chapter_summary = self.chapter_memory.rolling_summary

        return self.chapter_memory

    def get_chapter_memory(self) -> ChapterMemory:
        """Truy xuất Chapter Memory (Cấp 2)."""
        return self.chapter_memory

    def update_scene_memory(
        self,
        scene_id: str,
        scene_goal: str = "",
        frame_indices: list[int] | None = None,
        recent_narrations: list[str] | None = None,
        compressed_scene_history: str = "",
        energy_curve: list[float] | None = None,
        current_beat: str = "",
    ) -> SceneMemory:
        """Cập nhật Scene Memory (Cấp 3 - Cửa sổ 10 frames)."""
        self.scene_memory.scene_id = scene_id
        if scene_goal:
            self.scene_memory.scene_goal = scene_goal
        if frame_indices is not None:
            self.scene_memory.frame_indices = list(frame_indices)
        if recent_narrations is not None:
            self.scene_memory.recent_narrations = list(recent_narrations)
        if compressed_scene_history:
            self.scene_memory.compressed_scene_history = compressed_scene_history
        if energy_curve is not None:
            self.scene_memory.energy_curve = list(energy_curve)
        if current_beat:
            self.scene_memory.current_beat = current_beat
        return self.scene_memory

    def get_scene_memory(self) -> SceneMemory:
        """Truy xuất Scene Memory (Cấp 3)."""
        return self.scene_memory

    def set_page_memory(self, frame_index: int, page_memory: PageFrameMemory) -> None:
        """Ghi nhận Page/Frame Memory (Cấp 4)."""
        self.page_memories[frame_index] = page_memory

    def get_page_memory(self, frame_index: int) -> PageFrameMemory | None:
        """Truy xuất Page/Frame Memory (Cấp 4)."""
        return self.page_memories.get(frame_index)

    def compact_rolling_summary(self, new_events: list[str] | str) -> str:
        """Thực thi Sliding Compaction trên toàn bộ context."""
        compacted = self.compactor.compact(
            self.chapter_summary or self.chapter_memory.rolling_summary,
            new_events,
            milestones=self.chapter_memory.key_milestones,
        )
        self.chapter_summary = compacted
        self.chapter_memory.rolling_summary = compacted
        return compacted

    # ── Legacy Update methods ───────────────────────────────────

    def set_total_frames(self, total: int) -> None:
        self._total_frames = total

    def set_bible(self, bible: CharacterBible | None) -> None:
        self._bible = bible
        if bible and not self.global_memory.character_bible:
            self.global_memory.character_bible = bible

    def add_narration(self, text: str) -> None:
        if text:
            self.narrations.append(text)
            self.scene_memory.recent_narrations.append(text)
            if len(self.scene_memory.recent_narrations) > 10:
                self.scene_memory.recent_narrations.pop(0)

    def update_from_evidence(
        self,
        frame_index: int,
        visual_event: str,
        characters_visible: list[str],
        ocr_typed: list[dict],
        emotion: str,
        importance_score: float,
        *,
        event_summary: str = "",
    ) -> FrameSummary:
        """Build FrameSummary from live pipeline Evidence, store in FrameStore & PageFrameMemory."""
        diag = [
            t.get("text", "") for t in ocr_typed if t.get("type") in ("dialogue", "inner_thought")
        ]
        speaker = next(
            (
                t.get("speaker_id", "")
                for t in ocr_typed
                if t.get("type") in ("dialogue", "inner_thought")
                and t.get("speaker_id")
                and not str(t["speaker_id"]).startswith("unknown")
            ),
            "",
        )

        summary = FrameSummary(
            frame_index=frame_index,
            visual_event=visual_event,
            characters=list(characters_visible),
            actions=[],
            dialogue=diag,
            emotion=emotion,
            speaker=speaker,
            compressed_summary="",
        )
        self.frame_store.add(frame_index, summary)

        # Cập nhật PageFrameMemory (Cấp 4)
        ev_obj = FrameEvidence(
            frame_index=frame_index,
            visual_event=visual_event,
            ocr_typed=ocr_typed,
            characters_visible=list(characters_visible),
            emotion=emotion,
            importance_score=importance_score,
            confidence=0.9,
        )
        pfm = PageFrameMemory(
            frame_index=frame_index,
            evidence=ev_obj,
            raw_ocr_lines=diag,
        )
        self.page_memories[frame_index] = pfm

        # Update character_states ngay lập tức
        for cid in characters_visible:
            if cid:
                self.character_states[cid] = visual_event[:80]
                self.chapter_memory.character_states[cid] = visual_event[:80]

        # Key events tích lũy (importance >= 0.7)
        if importance_score >= 0.7 and visual_event:
            ev = f"F{frame_index}: {visual_event[:60]}"
            if ev not in self.key_events:
                self.key_events.append(ev)

        # Event summary → emotional arc heuristic
        if event_summary:
            self.key_events.append(f"F{frame_index}: {event_summary[:80]}")

        return summary

    def update_character_state(self, char_id: str, state: str) -> None:
        if char_id and state:
            self.character_states[char_id] = state[:80]
            self.chapter_memory.character_states[char_id] = state[:80]

    def update_from_scene(self, scene: SceneContext) -> None:
        """Update long-term context từ 1 scene hoàn chỉnh."""
        if not scene.vision_outputs:
            return

        # ── Character states ──────────────────────────────────────
        for vo in scene.vision_outputs:
            for cd in vo.characters:
                cid = cd.get("id", "")
                if cid:
                    self.character_states[cid] = vo.visual_event[:80]
                    self.chapter_memory.character_states[cid] = vo.visual_event[:80]

        # ── Key events (importance >= 0.7) ────────────────────────
        for vo in scene.vision_outputs:
            if vo.importance_score >= 0.7 and vo.visual_event:
                ev = f"F{vo.frame_index}: {vo.visual_event[:60]}"
                if ev not in self.key_events:
                    self.key_events.append(ev)

        # ── Emotional arc ─────────────────────────────────────────
        emotions = [v.emotion for v in scene.vision_outputs if v.emotion]
        if emotions:
            proto = max(set(emotions), key=emotions.count)
            if not self.emotional_arc or self.emotional_arc[-1] != proto:
                self.emotional_arc.append(proto)

        # ── Chapter summary với Sliding Compactor ─────────────────
        if scene.summary:
            clean = scene.summary.strip()
            if clean:
                self.compact_rolling_summary(clean)

    def load_previous_context(
        self,
        story_context_service: Any,
        story_id: str,
        current_chapter_index: int,
        max_previous: int = 3,
    ) -> None:
        """Load rolling_summaries từ các chapter trước, seed vào chapter_summary."""
        if not story_id or not story_context_service:
            return
        try:
            chapters = story_context_service.get_chapters(story_id)
        except Exception:
            return

        prev = [ch for ch in chapters if int(ch.get("chapter_index", 0)) < current_chapter_index]
        if not prev:
            return

        summaries = []
        for ch in sorted(prev, key=lambda x: int(x.get("chapter_index", 0)))[-max_previous:]:
            s = (ch.get("rolling_summary") or "").strip()
            if s:
                idx = ch.get("chapter_index", "?")
                summaries.append(f"[Chương {idx}] {s}")

        if summaries:
            self.chapter_summary = "\n\n".join(summaries)
            self.chapter_memory.rolling_summary = self.chapter_summary
            logger.info(
                "chapter_context.loaded %d previous chapters for story=%s cur_ch=%d",
                len(summaries),
                story_id,
                current_chapter_index,
            )

    # ── Render methods ──────────────────────────────────────────

    def render_story_position(self) -> str:
        if self._total_frames <= 0:
            return "Chưa xác định"
        done = len(self.narrations)
        pct = int(done / self._total_frames * 100) if self._total_frames > 0 else 0
        scene_count = len(self.scene_summaries) + 1
        return f"Tỷ lệ: {pct}% ({done}/{self._total_frames} frames) | Scene thứ {scene_count}"

    def render_recent_narrations(self, n: int = 3) -> str:
        if not self.narrations:
            return "  (chưa có narration)"
        lines = []
        for text in self.narrations[-n:]:
            lines.append(f"  • {text[:120]}")
        return "\n".join(lines)

    def _render_active_characters(self) -> str:
        """Render active characters with name rules (unlocked = callable)."""
        if not self.character_states:
            return "  (chưa có nhân vật nào được xác nhận)"
        lines = []
        for cid, state in self.character_states.items():
            entry = self._bible.get(cid) if self._bible else None
            if entry:
                status = "✓" if entry.unlocked else "✗"
                name = entry.canonical_name if entry.unlocked else entry.display_name
                line = f"  {status} {name}: {state[:60]}"
                if entry.role:
                    line += f" ({entry.role})"
            else:
                name = cid.replace("_", " ").title()
                line = f"  ? {name}: {state[:60]}"
            lines.append(line)
        return "\n".join(lines)

    def render_all_frames_history(
        self, current_frame_index: int, max_chars: int = 1500
    ) -> str:
        """Render tóm tắt diễn biến 1 câu của tất cả các frame trước đó, giới hạn token."""
        items = [s for s in self.frame_store.all_sorted() if s.frame_index < current_frame_index]
        if not items:
            return "  (chưa có diễn biến trước)"

        budget = max_chars
        parts: list[str] = []

        for s in reversed(items):
            event_desc = s.compressed_summary or s.visual_event
            line = f"  F{s.frame_index}: {event_desc}"
            if s.dialogue:
                diag = "; ".join(d[:40] for d in s.dialogue[:1])
                if diag:
                    line += f' — "{diag}"'

            current_len = sum(len(p) + 1 for p in parts)
            if current_len + len(line) + 1 > budget:
                break
            parts.append(line)

        parts.reverse()
        return "\n".join(parts)

    def render_hierarchical_context(
        self,
        frame_index: int,
        token_budget: int = 3500,
    ) -> str:
        """Render toàn bộ 4 cấp độ ký ức phân tầng có kiểm soát ngân sách token nghiêm ngặt (<4000 tokens).

        Phân bổ ngân sách token:
        - Cấp 1 (Global Memory): ~500 tokens
        - Cấp 2 (Chapter Memory): ~1000 tokens
        - Cấp 3 (Scene Memory): ~800 tokens
        - Cấp 4 (Page / Frame Memory): ~700 tokens
        """
        lines: list[str] = []

        # ── CẤP 1: GLOBAL MEMORY ──
        lines.append("=== [CẤP 1: GLOBAL MEMORY - THẾ GIỚI & NHÂN VẬT] ===")
        if self.global_memory.world_setting:
            lines.append(f"• Bối cảnh thế giới: {self.global_memory.world_setting[:400]}")
        if self.global_memory.style_guide:
            lines.append(f"• Quy tắc văn phong: {self.global_memory.style_guide[:300]}")
        if self.global_memory.forbidden_terms:
            lines.append(f"• Từ cấm kỵ: {', '.join(self.global_memory.forbidden_terms[:10])}")
        lines.append("• Trạng thái nhân vật:")
        lines.append(self._render_active_characters())
        lines.append("")

        # ── CẤP 2: CHAPTER MEMORY ──
        lines.append("=== [CẤP 2: CHAPTER MEMORY - DIỄN BIẾN TOÀN BỘ CHƯƠNG] ===")
        if self.chapter_memory.chapter_goal:
            lines.append(f"• Mục tiêu chương: {self.chapter_memory.chapter_goal}")
        lines.append(
            f"• Tóm tắt lũy kế: {self.chapter_memory.rolling_summary[:_MAX_LONG_TERM_CHARS] or self.chapter_summary[:_MAX_LONG_TERM_CHARS] or 'Mở đầu chương.'}"
        )
        if self.chapter_memory.key_milestones:
            lines.append(
                f"• Cột mốc chính: {'; '.join(self.chapter_memory.key_milestones[-5:])}"
            )
        lines.append("")

        # ── CẤP 3: SCENE MEMORY ──
        lines.append("=== [CẤP 3: SCENE MEMORY - 10 FRAMES GẦN NHẤT] ===")
        if self.scene_memory.scene_goal:
            lines.append(f"• Mục đích phân cảnh: {self.scene_memory.scene_goal}")
        lines.append("• Diễn biến chuỗi tranh gần nhất:")
        lines.append(self.render_all_frames_history(frame_index, max_chars=_WRITER_HISTORY_CHARS))
        if self.narrations:
            lines.append("• Lời dẫn các frame vừa qua:")
            for n in self.narrations[-_WRITER_RECENT_NARRATIONS:]:
                lines.append(f"  - {n[:_WRITER_NARRATION_CHARS]}")
        lines.append("")

        # ── CẤP 4: PAGE / FRAME MEMORY ──
        lines.append(f"=== [CẤP 4: PAGE/FRAME MEMORY - FRAME {frame_index}] ===")
        lines.append(self.frame_store.render_frame(frame_index, max_chars=_WRITER_CURRENT_CHARS))
        lines.append("")

        rendered = "\n".join(lines)
        if self.compactor.estimate_tokens(rendered) > token_budget:
            # Thu nhỏ lịch sử nếu vượt budget
            logger.info("Hierarchical context exceeds token budget, pruning history...")
            lines = rendered.split("\n")
            pruned = self.compactor.prune_history(lines, max_tokens=token_budget)
            rendered = "\n".join(pruned)

        return rendered

    def render_for_unified(self, frame_index: int) -> str:
        """Context block for the Unified Multimodal prompt."""
        lines = []
        lines.append("=== TOÀN BỘ CHUYỆN ĐẾN GIỜ ===")
        lines.append(
            self.chapter_summary[:500]
            or self.chapter_memory.rolling_summary[:500]
            or "Mở đầu chapter mới."
        )
        lines.append("")

        lines.append("=== NHÂN VẬT HOẠT ĐỘNG ===")
        lines.append(self._render_active_characters())
        lines.append("")

        lines.append("=== LỊCH SỬ DIỄN BIẾN TOÀN BỘ CÁC FRAME TRƯỚC (NÉN 1 CÂU) ===")
        lines.append(self.render_all_frames_history(frame_index, max_chars=1500))
        lines.append("")

        return "\n".join(lines)

    def render_for_writer(self, frame_index: int) -> str:
        """Trimmed context block for Writer prompt — chapter memory & history."""
        current = self.frame_store.get(frame_index)

        lines = []
        lines.append("=== TOÀN BỘ CHUYỆN ĐẾN GIỜ ===")
        lines.append(
            self.chapter_summary[:_WRITER_CHAPTER_CHARS]
            or self.chapter_memory.rolling_summary[:_WRITER_CHAPTER_CHARS]
            or "Mở đầu chapter mới."
        )
        lines.append("")

        lines.append("=== LỊCH SỬ DIỄN BIẾN TOÀN BỘ CÁC FRAME TRƯỚC ===")
        lines.append(self.render_all_frames_history(frame_index, max_chars=_WRITER_HISTORY_CHARS))
        lines.append("")

        if current:
            lines.append(f"=== FRAME NÀY ({frame_index}) ===")
            lines.append(
                self.frame_store.render_frame(frame_index, max_chars=_WRITER_CURRENT_CHARS)
            )
            lines.append("")

        if self.narrations:
            lines.append("=== NARRATION GẦN ĐÂY ===")
            for n in self.narrations[-_WRITER_RECENT_NARRATIONS:]:
                lines.append(f"  • {n[:_WRITER_NARRATION_CHARS]}")
            lines.append("")

        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        """Serialize ChapterContext for SQLite checkpointing."""
        return {
            "story_id": self.story_id,
            "chapter_summary": self.chapter_summary,
            "character_states": self.character_states,
            "key_events": self.key_events,
            "emotional_arc": self.emotional_arc,
            "narrations": self.narrations,
            "global_memory": {
                "story_id": self.global_memory.story_id,
                "world_setting": self.global_memory.world_setting,
                "style_guide": self.global_memory.style_guide,
                "forbidden_terms": self.global_memory.forbidden_terms,
            },
            "chapter_memory": {
                "chapter_index": self.chapter_memory.chapter_index,
                "chapter_goal": self.chapter_memory.chapter_goal,
                "rolling_summary": self.chapter_memory.rolling_summary,
                "key_milestones": self.chapter_memory.key_milestones,
                "character_states": self.chapter_memory.character_states,
            },
            "scene_memory": {
                "scene_id": self.scene_memory.scene_id,
                "scene_goal": self.scene_memory.scene_goal,
                "frame_indices": self.scene_memory.frame_indices,
                "recent_narrations": self.scene_memory.recent_narrations,
                "compressed_scene_history": self.scene_memory.compressed_scene_history,
                "energy_curve": self.scene_memory.energy_curve,
                "current_beat": self.scene_memory.current_beat,
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChapterContext:
        """Deserialize ChapterContext from dictionary snapshot."""
        ctx = cls(
            story_id=data.get("story_id", ""),
            chapter_summary=data.get("chapter_summary", ""),
            character_states=data.get("character_states", {}),
            key_events=data.get("key_events", []),
            emotional_arc=data.get("emotional_arc", []),
            narrations=data.get("narrations", []),
        )
        if "global_memory" in data and isinstance(data["global_memory"], dict):
            gm = data["global_memory"]
            ctx.global_memory = GlobalMemory(
                story_id=gm.get("story_id", ""),
                world_setting=gm.get("world_setting", ""),
                style_guide=gm.get("style_guide", ""),
                forbidden_terms=gm.get("forbidden_terms", []),
            )
        if "chapter_memory" in data and isinstance(data["chapter_memory"], dict):
            cm = data["chapter_memory"]
            ctx.chapter_memory = ChapterMemory(
                chapter_index=cm.get("chapter_index", 1),
                chapter_goal=cm.get("chapter_goal", ""),
                rolling_summary=cm.get("rolling_summary", ""),
                key_milestones=cm.get("key_milestones", []),
                character_states=cm.get("character_states", {}),
            )
        if "scene_memory" in data and isinstance(data["scene_memory"], dict):
            sm = data["scene_memory"]
            ctx.scene_memory = SceneMemory(
                scene_id=sm.get("scene_id", ""),
                scene_goal=sm.get("scene_goal", ""),
                frame_indices=sm.get("frame_indices", []),
                recent_narrations=sm.get("recent_narrations", []),
                compressed_scene_history=sm.get("compressed_scene_history", ""),
                energy_curve=sm.get("energy_curve", []),
                current_beat=sm.get("current_beat", ""),
            )
        return ctx


__all__ = [
    "SlidingCompactor",
    "ChapterContext",
    "FrameStore",
]
