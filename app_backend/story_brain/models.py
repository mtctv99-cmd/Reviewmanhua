"""Dataclasses cho Story Brain — bộ não dài hạn của NarrationAgent.

4 lớp memory:
  L1 WorkingMemory — luôn inject vào MỌI LLM call (~1500 token).
  L2 CharacterCard  — inject các nhân vật active của scene (~150 tok/char).
  L3 ChapterArc     — inject 3 chap gần nhất (~500 tok/chap).
  L4 RAG block      — hybrid retrieval từ memory_docs + vector_chunks.

ContextPack gom 4 lớp + có method for_<role>() trả prompt block đã render
sẵn cho từng tool (Writer / Vision / Critic / ScenePlanner).

Mọi dataclass immutable (frozen=True hoặc slots) để tránh side-effect khi
pack được share giữa các tool calls trong cùng 1 run.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True, frozen=True)
class CharacterCard:
    """L2 — 1 nhân vật của story.

    Mirror của bảng `characters` trong DB nhưng dataclass này dùng cho
    runtime; bảng DB lưu master record.
    """

    character_id: str
    canonical_name: str
    aliases: tuple[str, ...] = ()
    role: str = ""                                  # "nam chính", "phản diện"
    appearance: str = ""                            # ngoại hình ngắn
    speech_style: str = ""                          # cách nói chuyện
    relationship_notes: str = ""                    # quan hệ với chars khác
    status_notes: str = ""                          # trạng thái hiện tại
    catchphrase: str = ""                           # câu cửa miệng (nếu có)
    confidence: float = 1.0                         # 0..1, từ vision auto-detect
    revealed_at_chapter: int = 1                    # chapter nhân vật này lộ diện

    def display_short(self) -> str:
        """Render gọn cho prompt — 1-2 dòng."""
        bits = [self.canonical_name]
        if self.role:
            bits.append(self.role)
        if self.appearance:
            bits.append(self.appearance)
        return " | ".join(bits)


@dataclass(slots=True, frozen=True)
class ChapterArc:
    """L3 — beat structure của 1 chap đã narrate xong.

    WikiBuilder LLM-extract sau khi run xong; user có thể edit md.
    """

    chapter_index: int
    chapter_id: str = ""
    title: str = ""                                  # tự đặt hoặc từ vision
    frame_range: tuple[int, int] = (0, 0)            # inclusive
    arc_label: str = ""                              # "tuyển đệ tử", "đối đầu boss"
    beats: list[str] = field(default_factory=list)   # ["HOOK: ...", "CLIMAX: ..."]
    key_dialogues: list[str] = field(default_factory=list)
    emotional_arc: str = ""                          # "rage → sorrow → triumph"
    cross_refs: list[str] = field(default_factory=list)  # links to chars/lore

    def display_short(self) -> str:
        head = f"Chap {self.chapter_index}"
        if self.title:
            head += f" — {self.title}"
        if self.arc_label:
            head += f" [{self.arc_label}]"
        return head


@dataclass(slots=True, frozen=True)
class ContextPack:
    """Gom 3 lớp memory cho 1 run hoặc 1 scene.

    L1 (style/tone) đã gộp vào system prompt Writer — không cần runtime.
    Pack chỉ còn: L2 Characters + L3 ChapterArcs + L4 RAG.

    Pack là immutable; mỗi tool gọi for_<role>() để lấy đúng phần text
    của mình. Khi pack rỗng (story chưa bind) for_*() trả empty string,
    agent vẫn chạy được (backward-compatible).
    """

    story_id: str
    active_characters: tuple[CharacterCard, ...] = ()
    chapter_summaries: tuple[ChapterArc, ...] = ()  # last 3 chaps
    lessons: tuple[str, ...] = ()                    # story lessons learned
    rag_block: str = ""                              # đã render từ RagTool

    def is_empty(self) -> bool:
        return (
            not self.active_characters
            and not self.chapter_summaries
            and not self.lessons
            and not self.rag_block.strip()
        )

    @classmethod
    def empty(cls, story_id: str = "") -> "ContextPack":
        """Pack rỗng — backward-compat khi story chưa bind."""
        return cls(story_id=story_id)


@dataclass(slots=True, frozen=True)
class BrainSeed:
    """Snapshot raw từ DB lúc bắt đầu run, trước khi pack.

    Loader trả seed này; packer biến seed → ContextPack. Tách 2 bước
    để dễ test (load độc lập với pack render).
    """

    story_id: str
    story_name: str = ""
    characters: tuple[CharacterCard, ...] = ()
    chapter_arcs: tuple[ChapterArc, ...] = ()
