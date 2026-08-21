"""Character Bible (Tầng 3) — persistent long-term memory across the chapter.

Manages character identity, naming unlock state, relationships, and
visual descriptors. Bridges Story Brain (DB) with the streaming pipeline.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app_backend.narration.models import CharacterBibleEntry

logger = logging.getLogger("MKStudio.Narration.CharacterBible")


class CharacterBible:
    """Multi-tier character memory.

    Tầng 3a — Global: ID + canonical_name + unlocked + role (from Story Brain)
    Tầng 3b — Scene-local: descriptors, relationship, last_seen_frame
    Tầng 3c — Lock/unlock: auto-unlock when OCR speaks the canonical name
    """

    def __init__(self, story_context_service: Any = None, story_id: str = ""):
        self._entries: dict[str, CharacterBibleEntry] = {}
        self._story_context_service = story_context_service
        self._story_id = story_id
        self._frame_counter = 0
        self._story_profile = None
        self._lore_docs: list[Any] = []

    # ── load / seed ──────────────────────────────────────────────

    def load_from_story_brain(self, story_id: str | None = None) -> None:
        """Seed the bible from Story Brain DB characters."""
        sid = story_id or self._story_id
        if not sid or not self._story_context_service:
            logger.info("No story_id or context_service — empty bible")
            return
        try:
            adapter = getattr(self._story_context_service, "adapter", None)
            if adapter:
                if hasattr(adapter, "get_story_profile"):
                    self._story_profile = adapter.get_story_profile(sid)
                    logger.info("Loaded story profile for story_id: %s", sid)
                if hasattr(adapter, "list_lore_docs"):
                    self._lore_docs = adapter.list_lore_docs(sid)
                    logger.info("Loaded %d lore docs for story_id: %s", len(self._lore_docs), sid)
        except Exception as exc:
            logger.warning("CharacterBible failed to load story profile/lore: %s", exc)

        try:
            from app_backend.story_brain.store import StoryBrainStore

            store = StoryBrainStore(self._story_context_service)
            chars = store.list_characters(sid)
            for c in chars:
                disp_name = ""
                role_lower = str(c.role or "").lower()
                name_lower = str(c.canonical_name or "").lower()

                if "nam chính" in role_lower or "protagonist" in role_lower:
                    disp_name = "Thanh niên"
                elif "nữ chính" in role_lower or "heroine" in role_lower:
                    disp_name = "Cô gái"
                elif "phản diện" in role_lower or "antagonist" in role_lower:
                    g_hint = str(getattr(c, "gender_hint", "") or "").lower()
                    disp_name = "Cô ta" if g_hint == "female" else "Gã"
                elif "lão" in role_lower or "elder" in role_lower or "lão" in name_lower:
                    disp_name = "Ông lão"
                elif "vương" in name_lower:
                    disp_name = "Vị vương giả"
                elif "hộ vệ" in name_lower:
                    disp_name = "Hộ vệ"
                elif "lính" in name_lower or "canh" in name_lower:
                    disp_name = "Lính canh"
                elif "nha hoàn" in name_lower:
                    disp_name = "Tiểu nha hoàn"
                elif "gia nhân" in name_lower:
                    disp_name = "Gia nhân"
                elif "phu xe" in name_lower:
                    disp_name = "Phu xe"
                elif "tiểu thư" in name_lower or "nữ" in name_lower:
                    disp_name = "Cô gái"
                elif "thiếu gia" in name_lower:
                    disp_name = "Thanh niên"

                if not disp_name and getattr(c, "appearance", None):
                    app_lower = c.appearance.lower()
                    if "tóc đen" in app_lower or "thanh niên" in app_lower:
                        disp_name = "Thanh niên"
                    elif "tóc trắng" in app_lower or "lão" in app_lower:
                        disp_name = "Ông lão"
                    elif "cô gái" in app_lower or "nữ tử" in app_lower:
                        disp_name = "Cô gái"

                if not disp_name:
                    g_hint = str(getattr(c, "gender_hint", "") or "").lower()
                    if g_hint == "male":
                        disp_name = "Thanh niên"
                    elif g_hint == "female":
                        disp_name = "Cô gái"
                    else:
                        disp_name = "Người này"

                # Tránh trường hợp display_name bị lưu nhầm dạng character_X hoặc legacy_X
                if disp_name and re.match(
                    r"\b(?:character|legacy)_\d+\b", disp_name, re.IGNORECASE
                ):
                    disp_name = "Thanh niên"

                entry = CharacterBibleEntry(
                    character_id=c.character_id,
                    display_name=disp_name,
                    canonical_name=c.canonical_name,
                    visual_descriptors=[c.appearance] if getattr(c, "appearance", None) else [],
                    role=c.role,
                    unlocked=False,
                    aliases=list(c.aliases) if c.aliases else [],
                    gender_hint=getattr(c, "gender_hint", "unknown") or "unknown",
                    relationship=getattr(c, "relationship_notes", "") or "",
                )
                self._entries[c.character_id] = entry
            logger.info("Loaded %d characters from Story Brain", len(self._entries))
            if self._entries:
                return
        except Exception as exc:
            logger.warning("Failed to load from Story Brain: %s", exc)

    def load_from_project_settings(self, project_service: Any) -> None:
        """Merge legacy story_bible from project settings into CharacterBible."""
        if not project_service:
            return
        try:
            pipeline = (
                project_service.get_pipeline_settings()
                if hasattr(project_service, "get_pipeline_settings")
                else {}
            )
            gen = pipeline.get("generator") if isinstance(pipeline, dict) else {}
            bible = gen.get("story_bible") if isinstance(gen, dict) else {}
            policy = bible.get("xung_ho_policy") if isinstance(bible, dict) else {}
            policy = policy or {}

            mapping = {
                "protagonist_male": ("main", "male"),
                "protagonist_female": ("main", "female"),
                "antagonist": ("antagonist", "male"),
            }

            # Nếu đã có nhân vật trong Bible, hợp nhất alias xưng hô
            if self._entries:
                for k, (target_role, target_gender) in mapping.items():
                    aliases_list = policy.get(k) or []
                    if aliases_list and isinstance(aliases_list, list):
                        clean_aliases = [str(a).strip() for a in aliases_list if str(a).strip()]
                        if clean_aliases:
                            # Tìm nhân vật phù hợp với vai trò
                            for entry in self._entries.values():
                                r_lower = (entry.role or "").lower()
                                if target_role in r_lower or (
                                    target_role == "main"
                                    and ("nam chính" in r_lower or "nữ chính" in r_lower)
                                ):
                                    # Hợp nhất aliases mới mà chưa có trong entry
                                    for alias in clean_aliases:
                                        if (
                                            alias not in entry.aliases
                                            and alias.lower() != entry.canonical_name.lower()
                                        ):
                                            entry.aliases.append(alias)
                                    # Set xưng hô defaults nếu chưa có
                                    if not entry.pronoun:
                                        if target_gender == "male":
                                            entry.pronoun = "hắn"
                                        elif target_gender == "female":
                                            entry.pronoun = "cô"
                                    if not entry.fallback_ref and k == "antagonist":
                                        entry.fallback_ref = (
                                            "kẻ phản diện" if target_gender == "male" else "ả"
                                        )
                                logger.info(
                                    "Updated xung_ho for %s aliases=%s pronoun=%s",
                                    entry.character_id,
                                    clean_aliases,
                                    entry.pronoun,
                                )
                logger.info("Merged legacy xung_ho_policy into CharacterBible")
                return

            # Nếu Bible hoàn toàn rỗng (DB trống), nạp mới các nhân vật cơ bản
            for k, (target_role, target_gender) in mapping.items():
                names = policy.get(k) or []
                if names and isinstance(names, list) and str(names[0]).strip():
                    primary = str(names[0]).strip()
                    disp = "Thanh niên" if target_gender == "male" else "Cô gái"
                    entry = CharacterBibleEntry(
                        character_id=f"legacy_{k}",
                        display_name=disp,
                        canonical_name=primary,
                        visual_descriptors=[f"vai_tro: {target_role}"],
                        role=target_role,
                        unlocked=True,
                        aliases=[str(a).strip() for a in names[1:] if str(a).strip()],
                        gender_hint=target_gender,
                    )
                    self._entries[entry.character_id] = entry
            if self._entries:
                logger.info(
                    "Loaded %d characters from project settings (legacy)", len(self._entries)
                )
        except Exception as exc:
            logger.warning("Failed to load from project settings: %s", exc)

    def seed_from_registry(self, registry: dict[str, Any]) -> None:
        """Seed from legacy character registry dict."""
        for char_id, info in registry.items():
            entry = CharacterBibleEntry(
                character_id=char_id,
                display_name=info.get("display_name", ""),
                canonical_name=info.get("name", ""),
                visual_descriptors=info.get("visual_descriptors", []),
                role=info.get("role", ""),
                unlocked=info.get("usage_rule", "neutral_ref") == "can_name",
            )
            self._entries[char_id] = entry

    # ── lookup ───────────────────────────────────────────────────

    def get(self, character_id: str) -> CharacterBibleEntry | None:
        return self._entries.get(character_id)

    def get_by_name(self, name: str) -> CharacterBibleEntry | None:
        name_lower = name.lower().strip()
        for entry in self._entries.values():
            if entry.canonical_name.lower() == name_lower:
                return entry
            if name_lower in [a.lower() for a in entry.aliases]:
                return entry
        return None

    def all_entries(self) -> list[CharacterBibleEntry]:
        return list(self._entries.values())

    # ── mutations ────────────────────────────────────────────────

    def upsert(self, entry: CharacterBibleEntry) -> None:
        self._entries[entry.character_id] = entry

    def update_seen(self, character_id: str, frame_index: int) -> None:
        entry = self._entries.get(character_id)
        if entry:
            entry.last_seen_frame = max(entry.last_seen_frame, frame_index)

    def unlock_name(self, character_id: str, frame_index: int) -> None:
        entry = self._entries.get(character_id)
        if entry and not entry.unlocked:
            entry.unlocked = True
            entry.unlock_frame = frame_index
            logger.info("Unlocked '%s' (frame %d)", entry.canonical_name, frame_index)

    def try_unlock_from_ocr(self, ocr_texts: list[str], frame_index: int) -> list[str]:
        """Scan OCR text for canonical names — auto-unlock if found using word boundaries."""
        # Common Vietnamese pronouns that should never trigger auto-unlock
        _PRONOUN_STOPWORDS = {
            "y",
            "ta",
            "han",
            "nó",
            "ai",
            "gi",
            "anh",
            "co",
            "ong",
            "ba",
            "me",
            "cha",
            "con",
            "chi",
            "em",
            "chu",
            "bac",
            "thim",
            "mo",
            "cau",
            "to",
            "minh",
            "chung",
            "toi",
            "tao",
            "may",
            "ho",
            "do",
            "day",
            "nao",
            "sao",
            "the",
            "nay",
            "kia",
            "ay",
            "hắn",
            "cô",
            "gì",
            "chị",
            "bố",
            "mẹ",
            "hắn ta",
            "cậu ta",
            "cô ta",
            "gã",
            "hắn",
            "cậu",
            "gã",
            "y ta",
            "cô ấy",
            "anh ta",
            "chị ta",
        }
        unlocked: list[str] = []
        for entry in self._entries.values():
            if entry.unlocked:
                continue
            names_to_check = [entry.canonical_name] + entry.aliases
            # Filter out common pronouns to prevent false unlocks
            names_to_check = [
                n for n in names_to_check if n and n.strip().lower() not in _PRONOUN_STOPWORDS
            ]
            unlocked_this_entry = False
            for ocr in ocr_texts:
                if unlocked_this_entry:
                    break
                ocr_lower = ocr.lower()
                for name in names_to_check:
                    if name:
                        pattern = r"\b" + re.escape(name.lower()) + r"\b"
                        if re.search(pattern, ocr_lower):
                            self.unlock_name(entry.character_id, frame_index)
                            unlocked.append(entry.canonical_name)
                            unlocked_this_entry = True
                            break
        return unlocked

    def add_character(
        self,
        character_id: str,
        canonical_name: str,
        visual_descriptors: list[str] | None = None,
        role: str = "",
        unlocked: bool = False,
    ) -> CharacterBibleEntry:
        entry = CharacterBibleEntry(
            character_id=character_id,
            display_name=canonical_name,
            canonical_name=canonical_name,
            visual_descriptors=visual_descriptors or [],
            role=role,
            unlocked=unlocked,
        )
        self._entries[character_id] = entry
        return entry

    # ── context rendering ────────────────────────────────────────

    def _render_story_lore(self, limit: int = 5, max_chars: int = 1200) -> str:
        lines: list[str] = []
        docs = getattr(self, "_lore_docs", []) or []
        if not docs:
            return ""
        lines.append("=== STORY ART & LORE DÙNG CHUNG ===")
        used = 0
        for doc in docs[:limit]:
            content = str(getattr(doc, "content", "") or "").strip()
            if not content:
                continue
            doc_type = str(getattr(doc, "doc_type", "") or "").strip()
            prefix = f"[{doc_type}] " if doc_type else ""
            line = f"• {prefix}{content}"
            if used + len(line) > max_chars:
                break
            lines.append(line)
            used += len(line)
        return "\n".join(lines) if len(lines) > 1 else ""

    def render_for_vision(self, max_chars: int = 5000) -> str:
        """Build character context block for Vision prompt.

        Giới hạn tổng độ dài để tránh model bị quá tải prompt khi có
        nhiều nhân vật từ Story Brain (có thể lên đến 30+).
        """
        lines = []
        if hasattr(self, "_story_profile") and self._story_profile:
            lines.append("=== BỐI CẢNH & PHONG CÁCH TÁC PHẨM (STORY PROFILE) ===")
            if getattr(self._story_profile, "summary", ""):
                lines.append(f"Tóm tắt truyện: {self._story_profile.summary}")
            if getattr(self._story_profile, "world_rules", ""):
                lines.append(f"Quy tắc thế giới: {self._story_profile.world_rules}")
            if getattr(self._story_profile, "style_guide", ""):
                lines.append(f"Style / Mỹ thuật: {self._story_profile.style_guide}")
            if getattr(self._story_profile, "narration_notes", ""):
                lines.append(f"Lưu ý lời dẫn: {self._story_profile.narration_notes}")
            lines.append("")

        lore = self._render_story_lore(limit=5, max_chars=1200)
        if lore:
            lines.append(lore)
            lines.append("")

        lines.append("=== DANH SÁCH NHÂN VẬT TRONG TRUYỆN (BẮT BUỘC ĐỐI CHIẾU ĐỂ GÁN ĐÚNG ID) ===")
        # Giới hạn số nhân vật để tránh prompt quá dài gây model reject
        budget = max_chars - sum(len(line_item) + 1 for line_item in lines)
        char_count = 0
        for entry in self._entries.values():
            desc = (
                ", ".join(entry.visual_descriptors)
                if entry.visual_descriptors
                else "Không có mô tả ngoại hình"
            )
            aliases_str = f" (tên khác: {', '.join(entry.aliases)})" if entry.aliases else ""
            role_str = f" | Vai trò: {entry.role}" if entry.role else ""
            relation_str = f" | Mối quan hệ: {entry.relationship}" if entry.relationship else ""
            gender_str = (
                f" | Giới tính: {entry.gender_hint}"
                if entry.gender_hint and entry.gender_hint != "unknown"
                else ""
            )
            line = f"- ID: {entry.character_id} | Tên: {entry.canonical_name}{aliases_str}{gender_str} | Ngoại hình: {desc}{role_str}{relation_str}"
            budget -= len(line) + 1
            if budget < 0 and char_count >= 10:
                lines.append(
                    f"... và {len(self._entries) - char_count} nhân vật khác (xem Story Brain để biết chi tiết)"
                )
                break
            lines.append(line)
            char_count += 1
        return "\n".join(lines)

    def render_for_detector(self) -> str:
        """Light character context for Detector — only IDs, appearance, gender."""
        lines = []
        lore = self._render_story_lore(limit=3, max_chars=900)
        if lore:
            lines.append(lore)
            lines.append("")
        lines.append("=== NHÂN VẬT TRONG TRUYỆN (để ánh xạ ID) ===")
        for entry in self._entries.values():
            desc = (
                ", ".join(entry.visual_descriptors)
                if entry.visual_descriptors
                else "Không có mô tả ngoại hình"
            )
            gender_str = (
                f" | Giới tính: {entry.gender_hint}"
                if entry.gender_hint and entry.gender_hint != "unknown"
                else ""
            )
            line = f"- ID: {entry.character_id} | Tên: {entry.canonical_name}{gender_str} | Ngoại hình: {desc}"
            lines.append(line)
        return "\n".join(lines)

    def render_for_writer(self) -> str:
        """Build character context block for Writer prompt — story profile + active characters + xưng hô rules."""
        lines = []
        if hasattr(self, "_story_profile") and self._story_profile:
            lines.append("=== BỐI CẢNH & PHONG CÁCH TÁC PHẨM (STORY PROFILE) ===")
            if getattr(self._story_profile, "summary", ""):
                lines.append(f"Tóm tắt truyện: {self._story_profile.summary}")
            if getattr(self._story_profile, "world_rules", ""):
                lines.append(f"Quy tắc thế giới: {self._story_profile.world_rules}")
            if getattr(self._story_profile, "style_guide", ""):
                lines.append(f"Style / Mỹ thuật: {self._story_profile.style_guide}")
            if getattr(self._story_profile, "narration_notes", ""):
                lines.append(f"Lưu ý lời dẫn: {self._story_profile.narration_notes}")
            lines.append("")

        lore = self._render_story_lore(limit=5, max_chars=1400)
        if lore:
            lines.append(lore)
            lines.append("")

        lines.append("=== DANH SÁCH NHÂN VẬT (chỉ gọi tên riêng nếu có ✓) + QUY TẮC XƯNG HÔ ===")
        active = [e for e in self._entries.values() if e.last_seen_frame >= 0]
        entries_to_show = active if active else list(self._entries.values())
        for entry in entries_to_show:
            status = "✓" if entry.unlocked else "✗"
            name = entry.canonical_name if entry.unlocked else entry.display_name
            line = f"  {status} {entry.character_id}: {name}"
            if entry.visual_descriptors:
                line += f" ({', '.join(entry.visual_descriptors[:2])})"
            if entry.role:
                line += f" — {entry.role}"
            if entry.gender_hint and entry.gender_hint != "unknown":
                line += f" [{entry.gender_hint}]"
            # ── Xưng hô ───────────────────────────────────────────
            rules = []
            if entry.pronoun:
                rules.append(f"đại từ: {entry.pronoun}")
            if entry.fallback_ref:
                rules.append(f"tên tạm: {entry.fallback_ref}")
            if entry.address_notes:
                rules.append(f"lưu ý: {entry.address_notes}")
            if rules:
                line += f" | {'; '.join(rules)}"
            lines.append(line)

        # Thêm reminder rules
        lines.append("")
        lines.append("=== QUY TẮC XƯNG HÔ BẮT BUỘC ===")
        lines.append(
            "- NHÂN VẬT CHÍNH (Main Character): Luân phiên gọi bằng tên riêng (nếu có ✓), 'thanh niên', 'main' (VD: 'main nhà ta', 'thấy main ung dung...'), hoặc 'hắn' (hạn chế 'hắn' khi trong cảnh có kẻ địch nam để tránh nhầm lẫn)."
        )
        lines.append(
            "- NHÂN VẬT PHỤ / KẺ ĐỊCH: Gọi bằng tên riêng (nếu có ✓), hoặc danh xưng vai vế/chức vụ (Minh chủ, Đạo trưởng, Lão nhân, Gia chủ), hoặc đại từ phù hợp (lão, gã, y, nàng, đối phương)."
        )
        lines.append(
            "- PHÂN BIỆT RÕ NGƯỜI NÓI & SUY NGHĨ: Đọc kỹ 'Thoại bắt buộc' (must_include_lines) và 'Phân vai thoại' để biết câu nói/suy nghĩ đó là của MAIN hay KẺ ĐỊCH. Tuyệt đối không gán nhầm suy nghĩ của kẻ địch cho Main và ngược lại."
        )
        lines.append(
            "- TUYỆT ĐỐI KHÔNG dùng mô tả ngoại hình thể chất ('béo', 'gầy', 'mập') làm danh xưng."
        )
        lines.append(
            "- KHÔNG tự thêm chú thích trong ngoặc đơn '(...)'. Nếu cần giải thích, lồng vào câu kể tự nhiên."
        )
        lines.append(
            "- Nếu nhân vật đổi thân xác/tên gọi, tôn trọng tên hiện tại. Đừng gọi tên cũ nếu chưa tiết lộ."
        )
        lines.append(
            "- Mỗi frame chỉ dùng 1 cách gọi cho 1 nhân vật. KHÔNG lộn xộn giữa tên + đại từ trong cùng câu."
        )
        return "\n".join(lines)

    def get_active_characters(self, window: int = 20) -> list[CharacterBibleEntry]:
        """Characters seen in the last N frames."""
        threshold = self._frame_counter - window
        return [e for e in self._entries.values() if e.last_seen_frame >= threshold]

    # ── persistence (simple JSON) ────────────────────────────────

    def to_dict(self) -> dict[str, Any]:
        return {
            char_id: {
                "character_id": e.character_id,
                "display_name": e.display_name,
                "canonical_name": e.canonical_name,
                "visual_descriptors": e.visual_descriptors,
                "role": e.role,
                "unlocked": e.unlocked,
                "unlock_frame": e.unlock_frame,
                "last_seen_frame": e.last_seen_frame,
                "relationship": e.relationship,
                "aliases": e.aliases,
                "gender_hint": e.gender_hint,
                "confidence": e.confidence,
                "pronoun": e.pronoun,
                "fallback_ref": e.fallback_ref,
                "address_notes": e.address_notes,
            }
            for char_id, e in self._entries.items()
        }

    def load_from_dict(self, data: dict[str, Any]) -> None:
        for char_id, d in data.items():
            self._entries[char_id] = CharacterBibleEntry(
                character_id=d.get("character_id", char_id),
                display_name=d.get("display_name", ""),
                canonical_name=d.get("canonical_name", ""),
                visual_descriptors=d.get("visual_descriptors", []),
                role=d.get("role", ""),
                unlocked=d.get("unlocked", False),
                unlock_frame=d.get("unlock_frame", -1),
                last_seen_frame=d.get("last_seen_frame", -1),
                relationship=d.get("relationship", ""),
                aliases=d.get("aliases", []),
                gender_hint=d.get("gender_hint", "unknown"),
                confidence=d.get("confidence", 0.0),
                pronoun=d.get("pronoun", ""),
                fallback_ref=d.get("fallback_ref", ""),
                address_notes=d.get("address_notes", ""),
            )
