"""ChapterContext — 3-tầng bộ nhớ sống xuyên suốt chapter.

Tầng 1: Long-term (chapter_summary, character_states, key_events, emotional_arc)
Tầng 2: Short-term per-frame (FrameStore với FrameSummary)
Tầng 3: Preview (FramePreview — Writer only)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app_backend.narration.models import FramePreview, FrameSummary, SceneContext, VisionOutput

if TYPE_CHECKING:
    from app_backend.narration.character_bible import CharacterBible

logger = logging.getLogger("MKStudio.Narration.ChapterContext")

_MAX_LONG_TERM_CHARS = 1200
# ponytail: char caps; replace with provider tokenizer if shared token accounting lands.
_WRITER_CHAPTER_CHARS = 2400
_WRITER_HISTORY_CHARS = 3000
_WRITER_CURRENT_CHARS = 1200
_WRITER_RECENT_NARRATIONS = 5
_WRITER_NARRATION_CHARS = 160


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
            lines.append(f"  Hành động chi tiết:")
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

    def update_frame_summary(self, output: VisionOutput) -> FrameSummary:
        """Tạo FrameSummary từ VisionOutput, lưu vào FrameStore + update character_states."""
        diag = [
            te.get("text", "")
            for te in output.text_elements
            if te.get("type") in ("dialogue", "inner_thought")
        ]
        speaker = ""
        for te in output.text_elements:
            sid = te.get("speaker_id", "")
            if sid and not sid.startswith("unknown"):
                speaker = sid
                break

        summary = FrameSummary(
            frame_index=output.frame_index,
            visual_event=output.visual_event,
            characters=[c.get("id", "") for c in output.characters if c.get("id", "")],
            actions=[],
            dialogue=diag,
            emotion=output.emotion,
            speaker=speaker,
            compressed_summary=output.compressed_summary,
        )
        self.frame_store.add(output.frame_index, summary)

        # Update character_states ngay lập tức (không chờ scene flush)
        for cd in output.characters:
            cid = cd.get("id", "")
            if cid:
                self.character_states[cid] = output.visual_event[:80]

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

    def render_for_vision(self, frame_index: int) -> str:
        """Concise context block for Vision prompt."""
        # Ngân sách 1: Bộ ngữ cảnh/Lore 20-30 chap -> 1-2k token (~4000 - 8000 ký tự)
        # Ngân sách 2: Bối cảnh 10 frame gần nhất -> 2-2.5k token (~8000 - 10000 ký tự)
        return f"""=== DIỄN BIẾN ĐẾN GIỜ ===
{self.chapter_summary[:8000] or "Mở đầu chapter."}

=== TÌNH TRẠNG HIỆN TẠI ===
Vị trí: {self.render_story_position()}
Không khí: {self.emotional_arc[-1] if self.emotional_arc else "bình thường"}

=== NHÂN VẬT HOẠT ĐỘNG ===
{self._render_active_characters()}

=== 10 FRAME GẦN NHẤT ===
{self.frame_store.render_recent(10, max_chars=10000)}
"""

    def render_for_unified(self, frame_index: int) -> str:
        """Context block for the Unified Multimodal prompt."""
        lines = []
        lines.append("=== TOÀN BỘ CHUYỆN ĐẾN GIỜ ===")
        lines.append(self.chapter_summary[:8000] or "Mở đầu chapter mới.")
        lines.append("")

        lines.append("=== NHÂN VẬT HOẠT ĐỘNG ===")
        lines.append(self._render_active_characters())
        lines.append("")

        lines.append("=== LỊCH SỬ DIỄN BIẾN TOÀN BỘ CÁC FRAME TRƯỚC (NÉN 1 CÂU) ===")
        lines.append(self.render_all_frames_history(frame_index, max_chars=10000))
        lines.append("")

        if self.narrations:
            lines.append("=== NARRATION THỰC TẾ GẦN ĐÂY ===")
            for n in self.narrations[-10:]:
                lines.append(f"  • {n[:250]}")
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
