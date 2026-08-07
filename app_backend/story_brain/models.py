"""Dataclasses cho Story Brain — bộ não dài hạn của NarrationAgent.

L2 CharacterCard — inject các nhân vật active của scene (~150 tok/char).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class CharacterCard:
    """L2 — 1 nhân vật của story.

    Mirror của bảng `characters` trong DB nhưng dataclass này dùng cho
    runtime; bảng DB lưu master record.
    """

    character_id: str
    canonical_name: str
    aliases: tuple[str, ...] = ()
    role: str = ""  # "nam chính", "phản diện"
    appearance: str = ""  # ngoại hình ngắn
    speech_style: str = ""  # cách nói chuyện
    relationship_notes: str = ""  # quan hệ với chars khác
    status_notes: str = ""  # trạng thái hiện tại
    catchphrase: str = ""  # câu cửa miệng (nếu có)
    confidence: float = 1.0  # 0..1, từ vision auto-detect
    revealed_at_chapter: int = 1  # chapter nhân vật này lộ diện

    def display_short(self) -> str:
        """Render gọn cho prompt — 1-2 dòng."""
        bits = [self.canonical_name]
        if self.role:
            bits.append(self.role)
        if self.appearance:
            bits.append(self.appearance)
        return " | ".join(bits)
