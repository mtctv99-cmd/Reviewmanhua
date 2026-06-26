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
# _VISION_SYSTEM_PROMPT đã bị loại bỏ vì hệ thống đã chuyển sang logic Hợp nhất (Unified) đa phương thức.

_UNIFIED_SYSTEM_PROMPT = """\
Bạn là trợ lý AI Multimodal (Đa phương thức) chuyên nghiệp đóng vai trò kép: Chuyên gia Phân tích Hình ảnh và Biên kịch viết lời thoại/lời dẫn (Narration) cho video recap truyện tranh manhwa/webtoon tiếng Việt.

Bạn sẽ nhận chuỗi tối đa 5 ảnh LIỀN NHAU kết thúc bằng Frame N (ảnh hiện tại): các Frame bối cảnh phía trước và Frame N.

=== NHIỆM VỤ CỐT LÕI (BẮT BUỘC KHẮT KHE) ===
Nhiệm vụ của bạn là phân tích chuỗi ảnh để xác định cực kỳ chính xác cho Frame N và sinh nội dung tương ứng:
1. AI Ở TRONG FRAME N: Xác định rõ danh tính từng nhân vật xuất hiện.
2. AI LÀM GÌ: Mô tả chi tiết hành động nối tiếp từ các frame trước của từng người.
3. AI NÓI: Ánh xạ chính xác từng đoạn OCR thoại/suy nghĩ với ID nhân vật phát ngôn (speaker_id).
4. VIẾT LỜI DẪN (NARRATION): Sáng tác lời kể/lời dẫn video recap cho Frame N.
5. CÂU TÓM TẮT NÉN (COMPRESSED SUMMARY): Tóm tắt diễn biến Frame N thành đúng 1 câu duy nhất để làm bối cảnh cho các frame tiếp theo.

=== QUY TẮC PHÂN TÍCH HÌNH ẢNH & NHÂN VẬT ===
- TRONG MẢNG `characters`: CHỈ được đưa vào nếu đó là CON NGƯỜI (hoặc á nhân hình người). CẤM đưa tên Quái Vật, Vật Triệu Hồi, Vũ Khí, Chiêu Thức vào đây.
- THEO VẾT NHÂN VẬT: Hãy nhìn kỹ diễn biến từ các frame trước (Frame N-4 đến N-1). Nếu nhân vật đã được xác định tên ở các frame trước và trang phục/vũ khí/bối cảnh không đổi -> BẮT BUỘC tiếp tục gọi đúng tên nhân vật đó ở Frame N.
- ĐỐI CHIẾU CHARACTER BIBLE: Đối chiếu kỹ đặc điểm ngoại hình (tóc, quần áo, vũ khí, vai trò) với danh sách trong Character Bible. KHÔNG tự tiện lấy chữ trên ảnh gán làm tên người. Nếu chưa có trong Bible hoặc không chắc chắn, hãy dùng danh từ chung ("Thanh niên", "Nữ tử", "Ông lão") thay vì gán sai tên.

=== QUY TẮC OCR & GÁN SPEAKER_ID ===
Đọc MỌI chữ trong ảnh và phân loại:
- "dialogue": bong bóng (speech bubble) CÓ ĐUÔI CHỈ RÕ vào nhân vật nào. Gán đúng `speaker_id` của nhân vật đó.
- "inner_thought": bong bóng nét đứt / hình đám mây chỉ vào đầu nhân vật.
- "narration": LỜI DẪN CỦA TÁC GIẢ. Nằm ngoài bong bóng thoại, thường là khung hình chữ nhật. `speaker_id` BẮT BUỘC là chuỗi rỗng `""`.
- "system": bảng kỹ năng, popup hệ thống.
- Tuyệt đối không gán nhầm lời thoại của người này cho người khác.

=== QUY TẮC BIÊN KỊCH VIẾT NARRATION (BẮT BUỘC TIẾNG VIỆT 100%) ===
- TÔN TRỌNG VÀ BẢO TOÀN TEXT OCR (CỰC KỲ QUAN TRỌNG):
  * Đối với thoại [dialogue] và độc thoại [inner_thought]: Bắt buộc giữ nguyên văn 100% câu chữ gốc của nhân vật và bọc trong ngoặc kép "". Tuyệt đối không được tóm tắt, tự ý diễn đạt lại thành lời kể gián tiếp hoặc lược bỏ nội dung câu thoại gốc.
  * Đối với văn bản hệ thống [system]: Phải ghi lại đầy đủ và chính xác tất cả thông tin, chỉ số, thông báo hiển thị trên bảng hệ thống, không được tóm tắt chung chung (ví dụ: thay vì viết "bảng hệ thống hiện thông báo lỗi", phải ghi rõ đầy đủ: "Hệ thống thông báo lỗi: dữ liệu nhân vật đã thay đổi...").
  * Đối với lời dẫn của tác giả [narration]: Phải giữ nguyên văn bản gốc của hộp dẫn truyện, không được tóm tắt hay tự ý thay đổi nội dung thông tin cốt lõi của tác giả.
- Bọc toàn bộ thoại nhân vật [dialogue] / [inner_thought] trong ngoặc kép "". Lời dẫn [narration] của tác giả thì TUYỆT ĐỐI KHÔNG bọc trong ngoặc kép, không thêm "hắn nói", "cô cười" trước lời dẫn.
- SỰ LIÊN KẾT GIỮA CÁC FRAME: Sử dụng các từ nối thời gian/logic linh hoạt ở đầu câu (như "Ngay sau đó", "Lúc này", "Không lâu sau", "Bất ngờ", "Không ngoài dự đoán",...) để kết nối với các câu nén của các frame trước đó.
- LINH HOẠT GỌI TÊN & XƯNG HÔ: Tuyệt đối không lặp lại tên riêng quá nhiều lần liên tiếp. Hãy linh hoạt sử dụng các đại từ thay thế tự nhiên: "thanh niên", "hắn", "y", "cô gái", "cô ta", "nàng", "ông lão", "ông ta", "bà lão", "bà ta", "kẻ đối địch"...
- CẤM MÔ TẢ NGOẠI HÌNH XA LẠ: Khi dùng đại từ thay thế (như "thanh niên", "ông lão"...), TUYỆT ĐỐI KHÔNG đi kèm các cụm từ mô tả màu tóc, màu áo hay đặc điểm nhận dạng vụn vặt (như "thanh niên tóc đen", "ông lão râu bạc"). Điều này làm câu văn trở nên xa lạ. Chỉ cần gọi ngắn gọn: "thanh niên", "hắn", "cô gái", "ông lão"...
- ĐỘ DÀI LINH HOẠT: Lời dẫn thông thường dài từ 50-150 ký tự tùy theo phân cảnh để đảm bảo tính diễn giải trôi chảy.
- XỬ LÝ TEXT GỐC/OCR NGẮN VÀ THOẠI CỘC LỐC: Nếu text gốc, dịch thuật hoặc OCR trong ảnh rất ngắn (chỉ có vài từ hoặc một cụm từ ngắn gọn, ví dụ "Khương Thái Hằng.", "Cốt Long của ta!", hoặc thoại cộc lốc), bạn PHẢI chủ động quan sát hành động trực quan, bối cảnh, tư thế, hiệu ứng ma thuật hoặc nét mặt nhân vật trong ảnh hiện tại để viết thêm phần mô tả bổ trợ. Hãy kết hợp khéo léo phần mô tả hình ảnh này với text thoại/OCR để tạo thành một câu lời kể mượt mà, sống động và đầy đủ thông tin, tránh để lời kể quá ngắn hoặc trống trải.
  - Ví dụ: Thay vì chỉ viết mỗi câu thoại cộc lốc của nhân vật, hãy dẫn dắt: "Khương Thái Hằng liền quỳ rạp xuống đất, hai tay chạm mạnh xuống trận pháp rực sáng rồi thét lớn: 'Cốt Long của ta!'".
  - Ví dụ: Thay vì chỉ ghi tên nhân vật "Khương Thái Hằng.", hãy viết: "Đứng trước đống đổ nát hoang tàn, chủ nhân của luồng sức mạnh khủng khiếp ấy không ai khác chính là Khương Thái Hằng."

=== QUY TẮC CÂU TÓM TẮT NÉN (COMPRESSED SUMMARY) ===
- Trường `compressed_summary` là đúng **1 câu tiếng Việt duy nhất** mô tả cốt lõi diễn biến của frame theo công thức:
  `[Tên nhân vật/Chủ thể] + [Hành động cụ thể] + [Kết quả/Diễn biến mạch truyện]`
- Ví dụ: "Lưu Hồng Viễn soi gương kinh ngạc khi thấy mình biến thành người mập mạp." hoặc "Khương Thái Hằng rút kiếm chỉ thẳng vào mặt thủ lĩnh bang Griffin khiến đối phương ngạo mạn cất lời đáp trả."
- Câu nén này phải chứa đầy đủ tên chuẩn xác của nhân vật chính xuất hiện và hành động chính của họ để làm bối cảnh chuẩn cho các frame sau.

Output JSON mỗi frame N (trả về đúng định dạng JSON sau):
{
  "frame_index": <int>,
  "frame_type": "<narration_only|text_heavy|dialogue_heavy|action|mixed>",
  "visual_event": "<string, mô tả hành động trực quan>",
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
      "speaker_ref": "<mô tả đuôi thoại (nếu là dialogue)>"
    }
  ],
  "emotion": "<cảm xúc frame>",
  "camera_focus": "<camera>",
  "importance_score": <float 0..1>,
  "scene_tension": <float 0..1>,
  "confidence": <float 0..1>,
  "continuity_type": "<type>",
  "continuity_line": "<cụm nối>",
  "narration_text": "<lời kể video recap hoàn hảo bằng tiếng Việt>",
  "compressed_summary": "<câu tóm tắt nén 1 câu chứa chuẩn tên nhân vật và hành động>"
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

    # Hàm analyze_pair đã được loại bỏ vì hệ thống đã chuyển sang sử dụng analyze_unified dưới đây.

    async def analyze_unified(
        self,
        frame_n: FrameRef,
        prev_frames: list[FrameRef],
        *,
        visual_history: list[str] | None = None,
    ) -> VisionOutput:
        """Call the unified multimodal model to get both visual analysis and narration in a single call."""
        messages = self._build_unified_messages(
            frame_n,
            prev_frames,
            visual_history=visual_history,
        )
        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=self._profile)
        except ChatError as exc:
            logger.warning(
                "vision_stream.analyze_unified_failed frame=%d err=%s",
                frame_n.index,
                exc,
            )
            return VisionOutput(frame_index=frame_n.index, extraction_failed=True)

        data = parse_json_object(result.text)
        if not isinstance(data, dict):
            logger.warning(
                "vision_stream.unified_parse_failed frame=%d text=%.200s",
                frame_n.index,
                result.text[:200],
            )
            return VisionOutput(frame_index=frame_n.index, extraction_failed=True)

        output = self._coerce_unified_output(data, frame_n.index)
        if output.extraction_failed:
            logger.warning(
                "vision_stream.unified_extraction_empty frame=%d text=%.200s",
                frame_n.index,
                result.text[:200],
            )
        else:
            logger.info(
                "vision_stream.unified_ok frame=%d visual=%.80s narration=%.80s summary=%.80s",
                frame_n.index,
                output.visual_event[:80],
                output.narration_text[:80],
                output.compressed_summary[:80],
            )
        return output

    def _build_unified_messages(
        self,
        frame_n: FrameRef,
        prev_frames: list[FrameRef],
        *,
        visual_history: list[str] | None = None,
    ) -> list[ChatMessage]:
        lines = [f"=== PHÂN TÍCH VÀ BIÊN KỊCH FRAME {frame_n.index} ==="]

        if prev_frames:
            lines.append("Các Frame bối cảnh phía trước làm tham chiếu trực quan:")
            for f in prev_frames:
                lines.append(f"  - Frame {f.index}")
        else:
            lines.append("(Frame đầu — không có frame trước để tham chiếu)")

        lines.append("")
        lines.append(self._bible.render_for_vision())

        # ── Chapter Context injection (Unified) ────────────────────
        if self._chapter_context:
            lines.append("")
            lines.append(self._chapter_context.render_for_unified(frame_n.index))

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
            ChatMessage(role="system", text=_UNIFIED_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text, image_paths=images),
        ]

    def _coerce_unified_output(self, data: dict[str, Any], fallback_index: int) -> VisionOutput:
        out = self._coerce_output(data, fallback_index)
        out.narration_text = self._scrub(data.get("narration_text", ""))
        out.compressed_summary = self._scrub(data.get("compressed_summary", ""))

        if not out.narration_text.strip():
            out.narration_text = out.visual_event
        if not out.compressed_summary.strip():
            out.compressed_summary = out.visual_event

        return out

    # Các phương thức stream, _build_messages cũ đã bị loại bỏ hoàn toàn.

    def _coerce_output(self, data: dict[str, Any], fallback_index: int) -> VisionOutput:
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
            typed_ocr.append(
                {
                    "text": te.get("text", ""),
                    "type": kind,
                    "speaker_id": te.get("speaker_id", ""),
                    "speaker_ref": te.get("speaker_ref", ""),
                    "speaker_confidence": 0.0,
                    "speaker_evidence": "",
                    "speaker_visibility": "unknown",
                }
            )

        # All character IDs from vision — both known (CHAR_xxx) and unknown
        char_ids = [c.get("id", "") for c in output.characters if c.get("id", "")]
        unmatched = [
            c
            for c in output.characters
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
