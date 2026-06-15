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
# Hard-fail: marker mode 2-lớp cũ. Sau refactor 1-trường, narrator phải
# paraphrase TẤT CẢ system/SFX/narration_box thành câu kể tự nhiên.
# Nếu thấy bất kỳ marker nào còn nguyên trong text → reject ngay.
_MARKER_RE = re.compile(r"\[(?:Lời dẫn|Hệ thống|Âm thanh)\]", re.IGNORECASE)
# Hard-fail: pattern "<Tên>:" mở thoại kiểu chat. Narrator phải dùng động
# từ dẫn ("gằn giọng,", "thầm nhủ,") thay vì prefix "Tên: ...".
_SPEAKER_PREFIX_RE = re.compile(r"(?:^|[\.\!\?\n]\s*)([A-ZÀ-Ỹ][\wÀ-ỹ ]{0,40}?):\s*[\"“”]?[A-ZÀ-Ỵ“]")
# Dấu nháy thoại ĐƯỢC PHÉP (style kênh YouTube manhwa Việt: động từ dẫn +
# dấu phẩy + "thoại"). Không còn hard-fail — đây là pattern chuẩn của kênh.
_CJK_RE = re.compile(r"[一-鿿㐀-䶿豈-﫿぀-ゟ゠-ヿ]")
_HANGUL_RE = re.compile(r"[가-힯ᄀ-ᇿ㄰-㆏]")

_MAX_LEN = 380
_MIN_LEN = 30
_DIVERSITY_WINDOW = 5

_SCORE_SYSTEM_PROMPT = """\
Bạn là biên tập viên trưởng cho video kể chuyện manhwa tiếng Việt theo CHUẨN KÊNH 1-LỚP LIỀN MẠCH.

Output Writer là MỘT đoạn text DUY NHẤT (vừa hiển thị UI vừa TTS đọc), trong đó:
- Tả visual + cảm xúc + bối cảnh.
- TẤT CẢ system/SFX/narration_box ĐÃ ĐƯỢC PARAPHRASE thành câu kể tự nhiên (không marker, không "[Hệ thống]"/"[Lời dẫn]"/"[Âm thanh]").
- Dialogue/inner_thought được kể theo style kênh YouTube manhwa Việt: <động từ dẫn> ("gằn giọng", "lạnh nhạt đáp", "nhếch môi cười nói", "thầm nhủ") + dấu phẩy + "<nội dung thoại trong dấu nháy>". KHÔNG có "<Tên>:" prefix kiểu chat.

INPUT của bạn gồm:
  - Đoạn text cần chấm.
  - Evidence của frame (visual_event, scene, emotion, người nói nếu có).
  - OCR raw đã phân loại (raw từ Vision — để bạn so xem text có cover đủ ý không).
  - Tempo của scene.

BẠN PHẢI ĐÁNH GIÁ ĐOẠN TEXT QUA 6 TIÊU CHÍ CHECKLIST SAU (Trả về true nếu đạt, false nếu vi phạm):
1. satisfies_director_plan:
   - Đoạn text có tuân thủ đúng chỉ đạo cốt truyện của kịch bản DIRECTOR PLAN (story_function, must_mention, avoid) không?
   - Ví dụ: Director yêu cầu "avoid: Roderick" nhưng text lại nhắc đến Roderick -> false.
2. covers_ocr_content:
   - Đoạn text có nhúng đầy đủ tất cả các thoại hoặc thông báo OCR quan trọng từ Vision không?
   - Nếu OCR có dialogue/inner_thought hoặc narration_box quan trọng mà text bỏ qua/tóm tắt sai ý -> false.
3. no_repetition_of_recent_narrations:
   - So sánh text với RECENT NARRATION (3 frame trước) được cung cấp.
   - Nếu text mô tả lặp lại cùng hành động/cảm xúc/beat mà frame trước đã kể mà không thêm thông tin mới (hệ quả, phản ứng) -> false.
   - Nếu lặp lại nguyên văn cụm từ chính -> false.
4. no_forbidden_names:
   - Đoạn text có gọi tên nhân vật nằm trong danh sách CẤM gọi tên (Forbidden Names) không?
   - Nếu có -> false.
5. natural_vietnamese_style:
   - Lời dẫn có tự nhiên, gọn gàng, chuẩn phong cách manhwa review tiếng Việt, không bị cụt hay lỗi ngữ pháp không?
   - Đánh relaxed: aside/cà khịa_max 2/1 (không phải >=3). Slang đúng lúc OK. Không quá nghiêm.
   - BẮT BUỘC bắt lỗi "kể 2 lớp" của Narration Box: Nếu text chứa các câu kiểu "Dòng chữ kể rằng", "Tác giả viết rằng", "Có dòng chữ hiện lên", "Hiện lên dòng chữ..." -> false. (Phải nhúng trực tiếp OCR vào lời dẫn mà không giới thiệu về sự tồn tại của chữ viết).
6. tts_smoothness:
   - Text có mượt khi TTS đọc không? Kiểm tra: (a) câu nào >150 ký tự lời dẫn (không tính dialogue) -> false; (b) 3+ câu hành động liên tiếp không có dialogue/break -> false; (c) lặp cấu trúc câu >2 lần liên tiếp -> false; (d) dialogue có dấu nháy đôi đúng format không? (e) multi-speaker có tên/đại từ rõ ràng ở mỗi câu không? (f) dialogue-heavy frame (≥2 thoại) có narration setup >8 từ không? -> false nếu có; (g) emotion rage/shock có dùng câu >60 ký tự lời dẫn không? -> false nếu có (câu ngắn cho emotion mạnh).

KHI VISION FAIL (extraction_failed=True hoặc visual_event rỗng):
- Set tất cả các tiêu chí checklist = false. Ghi issues là "vision_extraction_failed — cần re-run vision".

LƯU Ý:
- Marker [Lời dẫn]/[Hệ thống]/[Âm thanh] và pattern "<Tên>:" đã được lọc trước đó, bạn không cần kiểm tra lại.
- Dấu nháy "..." quanh dialogue ĐƯỢC PHÉP và là bắt buộc — không đánh lỗi vì có dấu nháy.
- Khi vision confidence thấp (< 0.6), kiểm tra thoáng; không đánh lỗi vì narrator tả chung chung.

Tối đa 4 issues, mỗi issue ≤ 14 từ, NÊU LỖI CỤ THỂ KHI TIÊU CHÍ LÀ FALSE:
  - "bỏ sót dialogue '<trích>'".
  - "không khớp visual_event: <điểm lệch>".
  - "opener trùng <opener đã dùng>".
  - "tên cấm: <name>".
  - "paraphrase sai ý OCR: <điểm sai>".
  - "câu quá dài cho TTS: <số> ký tự".
  - "multi-speaker thiếu chủ ngữ: <vị trí>".
  - "lặp cấu trúc: <mô tả>".
KHÔNG khen, KHÔNG dài dòng.

Chỉ trả JSON theo format:
{
  "checklist": {
    "satisfies_director_plan": true|false,
    "covers_ocr_content": true|false,
    "no_repetition_of_recent_narrations": true|false,
    "no_forbidden_names": true|false,
    "natural_vietnamese_style": true|false,
    "tts_smoothness": true|false
  },
  "issues": ["<vấn đề ngắn nếu tiêu chí false>", ...]
}
"""

_REPAIR_SYSTEM_PROMPT = """\
Bạn là editor sửa narration cho video kể chuyện manhwa 1-LỚP LIỀN MẠCH.

NGUYÊN TẮC SỬA:
- Output là MỘT đoạn text 1-5 câu. Độ dài theo tempo: pause 40-120, normal 60-250, multi-dialogue 80-380 ký tự.
- KHÔNG marker [Lời dẫn]/[Hệ thống]/[Âm thanh] — paraphrase thành câu narrator kể.
- KHÔNG pattern "<Tên>:" prefix kiểu chat. Kể dialogue theo style kênh YouTube: <động từ dẫn> ("gằn giọng", "lạnh nhạt đáp", "nhếch môi cười nói", "thầm nhủ") + dấu phẩy + "<nội dung thoại trong dấu nháy>".
- Bám sát visual_event + OCR đã cho. Cover đầy đủ dialogue/system/SFX (nếu có) bằng cách EMBED inline.
- Giữ NGUYÊN người nói/cách gọi mà hướng dẫn yêu cầu (vd "có người"/"một giọng nói") — không tự đoán tên.
- Đọc số bằng chữ tiếng Việt (60→sáu mươi, 1000→một nghìn).
- Câu phải kết thúc gọn.
- TTS SMOOTHNESS: Nếu text có câu lời dẫn >150 ký tự (không tính dialogue trong nháy) → chia nhỏ. Nếu 3+ câu hành động liên tiếp → xen 1 câu reaction/dialogue break. Multi-speaker phải có tên/đại từ rõ ở mỗi câu dialogue. Tránh lặp cấu trúc câu >2 lần liên tiếp.
- DIALOGUE-HEAVY: Khi frame chủ yếu là dialogue (≥2 thoại), narration setup tối đa 5-8 từ rồi dẫn thẳng vào dialogue. Không tả visual lan man trước thoại.
- EMOTION PACING: rage/shock → câu ngắn 15-40 ký tự, động từ mạnh. sorrow/calm → câu chậm 40-80 ký tự. Tùy emotion điều chỉnh rhythm, không viết đều đều 1 kiểu.

OUTPUT:
- Trả về 1 đoạn text tiếng Việt, viết tự nhiên đủ ý, không markdown, không giải thích, không CJK/Hangul.
- KHÔNG bao quanh JSON; chỉ output đoạn thuần (hệ thống sẽ tự bóc).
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
        recent_narrations: list[str] | None = None,
        evidence: Any = None,
        ocr_text: str = "",
        scene: Any = None,
        rag_block: str = "",
        director_plan: Any = None,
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
                frame_index,
                hard_issues,
                text[:120],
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
            director_plan=director_plan,
            recent_narrations=recent_narrations,
        )
        passed = score >= self._threshold
        logger.info(
            "critic_tool.review.ai_score frame=%d score=%.2f passed=%s issues=%s text=%r",
            frame_index,
            score,
            passed,
            ai_issues,
            text[:120],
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
        rag_block: str = "",
        director_plan: Any = None,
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
                "OCR raw (đã phân loại — text mới PHẢI embed inline tất cả):\n" + ocr_text.strip()
            )
        instruction_parts.append(
            "Viết 1 đoạn tiếng Việt tự nhiên, đủ ý, súc tích (có thể tách bằng dấu chấm). "
            "Không marker, không '<Tên>:' prefix, không CJK, không markdown. "
            'Dialogue: <động từ dẫn>, "<thoại>" (dấu nháy đôi BẮT BUỘC).'
        )
        instruction = " | ".join(instruction_parts)

        user_blocks = []
        if rag_block and rag_block.strip():
            user_blocks.append(rag_block.strip())
        if evidence_block:
            user_blocks.append(evidence_block)
        if ocr_block:
            user_blocks.append(ocr_block)
        # DirectorPlan — nhắc Repair bám chỉ đạo cốt truyện khi viết lại
        if director_plan is not None:
            dp_parts: list[str] = ["=== DIRECTOR PLAN (bám sát khi sửa) ==="]
            if getattr(director_plan, "story_function", ""):
                dp_parts.append(f"Story Function: {director_plan.story_function}")
            if getattr(director_plan, "beat", ""):
                dp_parts.append(f"Beat: {director_plan.beat}")
            if getattr(director_plan, "writer_intent", ""):
                dp_parts.append(f"Writer Intent: {director_plan.writer_intent}")
            if getattr(director_plan, "must_keep_ocr", []):
                dp_parts.append("Must Keep OCR: " + " | ".join(director_plan.must_keep_ocr))
            if getattr(director_plan, "must_mention", []):
                dp_parts.append("Must Mention: " + " | ".join(director_plan.must_mention))
            if getattr(director_plan, "avoid", []):
                dp_parts.append("Avoid: " + " | ".join(director_plan.avoid))
            user_blocks.append("\n".join(dp_parts))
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

        # Tính độ dài lời dẫn (không tính phần OCR đã khớp nguyên văn)
        narrator_text = clean
        for ocr in must_include_ocr:
            if ocr and ocr in narrator_text:
                # Chỉ replace 1 lần đầu tiên cho mỗi OCR
                narrator_text = narrator_text.replace(ocr, "", 1)

        narrator_len = len(narrator_text.strip())

        # Hard fail nếu lời dẫn quá 180 ký tự (không tính thoại)
        if narrator_len > 180:
            hard.append(f"Lời dẫn quá dài: {narrator_len} ký tự (max 180, không tính thoại)")

        # TTS-friendly: tính lời dẫn KHÔNG tính dialogue trong dấu nháy
        tts_narrator = clean
        for match in re.finditer(r'"[^"]*"', clean):
            tts_narrator = tts_narrator.replace(match.group(0), "", 1)
        tts_narrator_len = len(tts_narrator.strip())
        if tts_narrator_len > 150:
            hard.append(f"Lời dẫn TTS quá dài: {tts_narrator_len} ký tự (max 150, không tính dialogue)")

        if len(clean) > max_chars:
            hard.append(f"Tổng text quá dài: {len(clean)} ký tự (max {max_chars})")
        if len(clean) < min_chars:
            hard.append(f"Tổng text quá ngắn: {len(clean)} ký tự (min {min_chars})")

        for pat in _FORBIDDEN_TOKENS:
            if pat.search(clean):
                hard.append(f"Từ cấm: {pat.pattern}")
        if _CJK_RE.search(clean):
            hard.append("Chứa ký tự CJK")
        if _HANGUL_RE.search(clean):
            hard.append("Chứa ký tự Hangul")
        # Hard reject markers còn sót — sau refactor 1-trường, narrator
        # PHẢI paraphrase mọi system/SFX/narration_box thành câu kể.
        marker_match = _MARKER_RE.search(clean)
        if marker_match:
            hard.append(f"Marker còn sót: '{marker_match.group(0)}' — paraphrase thành câu kể")
        # Hard reject pattern "<Tên>: ..." prefix kiểu chat — phải dùng
        # động từ dẫn ("gằn giọng,", "thầm nhủ,") thay vì prefix.
        speaker_match = _SPEAKER_PREFIX_RE.search(clean)
        if speaker_match:
            hard.append(
                f"Pattern '<Tên>:' chat-style: '{speaker_match.group(1).strip()}:' — "
                "phải dùng động từ dẫn"
            )
        # Cặp dấu nháy thoại ĐƯỢC PHÉP — style kênh YouTube manhwa Việt
        # dùng <động từ dẫn>, "<thoại>". Không còn check ở đây.

        for name in forbidden_names:
            if name and re.search(rf"\b{re.escape(name)}\b", clean, re.IGNORECASE):
                hard.append(f"Dùng tên bị cấm: {name}")

        # OCR đã nhập vào narration; không được mất text OCR chính.
        for raw in must_include_ocr:
            needle = str(raw or "").strip()
            if not needle or len(needle) < 2:
                continue
            # Cho phép paraphrase, nhưng nếu OCR ngắn/thuật ngữ rõ mà biến mất hoàn toàn thì hard fail.
            compact = re.sub(r"\s+", "", needle.lower())
            clean_compact = re.sub(r"\s+", "", clean.lower())
            key_tokens = [tok for tok in re.findall(r"[A-Za-zÀ-ỹ0-9]+", needle) if len(tok) >= 2]
            token_hits = sum(1 for tok in key_tokens if tok.lower() in clean.lower())
            if len(compact) <= 24 and compact not in clean_compact and token_hits == 0:
                hard.append(f"Bỏ sót OCR chính: {needle[:40]}")
                break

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
        director_plan: Any = None,
        recent_narrations: list[str] | None = None,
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
                ev_lines.append(f"Importance: {importance:.2f} | Scene tension: {tension:.2f}")
            if confidence:
                ev_lines.append(
                    f"Vision confidence: {confidence:.2f}"
                    + (
                        " (THẤP — chấm khoan dung khi narration tả chung chung)"
                        if confidence < 0.6
                        else ""
                    )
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
                            f"  • {ref or '(unnamed)'}" + (f" — {desc}" if desc else "")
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
            user_blocks.append("ĐƯỢC gọi tên (registry hợp lệ): " + ", ".join(allowed_names[:8]))
        if forbidden_names:
            user_blocks.append(
                "CẤM gọi tên (describe-only / không có trong panel): "
                + ", ".join(forbidden_names[:10])
            )

        if ocr_text and ocr_text.strip():
            # Đây là RAW OCR đã phân loại từ vision (debug/audit). Critic
            # so sánh xem ``text`` đã embed inline hết các loại
            # dialogue/system/SFX vào câu kể hay chưa.
            user_blocks.append(
                "OCR raw (đã phân loại — text PHẢI cover hết bằng paraphrase):\n" + ocr_text.strip()
            )

        # Recent narrations — Critic dùng để bắt lặp ý, không chỉ lặp opener.
        if recent_narrations:
            recent_lines = ["=== RECENT NARRATION (bắt lặp ý, không lặp beat) ==="]
            for n in recent_narrations[-3:]:
                clean = str(n or "").strip()
                if clean:
                    recent_lines.append(f"- {clean[:260]}")
            if len(recent_lines) > 1:
                user_blocks.append("\n".join(recent_lines))

        # Bơm DirectorPlan vào Critic để chấm độ tuân thủ kịch bản
        if director_plan is not None:
            dp_parts: list[str] = ["=== DIRECTOR PLAN (chỉ đạo bắt buộc bám) ==="]
            if getattr(director_plan, "story_function", ""):
                dp_parts.append(f"Story Function: {director_plan.story_function}")
            if getattr(director_plan, "beat", ""):
                dp_parts.append(f"Beat: {director_plan.beat}")
            if getattr(director_plan, "writer_intent", ""):
                dp_parts.append(f"Writer Intent: {director_plan.writer_intent}")
            if getattr(director_plan, "must_keep_ocr", []):
                dp_parts.append("Must Keep OCR: " + " | ".join(director_plan.must_keep_ocr))
            if getattr(director_plan, "must_mention", []):
                dp_parts.append("Must Mention: " + " | ".join(director_plan.must_mention))
            if getattr(director_plan, "avoid", []):
                dp_parts.append("Avoid: " + " | ".join(director_plan.avoid))
            user_blocks.append("\n".join(dp_parts))

        user_blocks.append(f"Text cần chấm:\n{text}")

        messages = [
            ChatMessage(role="system", text=_SCORE_SYSTEM_PROMPT),
            ChatMessage(role="user", text="\n\n".join(user_blocks)),
        ]
        try:
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._score_profile
            )
        except ChatError as exc:
            # Scoring unavailable: do not auto-pass; force repair/review below threshold.
            logger.warning("critic_tool.score_failed err=%s -> below_threshold", exc)
            return (
                max(0.0, float(self._threshold) - 2.0),
                ["critic_unavailable — cần review lại vì critic backend lỗi"],
            )
        data = parse_json_object(result.text)

        # Đọc checklist JSON và score cũ (nếu có)
        checklist = data.get("checklist") if data else None
        raw_score = data.get("score") if data else None

        # Mặc định chưa đạt (nếu parse lỗi)
        score = 5.0

        if isinstance(checklist, dict):
            # Kiểm tra xem có tiêu chí nào là False hay không
            failed_items = [k for k, v in checklist.items() if v is False]
            if not failed_items:
                score = 10.0
            else:
                score = 5.0
        elif raw_score is not None:
            # Tương thích ngược với format score cũ
            try:
                numeric_score = float(raw_score)
                if numeric_score >= float(self._threshold):
                    score = numeric_score
                else:
                    score = numeric_score
            except (TypeError, ValueError):
                logger.warning(
                    "critic_tool.score_unparsed -> below_threshold raw=%r",
                    (result.text or "")[:160],
                )
                return (5.0, ["score_unparsed — output critic không có field checklist hoặc score hợp lệ"])
        else:
            logger.warning(
                "critic_tool.score_unparsed -> below_threshold raw=%r",
                (result.text or "")[:160],
            )
            # Fallback nếu không parse được checklist hay score
            return (5.0, ["score_unparsed — output critic không có field checklist hoặc score"])

        issues_raw = data.get("issues")
        issues = (
            [str(i).strip() for i in issues_raw if str(i).strip()]
            if isinstance(issues_raw, list)
            else []
        )

        # Tự động map checklist = False vào issues nếu chưa có
        if isinstance(checklist, dict):
            for k, v in checklist.items():
                if v is False:
                    lbl = ""
                    if k == "satisfies_director_plan":
                        lbl = "Không tuân thủ Director Plan"
                    elif k == "covers_ocr_content":
                        lbl = "Bỏ sót hoặc sai lệch OCR thoại/tin nhắn"
                    elif k == "no_repetition_of_recent_narrations":
                        lbl = "Lặp ý so với các câu trước"
                    elif k == "no_forbidden_names":
                        lbl = "Vi phạm dùng tên bị cấm"
                    elif k == "natural_vietnamese_style":
                        lbl = "Văn phong tiếng Việt không tự nhiên hoặc lỗi cấu trúc"
                    elif k == "tts_smoothness":
                        lbl = "Text không mượt khi TTS đọc (câu quá dài/thiếu break/lặp cấu trúc)"

                    if lbl and not any(lbl.lower() in iss.lower() for iss in issues):
                        issues.append(lbl)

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
        if data:
            # Schema mới: ``text``. Giữ ``narration`` cho backward compat
            # với run đang dở dang sau migration.
            for key in ("text", "narration", "tts_text"):
                value = data.get(key)
                if value:
                    return str(value).strip()
        return (text or "").strip()
