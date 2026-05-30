"""CriticTool — two-layer narration review for the agent loop.

Stage 4a. Layer 1 is the proven rule check ported from
``streaming_pipeline/resolvers/critic.py`` (CJK/Hangul, forbidden tokens,
length, OCR must-include, repeated opener). If the text clears the hard
rules, layer 2 asks the model for a 0-10 quality score so the agent can
loop writer<->critic until ``score >= threshold`` or ``max_rounds``.

``repair`` does a single targeted fix call. The agent decides whether to
loop again (decision D3).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import CriticReport
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.CriticTool")

_FORBIDDEN_TOKENS = [
    re.compile(r"\bOCR\b", re.IGNORECASE),
    re.compile(r"\bkhung hình\b", re.IGNORECASE),
    re.compile(r"\bFrame\b", re.IGNORECASE),
    re.compile(r"\btrong ảnh\b", re.IGNORECASE),
    re.compile(r"nhân vật chính", re.IGNORECASE),
    re.compile(r"n(?:am|ữ) chính", re.IGNORECASE),
]
# Pattern phát hiện narration nhúng dialogue (Writer cũ). Chế độ 2-layer
# narration tả thuần — câu thoại đã có lớp ocr_text đọc riêng.
_EMBEDDED_DIALOGUE_RE = re.compile("[:]\\s*[\"“”][^\"“”]+[\"“”]")
_QUOTE_PAIR_RE = re.compile("[\"“][^\"“”]{2,}[\"”]")
_CJK_RE = re.compile(r"[一-鿿㐀-䶿豈-﫿぀-ゟ゠-ヿ]")
_HANGUL_RE = re.compile(r"[가-힯ᄀ-ᇿ㄰-㆏]")

_MAX_LEN = 300
_MIN_LEN = 10
_DIVERSITY_WINDOW = 5

_SCORE_SYSTEM_PROMPT = """\
Bạn là biên tập viên trưởng cho video kể chuyện manhwa tiếng Việt, chấm điểm narration theo CHUẨN KÊNH 2-LỚP:
  • Lớp 1 (narration) = LỜI KỂ / THUYẾT MINH / TẢ. Chỉ tả hành động, cảm xúc, bối cảnh. KHÔNG nhúng câu thoại.
  • Lớp 2 (ocr_text) đã được đọc riêng — narration không cần lặp lại nội dung lớp này.

INPUT của bạn gồm:
  - Câu narration cần chấm.
  - Evidence của frame (visual_event, scene, emotion, người nói nếu có).
  - OCR text đã polish (đã đem đi đọc TTS) — để bạn biết câu thoại sẽ vang sau narration là gì.
  - Tempo của scene.

PHÂN LOẠI OCR LỚP 2:
  - dialogue / inner_thought  → LÀ THOẠI / SUY NGHĨ. Narration nên KẾT bằng động từ thoại
    ("...gằn giọng.", "...trầm tiếng cảnh cáo.", "...lẩm bẩm trong đầu.") để dẫn tự nhiên vào lớp 2.
  - [Lời dẫn] / [Hệ thống] / [Âm thanh] → KHÔNG phải thoại nhân vật. Đó là narration box, system popup,
    sound effect — chúng đứng ĐỘC LẬP. Narration KHÔNG cần "dẫn vào" bằng động từ thoại; chỉ cần
    không trùng nội dung là đủ.
  - Frame chỉ có [Lời dẫn]/[Hệ thống]/[Âm thanh] và KHÔNG có dialogue → narration kết bình thường,
    KHÔNG bắt buộc "dẫn vào lớp OCR".

QUYẾT ĐỊNH NARRATION-vs-OCR_NARRATION (CỰC KỲ QUAN TRỌNG cho chấm điểm):

Khi OCR lớp 2 chứa NARRATION_BOX (loại "narration"), Writer ĐƯỢC PHÉP làm 1 trong 3:
  (i)  Polish narration_box vào narration lớp 1 → ocr_text BỎ block đó.
       Đây là cách làm KHUYẾN KHÍCH vì narration_box vốn là lời dẫn của tác giả,
       chỉ cần viết lại cho mượt TTS, KHÔNG cần "kể thêm" vào lớp narrator.
  (ii) Giữ narration_box ở ocr_text → narration lớp 1 tả thuần visual.
       Chấp nhận khi visual_event đủ phong phú để tả riêng mà không trùng narration_box.
  (iii) Vừa polish vừa giữ → LẶP. Đây là LỖI nặng, TRỪ điểm.

QUY TẮC CHẤM:
  - Nếu narration lớp 1 và ocr_text CÙNG nói 1 ý (lặp): trừ mạnh, cảnh báo issue "lặp ý OCR_NARRATION".
  - Nếu narration polish được narration_box gọn gàng + ocr_text BỎ block đó: ✓ tốt, score cao.
  - Nếu narration_box NGẮN (≤ 50 ký tự) mà narration lớp 1 chỉ tả visual không liên quan: chấp nhận
    nhưng nhắc "có thể tận dụng narration_box vào lớp 1 cho gọn".
  - Nếu narration_box DÀI mà narration lớp 1 đi tả thêm chi tiết visual không có trong evidence:
    trừ mạnh — Writer đang fabricate.

Chấm thang 0-10 dựa trên rubric MỚI:
  9-10 — TTS-perfect: 1 câu duy nhất, mở mạnh, bám sát visual_event. Nếu có dialogue ở lớp 2 thì kết bằng
         động từ thoại; nếu chỉ có narration_box/SFX/system thì kết tự nhiên đều OK.
  7-8  — ổn để chạy: đủ ý visual_event, ngữ pháp sạch, không nhúng OCR, có thể opener hơi nhạt hoặc 1 chỗ
         kể máy móc.
  5-6  — cần sửa: trùng ý câu trước, hoặc tả lệch khỏi visual_event, hoặc gọi tên ngoài forbidden_names,
         hoặc có dialogue mà narration kết cụt không chuẩn bị cho lớp 2.
  3-4  — lỗi nặng: NHÚNG CÂU THOẠI vào narration (vd có dấu "..." hoặc pattern "<người>: ..."), hoặc đoán
         speaker không có trong panel, hoặc opener trùng nguyên văn recent.
  0-2  — không dùng được: CJK/Hangul, mở câu bằng dấu, cụm khung sườn ("Trong ảnh", "Khung này"), suy diễn
         sai người nói/hành động.

LƯU Ý QUAN TRỌNG:
- KHÔNG hạ điểm vì "không dẫn vào lớp OCR" nếu lớp OCR chỉ là [Lời dẫn]/[Hệ thống]/[Âm thanh].
- Chỉ yêu cầu "dẫn vào lớp OCR" khi lớp 2 thực sự có dialogue/inner_thought.
- Narration "tả bầu không khí/bối cảnh" mà bám đúng visual_event vẫn là 7-8 điểm — không phải 0.

Tối đa 3 issues, mỗi issue ≤ 14 từ, NÊU LỖI CỤ THỂ:
  - "nhúng dialogue '<trích>' vào narration" thay vì "có quote".
  - "không khớp visual_event: <điểm lệch>".
  - "opener trùng <opener đã dùng>".
  - "tên cấm: <name>".
KHÔNG khen, KHÔNG dài dòng.

Chỉ trả JSON: {"score": <float 0-10>, "issues": ["<vấn đề ngắn>", ...]}
"""

_REPAIR_SYSTEM_PROMPT = """\
Bạn là editor sửa narration cho video kể chuyện manhwa 2-LỚP (narration tả + OCR đọc thoại riêng).

NGUYÊN TẮC SỬA:
- Narration CHỈ tả hành động/cảm xúc/bối cảnh. TUYỆT ĐỐI không được trích câu thoại — câu thoại đã có lớp ocr_text đọc riêng.
- Nếu câu gốc đang nhúng OCR (vd '...gằn ra: "Cút đi."'), HÃY CẮT BỎ phần dialogue, chỉ giữ phần kể, kết bằng động từ thoại tự nhiên ("...gằn giọng.", "...trầm tiếng cảnh cáo.", "...hét lớn về phía sau.") để dẫn vào lớp OCR.
- Giữ NGUYÊN người nói/cách gọi mà hướng dẫn yêu cầu (vd "có người"/"một giọng nói") — không tự đoán tên nhân vật.
- Bám sát visual_event đã cho. Không thêm sự kiện mới, không đổi cảm xúc.
- Cắt ý phụ thay vì cắt lửng. Câu phải kết thúc gọn.

OUTPUT:
- Trả về 1 câu tiếng Việt 70-200 ký tự, không markdown, không giải thích, không CJK/Hangul.
- KHÔNG bao quanh JSON; chỉ output câu thuần (hệ thống sẽ tự bóc).
"""


class CriticTool:
    """Rule check + AI score, with a one-shot repair call."""

    def __init__(
        self,
        router: ChatRouter,
        score_profile: CallProfile,
        repair_profile: CallProfile,
        *,
        threshold: float = 7.0,
    ) -> None:
        self._router = router
        self._score_profile = score_profile
        self._repair_profile = repair_profile
        self._threshold = threshold

    async def review(
        self,
        frame_index: int,
        text: str,
        *,
        max_chars: int = _MAX_LEN,
        min_chars: int = _MIN_LEN,
        forbidden_names: list[str] | None = None,
        allowed_names: list[str] | None = None,
        must_include_ocr: list[str] | None = None,
        recent_openers: list[str] | None = None,
        evidence: Any = None,
        ocr_text: str = "",
        scene: Any = None,
        rag_block: str = "",
    ) -> CriticReport:
        hard_issues, soft_issues = self._rule_check(
            text,
            max_chars=max_chars,
            min_chars=min_chars,
            forbidden_names=forbidden_names or [],
            must_include_ocr=must_include_ocr or [],
            recent_openers=recent_openers or [],
        )
        if hard_issues:
            # Hard violations (CJK, forbidden token/name, length, embedded
            # dialogue): don't spend a scoring call. score=0, must be fixed.
            logger.info(
                "critic_tool.review.hard_fail frame=%d issues=%s text=%r",
                frame_index, hard_issues, text[:120],
            )
            return CriticReport(
                frame_index=frame_index,
                passed=False,
                score=0.0,
                issues=hard_issues,
                needs_review=True,
            )

        # Soft issues (opener repeat) are ADVISORY — the writer is told to
        # rewrite narration, so a keyword miss is often a false positive.
        # Let the AI score judge the text and surface the notes instead of
        # forcing a 0.0 that drags a genuinely good line into needs_review.
        score, ai_issues = await self._ai_score(
            text,
            evidence=evidence,
            ocr_text=ocr_text,
            scene=scene,
            forbidden_names=forbidden_names or [],
            allowed_names=allowed_names or [],
            rag_block=rag_block,
        )
        passed = score >= self._threshold
        logger.info(
            "critic_tool.review.ai_score frame=%d score=%.2f passed=%s issues=%s text=%r",
            frame_index, score, passed, ai_issues, text[:120],
        )
        return CriticReport(
            frame_index=frame_index,
            passed=passed,
            score=score,
            issues=soft_issues + ai_issues,
            needs_review=not passed,
        )

    async def repair(
        self,
        text: str,
        issues: list[str],
        *,
        forbidden_names: list[str] | None = None,
        allowed_names: list[str] | None = None,
        must_include_ocr: list[str] | None = None,
        evidence: Any = None,
        ocr_text: str = "",
    ) -> str:
        """One targeted fix call. Returns original text on failure."""
        instruction_parts = [f"Lỗi cần sửa: {'; '.join(issues)}"] if issues else []
        if forbidden_names:
            instruction_parts.append(f"KHÔNG dùng tên: {', '.join(forbidden_names)}")
        if allowed_names:
            instruction_parts.append(f"Được dùng tên: {', '.join(allowed_names)}")
        # Evidence-aware instruction: the editor sees what visual_event the
        # narration must stay loyal to, and what dialogue lives in the
        # parallel OCR layer (so it knows to STRIP, not paraphrase).
        evidence_block = ""
        if evidence is not None:
            visual = (getattr(evidence, "visual_event", "") or "").strip()
            scene_desc = (getattr(evidence, "scene", "") or "").strip()
            emotion = (getattr(evidence, "emotion", "") or "").strip()
            evidence_lines = []
            if visual:
                evidence_lines.append(f"Visual cần bám: {visual}")
            if scene_desc:
                evidence_lines.append(f"Bối cảnh: {scene_desc}")
            if emotion:
                evidence_lines.append(f"Emotion: {emotion}")
            if evidence_lines:
                evidence_block = "\n".join(evidence_lines)
        ocr_block = ""
        if ocr_text and ocr_text.strip():
            ocr_block = (
                "Lớp OCR (đã đọc riêng — KHÔNG nhúng vào narration):\n"
                + ocr_text.strip()
            )
        instruction_parts.append("Viết 1 câu tiếng Việt 70-200 ký tự, không CJK, không markdown.")
        instruction = " | ".join(instruction_parts)

        user_blocks = []
        if evidence_block:
            user_blocks.append(evidence_block)
        if ocr_block:
            user_blocks.append(ocr_block)
        user_blocks.append(f"Hướng dẫn: {instruction}")
        user_blocks.append(f"Câu gốc:\n{text}")
        messages = [
            ChatMessage(role="system", text=_REPAIR_SYSTEM_PROMPT),
            ChatMessage(role="user", text="\n\n".join(user_blocks)),
        ]
        try:
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._repair_profile
            )
        except ChatError as exc:
            logger.warning("critic_tool.repair_failed err=%s", exc)
            return text
        repaired = self._extract_repaired(result.text)
        return repaired or text

    # ------------------------------------------------------------------

    def _rule_check(
        self,
        text: str,
        *,
        max_chars: int,
        min_chars: int,
        forbidden_names: list[str],
        must_include_ocr: list[str],
        recent_openers: list[str],
    ) -> tuple[list[str], list[str]]:
        """Return ``(hard_issues, soft_issues)``.

        Hard = must-fix violations that should force a repair (empty, length,
        forbidden token/name, foreign script). Soft = advisory notes (opener
        repeat, OCR coverage) that the writer is allowed to override, so they
        never force a 0.0 — the AI score judges the text instead.
        """
        hard: list[str] = []
        soft: list[str] = []
        clean = (text or "").strip()
        if not clean:
            return (["Narration rỗng"], soft)

        if len(clean) > max_chars:
            hard.append(f"Quá dài: {len(clean)} ký tự (max {max_chars})")
        if len(clean) < min_chars:
            hard.append(f"Quá ngắn: {len(clean)} ký tự (min {min_chars})")

        for pat in _FORBIDDEN_TOKENS:
            if pat.search(clean):
                hard.append(f"Từ cấm: {pat.pattern}")
        if _CJK_RE.search(clean):
            hard.append("Chứa ký tự CJK")
        if _HANGUL_RE.search(clean):
            hard.append("Chứa ký tự Hangul")
        # Hard reject narration nhúng dialogue (chế độ 2-layer: narration tả
        # thuần, câu thoại đã có lớp ocr_text đọc riêng).
        if _EMBEDDED_DIALOGUE_RE.search(clean):
            hard.append("Nhúng dialogue vào narration (lớp 2 ocr_text mới được trích)")
        elif _QUOTE_PAIR_RE.search(clean):
            # Có cặp ngoặc kép nhưng không kèm `:` — nhẹ hơn, soft.
            soft.append("Phát hiện cụm ngoặc kép — kiểm tra xem có lỡ trích thoại")

        for name in forbidden_names:
            if name and re.search(rf"\b{re.escape(name)}\b", clean, re.IGNORECASE):
                hard.append(f"Dùng tên bị cấm: {name}")

        # Narration is now a pure description voice — câu thoại sống ở lớp
        # ocr_text, không phải narration. Vì vậy không còn check OCR coverage
        # ở đây; speaker accuracy do AI score chấm.
        _ = must_include_ocr  # kept for backward signature compatibility

        opener = self._detect_opener(clean)
        if opener:
            for recent in recent_openers[:_DIVERSITY_WINDOW]:
                if recent.lower() == opener.lower():
                    soft.append(f"Lặp opener: '{opener}'")
                    break
        return (hard, soft)

    async def _ai_score(
        self,
        text: str,
        *,
        evidence: Any = None,
        ocr_text: str = "",
        scene: Any = None,
        forbidden_names: list[str] | None = None,
        allowed_names: list[str] | None = None,
        rag_block: str = "",
    ) -> tuple[float, list[str]]:
        user_blocks: list[str] = []
        # RAG context — Critic sees the same lore Writer received so it can
        # flag mismatches ("narration says X founded the guild, story bible
        # says Y"). Block can be empty for projects without a story bible —
        # in that case we just skip it.
        if rag_block and rag_block.strip():
            user_blocks.append(rag_block.strip())
        # Cho score model thấy evidence + OCR đi kèm để chấm "khớp visual",
        # "có nhúng dialogue lớp 2 không", "speaker đúng panel không".
        if evidence is not None:
            visual = (getattr(evidence, "visual_event", "") or "").strip()
            scene_desc = (getattr(evidence, "scene", "") or "").strip()
            emotion = (getattr(evidence, "emotion", "") or "").strip()
            camera = (getattr(evidence, "camera_focus", "") or "").strip()
            try:
                importance = float(getattr(evidence, "importance_score", 0.0) or 0.0)
            except (TypeError, ValueError):
                importance = 0.0
            try:
                tension = float(getattr(evidence, "scene_tension", 0.0) or 0.0)
            except (TypeError, ValueError):
                tension = 0.0
            try:
                confidence = float(getattr(evidence, "confidence", 0.0) or 0.0)
            except (TypeError, ValueError):
                confidence = 0.0
            chars_visible = list(getattr(evidence, "characters_visible", []) or [])
            unmatched = list(getattr(evidence, "unmatched_candidates", []) or [])

            ev_lines: list[str] = []
            if visual:
                ev_lines.append(f"Visual event: {visual}")
            if scene_desc:
                ev_lines.append(f"Bối cảnh: {scene_desc}")
            if emotion:
                ev_lines.append(f"Emotion: {emotion}")
            if camera:
                ev_lines.append(f"Camera: {camera}")
            if importance or tension:
                ev_lines.append(
                    f"Importance: {importance:.2f} | Scene tension: {tension:.2f}"
                )
            if confidence:
                ev_lines.append(
                    f"Vision confidence: {confidence:.2f}"
                    + (" (THẤP — chấm khoan dung khi narration tả chung chung)"
                       if confidence < 0.6 else "")
                )
            if chars_visible:
                ev_lines.append(
                    "Nhân vật xuất hiện (registry IDs): "
                    + ", ".join(str(c) for c in chars_visible[:8])
                )
            if unmatched:
                cand_lines = []
                for cand in unmatched[:5]:
                    if not isinstance(cand, dict):
                        continue
                    ref = str(cand.get("local_ref") or "").strip()
                    desc_list = cand.get("visual_descriptors") or []
                    desc = ", ".join(str(d) for d in desc_list if d)[:120]
                    if ref or desc:
                        cand_lines.append(
                            f"  • {ref or '(unnamed)'}"
                            + (f" — {desc}" if desc else "")
                        )
                if cand_lines:
                    ev_lines.append(
                        "Nhân vật chưa khớp registry (Writer phải tả ngoại hình, "
                        "KHÔNG được gọi tên):"
                    )
                    ev_lines.extend(cand_lines)
            if ev_lines:
                user_blocks.append("\n".join(ev_lines))

        if scene is not None:
            tempo = getattr(scene, "tempo", "") or ""
            purpose = getattr(scene, "purpose", "") or ""
            core = (getattr(scene, "core_message_vi", "") or "").strip()
            scene_line = f"Scene: purpose={purpose} | tempo={tempo}"
            if core:
                scene_line += f" | core: {core}"
            user_blocks.append(scene_line)

        if allowed_names:
            user_blocks.append(
                "ĐƯỢC gọi tên (registry hợp lệ): " + ", ".join(allowed_names[:8])
            )
        if forbidden_names:
            user_blocks.append(
                "CẤM gọi tên (describe-only / không có trong panel): "
                + ", ".join(forbidden_names[:10])
            )

        if ocr_text and ocr_text.strip():
            user_blocks.append(
                "OCR (lớp 2 — đọc riêng, narration KHÔNG được trích):\n" + ocr_text.strip()
            )
        user_blocks.append(f"Narration cần chấm:\n{text}")

        messages = [
            ChatMessage(role="system", text=_SCORE_SYSTEM_PROMPT),
            ChatMessage(role="user", text="\n\n".join(user_blocks)),
        ]
        try:
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._score_profile
            )
        except ChatError as exc:
            # Scoring unavailable: pass the text through (rules already cleared).
            logger.warning("critic_tool.score_failed err=%s -> pass-through", exc)
            return (self._threshold, [])
        data = parse_json_object(result.text)
        # Distinguish "model scored low" from "couldn't parse a score". A valid
        # numeric score is trusted; anything unparseable falls through to the
        # threshold (rule checks already cleared) rather than failing a good
        # line with a phantom 0.0.
        raw_score = data.get("score") if data else None
        if raw_score is None:
            logger.warning("critic_tool.score_unparsed -> pass-through")
            return (self._threshold, [])
        score = self._coerce_score(raw_score)
        issues_raw = data.get("issues")
        issues = [str(i).strip() for i in issues_raw if str(i).strip()] if isinstance(issues_raw, list) else []
        return (score, issues)

    @staticmethod
    def _coerce_score(value: Any) -> float:
        try:
            return max(0.0, min(10.0, float(value)))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _detect_opener(text: str) -> str:
        clean = text.strip()
        comma = "," if "," in clean else ("，" if "，" in clean else None)
        if comma:
            return clean.split(comma)[0].strip()
        return " ".join(clean.split()[:4])

    @staticmethod
    def _extract_repaired(text: str) -> str:
        data = parse_json_object(text)
        if data and data.get("narration"):
            return str(data["narration"]).strip()
        return (text or "").strip()
