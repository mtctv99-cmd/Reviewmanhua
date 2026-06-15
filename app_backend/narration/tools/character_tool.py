"""CharacterTool — resolves naming locks per frame from the registry.

Ported from the proven ``streaming_pipeline`` logic (CharacterResolver +
Pool_S discovery), but standalone and AI-free: it only matches what Vision
already saw against the character registry and decides how the Writer may
refer to each person. No LLM call — naming a brand-new character is left to
the Summary/registry layer, never invented here.

Output: ``{frame_index: CharLocks}`` — for each frame, which names are
allowed, which are forbidden, the dominant usage rule, and the speaker ref
for pronoun tracking.

Registry entries are read duck-typed: either plain dicts or objects with
``display_name`` / ``usage_rule`` / ``character_reference_lock`` /
``visual_descriptors`` / ``relationships`` attributes.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from app_backend.narration.models import CharLocks, Evidence, Scene

logger = logging.getLogger("MKStudio.Narration.CharacterTool")


def _field(entry: Any, name: str, default: Any = "") -> Any:
    if isinstance(entry, dict):
        return entry.get(name, default)
    return getattr(entry, name, default)


class CharacterTool:
    """Builds per-frame CharLocks from Vision evidence + the registry."""

    def resolve(
        self,
        scene: Scene,
        evidence_list: list[Evidence],
        registry: dict[str, Any] | None,
    ) -> dict[int, CharLocks]:
        registry = registry or {}
        # describe_only entries are never name-able; precompute their labels
        # so any frame that does NOT confidently match them forbids the name.
        describe_only_labels: dict[str, list[str]] = {}
        for char_id, entry in registry.items():
            if str(_field(entry, "usage_rule", "describe_only")) == "describe_only":
                labels = [
                    str(_field(entry, "display_name", "")).strip(),
                    str(_field(entry, "character_reference_lock", "")).strip(),
                ]
                describe_only_labels[char_id] = [lbl for lbl in labels if lbl]

        out: dict[int, CharLocks] = {}
        for ev in evidence_list:
            out[ev.frame_index] = self._resolve_frame(ev, registry, describe_only_labels)
        return out

    # ------------------------------------------------------------------

    def _resolve_frame(
        self,
        ev: Evidence,
        registry: dict[str, Any],
        describe_only_labels: dict[str, list[str]],
    ) -> CharLocks:
        allowed: list[str] = []
        allowed_descriptors: dict[str, str] = {}
        matched_ids: set[str] = set()
        primary_rule = ""

        # 1. Characters Vision matched to registry IDs.
        for raw_id in ev.characters_visible or []:
            char_id = str(raw_id).strip()
            entry = registry.get(char_id)
            if entry is None:
                continue
            matched_ids.add(char_id)
            rule = str(_field(entry, "usage_rule", "describe_only"))
            name = self._nameable(entry, rule)
            if name:
                allowed.append(name)
                desc = self._descriptor(entry)
                if desc:
                    allowed_descriptors[name] = desc
            primary_rule = self._stronger_rule(primary_rule, rule)

        # 1b. OCR speaker_ref → registry match (stronger signal than visual alone).
        #     Nếu Vision speaker_ref khớp tên/alias trong registry → thêm vào allowed.
        for item in ev.ocr_typed or []:
            if not isinstance(item, dict):
                continue
            sp_ref = str(item.get("speaker_ref") or "").strip()
            if not sp_ref:
                continue
            sp_id = str(item.get("speaker_id") or "").strip()
            if sp_id and sp_id in matched_ids:
                continue
            # Try to match sp_ref against registry display_name / reference_lock / aliases
            for char_id, entry in registry.items():
                if char_id in matched_ids:
                    continue
                if str(_field(entry, "usage_rule", "")) != "can_name":
                    continue
                if self._name_in_text(entry, sp_ref.lower()):
                    matched_ids.add(char_id)
                    name = self._nameable(entry, "can_name")
                    if name:
                        allowed.append(name)
                        desc = self._descriptor(entry)
                        if desc:
                            allowed_descriptors[name] = desc
                    primary_rule = self._stronger_rule(primary_rule, "can_name")
                    break

        # 2. OCR name match — a can_name character spoken/written by name.
        ocr_text = self._ocr_text(ev).lower()
        if ocr_text:
            for char_id, entry in registry.items():
                if char_id in matched_ids:
                    continue
                if str(_field(entry, "usage_rule", "")) != "can_name":
                    continue
                if self._name_in_text(entry, ocr_text):
                    matched_ids.add(char_id)
                    name = self._nameable(entry, "can_name")
                    if name:
                        allowed.append(name)
                        desc = self._descriptor(entry)
                        if desc:
                            allowed_descriptors[name] = desc
                    primary_rule = self._stronger_rule(primary_rule, "can_name")

        # 3. Forbid describe_only names - TRONG MỌI TRƯỜNG HỢP để tránh spoil.
        # Ngay cả khi Vision matched_ids, tên đó vẫn phải bị cấm cho đến khi
        # được registry cho phép chính thức (can_name).
        forbidden: list[str] = []
        for char_id, labels in describe_only_labels.items():
            forbidden.extend(labels)

        # 4. Speaker ref for pronoun tracking: a single resolvable speaker.
        speaker_ref = self._speaker_ref(ev, registry)

        return CharLocks(
            allowed_names=list(dict.fromkeys(n for n in allowed if n)),
            allowed_descriptors=allowed_descriptors,
            forbidden_names=list(dict.fromkeys(f for f in forbidden if f)),
            speaker_ref=speaker_ref,
            usage_rule=primary_rule or "neutral_ref",
        )

    # ------------------------------------------------------------------

    @staticmethod
    def _descriptor(entry: Any) -> str:
        parts: list[str] = []
        descriptors = _field(entry, "visual_descriptors", []) or []
        if isinstance(descriptors, list):
            parts.extend(str(d).strip() for d in descriptors if str(d).strip())
        appearance = str(_field(entry, "appearance_summary", "") or _field(entry, "appearance", "")).strip()
        if appearance:
            parts.append(appearance)
        relationships = _field(entry, "relationships", {}) or {}
        if isinstance(relationships, dict):
            role = str(relationships.get("role") or "").strip()
            if role:
                parts.append(f"vai_tro: {role}")
        # Age/gender hint for writer fallback naming
        age = str(_field(entry, "age_range", "") or "").strip().lower()
        gender = str(_field(entry, "gender", "") or "").strip().lower()
        if age or gender:
            hint = ""
            if "young" in age or "teen" in age or "15" in age or "20" in age:
                hint = "trẻ (~15-30)" if gender != "female" else "trẻ (~15-30, nữ)"
            elif "middle" in age or "30" in age or "40" in age or "50" in age:
                hint = "trung niên (~30-55)" if gender != "female" else "trung niên (~30-55, nữ)"
            elif "old" in age or "elder" in age or "55" in age or "60" in age:
                hint = "lớn tuổi (~55+)" if gender != "female" else "lớn tuổi (~55+, nữ)"
            if hint:
                parts.append(f"gợi ý gọi: {hint}")
        return "; ".join(dict.fromkeys(parts))[:300]

    @staticmethod
    def _nameable(entry: Any, rule: str) -> str:
        """The name the Writer may use, only when the rule permits naming."""
        if rule != "can_name":
            return ""
        lock = str(_field(entry, "character_reference_lock", "")).strip()
        name = str(_field(entry, "display_name", "")).strip()
        return lock or name

    @staticmethod
    def _stronger_rule(current: str, candidate: str) -> str:
        """can_name > neutral_ref > describe_only; keep the strongest seen."""
        order = {"can_name": 3, "neutral_ref": 2, "describe_only": 1, "": 0}
        return candidate if order.get(candidate, 0) > order.get(current, 0) else current

    @staticmethod
    def _ocr_text(ev: Evidence) -> str:
        parts: list[str] = []
        for item in ev.ocr_typed or []:
            if isinstance(item, dict):
                text = str(item.get("text") or "").strip()
                if text:
                    parts.append(text)
        if not parts:
            parts = [str(b).strip() for b in (ev.ocr_blocks or []) if str(b).strip()]
        return " ".join(parts)

    @staticmethod
    def _name_in_text(entry: Any, text_lower: str) -> bool:
        name = str(_field(entry, "display_name", "")).strip().lower()
        lock = str(_field(entry, "character_reference_lock", "")).strip().lower()
        if name and name in text_lower:
            return True
        if lock and lock in text_lower:
            return True
        # Partial name match: if OCR has "Lâm Động" and registry has "Lâm Động"
        # (with spaces/dashes normalized), match on normalized forms.
        if name:
            norm_name = re.sub(r"[\s\-]+", "", name)
            norm_text = re.sub(r"[\s\-]+", "", text_lower)
            if norm_name and norm_name in norm_text:
                return True
        if lock:
            norm_lock = re.sub(r"[\s\-]+", "", lock)
            norm_text = re.sub(r"[\s\-]+", "", text_lower)
            if norm_lock and norm_lock in norm_text:
                return True
        relationships = _field(entry, "relationships", {}) or {}
        aliases = str(relationships.get("aliases", "")) if isinstance(relationships, dict) else ""
        for alias in aliases.split(","):
            alias = alias.strip().lower()
            if alias and alias in text_lower:
                return True
        return False

    def _speaker_ref(self, ev: Evidence, registry: dict[str, Any]) -> str:
        # Nếu có speaker_id khớp registry, dùng tên/lock
        speakers: set[str] = set()
        v_speaker_ref = ""  # fallback sang speaker_ref trực tiếp từ Vision
        for item in ev.ocr_typed or []:
            if isinstance(item, dict):
                sp = str(item.get("speaker_id") or "").strip()
                if sp:
                    speakers.add(sp)
                # Lấy ref thô từ ảnh nếu có (vd: "ông lão", "người phụ nữ")
                ref = str(item.get("speaker_ref") or "").strip()
                if ref and not v_speaker_ref:
                    v_speaker_ref = ref

        if len(speakers) == 1:
            speaker_id = next(iter(speakers))
            entry = registry.get(speaker_id)
            if entry is not None:
                lock = str(_field(entry, "character_reference_lock", "")).strip()
                name = str(_field(entry, "display_name", "")).strip()
                rule = str(_field(entry, "usage_rule", ""))
                if rule == "can_name" and (lock or name):
                    return lock or name
                if lock:
                    return lock

        # Nếu không có ID chính xác, dùng mô tả trực quan từ Vision (v_speaker_ref)
        if v_speaker_ref:
            return v_speaker_ref

        return ""
