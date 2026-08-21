"""Tier 3: Story Planner & Logic Agent (Fact vs Inference Engine).

Architecture:
- Analyzes objective visual evidence (Tier 1 FrameEvidence), Lookahead Buffer (5-10 frames preview),
  and 4-Tier Hierarchical Memory (GlobalMemory, ChapterMemory, SceneMemory, PageFrameMemory).
- Determines Scene Intent & Goal Framing:
  * scene_goal: "Đoạn này dùng để làm gì?"
  * narrative_hook: Hook mở đầu kịch tính/tò mò
  * climax_target: Đích đến cao trào phân cảnh
  * key_events: Danh sách sự kiện mấu chốt
  * pacing_instruction: Nhịp điệu kịch bản
  * foreshadowing_hints: Manh mối phục bút cài cắm
- Implements Epistemic Status Guardrails (Fact vs Inference vs Unknown):
  * FACT: Dữ kiện trực quan rõ ràng hoặc thoại OCR -> Khẳng định chắc chắn, dứt khoát.
  * INFERENCE: Suy luận logic có căn cứ -> Dùng giọng phỏng đoán/mềm ("dường như", "có vẻ", "đang toan tính").
  * UNKNOWN: Chi tiết chưa rõ, bí ẩn, chưa unlock -> TUYỆT ĐỐI KHÔNG tự bịa thông tin.
- Generates WriterGuidance with must_include_lines, ocr_plan, naming_directive, avoid, tone.
- Provides robust deterministic fallback when LLM is offline or times out.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import (
    ChapterMemory,
    CharacterResolution,
    EpistemicStatus,
    Evidence,
    FrameEvidence,
    GlobalMemory,
    LogicOutput,
    OcrTranslation,
    PlanGuidance,
    SceneMemory,
    WriterGuidance,
)
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.LogicAgent")

_INCLUDE_OCR_TYPES = {"dialogue", "inner_thought"}
_OCR_TYPE_ALIASES = {
    "thought": "inner_thought",
    "sfx": "sound_effect",
    "sign": "system",
    "ui": "system",
    "caption": "narration",
}
_PSEUDO_SPEAKERS = {
    "narration": "narrator",
    "system": "system",
    "sound_effect": "sound_effect",
    "irrelevant": "irrelevant",
}


def _coerce_ocr_type(value: Any) -> str:
    kind = str(value or "dialogue").strip().lower()
    return _OCR_TYPE_ALIASES.get(kind, kind)


def _speaker_for_ocr(kind: str, value: Any) -> str:
    return _PSEUDO_SPEAKERS.get(kind, str(value or "").strip() or "unknown_speaker")


def _ocr_text_key(value: Any) -> str:
    return " ".join(str(value or "").casefold().split())


def _vision_speakers_by_text(ocr_typed: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    speakers: dict[str, tuple[str, str]] = {}
    for item in ocr_typed:
        key = _ocr_text_key(item.get("text"))
        if key:
            speakers.setdefault(
                key,
                (
                    _coerce_ocr_type(item.get("type")),
                    str(item.get("speaker_id") or "").strip(),
                ),
            )
    return speakers


def _speaker_for_translation(
    kind: str,
    raw_ocr: Any,
    corrected_ocr: Any,
    model_speaker: Any,
    vision_speakers: dict[str, tuple[str, str]],
) -> str:
    for value in (raw_ocr, corrected_ocr):
        vision_hint = vision_speakers.get(_ocr_text_key(value))
        if vision_hint and vision_hint[0] in _INCLUDE_OCR_TYPES and kind in _INCLUDE_OCR_TYPES:
            return _speaker_for_ocr(kind, vision_hint[1])
    return _speaker_for_ocr(kind, model_speaker)


def _ocr_plan_action(kind: str, text: str) -> str:
    if kind in {"sound_effect", "irrelevant"}:
        return "skip"
    return "bridge" if len(text.split()) <= 8 else "summarize"


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def classify_epistemic_status(
    statement: str,
    evidence: Optional[FrameEvidence | Evidence] = None,
    bible: Any = None,
) -> EpistemicStatus:
    """Phân loại tính xác thực của một nhận định hoặc dữ kiện theo chuẩn Tier 3:

    - FACT: Dữ kiện trực quan rõ ràng trên tranh hoặc trích dẫn trực tiếp từ thoại OCR.
    - INFERENCE: Suy luận logic, cảm xúc, ý đồ, tương quan lực lượng từ bối cảnh.
    - UNKNOWN: Yếu tố bí ẩn, xuất thân chưa rõ, kẻ giấu mặt, thông tin chưa mở khóa.
    """
    if not statement or not str(statement).strip():
        return EpistemicStatus.UNKNOWN

    st_str = str(statement).strip()
    st_lower = st_str.lower()

    # 1. Unknown patterns (kẻ bí ẩn, chưa rõ lai lịch, che mặt, chưa unlock,...)
    unknown_patterns = [
        "chưa rõ",
        "bí ẩn",
        "giấu mặt",
        "ẩn danh",
        "chưa xác định",
        "không rõ",
        "tung tích",
        "kẻ bí ẩn",
        "người đứng sau",
        "lai lịch",
        "chưa unlock",
        "unknown",
        "chưa biết",
        "bí mật chưa hé lộ",
        "thân phận bí ẩn",
        "kẻ lạ mặt",
        "người áo đen",
        "chưa rõ nguồn gốc",
    ]
    for p in unknown_patterns:
        if p in st_lower:
            return EpistemicStatus.UNKNOWN

    # 2. Inference patterns (cảm xúc, toan tính, suy đoán, dự báo, ý đồ,...)
    inference_patterns = [
        "dường như",
        "có vẻ",
        "toan tính",
        "sát ý",
        "ý đồ",
        "âm mưu",
        "suy đoán",
        "nghi ngờ",
        "dự đoán",
        "tính toán",
        "chuẩn bị",
        "lo sợ",
        "lo lắng",
        "tự tin",
        "khinh thường",
        "có lẽ",
        "khả năng",
        "đang nhắm tới",
        "muốn",
        "định",
        "đang tìm cách",
        "có ý định",
        "bất an",
        "kinh ngạc",
        "ngầm",
    ]
    for p in inference_patterns:
        if p in st_lower:
            return EpistemicStatus.INFERENCE

    # 3. Direct evidence matching (dialogue OCR, visual event)
    if evidence:
        for d in getattr(evidence, "dialogue_ocr", []) or []:
            if str(d).lower() in st_lower or st_lower in str(d).lower():
                return EpistemicStatus.FACT
        for o in getattr(evidence, "ocr_typed", []) or []:
            txt = str(o.get("text", "")).lower()
            if txt and (txt in st_lower or st_lower in txt):
                return EpistemicStatus.FACT
        ve = str(getattr(evidence, "visual_event", "") or "").lower()
        if ve and (ve in st_lower or st_lower in ve):
            return EpistemicStatus.FACT
        for v in getattr(evidence, "visual_events", []) or []:
            if str(v).lower() in st_lower or st_lower in str(v).lower():
                return EpistemicStatus.FACT

    # 4. Action & observable keywords -> FACT
    action_words = [
        "tấn công",
        "chém",
        "đấm",
        "bước",
        "nhìn",
        "nói",
        "vung",
        "hất",
        "xuất hiện",
        "cầm",
        "chạy",
        "đứng",
        "ngồi",
        "ngã",
        "rơi",
        "bay",
        "phát nổ",
        "khói",
        "lửa",
        "kiếm",
        "đao",
        "trà",
        "chén",
        "áo",
        "mắt",
        "tay",
        "mặt",
    ]
    if any(w in st_lower for w in action_words):
        return EpistemicStatus.FACT

    return EpistemicStatus.INFERENCE


def _normalize_epistemic_tags(
    raw_tags: Any,
    evidence: Optional[FrameEvidence | Evidence] = None,
) -> dict[str, EpistemicStatus]:
    tags: dict[str, EpistemicStatus] = {}
    if isinstance(raw_tags, dict):
        for k, v in raw_tags.items():
            key_str = str(k).strip()
            if not key_str:
                continue
            if isinstance(v, EpistemicStatus):
                tags[key_str] = v
            elif isinstance(v, str):
                v_clean = v.strip().upper()
                if v_clean in ("FACT", "INFERENCE", "UNKNOWN"):
                    tags[key_str] = EpistemicStatus(v_clean)
                else:
                    tags[key_str] = classify_epistemic_status(key_str, evidence)
            else:
                tags[key_str] = classify_epistemic_status(key_str, evidence)

    # If tags are empty, automatically construct from evidence facts
    if not tags and evidence:
        if evidence.visual_event:
            tags[evidence.visual_event[:60]] = EpistemicStatus.FACT
        for o in evidence.ocr_typed:
            txt = str(o.get("text", "")).strip()
            if txt:
                kind = _coerce_ocr_type(o.get("type"))
                if kind in _INCLUDE_OCR_TYPES:
                    tags[f"Thoại: {txt[:40]}"] = EpistemicStatus.FACT
        if evidence.emotion:
            tags[f"Cảm xúc: {evidence.emotion}"] = EpistemicStatus.INFERENCE
        if evidence.unmatched_candidates:
            tags["Nhân vật chưa xác định rõ danh tính"] = EpistemicStatus.UNKNOWN

    return tags


def _normalize_writer_guidance(
    wg_data: Any,
    ocr_trans: list[OcrTranslation],
    bible: Any = None,
    unlocked_characters: set[str] | None = None,
) -> WriterGuidance:
    raw = wg_data if isinstance(wg_data, dict) else {}
    must_include: list[dict[str, str]] = []
    ocr_plan: list[dict[str, str]] = []
    seen_must: set[tuple[str, str]] = set()
    seen_plan: set[tuple[str, str]] = set()

    def add_must(kind: str, speaker: str, text: str) -> None:
        text = str(text or "").strip()
        if not text:
            return
        key = (kind, text)
        if key not in seen_must:
            seen_must.add(key)
            must_include.append({"speaker": speaker, "text": text, "type": kind})

    def add_plan(
        kind: str, text: str, action: str = "", reason: str = "", speaker: str = ""
    ) -> None:
        text = str(text or "").strip()
        if not text:
            return
        kind = _coerce_ocr_type(kind)
        key = (kind, text)
        if key not in seen_plan:
            seen_plan.add(key)
            ocr_plan.append(
                {
                    "type": kind,
                    "speaker": _speaker_for_ocr(kind, speaker),
                    "text": text,
                    "action": action or _ocr_plan_action(kind, text),
                    "reason": str(reason or "không phải thoại"),
                }
            )

    for item in _as_list(raw.get("ocr_plan")):
        if isinstance(item, dict):
            add_plan(
                item.get("type", "narration"),
                item.get("text", ""),
                item.get("action", ""),
                item.get("reason", ""),
                item.get("speaker", ""),
            )

    for item in ocr_trans:
        text = item.translated_vi or item.corrected_ocr or item.raw_ocr
        if item.must_include and item.type in _INCLUDE_OCR_TYPES:
            add_must(item.type, item.speaker, text)
        elif item.type not in _INCLUDE_OCR_TYPES:
            add_plan(item.type, text, speaker=item.speaker)

    for item in _as_list(raw.get("must_include_lines")):
        if not isinstance(item, dict):
            continue
        kind = _coerce_ocr_type(item.get("type", "dialogue"))
        text = str(item.get("text", "")).strip()
        if kind in _INCLUDE_OCR_TYPES:
            add_must(kind, _speaker_for_ocr(kind, item.get("speaker")), text)
        else:
            add_plan(kind, text, speaker=item.get("speaker", ""))

    avoid = [str(x) for x in _as_list(raw.get("avoid")) if str(x).strip()]
    if not avoid:
        avoid = [
            "trong ảnh",
            "khung tranh",
            "khung hình này",
            "bức hình",
            "Người này",
            "nhân vật này",
        ]

    # Formulate naming directive
    naming = str(raw.get("naming_directive") or "").strip()
    if not naming:
        protagonist_names = []
        if bible and hasattr(bible, "all_entries"):
            for e in bible.all_entries():
                role = str(getattr(e, "role", "")).lower()
                if role in ("protagonist", "main", "nam chính", "nữ chính"):
                    protagonist_names.append(
                        getattr(e, "canonical_name", "") or getattr(e, "display_name", "")
                    )
        if protagonist_names:
            names_str = ", ".join(f"'{n}'" for n in protagonist_names if n)
            naming = (
                f"Luân phiên gọi nhân vật chính bằng {names_str}, 'main', 'thanh niên', hoặc 'hắn'. "
                f"Đối với nhân vật phụ, gọi theo danh xưng hoặc tên đã mở khóa."
            )
        else:
            naming = (
                "Luân phiên gọi nhân vật chính bằng 'main', 'thanh niên', 'hắn'. "
                "Tuyệt đối không dùng ID kỹ thuật."
            )

    return WriterGuidance(
        focus=str(raw.get("focus") or ""),
        must_include_lines=must_include,
        ocr_plan=ocr_plan,
        avoid=avoid,
        tone=str(raw.get("tone") or "kịch tính, dồn dập"),
        naming_directive=naming,
    )


_STORY_PLANNER_SYSTEM_PROMPT = """\
Bạn là Tier 3 Story Planner & Logic Agent — Kiến trúc sư kịch bản và định hướng nội dung cho video review/recap truyện tranh manhwa/webtoon triệu view.
Nhiệm vụ của bạn là phân tích dữ kiện hình ảnh khách quan từ Vision Reader (Tier 1), đối chiếu với Bộ nhớ phân tầng (Tier 2 Hierarchical Memory) và Quét trước Lookahead Buffer (5-10 frames), từ đó xác định Ý đồ phân cảnh (Scene Intent), phân định tính xác thực (Fact vs Inference vs Unknown), và xây dựng chỉ đạo chi tiết (WriterGuidance) cho Writer.

=== NGUYÊN TẮC CỐT LÕI TIER 3 ===

1. ĐỊNH HƯỚNG Ý ĐỒ PHÂN CẢNH (SCENE INTENT & GOAL FRAMING):
   - Trả lời câu hỏi: "Đoạn này dùng để làm gì trong tổng thể câu chuyện?" thay vì chỉ "Trong ảnh có gì".
   - `scene_goal`: Mục tiêu cốt lõi của phân cảnh (VD: "Main vạch trần âm mưu của Trưởng lão và bảo vệ sư muội").
   - `narrative_hook`: Yếu tố mở đầu tạo sự tò mò, bất ngờ, giật gân, cuốn người xem (VD: "Viên đan dược phát ra tử khí bất thường khiến không khí đặc quánh").
   - `climax_target`: Điểm cao trào bùng nổ của phân cảnh cần hướng tới trong các frame tới (dựa trên Lookahead Buffer).
   - `key_events`: Danh sách 2-4 sự kiện mấu chốt diễn ra.
   - `pacing_instruction`: Nhịp điệu dẫn dắt (VD: "Dồn dập, căng thẳng từng giây" hoặc "Chậm rãi, tạo tò mò rồi bùng nổ").
   - `foreshadowing_hints`: Manh mối phục bút cài cắm cho các frame tiếp theo (từ Lookahead Buffer).

2. PHÂN ĐỊNH TRIỆT ĐỂ TÍNH XÁC THỰC (FACT VS INFERENCE VS UNKNOWN):
   - `FACT`: Dữ kiện nhìn thấy rõ ràng trên khung tranh (hành động rõ, bối cảnh trực quan) hoặc trích dẫn từ OCR thoại chắc chắn.
     -> Được phép khẳng định dứt khoát, trực diện.
   - `INFERENCE`: Suy luận logic có căn cứ từ bối cảnh trước và hành động hiện tại (ý đồ, tâm lý, tương quan sức mạnh).
     -> BẮT BUỘC viết với giọng mềm/phỏng đoán ("dường như", "có vẻ", "đang toan tính", "dường như đang nhắm tới").
   - `UNKNOWN`: Chi tiết chưa được tác giả hé lộ (nhân vật bí ẩn che mặt, kẻ đứng sau giật dây, xuất thân chưa unlock).
     -> TUYỆT ĐỐI CẤM tự bịa đặt thông tin, cấm phóng tác quá khứ/lai lịch khi chưa có dữ liệu từ Memory hay Vision.
   - Đánh dấu `epistemic_tags` cho từng nhận định chính trong phân cảnh theo 3 trạng thái trên.

3. XỬ LÝ OCR & PHÂN ĐỊNH NGƯỜI NÓI (SPEAKER RESOLUTION):
   - Dịch sát nghĩa, chuẩn văn phong tiếng Việt tự nhiên cho thoại truyện tranh.
   - Phân loại rõ ràng:
     * `dialogue` (thoại bong bóng), `inner_thought` (suy nghĩ) -> `must_include=true`.
     * `narration` (caption dẫn truyện dài/ngắn) -> action="summarize" (dài) hoặc "bridge" (ngắn).
     * `system` / `sign` (bảng trạng thái, giao diện) -> action="summarize" hoặc "bridge".
     * `sound_effect` (âm thanh hiệu ứng), `irrelevant` (watermark) -> action="skip".
   - Phân định chuẩn xác ai đang nói/nghĩ (Main vs Kẻ địch vs NPC). CẤM gán nhầm thoại của Kẻ địch cho Main!

4. HƯỚNG DẪN BIÊN KỊCH (WRITER GUIDANCE & NAMING DIRECTIVE):
   - `naming_directive`: Chỉ đạo cách gọi tên nhân vật chính theo quy tắc (*Khương Thái Hằng*, *main*, *thanh niên*, *hắn*) và danh xưng nhân vật phụ.
   - `focus`: Điểm nhấn trọng tâm cảm xúc/hành động của frame.
   - `must_include_lines`: Danh sách các câu thoại bắt buộc trích dẫn trong ngoặc kép.
   - `ocr_plan`: Kế hoạch xử lý các text bối cảnh/caption.
   - `avoid`: Danh sách từ cấm kỵ ("trong ảnh", "khung tranh", "khung hình này", "bức tranh", leaked technical IDs như "char_001").
   - `tone`: Sắc thái giọng điệu phù hợp.

=== OUTPUT JSON BẮT BUỘC ===
{
  "plan_guidance": {
    "scene_goal": "Mục tiêu phân cảnh...",
    "narrative_hook": "Hook giật gân/tò mò...",
    "climax_target": "Đích đến cao trào...",
    "key_events": ["Sự kiện 1", "Sự kiện 2"],
    "epistemic_tags": {
      "tên_dữ_kiện_1": "FACT",
      "tên_suy_luận_2": "INFERENCE",
      "chi_tiết_bí_ẩn_3": "UNKNOWN"
    },
    "pacing_instruction": "Chỉ dẫn nhịp điệu...",
    "foreshadowing_hints": ["Manh mối phục bút 1"]
  },
  "ocr_translations": [
    {
      "raw_ocr": "chữ gốc",
      "corrected_ocr": "chữ gốc đã sửa typo",
      "translated_vi": "bản dịch tiếng Việt sát nghĩa",
      "must_include": true,
      "type": "dialogue|inner_thought|narration|system|sound_effect|irrelevant",
      "speaker": "tên_nhân_vật|narrator|system|sound_effect|irrelevant"
    }
  ],
  "character_resolutions": [
    {
      "temp_id": "person_A",
      "resolved_character_id": "canonical_name (hoặc unknown)",
      "confidence": 0.95,
      "reason": "Giải thích căn cứ nhận diện"
    }
  ],
  "event_summary": "Tóm tắt sự kiện trực quan trong 1 câu",
  "writer_guidance": {
    "focus": "Trọng tâm cảm xúc/hành động...",
    "must_include_lines": [
      {"speaker": "canonical_name", "text": "bản dịch tiếng Việt", "type": "dialogue"}
    ],
    "ocr_plan": [
      {"type": "narration", "text": "bản dịch tiếng Việt", "action": "summarize|bridge|skip", "reason": "giải thích"}
    ],
    "avoid": ["trong ảnh", "khung tranh", "khung hình này"],
    "tone": "kịch tính, dồn dập",
    "naming_directive": "Gọi Khương Thái Hằng hoặc 'main', 'thanh niên', 'hắn'"
  }
}
Lưu ý: Bạn KHÔNG ĐƯỢC viết lời TTS. Chỉ xuất ra JSON hướng dẫn kịch bản thuần túy.
"""


class StoryPlanner:
    """Tier 3: Story Planner & Fact vs Inference Engine.

    Phân tích bối cảnh từ FrameEvidence, Lookahead Buffer (5-10 frames), và 4 tầng bộ nhớ
    (GlobalMemory, ChapterMemory, SceneMemory, PageFrameMemory) để định hướng kịch bản phân cảnh
    (Scene Goal, Narrative Hook, Climax, Key Events) và tạo WriterGuidance chi tiết cho Writer.
    """

    def __init__(
        self,
        router: Optional[ChatRouter] = None,
        profile: Optional[CallProfile] = None,
        character_bible: Any = None,
        global_memory: Optional[GlobalMemory] = None,
    ):
        self._router = router
        self._profile = profile or CallProfile(call_site="logic")
        self._bible = character_bible
        self._global_memory = global_memory

    async def plan_frame(
        self,
        evidence: Evidence | FrameEvidence,
        image_path: str = "",
        *,
        lookahead_evidences: list[FrameEvidence] | dict[int, FrameEvidence] | None = None,
        global_memory: Optional[GlobalMemory] = None,
        chapter_memory: Optional[ChapterMemory] = None,
        scene_memory: Optional[SceneMemory] = None,
        chapter_context: Any = None,
        recent_events: list[str] | None = None,
        preview_evidences: list[Evidence] | None = None,
        unlocked_characters: set[str] | None = None,
    ) -> LogicOutput:
        """Phân tích một frame kết hợp Lookahead buffer và 4 tầng memory."""
        # Unify lookahead sources
        lookaheads: list[FrameEvidence] = []
        if isinstance(lookahead_evidences, dict):
            lookaheads = [
                v for k, v in sorted(lookahead_evidences.items()) if k > evidence.frame_index
            ]
        elif isinstance(lookahead_evidences, list):
            lookaheads = [v for v in lookahead_evidences if v.frame_index > evidence.frame_index]
        elif preview_evidences:
            lookaheads = [v for v in preview_evidences if v.frame_index > evidence.frame_index]

        # Use deterministic fallback if no router available
        if self._router is None:
            return self.plan_deterministic(
                evidence=evidence,
                lookahead_evidences=lookaheads,
                global_memory=global_memory or self._global_memory,
                chapter_memory=chapter_memory,
                scene_memory=scene_memory,
                unlocked_characters=unlocked_characters,
            )

        messages = self._build_messages(
            evidence=evidence,
            image_path=image_path,
            lookahead_evidences=lookaheads,
            global_memory=global_memory or self._global_memory,
            chapter_memory=chapter_memory,
            scene_memory=scene_memory,
            chapter_context=chapter_context,
            recent_events=recent_events,
            unlocked_characters=unlocked_characters,
        )

        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._router.complete, messages, profile=self._profile),
                timeout=60,
            )
        except ChatError as exc:
            logger.warning(f"story_planner.error frame={evidence.frame_index} err={exc}")
            return self.plan_deterministic(
                evidence=evidence,
                lookahead_evidences=lookaheads,
                global_memory=global_memory or self._global_memory,
                chapter_memory=chapter_memory,
                scene_memory=scene_memory,
                unlocked_characters=unlocked_characters,
            )
        except asyncio.TimeoutError:
            logger.warning(f"story_planner.timeout frame={evidence.frame_index}")
            return self.plan_deterministic(
                evidence=evidence,
                lookahead_evidences=lookaheads,
                global_memory=global_memory or self._global_memory,
                chapter_memory=chapter_memory,
                scene_memory=scene_memory,
                unlocked_characters=unlocked_characters,
            )

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            logger.warning(f"story_planner.parse_failed frame={evidence.frame_index}")
            return self.plan_deterministic(
                evidence=evidence,
                lookahead_evidences=lookaheads,
                global_memory=global_memory or self._global_memory,
                chapter_memory=chapter_memory,
                scene_memory=scene_memory,
                unlocked_characters=unlocked_characters,
            )

        # Parse OCR translations
        ocr_trans: list[OcrTranslation] = []
        vision_speakers = _vision_speakers_by_text(evidence.ocr_typed)
        for t in _as_list(data.get("ocr_translations")):
            if not isinstance(t, dict):
                continue
            kind = _coerce_ocr_type(t.get("type", "dialogue"))
            ocr_trans.append(
                OcrTranslation(
                    raw_ocr=str(t.get("raw_ocr", "")),
                    corrected_ocr=str(t.get("corrected_ocr", "")),
                    translated_vi=str(t.get("translated_vi", "")),
                    must_include=kind in _INCLUDE_OCR_TYPES and bool(t.get("must_include", True)),
                    type=kind,
                    speaker=_speaker_for_translation(
                        kind,
                        t.get("raw_ocr", ""),
                        t.get("corrected_ocr", ""),
                        t.get("speaker", ""),
                        vision_speakers,
                    ),
                )
            )

        # Parse Character Resolutions
        char_res: list[CharacterResolution] = []
        for c in data.get("character_resolutions", []):
            if isinstance(c, dict):
                char_res.append(
                    CharacterResolution(
                        temp_id=str(c.get("temp_id", "")),
                        resolved_character_id=str(c.get("resolved_character_id", "unknown")),
                        confidence=float(c.get("confidence", 0.0)),
                        reason=str(c.get("reason", "")),
                    )
                )

        # Parse PlanGuidance (Tier 3)
        raw_plan = data.get("plan_guidance")
        plan_guidance: Optional[PlanGuidance] = None
        if isinstance(raw_plan, dict):
            ep_tags = _normalize_epistemic_tags(raw_plan.get("epistemic_tags"), evidence)
            plan_guidance = PlanGuidance(
                scene_goal=str(raw_plan.get("scene_goal", "")),
                narrative_hook=str(raw_plan.get("narrative_hook", "")),
                climax_target=str(raw_plan.get("climax_target", "")),
                key_events=[str(x) for x in _as_list(raw_plan.get("key_events")) if str(x).strip()],
                epistemic_tags=ep_tags,
                pacing_instruction=str(raw_plan.get("pacing_instruction", "")),
                foreshadowing_hints=[
                    str(x) for x in _as_list(raw_plan.get("foreshadowing_hints")) if str(x).strip()
                ],
            )
        else:
            # Generate deterministic PlanGuidance if LLM omitted it
            fallback_out = self.plan_deterministic(
                evidence=evidence,
                lookahead_evidences=lookaheads,
                global_memory=global_memory or self._global_memory,
                chapter_memory=chapter_memory,
                scene_memory=scene_memory,
                unlocked_characters=unlocked_characters,
            )
            plan_guidance = fallback_out.plan_guidance

        # Parse WriterGuidance
        guidance = _normalize_writer_guidance(
            data.get("writer_guidance", {}),
            ocr_trans,
            bible=self._bible,
            unlocked_characters=unlocked_characters,
        )

        logger.info(
            f"story_planner.ok frame={evidence.frame_index} ocr={len(ocr_trans)} has_plan={plan_guidance is not None}"
        )
        return LogicOutput(
            ocr_translations=ocr_trans,
            character_resolutions=char_res,
            event_summary=str(data.get("event_summary", "")),
            writer_guidance=guidance,
            plan_guidance=plan_guidance,
        )

    async def analyze(
        self,
        evidence: Evidence | FrameEvidence,
        image_path: str = "",
        *,
        chapter_context: Any = None,
        recent_events: list[str] | None = None,
        preview_evidences: list[Evidence] | None = None,
        lookahead_evidences: list[FrameEvidence] | dict[int, FrameEvidence] | None = None,
        global_memory: Optional[GlobalMemory] = None,
        chapter_memory: Optional[ChapterMemory] = None,
        scene_memory: Optional[SceneMemory] = None,
        unlocked_characters: set[str] | None = None,
    ) -> LogicOutput:
        """Backward-compatible alias matching LogicAgent signature."""
        return await self.plan_frame(
            evidence=evidence,
            image_path=image_path,
            lookahead_evidences=lookahead_evidences or preview_evidences,
            global_memory=global_memory,
            chapter_memory=chapter_memory,
            scene_memory=scene_memory,
            chapter_context=chapter_context,
            recent_events=recent_events,
            preview_evidences=preview_evidences,
            unlocked_characters=unlocked_characters,
        )

    def plan_deterministic(
        self,
        evidence: Evidence | FrameEvidence,
        *,
        lookahead_evidences: list[FrameEvidence] | dict[int, FrameEvidence] | None = None,
        global_memory: Optional[GlobalMemory] = None,
        chapter_memory: Optional[ChapterMemory] = None,
        scene_memory: Optional[SceneMemory] = None,
        unlocked_characters: set[str] | None = None,
    ) -> LogicOutput:
        """Pure rule-based fallback generating rich PlanGuidance and WriterGuidance."""
        # 1. OCR Translations
        ocr_trans: list[OcrTranslation] = []
        for ocr in getattr(evidence, "ocr_typed", []) or []:
            kind = _coerce_ocr_type(ocr.get("type", "dialogue"))
            text = str(ocr.get("text", "")).strip()
            speaker = str(ocr.get("speaker_id", "unknown")).strip()
            if not text:
                continue
            is_dialogue = kind in _INCLUDE_OCR_TYPES
            ocr_trans.append(
                OcrTranslation(
                    raw_ocr=text,
                    corrected_ocr=text,
                    translated_vi=text,
                    must_include=is_dialogue,
                    type=kind,
                    speaker=_speaker_for_ocr(kind, speaker),
                )
            )

        # 2. Lookahead analysis
        lookahead_list: list[FrameEvidence] = []
        if isinstance(lookahead_evidences, dict):
            lookahead_list = [
                v for k, v in sorted(lookahead_evidences.items()) if k > evidence.frame_index
            ]
        elif isinstance(lookahead_evidences, list):
            lookahead_list = [
                v for v in lookahead_evidences if v.frame_index > evidence.frame_index
            ]

        # Climax target & Foreshadowing
        climax_target = ""
        foreshadowing_hints: list[str] = []
        if lookahead_list:
            peak_frame = max(
                lookahead_list,
                key=lambda f: (
                    f.scene_tension or 0.0,
                    f.importance or 0.0,
                    1 if f.frame_type == "action" else 0,
                ),
            )
            if (
                peak_frame.scene_tension > 0.5
                or peak_frame.importance > 0.6
                or peak_frame.frame_type == "action"
            ):
                climax_target = (
                    f"Frame {peak_frame.frame_index}: {peak_frame.visual_event or 'Đỉnh điểm bùng nổ trận chiến'}"
                )
            for fut in lookahead_list[:5]:
                if fut.visual_event:
                    foreshadowing_hints.append(f"F{fut.frame_index}: {fut.visual_event}")

        # Scene Goal
        scene_goal = ""
        if scene_memory and scene_memory.scene_goal:
            scene_goal = scene_memory.scene_goal
        elif chapter_memory and chapter_memory.chapter_goal:
            scene_goal = (
                f"{chapter_memory.chapter_goal} - Diễn biến Frame {evidence.frame_index}"
            )
        else:
            scene_goal = f"Phân cảnh Frame {evidence.frame_index}: {evidence.visual_event or 'Diễn biến trận chiến và hành động'}"

        # Narrative Hook
        narrative_hook = ""
        if ocr_trans:
            dialogue_items = [t.translated_vi for t in ocr_trans if t.must_include]
            if dialogue_items:
                narrative_hook = f'Điểm nhấn đối thoại: "{dialogue_items[0]}"'
        if not narrative_hook and evidence.visual_event:
            narrative_hook = f"Biến cố mở màn: {evidence.visual_event}"

        # Epistemic tags
        epistemic_tags = _normalize_epistemic_tags({}, evidence)

        # Key events
        key_events: list[str] = []
        if evidence.visual_event:
            key_events.append(evidence.visual_event)
        for fut in lookahead_list[:2]:
            if fut.visual_event:
                key_events.append(fut.visual_event)

        # Pacing instruction
        if evidence.scene_tension > 0.6 or evidence.frame_type == "action":
            pacing = "Dồn dập, căng thẳng, đẩy nhanh nhịp độ trận chiến"
            tone = "kịch tính, dồn dập"
        elif evidence.frame_type == "dialogue_heavy" or ocr_trans:
            pacing = "Tập trung vào đối thoại sắc bén, nhịp điệu dứt khoát"
            tone = "lôi cuốn, sắc sảo"
        else:
            pacing = "Tự nhiên, gợi mở sự tò mò và theo dõi diễn biến"
            tone = "tự nhiên, hào hùng"

        plan = PlanGuidance(
            scene_goal=scene_goal,
            narrative_hook=narrative_hook,
            climax_target=climax_target,
            key_events=key_events,
            epistemic_tags=epistemic_tags,
            pacing_instruction=pacing,
            foreshadowing_hints=foreshadowing_hints,
        )

        writer_g = _normalize_writer_guidance(
            {
                "focus": evidence.visual_event or "Diễn biến khung hình",
                "tone": tone,
            },
            ocr_trans,
            bible=self._bible,
            unlocked_characters=unlocked_characters,
        )

        return LogicOutput(
            ocr_translations=ocr_trans,
            character_resolutions=[],
            event_summary=evidence.visual_event or "",
            writer_guidance=writer_g,
            plan_guidance=plan,
        )

    def _build_messages(
        self,
        evidence: Evidence | FrameEvidence,
        image_path: str,
        lookahead_evidences: list[FrameEvidence] | None,
        global_memory: Optional[GlobalMemory],
        chapter_memory: Optional[ChapterMemory],
        scene_memory: Optional[SceneMemory],
        chapter_context: Any,
        recent_events: list[str] | None,
        unlocked_characters: set[str] | None = None,
    ) -> list[ChatMessage]:
        lines = [f"=== FRAME {evidence.frame_index} EVIDENCE ==="]
        lines.append(f"Visual event: {evidence.visual_event}")
        if getattr(evidence, "location", ""):
            lines.append(f"Location: {evidence.location}")
        if getattr(evidence, "emotion", ""):
            lines.append(f"Emotion: {evidence.emotion}")
        if getattr(evidence, "scene_tension", 0.0) > 0.0:
            lines.append(f"Scene tension: {evidence.scene_tension}")
        if getattr(evidence, "importance", 0.0) > 0.0:
            lines.append(f"Importance: {evidence.importance}")

        visible_chars = getattr(evidence, "characters_visible", []) or []
        lines.append(
            f"Characters visible: {', '.join(visible_chars) if visible_chars else 'none'}"
        )

        if evidence.ocr_typed:
            lines.append("\n=== RAW OCR & TEXT ELEMENTS ===")
            for ocr in evidence.ocr_typed:
                kind = _coerce_ocr_type(ocr.get("type", "?"))
                speaker = _speaker_for_ocr(kind, ocr.get("speaker_id", ""))
                speaker_ref = str(ocr.get("speaker_ref", "")).strip()
                hint = f" speaker={speaker}"
                if speaker_ref and speaker == "unknown_speaker":
                    hint += f" speaker_ref={speaker_ref}"
                lines.append(f'[{kind}{hint}] "{ocr.get("text", "")}"')

        # Lookahead Buffer Preview (5-10 frames)
        if lookahead_evidences:
            lines.append("\n=== LOOKAHEAD BUFFER PREVIEW (5-10 FRAMES TIẾP THEO) ===")
            for p in lookahead_evidences[:10]:
                ocr_info = f" (OCR: {', '.join(p.dialogue_ocr[:2])})" if p.dialogue_ocr else ""
                lines.append(
                    f"  - F{p.frame_index} [{p.frame_type}, tension={p.scene_tension}]: {p.visual_event}{ocr_info}"
                )

        # Hierarchical Story Memory Context (Tier 2)
        if global_memory or chapter_memory or scene_memory:
            lines.append("\n=== HIERARCHICAL STORY MEMORY ===")
            if global_memory:
                if global_memory.world_setting:
                    lines.append(f"[Global Lore] {global_memory.world_setting}")
                if global_memory.style_guide:
                    lines.append(f"[Style Guide] {global_memory.style_guide}")
                if global_memory.forbidden_terms:
                    lines.append(
                        f"[Forbidden Terms] {', '.join(global_memory.forbidden_terms)}"
                    )
            if chapter_memory:
                if chapter_memory.chapter_goal:
                    lines.append(f"[Chapter Goal] {chapter_memory.chapter_goal}")
                if chapter_memory.rolling_summary:
                    lines.append(f"[Rolling Summary] {chapter_memory.rolling_summary[-600:]}")
            if scene_memory:
                if scene_memory.scene_goal:
                    lines.append(f"[Scene Goal] {scene_memory.scene_goal}")
                if scene_memory.recent_narrations:
                    lines.append(
                        f"[Recent Narrations (last 10 frames)] {'; '.join(scene_memory.recent_narrations[-3:])}"
                    )
                if scene_memory.compressed_scene_history:
                    lines.append(
                        f"[Compressed Scene History] {scene_memory.compressed_scene_history[-400:]}"
                    )

        # Legacy ChapterContext fallback
        if chapter_context and hasattr(chapter_context, "render_for_unified"):
            lines.append(f"\n{chapter_context.render_for_unified(evidence.frame_index)}")

        if recent_events:
            lines.append("\n=== RECENT EVENTS (Rolling Context) ===")
            for ev in recent_events[-5:]:
                lines.append(f"- {ev}")

        text = "\n".join(lines)
        images = []
        if image_path:
            from app_backend.narration.vision_stream import _build_image_data_url

            url = _build_image_data_url(image_path)
            if url:
                images.append(url)

        return [
            ChatMessage(role="system", text=_STORY_PLANNER_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text, image_paths=images),
        ]


# Backward compatible alias for LogicAgent
LogicAgent = StoryPlanner

__all__ = [
    "StoryPlanner",
    "LogicAgent",
    "classify_epistemic_status",
]
