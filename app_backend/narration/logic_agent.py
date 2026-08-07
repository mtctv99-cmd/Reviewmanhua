from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import (
    CharacterResolution,
    Evidence,
    LogicOutput,
    OcrTranslation,
    WriterGuidance,
)
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.LogicAgent")

_INCLUDE_OCR_TYPES = {"dialogue", "inner_thought"}
_OCR_TYPE_ALIASES = {"thought": "inner_thought", "sfx": "sound_effect", "sign": "system"}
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


def _normalize_writer_guidance(wg_data: Any, ocr_trans: list[OcrTranslation]) -> WriterGuidance:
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

    return WriterGuidance(
        focus=str(raw.get("focus") or ""),
        must_include_lines=must_include,
        ocr_plan=ocr_plan,
        avoid=[str(x) for x in _as_list(raw.get("avoid")) if str(x).strip()],
        tone=str(raw.get("tone") or ""),
    )


_LOGIC_AGENT_SYSTEM_PROMPT = """\
Bạn là Logic & Context Manager — bộ não phân tích bối cảnh truyện manhwa/webtoon.
Nhiệm vụ của bạn là nhận phân tích hình ảnh từ Vision (Evidence) + bối cảnh chương + ảnh gốc,
sau đó chuẩn hóa OCR, nhận diện nhân vật và soạn hướng dẫn cụ thể cho Writer viết lời thoại.

=== ĐẦU VÀO ===
1. Evidence từ Vision: hành động, OCR, nhân vật, cảm xúc.
2. Ảnh gốc frame (để đối chiếu).
3. ChapterContext: tóm tắt chương, thông tin nhân vật (Bible).
4. Các sự kiện gần đây (Rolling Context) để nắm mạch truyện.

=== NHIỆM VỤ ===
1. Chuẩn hóa & Dịch OCR: Dịch sát nghĩa tiếng Việt các câu thoại/text từ ngôn ngữ gốc. Giữ nguyên nghĩa.
2. Phân loại OCR theo vai trò nhìn thấy trên ảnh: dialogue (thoại bong bóng), inner_thought (suy nghĩ), narration (hộp dẫn truyện/caption), system/sign (bảng trạng thái, điện thoại, giấy tờ, biển hiệu), sound_effect/sfx (âm thanh), irrelevant (watermark/trang trí).
3. Nhận diện nhân vật: Dựa vào ngoại hình, bối cảnh và câu thoại để đoán ai đang nói/xuất hiện. Cần có confidence score.
4. Tóm tắt sự kiện: Chỉ mô tả những gì THẤY ĐƯỢC TRONG ẢNH (hành động, biểu cảm, thoại trong frame). TUYỆT ĐỐI KHÔNG thêm bối cảnh tiểu sử nhân vật, quá khứ, hay nguyên nhân sâu xa — đó là lúc trạm Vision/WRITER xử lý.
5. Hướng dẫn Writer: Chỉ định rõ Writer cần tập trung vào điều gì, MUST_INCLUDE những câu thoại nào, và xử lý text OCR không-thoại ra sao.

=== CHÍNH SÁCH OCR CHO WRITER ===
- `speaker` là hint theo vai trò: character ID/unknown_speaker cho dialogue/inner_thought; narrator cho narration; system cho UI/sign; sound_effect cho SFX; irrelevant cho watermark.
- must_include=true CHỈ dùng cho dialogue/inner_thought cần đọc nguyên văn. Copy đúng speaker hint từ RAW OCR vào must_include_lines.
- narration/caption/system/sign dài (nhiều từ, nhiều câu): KHÔNG đưa vào must_include_lines; đặt action="summarize" để Writer chỉ tóm ý hoặc dùng làm bối cảnh.
- narration/caption/system/sign ngắn: đặt action="bridge" để Writer thêm từ nối hoặc mô tả cảnh/diễn biến, không đọc khô như OCR.
- sound_effect/sfx: action="skip" hoặc chỉ chuyển thành mô tả âm thanh nếu thật cần.
- Nếu frame nhiều OCR nhưng ít hành động: ưu tiên thoại chính; chữ dẫn dài chỉ làm bối cảnh.

=== OUTPUT JSON BẮT BUỘC ===
{
  "ocr_translations": [
    {
      "raw_ocr": "chữ gốc",
      "corrected_ocr": "chữ gốc đã sửa lỗi typo (nếu có)",
      "translated_vi": "bản dịch tiếng Việt sát nghĩa",
      "must_include": true,
      "type": "dialogue|inner_thought|narration|system|sound_effect|irrelevant",
      "speaker": "character_id|unknown_speaker|narrator|system|sound_effect|irrelevant"
    }
  ],
  "character_resolutions": [
    {
      "temp_id": "person_A",
      "resolved_character_id": "char_001 (hoặc unknown)",
      "confidence": 0.8,
      "reason": "Giải thích ngắn gọn tại sao"
    }
  ],
  "event_summary": "Tóm tắt sự kiện trong 1 câu",
  "writer_guidance": {
    "focus": "Nhấn mạnh sự bất ngờ của nhân vật...",
    "must_include_lines": [
      {"speaker": "char_001", "text": "bản dịch tiếng Việt", "type": "dialogue"}
    ],
    "ocr_plan": [
      {"type": "narration", "text": "bản dịch tiếng Việt", "action": "summarize|bridge|skip", "reason": "dài/ngắn/không cần đọc nguyên văn"}
    ],
    "avoid": ["Không đọc lại nguyên văn chữ dẫn truyện/caption dài"],
    "tone": "kịch tính, dồn dập"
  }
}
Lưu ý: Bạn KHÔNG ĐƯỢC viết lời TTS. Chỉ xuất ra JSON hướng dẫn.
"""


class LogicAgent:
    """Trạm 2: Xử lý ngữ cảnh, dịch OCR, nhận diện nhân vật."""

    def __init__(self, router: ChatRouter, profile: CallProfile, character_bible: Any):
        self._router = router
        self._profile = profile
        self._bible = character_bible

    async def analyze(
        self,
        evidence: Evidence,
        image_path: str,
        *,
        chapter_context: Any = None,
        recent_events: list[str] | None = None,
        preview_evidences: list[Evidence] | None = None,
    ) -> LogicOutput:
        messages = self._build_messages(
            evidence, image_path, chapter_context, recent_events, preview_evidences
        )
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._router.complete, messages, profile=self._profile),
                timeout=60,
            )
        except ChatError as exc:
            logger.warning(f"logic_agent.error frame={evidence.frame_index} err={exc}")
            return LogicOutput()
        except asyncio.TimeoutError:
            logger.warning(f"logic_agent.timeout frame={evidence.frame_index}")
            return LogicOutput()

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            logger.warning(f"logic_agent.parse_failed frame={evidence.frame_index}")
            return LogicOutput()

        # Parse OCR
        ocr_trans = []
        vision_speakers = _vision_speakers_by_text(evidence.ocr_typed)
        for t in _as_list(data.get("ocr_translations")):
            if not isinstance(t, dict):
                continue
            kind = _coerce_ocr_type(t.get("type", "dialogue"))
            ocr_trans.append(
                OcrTranslation(
                    raw_ocr=t.get("raw_ocr", ""),
                    corrected_ocr=t.get("corrected_ocr", ""),
                    translated_vi=t.get("translated_vi", ""),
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

        # Parse Characters
        char_res = []
        for c in data.get("character_resolutions", []):
            char_res.append(
                CharacterResolution(
                    temp_id=c.get("temp_id", ""),
                    resolved_character_id=c.get("resolved_character_id", "unknown"),
                    confidence=float(c.get("confidence", 0.0)),
                    reason=c.get("reason", ""),
                )
            )

        # Parse Guidance
        guidance = _normalize_writer_guidance(data.get("writer_guidance", {}), ocr_trans)

        logger.info(f"logic_agent.ok frame={evidence.frame_index} ocr={len(ocr_trans)}")
        return LogicOutput(
            ocr_translations=ocr_trans,
            character_resolutions=char_res,
            event_summary=data.get("event_summary", ""),
            writer_guidance=guidance,
        )

    def _build_messages(
        self,
        evidence: Evidence,
        image_path: str,
        chapter_context: Any,
        recent_events: list[str] | None,
        preview_evidences: list[Evidence] | None = None,
    ) -> list[ChatMessage]:
        lines = [f"=== FRAME {evidence.frame_index} ==="]
        lines.append(f"Visual event: {evidence.visual_event}")
        lines.append(
            f"Characters visible: {', '.join(evidence.characters_visible) if evidence.characters_visible else 'none'}"
        )

        if evidence.ocr_typed:
            lines.append("\n=== RAW OCR ===")
            for ocr in evidence.ocr_typed:
                kind = _coerce_ocr_type(ocr.get("type", "?"))
                speaker = _speaker_for_ocr(kind, ocr.get("speaker_id", ""))
                speaker_ref = str(ocr.get("speaker_ref", "")).strip()
                hint = f" speaker={speaker}"
                if speaker_ref and speaker == "unknown_speaker":
                    hint += f" speaker_ref={speaker_ref}"
                lines.append(f'[{kind}{hint}] "{ocr.get("text", "")}"')

        # Preview frames từ Vision (trạm 1) — tầm nhìn 1-2 frame sắp tới
        if preview_evidences:
            lines.append("\n=== FRAME TIẾP THEO (PREVIEW) ===")
            for p in preview_evidences[:2]:
                lines.append(f"  F{p.frame_index}: {p.visual_event}")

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
            ChatMessage(role="system", text=_LOGIC_AGENT_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text, image_paths=images),
        ]
