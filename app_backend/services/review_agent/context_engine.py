from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, is_dataclass
from typing import Any

from app_backend.core.ports.ai_models import CharacterEvidence, EvidencePacket, TextBlock

FrameRole = str
Tempo = str

FRAME_ROLES = {
    "action",
    "dialogue",
    "reaction",
    "reveal",
    "bridge",
    "silence",
    "system",
    "transition",
}
TEMPOS = {"short", "medium", "emphasis"}


@dataclass(slots=True)
class ReviewResolvedCharacter:
    local_ref: str
    canonical_name: str = ""
    narrator_ref: str = ""
    usage_rule: str = "neutral_ref"
    confidence: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ReviewContextPacket:
    frame_index: int
    total_frames: int
    frame_role: FrameRole
    tempo: Tempo
    story_beat: str
    main_event: str
    continuity_line: str
    resolved_characters: list[ReviewResolvedCharacter] = field(default_factory=list)
    character_reference_lock: dict[str, str] = field(default_factory=dict)
    recent_narrations: list[str] = field(default_factory=list)
    opener_history: list[str] = field(default_factory=list)
    must_include: list[str] = field(default_factory=list)
    may_include: list[str] = field(default_factory=list)
    must_avoid: list[str] = field(default_factory=list)
    composition_mode: str = "narration"
    target_text_shape: dict[str, Any] = field(default_factory=dict)
    open_threads: list[str] = field(default_factory=list)
    tension_level: float = 0.4
    risk_flags: list[str] = field(default_factory=list)
    continuity_state_update: dict[str, Any] = field(default_factory=dict)
    evidence_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["resolved_characters"] = [c.to_dict() for c in self.resolved_characters]
        return data


class ReviewNarrativeMemory:
    """Small in-run memory used to keep adjacent frame narration coherent."""

    def __init__(self) -> None:
        self.recent_narrations: list[str] = []
        self.opener_history: list[str] = []
        self.character_reference_memory: dict[str, str] = {}
        self.open_threads: list[str] = []

    def snapshot(self) -> dict[str, Any]:
        return {
            "recent_narrations": list(self.recent_narrations[-8:]),
            "opener_history": list(self.opener_history[-8:]),
            "character_reference_memory": dict(self.character_reference_memory),
            "open_threads": list(self.open_threads[-6:]),
        }

    def remember(self, *, text_tts: str, packet: ReviewContextPacket) -> None:
        text = _normalize_text(text_tts)
        if text:
            self.recent_narrations.append(text)
            opener = first_words(text, 4)
            if opener:
                self.opener_history.append(opener.lower())
            self.recent_narrations = self.recent_narrations[-10:]
            self.opener_history = self.opener_history[-10:]

        for character in packet.resolved_characters:
            if character.local_ref and character.narrator_ref:
                self.character_reference_memory[character.local_ref] = character.narrator_ref

        if packet.open_threads:
            merged = [*self.open_threads, *packet.open_threads]
            deduped: list[str] = []
            for item in merged:
                clean = _normalize_text(item)
                if clean and clean not in deduped:
                    deduped.append(clean)
            self.open_threads = deduped[-6:]


class ReviewNarrativeContextEngine:
    """Rule-based context layer between vision evidence and writer."""

    def build_packet(
        self,
        *,
        evidence: EvidencePacket,
        frame_index: int,
        total_frames: int,
        story_context: dict[str, Any],
        memory: ReviewNarrativeMemory | dict[str, Any] | None = None,
    ) -> ReviewContextPacket:
        memory_snapshot = (
            memory.snapshot() if isinstance(memory, ReviewNarrativeMemory) else dict(memory or {})
        )
        recent_narrations = [
            _normalize_text(item)
            for item in memory_snapshot.get("recent_narrations", [])[-8:]
            if _normalize_text(item)
        ]
        opener_history = [
            _normalize_text(item).lower()
            for item in memory_snapshot.get("opener_history", [])[-8:]
            if _normalize_text(item)
        ]
        reference_memory = {
            str(k): str(v)
            for k, v in (memory_snapshot.get("character_reference_memory") or {}).items()
            if str(k) and str(v)
        }

        text_blocks = [b for b in evidence.text_blocks if _block_text(b)]
        story_text = [_block_text(b) for b in text_blocks if _is_story_text_block(b)]
        visual_event = _main_visual_event(evidence)
        main_event = self._resolve_main_event(visual_event=visual_event, story_text=story_text)
        frame_role = self._resolve_frame_role(evidence=evidence, story_text=story_text)
        tempo = self._resolve_tempo(
            frame_role=frame_role,
            evidence=evidence,
            opener_history=opener_history,
            frame_index=frame_index,
            total_frames=total_frames,
        )
        resolved_characters = self._resolve_characters(
            evidence=evidence,
            story_context=story_context,
            reference_memory=reference_memory,
        )
        continuity_line = self._resolve_continuity_line(
            frame_index=frame_index,
            frame_role=frame_role,
            opener_history=opener_history,
            recent_narrations=recent_narrations,
        )
        must_include = self._build_must_include(story_text=story_text, main_event=main_event)
        must_avoid = self._build_must_avoid(
            evidence=evidence,
            story_context=story_context,
            resolved_characters=resolved_characters,
        )
        risk_flags = self._risk_flags(evidence=evidence, resolved_characters=resolved_characters)
        story_beat = self._story_beat(frame_index=frame_index, total_frames=total_frames)
        character_lock = {
            c.local_ref: c.narrator_ref
            for c in resolved_characters
            if c.local_ref and c.narrator_ref and c.usage_rule != "describe_only"
        }
        target_shape = self._target_text_shape(frame_role=frame_role, tempo=tempo)
        open_threads = self._open_threads(
            main_event=main_event,
            frame_role=frame_role,
            previous_threads=list(memory_snapshot.get("open_threads") or []),
        )
        tension = self._tension_level(
            frame_role=frame_role, evidence=evidence, story_beat=story_beat
        )

        return ReviewContextPacket(
            frame_index=frame_index,
            total_frames=total_frames,
            frame_role=frame_role,
            tempo=tempo,
            story_beat=story_beat,
            main_event=main_event,
            continuity_line=continuity_line,
            resolved_characters=resolved_characters,
            character_reference_lock=character_lock,
            recent_narrations=recent_narrations,
            opener_history=opener_history,
            must_include=must_include,
            may_include=[visual_event] if visual_event and visual_event not in must_include else [],
            must_avoid=must_avoid,
            composition_mode=self._composition_mode(frame_role),
            target_text_shape=target_shape,
            open_threads=open_threads,
            tension_level=tension,
            risk_flags=risk_flags,
            continuity_state_update={
                "last_event": main_event,
                "last_role": frame_role,
                "last_tempo": tempo,
            },
            evidence_summary=self._evidence_summary(evidence=evidence, main_event=main_event),
        )

    def _resolve_frame_role(self, *, evidence: EvidencePacket, story_text: list[str]) -> FrameRole:
        block_types = {str(b.block_type or "").lower() for b in evidence.text_blocks}
        visual_text = " ".join(
            str(v)
            for v in [
                evidence.visual_facts.get("detailed_scene_events"),
                evidence.visual_facts.get("scene"),
                *_as_text_list(evidence.visual_facts.get("actions")),
            ]
            if str(v).strip()
        ).lower()

        if block_types & {"system", "system_ui", "metadata"} and not story_text:
            return "system"
        if story_text or block_types & {"dialogue", "thought", "narration_box"}:
            return "dialogue"
        if any(word in visual_text for word in ("bí mật", "tiết lộ", "xuất hiện", "phát hiện")):
            return "reveal"
        if any(word in visual_text for word in ("đánh", "lao", "chém", "tấn công", "đụng độ")):
            return "action"
        if any(
            word in visual_text for word in ("ngạc nhiên", "sững", "khựng", "hoảng", "giật mình")
        ):
            return "reaction"
        if not visual_text and not evidence.characters_visible:
            return "silence"
        return "action"

    def _resolve_tempo(
        self,
        *,
        frame_role: FrameRole,
        evidence: EvidencePacket,
        opener_history: list[str],
        frame_index: int,
        total_frames: int,
    ) -> Tempo:
        confidence = _safe_float(evidence.metadata.get("confidence"), 0.0)
        if frame_role in {"reveal", "action"} and confidence >= 0.65:
            recent_emphasis = sum(1 for item in opener_history[-2:] if item.startswith("ngay"))
            return "medium" if recent_emphasis >= 2 else "emphasis"
        if frame_role in {"dialogue", "silence", "system"}:
            return "short"
        if total_frames and frame_index >= max(1, total_frames - 1):
            return "emphasis"
        return "medium"

    def _resolve_characters(
        self,
        *,
        evidence: EvidencePacket,
        story_context: dict[str, Any],
        reference_memory: dict[str, str],
    ) -> list[ReviewResolvedCharacter]:
        known = _known_character_records(story_context)
        resolved: list[ReviewResolvedCharacter] = []
        for idx, character in enumerate(evidence.characters_visible, start=1):
            local_ref = character.local_ref or f"person_{idx}"
            confidence = _safe_float(character.confidence, 0.0)
            match_name = _match_known_character(character, known)
            previous_ref = reference_memory.get(local_ref, "")
            if match_name and confidence >= 0.7:
                narrator_ref = previous_ref or match_name
                usage_rule = "can_name"
                reason = "matched_known_character"
            elif confidence >= 0.55:
                narrator_ref = previous_ref or _neutral_ref(character)
                usage_rule = "neutral_ref"
                reason = "identity_uncertain"
            else:
                narrator_ref = _description_ref(character)
                usage_rule = "describe_only"
                reason = "low_confidence"

            resolved.append(
                ReviewResolvedCharacter(
                    local_ref=local_ref,
                    canonical_name=match_name,
                    narrator_ref=narrator_ref,
                    usage_rule=usage_rule,
                    confidence=confidence,
                    reason=reason,
                )
            )
        return resolved

    def _resolve_continuity_line(
        self,
        *,
        frame_index: int,
        frame_role: FrameRole,
        opener_history: list[str],
        recent_narrations: list[str],
    ) -> str:
        if frame_index <= 1 or not recent_narrations:
            return ""
        candidates = {
            "dialogue": ["Lúc này,", "Ngay sau đó,", "Không chần chừ,"],
            "reaction": ["Phản ứng ấy khiến", "Cùng lúc đó,", "Ngay khoảnh khắc này,"],
            "reveal": ["Đúng lúc mọi chuyện căng nhất,", "Rồi bí mật mới lộ ra,", "Ngay sau đó,"],
            "bridge": ["Trong khi đó,", "Ở một diễn biến khác,", "Sau đó,"],
            "silence": ["Không khí chùng xuống,", "Một nhịp im lặng trôi qua,"],
        }.get(frame_role, ["Ngay sau đó,", "Lúc này,", "Tiếp theo,"])
        used = {item.lower() for item in opener_history[-6:]}
        for candidate in candidates:
            if first_words(candidate, 4).lower() not in used:
                return candidate
        return ""

    def _resolve_main_event(self, *, visual_event: str, story_text: list[str]) -> str:
        if visual_event:
            return _trim(visual_event, 180)
        if story_text:
            return _trim(story_text[0], 180)
        return "Mạch truyện chuyển sang diễn biến kế tiếp."

    def _build_must_include(self, *, story_text: list[str], main_event: str) -> list[str]:
        included: list[str] = []
        for text in story_text[:3]:
            clean = _trim(text, 180)
            if clean and clean not in included:
                included.append(clean)
        if not included and main_event:
            included.append(_trim(main_event, 160))
        return included

    def _build_must_avoid(
        self,
        *,
        evidence: EvidencePacket,
        story_context: dict[str, Any],
        resolved_characters: list[ReviewResolvedCharacter],
    ) -> list[str]:
        avoid = [
            "OCR",
            "Frame",
            "khung hình",
            "trong ảnh",
            "nhân vật chính",
            "nam chính",
            "nữ chính",
        ]
        resolved_names = {
            c.canonical_name.lower()
            for c in resolved_characters
            if c.canonical_name and c.usage_rule == "can_name"
        }
        if evidence.hard_flags.get("identity_uncertain"):
            for record in _known_character_records(story_context):
                name = str(record.get("name") or "").strip()
                if name and name.lower() not in resolved_names:
                    avoid.append(name)
        if evidence.hard_flags.get("ocr_uncertain"):
            avoid.append("chắc chắn nói rằng")
        return _dedupe(avoid)

    def _risk_flags(
        self,
        *,
        evidence: EvidencePacket,
        resolved_characters: list[ReviewResolvedCharacter],
    ) -> list[str]:
        flags: list[str] = []
        if evidence.hard_flags.get("ocr_uncertain"):
            flags.append("ocr_uncertain")
        if evidence.hard_flags.get("identity_uncertain"):
            flags.append("identity_uncertain")
        if any(c.usage_rule == "describe_only" for c in resolved_characters):
            flags.append("character_low_confidence")
        if _safe_float(evidence.metadata.get("confidence"), 1.0) < 0.5:
            flags.append("low_vision_confidence")
        return _dedupe(flags)

    def _story_beat(self, *, frame_index: int, total_frames: int) -> str:
        if total_frames <= 1:
            return "single"
        ratio = frame_index / max(total_frames, 1)
        if ratio <= 0.15:
            return "setup"
        if ratio >= 0.85:
            return "payoff"
        return "development"

    def _target_text_shape(self, *, frame_role: FrameRole, tempo: Tempo) -> dict[str, Any]:
        if tempo == "short":
            return {"min_chars": 45, "max_chars": 120, "max_sentences": 1}
        if tempo == "emphasis":
            return {"min_chars": 70, "max_chars": 220, "max_sentences": 2}
        return {"min_chars": 60, "max_chars": 170, "max_sentences": 2}

    def _composition_mode(self, frame_role: FrameRole) -> str:
        if frame_role == "dialogue":
            return "dialogue_forward"
        if frame_role == "reveal":
            return "emphasis_reveal"
        if frame_role == "bridge":
            return "continuity_bridge"
        return "narration"

    def _open_threads(
        self,
        *,
        main_event: str,
        frame_role: FrameRole,
        previous_threads: list[str],
    ) -> list[str]:
        threads = [_normalize_text(item) for item in previous_threads if _normalize_text(item)]
        if frame_role in {"reveal", "action"} and main_event:
            threads.append(_trim(main_event, 100))
        return _dedupe(threads)[-6:]

    def _tension_level(
        self, *, frame_role: FrameRole, evidence: EvidencePacket, story_beat: str
    ) -> float:
        base = {"setup": 0.35, "development": 0.5, "payoff": 0.7}.get(story_beat, 0.45)
        if frame_role in {"action", "reveal"}:
            base += 0.2
        if evidence.hard_flags:
            base -= 0.1
        return max(0.0, min(1.0, round(base, 2)))

    def _evidence_summary(self, *, evidence: EvidencePacket, main_event: str) -> str:
        text_bits = [_block_text(b) for b in evidence.text_blocks if _block_text(b)]
        chars = [
            c.narrator_ref or c.canonical_name
            for c in self._resolve_characters(
                evidence=evidence,
                story_context={},
                reference_memory={},
            )
        ]
        parts = [main_event, *text_bits[:2], *[c for c in chars if c]]
        return _trim(" | ".join(_dedupe(parts)), 260)


def fallback_text_from_context(packet: ReviewContextPacket) -> str:
    include = [_normalize_text(item) for item in packet.must_include if _normalize_text(item)]
    event = _normalize_text(packet.main_event)
    lead = _normalize_text(packet.continuity_line)

    if packet.frame_role == "dialogue" and include:
        text = include[0]
    elif packet.frame_role == "reaction":
        ref = next(
            (c.narrator_ref for c in packet.resolved_characters if c.narrator_ref),
            "người này",
        )
        text = f"{ref} khựng lại trước biến chuyển vừa xảy ra."
    elif packet.frame_role == "reveal":
        text = event or "Một bí mật mới vừa được hé lộ."
    elif packet.frame_role == "silence":
        text = "Không khí bỗng chùng xuống, như báo hiệu chuyện chẳng lành."
    else:
        text = event or (include[0] if include else "Diễn biến kế tiếp bắt đầu căng hơn.")

    if lead and not text.lower().startswith(lead.lower()):
        text = f"{lead} {text}".strip()
    return _trim(text, int(packet.target_text_shape.get("max_chars") or 170))


def evidence_packet_to_dict(packet: EvidencePacket) -> dict[str, Any]:
    if is_dataclass(packet):
        return asdict(packet)
    return dict(packet)


def first_words(text: str, count: int) -> str:
    words = _normalize_text(text).split()
    return " ".join(words[: max(1, count)])


def _known_character_records(context: dict[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for raw in context.get("characters") or []:
        label = _normalize_text(str(raw))
        if not label:
            continue
        name = re.split(r"\s[-\[(]", label, maxsplit=1)[0].strip()
        aliases: list[str] = []
        paren = re.search(r"\(([^)]+)\)", label)
        if paren:
            aliases = [p.strip() for p in paren.group(1).split(",") if p.strip()]
        records.append({"name": name or label, "aliases": aliases, "label": label})
    return records


def _match_known_character(character: CharacterEvidence, records: list[dict[str, Any]]) -> str:
    haystack_parts = [
        character.local_ref,
        character.role_hint,
        character.gender_guess,
        character.age_band,
        " ".join(character.appearance or []),
        *(str(v) for v in (character.metadata or {}).values() if isinstance(v, str)),
    ]
    haystack = " ".join(haystack_parts).lower()
    for record in records:
        names = [record.get("name", ""), *(record.get("aliases") or [])]
        for name in names:
            clean = _normalize_text(str(name))
            if clean and clean.lower() in haystack:
                return clean
    return ""


def _neutral_ref(character: CharacterEvidence) -> str:
    gender = (character.gender_guess or "").lower()
    role = (character.role_hint or "").strip()
    if role and role.lower() not in {"main", "protagonist", "unknown", "person"}:
        return role
    if any(token in gender for token in ("female", "nu", "nữ", "girl", "woman")):
        return "cô ta"
    if any(token in gender for token in ("male", "nam", "boy", "man")):
        return "anh ta"
    return "người này"


def _description_ref(character: CharacterEvidence) -> str:
    if character.appearance:
        return _trim(", ".join(character.appearance), 60)
    return _neutral_ref(character)


def _main_visual_event(evidence: EvidencePacket) -> str:
    facts = evidence.visual_facts or {}
    candidates = [
        facts.get("detailed_scene_events"),
        *_as_text_list(facts.get("actions")),
        facts.get("scene"),
        facts.get("emotion"),
    ]
    for value in candidates:
        clean = _normalize_text(str(value or ""))
        if clean:
            return clean
    caption = _normalize_text(str(evidence.metadata.get("caption_candidate") or ""))
    return caption


def _block_text(block: TextBlock) -> str:
    return _normalize_text(block.translated_text or block.raw_text)


def _as_text_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        clean = _normalize_text(value)
        return [clean] if clean else []
    if isinstance(value, (list, tuple, set)):
        return [_normalize_text(str(item)) for item in value if _normalize_text(str(item))]
    clean = _normalize_text(str(value))
    return [clean] if clean else []


def _is_story_text_block(block: TextBlock) -> bool:
    block_type = str(block.block_type or "").lower()
    return bool(block.is_story_text or block_type in {"dialogue", "thought", "narration_box"})


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _trim(text: str, limit: int) -> str:
    clean = _normalize_text(text)
    if len(clean) <= limit:
        return clean
    return clean[: max(0, limit - 1)].rstrip(" ,.;:") + "…"


def _dedupe(items: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        clean = _normalize_text(item)
        key = clean.lower()
        if clean and key not in seen:
            result.append(clean)
            seen.add(key)
    return result
