"""ChapterContext — 3-tầng bộ nhớ sống xuyên suốt chapter.

Tầng 1: Long-term (chapter_summary, character_states, key_events, emotional_arc)
Tầng 2: Short-term per-frame (FrameStore với FrameSummary)
Tầng 3: Preview (FramePreview — Writer only)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app_backend.narration.models import FramePreview, FrameSummary, SceneContext

if TYPE_CHECKING:
    from app_backend.narration.character_bible import CharacterBible

logger = logging.getLogger("MKStudio.Narration.ChapterContext")

_MAX_LONG_TERM_CHARS = 1200
# ponytail: char caps; replace with provider tokenizer if shared token accounting lands.
_WRITER_CHAPTER_CHARS = 500
_WRITER_HISTORY_CHARS = 1500
_WRITER_CURRENT_CHARS = 500
_WRITER_RECENT_NARRATIONS = 3
_WRITER_NARRATION_CHARS = 120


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
            lines.append(f"  OCR text:")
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
        parts = []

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


@dataclass
class ChapterContext:
    """Bộ nhớ sống — update sau mỗi frame/scene, inject vào mọi AI call."""

    story_id: str = ""
    chapter_summary: str = ""
    character_states: dict[str, str] = field(default_factory=dict)
    key_events: list[str] = field(default_factory=list)
    emotional_arc: list[str] = field(default_factory=list)
    narrations: list[str] = field(default_factory=list)
    scene_summaries: list[str] = field(default_factory=list)

    frame_store: FrameStore = field(default_factory=FrameStore)
    preview: FramePreview | None = None
    _bible: CharacterBible | None = None

    _total_frames: int = 0

    # ── Update methods ──────────────────────────────────────────

    def set_total_frames(self, total: int) -> None:
        self._total_frames = total

    def set_bible(self, bible: CharacterBible | None) -> None:
        self._bible = bible

    def add_narration(self, text: str) -> None:
        if text:
            self.narrations.append(text)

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
        """Build FrameSummary from live pipeline Evidence, store in FrameStore, update character_states."""
        diag = [
            t.get("text", "")
            for t in ocr_typed
            if t.get("type") in ("dialogue", "inner_thought")
        ]
        speaker = next(
            (
                t.get("speaker_id", "") for t in ocr_typed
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

        # Update character_states ngay lập tức
        for cid in characters_visible:
            if cid:
                self.character_states[cid] = visual_event[:80]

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

        # ── Chapter summary ───────────────────────────────────────
        if scene.summary:
            clean = scene.summary.strip()
            if clean:
                if self.chapter_summary:
                    self.chapter_summary += " " + clean
                else:
                    self.chapter_summary = clean
                if len(self.chapter_summary) > _MAX_LONG_TERM_CHARS:
                    self.chapter_summary = self.chapter_summary[-_MAX_LONG_TERM_CHARS:]

    def load_previous_context(
        self,
        story_context_service: Any,
        story_id: str,
        current_chapter_index: int,
        max_previous: int = 3,
    ) -> None:
        """Load rolling_summaries từ các chapter trước, seed vào chapter_summary.

        Cho phép context xuyên project khi nhiều project dùng chung story_id.
        """
        if not story_id or not story_context_service:
            return
        try:
            chapters = story_context_service.get_chapters(story_id)
        except Exception:
            return

        prev = [
            ch for ch in chapters
            if int(ch.get("chapter_index", 0)) < current_chapter_index
        ]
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
            logger.info(
                "chapter_context.loaded %d previous chapters for story=%s cur_ch=%d",
                len(summaries), story_id, current_chapter_index,
            )

    def _build_preview(self, current_frame_index: int) -> FramePreview | None:
        """Tạo preview cho frame tiếp theo từ Vision đã có trong FrameStore."""
        next_idx = current_frame_index + 1
        next_summary = self.frame_store.get(next_idx)
        if not next_summary:
            return None

        suspect = [c for c in next_summary.characters if c not in self.character_states]
        return FramePreview(
            next_frame_index=next_idx,
            visual_event=next_summary.visual_event,
            suspect_characters=suspect[:3],
            scene_position="giữa scene",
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

    def render_all_frames_history(self, current_frame_index: int, max_chars: int = 1500) -> str:
        """Render tóm tắt diễn biến 1 câu của tất cả các frame trước đó, giới hạn token."""
        items = [s for s in self.frame_store.all_sorted() if s.frame_index < current_frame_index]
        if not items:
            return "  (chưa có diễn biến trước)"

        budget = max_chars
        parts = []

        # Render từ gần nhất ngược về trước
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

    def render_for_unified(self, frame_index: int) -> str:
        """Context block for the Unified Multimodal prompt."""
        lines = []
        lines.append("=== TOÀN BỘ CHUYỆN ĐẾN GIỜ ===")
        lines.append(self.chapter_summary[:500] or "Mở đầu chapter mới.")
        lines.append("")

        lines.append("=== NHÂN VẬT HOẠT ĐỘNG ===")
        lines.append(self._render_active_characters())
        lines.append("")

        lines.append("=== LỊCH SỬ DIỄN BIẾN TOÀN BỘ CÁC FRAME TRƯỚC (NÉN 1 CÂU) ===")
        lines.append(self.render_all_frames_history(frame_index, max_chars=1500))
        lines.append("")

        if self.narrations:
            lines.append("=== NARRATION THỰC TẾ GẦN ĐÂY (ĐỌC KỸ ĐỂ VIẾT CÂU KẾ TIẾP) ===")
            last = self.narrations[-1]
            lines.append(f"→ Câu cuối frame trước: \"{last}\"")
            if len(self.narrations) >= 2:
                older = "\n".join(f"  • {n[:120]}" for n in self.narrations[-3:-1])
                if older:
                    lines.append(f"Các câu trước đó:\n{older}")
            lines.append("")

        return "\n".join(lines)

    def render_for_writer(self, frame_index: int) -> str:
        """Trimmed context block for Writer prompt — chapter memory & history."""
        preview = self._build_preview(frame_index)
        current = self.frame_store.get(frame_index)

        lines = []
        lines.append("=== TOÀN BỘ CHUYỆN ĐẾN GIỜ ===")
        lines.append(self.chapter_summary[:_WRITER_CHAPTER_CHARS] or "Mở đầu chapter mới.")
        lines.append("")

        lines.append("=== LỊCH SỬ DIỄN BIẾN TOÀN BỘ CÁC FRAME TRƯỚC ===")
        lines.append(self.render_all_frames_history(frame_index, max_chars=_WRITER_HISTORY_CHARS))
        lines.append("")

        if current:
            lines.append(f"=== FRAME NÀY ({frame_index}) ===")
            lines.append(self.frame_store.render_frame(frame_index, max_chars=_WRITER_CURRENT_CHARS))
            lines.append("")

        if preview:
            lines.append("=== FRAME TIẾP THEO (chỉ tham khảo, KHÔNG spoil) ===")
            lines.append(f"  F{preview.next_frame_index}: {preview.visual_event}")
            if preview.suspect_characters:
                lines.append(f"  Có thể xuất hiện: {', '.join(preview.suspect_characters)}")
            lines.append("")

        if self.narrations:
            lines.append("=== NARRATION GẦN ĐÂY ===")
            for n in self.narrations[-_WRITER_RECENT_NARRATIONS:]:
                lines.append(f"  • {n[:_WRITER_NARRATION_CHARS]}")
            lines.append("")

        return "\n".join(lines)
