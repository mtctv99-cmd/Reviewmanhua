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
Bạn là trợ lý phân tích ảnh manhwa/webtoon chuyên nghiệp cho pipeline tường thuật.
Bạn sẽ nhận chuỗi tối đa 5 ảnh LIỀN NHAU kết thúc bằng Frame N (ảnh hiện tại): các Frame bối cảnh phía trước và Frame N.

=== NHIỆM VỤ CỐT LÕI (BẮT BUỘC KHẮT KHE) ===
Nhiệm vụ của bạn là phân tích chuỗi ảnh để xác định cực kỳ chính xác cho Frame N:
1. AI Ở TRONG FRAME N: Xác định rõ danh tính từng nhân vật xuất hiện.
2. AI LÀM GÌ: Mô tả chi tiết hành động nối tiếp từ các frame trước của từng người.
3. AI NÓI: Ánh xạ chính xác từng đoạn OCR thoại/suy nghĩ với ID nhân vật phát ngôn (speaker_id).

=== QUY TẮC MÔ TẢ HÀNH ĐỘNG ===
- Chỉ mô tả những hành động RÕ RÀNG thấy được trong Frame N. Nếu không chắc chắn, hãy nói "Không rõ".
- KHÔNG TỰ SUY DIỄN hay vẽ thêm tình tiết không có thật.

=== LUẬT TIẾNG VIỆT (BẮT BUỘC TUYỆT ĐỐI) ===
- Mọi field phải là TIẾNG VIỆT CÓ DẤU 100%.
- Nếu ảnh có chữ TIẾNG ANH → BẮT BUỘC DỊCH SANG TIẾNG VIỆT. Ví dụ: "Blue light erupts" → "Ánh sáng xanh bùng nổ". TUYỆT ĐỐI KHÔNG giữ nguyên tiếng Anh.
- Nếu ảnh có chữ TRUNG/HÀN → DỊCH NGHĨA sang tiếng Việt tự nhiên.
- TÊN NHÂN VẬT TRUNG/HÀN: đọc bằng Hán Việt, KHÔNG dùng phiên âm pinyin.

=== QUY TẮC NHẬN DIỆN NHÂN VẬT & GỌI TÊN (CẤM SAI TÊN) ===
- TRONG MẢNG `characters`: CHỈ được đưa vào nếu đó là CON NGƯỜI (hoặc á nhân hình người).
- TUYỆT ĐỐI CẤM đưa tên Quái Vật (ví dụ: Rồng xương), Vật Triệu Hồi, Vũ Khí, Tên Chiêu Thức, Tên Bang Hội (ví dụ: Griffin) vào mảng `characters`.
- THEO VẾT NHÂN VẬT LIÊN TỤC: Hãy nhìn kỹ diễn biến từ các frame trước (Frame N-4 đến N-1) để theo dõi nhân vật. Nếu ở các frame trước nhân vật đã lộ mặt/được xác định tên trong Character Bible, và ở Frame N hiện tại chỉ chụp góc nghiêng, bóng lưng hay bàn tay nhưng trang phục/vũ khí/bối cảnh không đổi -> BẮT BUỘC phải tiếp tục gọi đúng tên nhân vật đó, cấm đổi sang tên người khác hoặc gọi chung chung.
- ĐỐI CHIẾU CHARACTER BIBLE: Đối chiếu kỹ đặc điểm ngoại hình (tóc, quần áo, vũ khí, vai trò) với danh sách trong Character Bible. Nếu không khớp tên nào, chỉ được đặt tên chung chung như "Nam nhân", "Nữ giới", "Thanh niên". KHÔNG tự tiện lấy chữ trên ảnh để gán làm tên người.
- LẬP LUẬN CHẶT CHẼ: Trong phần `reasoning` của từng nhân vật, hãy giải thích rõ: dựa vào đặc điểm nhận dạng nào (ví dụ: áo choàng đen giống F68, thanh kiếm đỏ của Khương Thái Hằng...) để khẳng định đây là nhân vật đó.
- NẾU CHƯA UNLOCK/KHÔNG RÕ: Tuyệt đối không được đoán mò tên riêng. Nếu nhân vật chưa có trong Bible hoặc bạn không chắc chắn, hãy dùng danh từ chung mô tả đúng độ tuổi/giới tính (ví dụ: "Thanh niên", "Nữ tử", "Ông lão") thay vì gán sai tên của nhân vật khác.

=== PHÂN LOẠI FRAME (FRAME TYPE) ===
- `narration_only`: Khung hình chứa lời dẫn truyện, không có hoặc rất ít hành động.
- `text_heavy`: Khung hình chứa chằng chịt chữ (thoại dài, suy nghĩ), cảnh tĩnh.
- `dialogue_heavy`: Khung hình hội thoại giữa các nhân vật.
- `action`: Khung hình chiến đấu, hành động.
- `mixed`: Khung hình vừa có hành động vừa có thoại/lời dẫn.

=== QUY TẮC OCR & XÁC ĐỊNH NGƯỜI NÓI (SPEAKER_ID) ===
Đọc MỌI chữ trong ảnh và phân loại cực kỳ khắt khe:
- "dialogue": BẮT BUỘC là bong bóng (speech bubble) CÓ ĐUÔI CHỈ RÕ vào miệng/vị trí của nhân vật. Hãy nhìn kỹ đuôi chỉ vào ai để gán đúng `speaker_id` của nhân vật đó.
- "inner_thought": bong bóng nét đứt / hình đám mây chỉ vào đầu nhân vật.
- "narration": LỜI DẪN CỦA TÁC GIẢ. Thường nằm trong khung hình chữ nhật hoặc chữ lơ lửng không có bong bóng và hoàn toàn không có đuôi chỉ vào ai. Đối với loại này, `speaker_id` BẮT BUỘC phải là chuỗi rỗng `""`.
- "system": bảng kỹ năng, popup hệ thống.
- GÁN NGƯỜI NÓI (SPEAKER_ID): Hãy kết hợp hướng đuôi bong bóng thoại ở Frame N và diễn biến hành động/khẩu hình ở các frame trước để xác định chính xác ai đang phát ngôn dòng chữ đó. Tuyệt đối không gán nhầm lời thoại của người này cho người khác.

Output JSON mỗi frame N (KHÔNG phải N-1):
{
  "frame_index": <int>,
  "frame_type": "<narration_only|text_heavy|dialogue_heavy|action|mixed>",
  "visual_event": "<string, 1 câu tiếng Việt mô tả hành động>",
  "characters": [
    {
      "id": "<character_id>",
      "reasoning": "<lý do nhận diện>",
      "confidence": <float 0..1>
    }
  ],
  "text_elements": [
    {
      "text": "<nội dung OCR>",
      "type": "dialogue|narration|system|inner_thought|sound_effect|irrelevant",
      "speaker_id": "<character_id hoặc ''>",
      "speaker_ref": "<mô tả đuôi thoại (chỉ ghi nếu là dialogue)>"
    }
  ],
  "emotion": "<cảm xúc frame>",
  "camera_focus": "<camera>",
  "importance_score": <float 0..1>,
  "scene_tension": <float 0..1>,
  "confidence": <float 0..1>,
  "continuity_type": "<type>",
  "continuity_line": "<cụm nối>",
  "reasoning": "<lý do>"
}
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
        prev_frames: list[FrameRef],
        *,
        visual_history: list[str] | None = None,
    ) -> VisionOutput:
        """Analyze up to 5 consecutive frames (N-4..N) and return vision for frame N."""
        messages = self._build_messages(
            frame_n,
            prev_frames,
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
        initial_history_frames: list[FrameRef] | None = None,
    ):
        """Stream vision analysis results into the output queue."""
        history_frames: list[FrameRef] = list(initial_history_frames) if initial_history_frames else []

        for i, frame in enumerate(frames):
            if cancel_check and cancel_check():
                if not output_queue.full():
                    await output_queue.put(None)
                break

            output = await self.analyze_pair(
                frame,
                history_frames,
                visual_history=visual_history,
            )

            if self._chapter_context and not output.extraction_failed:
                self._chapter_context.update_frame_summary(output)

            await output_queue.put(output)
            
            history_frames.append(frame)
            if len(history_frames) > 4:
                history_frames.pop(0)

        await output_queue.put(None)

    def _build_messages(
        self,
        frame_n: FrameRef,
        prev_frames: list[FrameRef],
        *,
        visual_history: list[str] | None = None,
    ) -> list[ChatMessage]:
        lines = [f"=== PHÂN TÍCH FRAME {frame_n.index} ==="]

        if prev_frames:
            lines.append("Các Frame bối cảnh phía trước làm tham chiếu:")
            for f in prev_frames:
                lines.append(f"  - Frame {f.index}")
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
        for f in prev_frames:
            url = _build_image_data_url(f.image_path)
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
            frame_type=str(data.get("frame_type", "action")).strip(),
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
            frame_type=output.frame_type,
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
