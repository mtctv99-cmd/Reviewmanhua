"""Vision Analyzer (Trạm 1) — 2-frame vision with context injection.

Processes frames in pairs (N-1, N) with short-term + long-term context
from the Character Bible. Streams results into an async queue for
downstream consumers.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import mimetypes
from pathlib import Path
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatError, ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.chapter_context import ChapterContext
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.models import Evidence, FrameRef, VisionOutput
from app_backend.narration.text_utils import (
    has_foreign_script,
    parse_json_object,
    scrub_foreign_script,
)

logger = logging.getLogger("MKStudio.Narration.VisionStream")

_VALID_OCR_TYPES = frozenset(
    {"dialogue", "narration", "system", "inner_thought", "sound_effect", "irrelevant"}
)

_VISION_SYSTEM_PROMPT = """\
Bạn là trợ lý phân tích ảnh manhwa/webtoon cho pipeline tường thuật.
Bạn sẽ nhận 2 ảnh LIỀN NHAU: Frame N-1 (ảnh trước) và Frame N (ảnh hiện tại).
Dùng Frame N-1 để NHẬN DIỆN NHÂN VẬT (trang phục, tóc, vũ khí) cho Frame N,
đặc biệt khi nhân vật quay lưng hoặc bị che khuất.

=== LUẬT TIẾNG VIỆT ===
- Mọi field phải là TIẾNG VIỆT CÓ DẤU 100%.
- Nếu ảnh có chữ Trung/Hán → ĐỌC NGHĨA và DỊCH sang tiếng Việt tự nhiên.
- KHÔNG trả ký tự Hán/CJK trong visual_event, scene, text_elements.
- TÊN NHÂN VẬT TRUNG/HÀN: đọc bằng Hán Việt, KHÔNG dùng phiên âm pinyin.
  Ví dụ: 姜泰恒 → Giang Thái Hằng (không phải Jiang Taiheng)
         陈小明 → Trần Tiểu Minh (không phải Chen Xiaoming)
         김철수 → Kim Triết Tú (không phải Kim Cheolsu)

=== NHẬN DIỆN NHÂN VẬT (3 TIER) ===
Bạn sẽ nhận danh sách nhân vật đã biết (Character Bible).
Dùng Frame N-1 để xác nhận nhân vật trong Frame N dựa vào:
- Màu tóc, kiểu tóc (bất biến)
- Vũ khí đặc trưng
- Trang phục (có thể đổi nhưng vẫn là manh mối)
- Hào quang / aura

TIER 1 (< 50% khớp): KHÔNG đưa vào characters. Đưa vào unmatched_candidates.
TIER 2 (50-79% khớp): Đưa vào characters với ID từ Bible. Dùng đại từ tuổi/giới.
TIER 3 (>=80% khớp): Đưa vào characters. Dùng tên thật.

=== QUY TẮC OCR ===
Đọc MỌI chữ trong ảnh, phân loại theo VISUAL cues:
- "dialogue": speech bubble (bo tròn, có đuôi chỉ người nói)
- "narration": khung chữ NHẬT, góc vuông, KHÔNG có đuôi (lời tác giả)
- "system": popup trạng thái, HUD, level-up
- "inner_thought": bong bóng suy nghĩ (mây/nét đứt)
- "sound_effect": chữ vẽ vào art (Ầm, Rẹt, BOOM)
- "irrelevant": biển hiệu trang trí

OCR OUTPUT RULES:
- text field: Nếu là CJK/Hán → DỊCH sang tiếng Việt. Nếu là tiếng Việt → GIỮ NGUYÊN.
  Ví dụ: "姜泰恒。" → "Giang Thái Hằng."
         "Cẩn thận!" → "Cẩn thận!"
- speaker_id: dùng tên Hán Việt hoặc character_id đã biết.
- speaker_ref: mô tả ngắn ngưới nói (vd: "thanh niên tóc đỏ", "cô gái áo trắng").

=== NHẬN DIỆN NHÂN VẬT TỪ OCR ===
Khi OCR chứa TÊN NHÂN VẬT (tên riêng, name tag, danh hiệu), PHẢI:
1. Thêm nhân vật đó vào `characters` field với id = tên (Hán Việt, vd: "Giang_Thai_Hang")
2. Trong `reasoning` ghi: "OCR xác nhận tên: <tên>"
3. Nếu tên xuất hiện trong narration box (khung chữ nhật) thì đó là NAME TAG → độ tin cậy cao

Ví dụ:
- OCR = [narration] "姜泰恒。" → characters: [{"id": "Giang_Thai_Hang", "reasoning": "OCR name tag", "confidence": 0.95}]
- OCR = [dialogue] "Arthur, ngươi tới rồi!" → characters: [{"id": "Arthur", "reasoning": "OCR dialogue gọi tên", "confidence": 0.9}], text_elements speaker_id = "Arthur"
- OCR = [narration] "Chính là hắn, Bất Tử Vương." → characters thêm "Bất_Tử_Vương" với role_hint = "danh hiệu"

QUAN TRỌNG:
- characters field PHẢI chứa tất cả nhân vật XUẤT HIỆN trong frame này.
- Dù không có trong Bible, vẫn phải liệt kê (có id là tên hoặc mô tả).
- KHÔNG để characters = [] nếu frame có người.

Output JSON mỗi frame N (KHÔNG phải N-1):
{
  "frame_index": <int>,
  "visual_event": "<string, 1 câu tiếng Việt mô tả hành động chính>",
  "characters": [
    {
      "id": "<character_id từ Bible hoặc mô tả như 'thanh_nien_ao_xanh'>",
      "reasoning": "<lý do nhận diện, tiếng Việt>",
      "confidence": <float 0..1>
    }
  ],
  "text_elements": [...]
}
  ],
  "text_elements": [
    {
      "text": "<nội dung OCR>",
      "type": "dialogue|narration|system|inner_thought|sound_effect|irrelevant",
      "speaker_id": "<character_id hoặc ''>",
      "speaker_ref": "<mô tả người nói>"
    }
  ],
  "emotion": "<cảm xúc frame>",
  "camera_focus": "<close_up_face|medium_shot|wide_shot|action_zoom|detail>",
  "importance_score": <float 0..1>,
  "scene_tension": <float 0..1>,
  "confidence": <float 0..1>,
  "continuity_type": "<none|direct_reaction|speaker_switch|focus_switch|consequence>",
  "continuity_line": "<cụm dẫn 3-8 từ hoặc ''>",
  "reasoning": "<string, giải thích ngắn về phân tích của bạn>"
}

QUAN TRỌNG:
- Frame KHÔNG có nhân vật (cảnh vật) → characters = [].
- Frame KHÔNG có OCR → text_elements = [].
- Nếu không đọc được ảnh → confidence=0.0.
- visual_event KHÔNG được để trống nếu ảnh đọc được — phải mô tả hành động chính.
"""


def _build_image_data_url(frame_path: str) -> str | None:
    if not frame_path:
        return None
    path = Path(frame_path)
    if not (path.exists() and path.is_file()):
        return frame_path
    try:
        data = path.read_bytes()
    except OSError as exc:
        logger.warning("vision_stream.read_failed path=%s err=%s", frame_path, exc)
        return None
    mime = mimetypes.guess_type(frame_path)[0] or "image/png"
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


class VisionAnalyzer:
    """2-frame vision analysis with Character Bible context injection."""

    def __init__(
        self,
        router: ChatRouter,
        profile: CallProfile,
        character_bible: CharacterBible,
        chapter_context: ChapterContext | None = None,
    ):
        self._router = router
        self._profile = profile
        self._bible = character_bible
        self._chapter_context = chapter_context

    async def analyze_pair(
        self,
        frame_n: FrameRef,
        frame_n_prev: FrameRef | None,
        *,
        visual_history: list[str] | None = None,
    ) -> VisionOutput:
        """Analyze 2 consecutive frames (N-1, N) and return vision for frame N."""
        messages = self._build_messages(
            frame_n,
            frame_n_prev,
            visual_history=visual_history,
        )
        try:
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._profile
            )
        except ChatError as exc:
            logger.warning(
                "vision_stream.analyze_pair_failed frame=%d err=%s",
                frame_n.index,
                exc,
            )
            return VisionOutput(
                frame_index=frame_n.index, extraction_failed=True
            )

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            logger.warning("vision_stream.parse_failed frame=%d text=%.200s", frame_n.index, result.text[:200])
            return VisionOutput(
                frame_index=frame_n.index, extraction_failed=True
            )
        output = self._coerce_output(data, frame_n.index)
        if output.extraction_failed:
            logger.warning("vision_stream.extraction_empty frame=%d text=%.200s", frame_n.index, result.text[:200])
        else:
            logger.info(
                "vision_stream.ok frame=%d visual=%.80s ocr=%d chars=%d",
                frame_n.index,
                output.visual_event[:80],
                len(output.text_elements),
                sum(len(t.get("text", "")) for t in output.text_elements),
            )
        return output

    async def stream(
        self,
        frames: list[FrameRef],
        output_queue: asyncio.Queue,
        *,
        visual_history: list[str] | None = None,
        cancel_check=None,
    ):
        """Stream vision analysis results into the output queue."""
        prev_frame: FrameRef | None = None

        for i, frame in enumerate(frames):
            if cancel_check and cancel_check():
                if not output_queue.full():
                    await output_queue.put(None)
                break

            output = await self.analyze_pair(
                frame,
                prev_frame,
                visual_history=visual_history,
            )

            if self._chapter_context and not output.extraction_failed:
                self._chapter_context.update_frame_summary(output)

            await output_queue.put(output)
            prev_frame = frame

        await output_queue.put(None)

    def _build_messages(
        self,
        frame_n: FrameRef,
        frame_n_prev: FrameRef | None,
        *,
        visual_history: list[str] | None = None,
    ) -> list[ChatMessage]:
        lines = [f"=== PHÂN TÍCH FRAME {frame_n.index} ==="]

        if frame_n_prev:
            lines.append(f"Frame N-1 = {frame_n_prev.index} (tham chiếu nhân vật)")
        else:
            lines.append("(Frame đầu — không có frame trước để tham chiếu)")

        lines.append("")
        lines.append(self._bible.render_for_vision())

        # ── Chapter Context injection ─────────────────────────────
        if self._chapter_context:
            lines.append("")
            lines.append(self._chapter_context.render_for_vision(frame_n.index))

        if visual_history:
            lines.append("")
            lines.append("=== MẠCH HÀNH ĐỘNG TRƯỚC ĐÓ (Visual History) ===")
            lines.extend(f"  • {v}" for v in visual_history[-10:])

        text = "\n".join(lines)
        images = []
        if frame_n_prev:
            url = _build_image_data_url(frame_n_prev.image_path)
            if url:
                images.append(url)
        url = _build_image_data_url(frame_n.image_path)
        if url:
            images.append(url)

        return [
            ChatMessage(role="system", text=_VISION_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text, image_paths=images),
        ]

    def _coerce_output(
        self, data: dict[str, Any], fallback_index: int
    ) -> VisionOutput:
        raw_idx = data.get("frame_index", fallback_index)
        try:
            frame_index = int(raw_idx)
        except (TypeError, ValueError):
            frame_index = fallback_index

        visual = self._scrub(data.get("visual_event", ""))
        return VisionOutput(
            frame_index=frame_index,
            visual_event=visual,
            characters=data.get("characters", []),
            text_elements=data.get("text_elements", []),
            emotion=self._scrub(data.get("emotion", "")),
            camera_focus=str(data.get("camera_focus", "")).strip(),
            importance_score=self._clamp(data.get("importance_score", 0.5)),
            scene_tension=self._clamp(data.get("scene_tension", 0.0)),
            confidence=self._clamp(data.get("confidence", 0.0)),
            reasoning=self._scrub(data.get("reasoning", "")),
            continuity_type=str(data.get("continuity_type", "none")).strip(),
            continuity_line=self._scrub(data.get("continuity_line", "")),
            extraction_failed=not visual.strip(),
        )

    def to_evidence(self, output: VisionOutput) -> Evidence:
        """Convert VisionOutput to Evidence for downstream compatibility."""
        typed_ocr = []
        for te in output.text_elements:
            kind = te.get("type", "irrelevant")
            if kind not in _VALID_OCR_TYPES:
                kind = "irrelevant"
            typed_ocr.append({
                "text": te.get("text", ""),
                "type": kind,
                "speaker_id": te.get("speaker_id", ""),
                "speaker_ref": te.get("speaker_ref", ""),
                "speaker_confidence": 0.0,
                "speaker_evidence": "",
                "speaker_visibility": "unknown",
            })

        # All character IDs from vision — both known (CHAR_xxx) and unknown
        char_ids = [c.get("id", "") for c in output.characters if c.get("id", "")]
        unmatched = [
            c for c in output.characters
            if c.get("id", "").startswith("unknown") or not c.get("id", "")
        ]

        return Evidence(
            frame_index=output.frame_index,
            visual_event=output.visual_event,
            scene="",
            ocr_blocks=[te.get("text", "") for te in output.text_elements],
            ocr_typed=typed_ocr,
            characters_visible=char_ids,
            unmatched_candidates=unmatched,
            emotion=output.emotion,
            camera_focus=output.camera_focus,
            continuity_type=output.continuity_type,
            continuity_line=output.continuity_line,
            importance_score=output.importance_score,
            scene_tension=output.scene_tension,
            confidence=output.confidence,
            extraction_failed=output.extraction_failed,
        )

    @staticmethod
    def _scrub(value: Any) -> str:
        s = str(value or "")
        if has_foreign_script(s):
            return scrub_foreign_script(s)
        return s.strip()

    @staticmethod
    def _clamp(value: Any) -> float:
        try:
            return max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            return 0.0
