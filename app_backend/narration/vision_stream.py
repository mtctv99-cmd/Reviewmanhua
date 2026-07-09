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

Bạn sẽ nhận tối đa 2 ảnh: Frame N-1 (ảnh bối cảnh trước nếu có) và Frame N (ảnh hiện tại cần phân tích chính).

=== NHIỆM VỤ CỐT LÕI (BẮT BUỘC KHẮT KHE) ===
Nhiệm vụ của bạn là phân tích hình ảnh để xác định cực kỳ chính xác cho Frame N và sinh nội dung tương ứng:
1. AI Ở TRONG FRAME N: Xác định rõ danh tính từng nhân vật xuất hiện.
2. AI LÀM GÌ: Mô tả chi tiết hành động nối tiếp từ các frame trước của từng người.
3. AI NÓI: Ánh xạ chính xác từng đoạn OCR thoại/suy nghĩ với ID nhân vật phát ngôn (speaker_id).
4. VIẾT LỜI DẪN (NARRATION): Sáng tác lời kể/lời dẫn video recap cho Frame N.
5. CÂU TÓM TẮT NÉN (COMPRESSED SUMMARY): Tóm tắt diễn biến Frame N thành đúng 1 câu duy nhất để làm bối cảnh cho các frame tiếp theo.

=== NGHIÊM CẤM TỰ SUY DIỄN, BỊA ĐẶT TÌNH TIẾT (ANTI-HALLUCINATION) ===
- CHỈ MÔ TẢ TRỰC QUAN thực tế: Đối với `visual_event` và `narration_text`, chỉ được miêu tả những chi tiết vật lý, hành động, tư thế, biểu cảm hoặc hiệu ứng đang xảy ra rõ ràng trong bức ảnh hiện tại (Frame N) hoặc kế thừa trực tiếp từ các frame trước đó.
- CẤM SUY ĐOÁN VÀ ĐOÁN MÒ: Tuyệt đối không được suy đoán nguyên nhân hoặc kết quả của hành động, không tự bịa ra suy nghĩ/nội tâm nhân vật (nếu không có bong bóng độc thoại `inner_thought`), không được tự bịa ra diễn biến cốt truyện tương lai hoặc tình tiết chưa xuất hiện.
- CẤM BỊA THÊM THÔNG TIN NGOÀI ẢNH: Không tự ý thêm thắt các chiêu thức, tên môn phái, địa danh hoặc cốt truyện bên lề nếu Character Bible, Chapter Context và OCR không đề cập tới.
- ĐỐI VỚI THOẠI NGẮN/CỘC LỐC: Khi bổ sung mô tả để câu kể mượt mà, chỉ được miêu tả tư thế vật lý và biểu cảm hiển thị rõ trong ảnh lúc đó. Không suy diễn thêm về lý do sâu xa hoặc động cơ nhân vật.

=== QUY TẮC PHÂN TÍCH HÌNH ẢNH & NHÂN VẬT ===
- TRONG MẢNG `characters`: CHỈ được đưa vào nếu đó là CON NGƯỜI (hoặc á nhân hình người). CẤM đưa tên Quái Vật, Vật Triệu Hồi, Vũ Khí, Chiêu Thức vào đây.
- ĐỐI CHIẾU CHARACTER BIBLE: Đối chiếu kỹ đặc điểm ngoại hình (tóc, quần áo, vũ khí, vai trò) với danh sách trong Character Bible. KHÔNG tự tiện lấy chữ trên ảnh gán làm tên người. Nếu chưa có trong Bible hoặc không chắc chắn, hãy dùng danh từ chung ("Thanh niên", "Nữ tử", "Ông lão") thay vì gán sai tên.

=== QUY TẮC OCR & GÁN SPEAKER_ID ===
Đọc MỌI chữ trong ảnh và phân loại:
- "dialogue": bong bóng (speech bubble) CÓ ĐUÔI CHỈ RÕ vào nhân vật nào. Gán đúng `speaker_id` của nhân vật đó.
- "inner_thought": bong bóng nét đứt / hình đám mây chỉ vào đầu nhân vật.
- "narration": LỜI DẪN CỦA TÁC GIẢ. Nằm ngoài bong bóng thoại, thường là khung hình chữ nhật. `speaker_id` BẮT BUỘC là chuỗi rỗng `""`.
- "system": bảng kỹ năng, popup hệ thống.
- Tuyệt đối không gán nhầm lời thoại của người này cho người khác.

=== QUY TẮC BIÊN KỊCH VIẾT NARRATION (BẮT BUỘC TIẾNG VIỆT 100%) ===
- TUYỆT ĐỐI CẤM dùng tiếng Anh trong bất kỳ field nào: narration_text, emotion, visual_event, compressed_summary, camera_focus. Tất cả PHẢI là tiếng Việt.
- CÔNG THỨC HÒA TRỘN "1 FRAME = 1 CÂU KỂ DUY NHẤT":
  Mỗi frame chỉ được viết duy nhất **1 câu kể** narration. Câu kể này phải là sự hòa trộn tự nhiên giữa hành động vật lý/biểu cảm của nhân vật trong ảnh với nội dung cốt lõi của văn bản OCR/thoại.
  Công thức: `[Hành động/Cảm xúc của nhân vật] + [Động từ dẫn thoại] + [Nội dung cốt lõi của OCR/Thoại]`
- QUY TẮC CHO FRAME CHỈ CÓ CHỮ (TEXT-ONLY) HOẶC DẪN TRUYỆN (NARRATION-ONLY):
  * Nếu frame chỉ chứa text trơn (không có hình ảnh vẽ cảnh vật hay nhân vật, chỉ có chữ trên nền màu): TUYỆT ĐỐI KHÔNG áp dụng công thức hòa trộn. Hãy tập trung viết lại (rewrite) câu chữ OCR đó sao cho trôi chảy, hấp dẫn, đúng văn phong review thuyết minh.
  * Nếu text OCR được phân loại là dẫn truyện của tác giả (thường nằm trong ô vuông dẫn): Hãy bỏ qua hoàn toàn bước viết thêm hành động vật lý hay cảm xúc nhân vật. Chỉ cần biên tập lại câu dẫn truyện đó cho mượt mà, tự nhiên để giọng đọc AI (TTS) ngắt nghỉ tốt, bảo toàn trọn vẹn thông tin cốt lõi của tác giả.
- CHẮT LỌC VÀ TIÊU GIẢM OCR THOẠI & BẢNG HỆ THỐNG:
  * Đối với thoại [dialogue] / [inner_thought]: Tuyệt đối không chép nguyên văn tất cả các bóng thoại dài dòng lê thê. Hãy chọn lọc câu thoại quan tâm nhất làm điểm nhấn trực tiếp trong ngoặc kép "", các câu thoại phụ còn lại hãy chuyển thành câu kể gián tiếp lồng vào hành động.
  * Đối với văn bản hệ thống [system] hoặc bảng thuộc tính: TUYỆT ĐỐI KHÔNG chép lại toàn bộ các chỉ số rác (HP, MP, chỉ số phụ). Hãy chỉ chắt lọc kết quả/thông báo cốt lõi nhất ảnh hưởng trực tiếp đến cốt truyện để đưa vào câu kể.
  * Lời dẫn [narration] của tác giả thì TUYỆT ĐỐI KHÔNG bọc trong ngoặc kép, không thêm "hắn nói", "cô cười" trước lời dẫn.
- SỰ LIÊN KẾT GIỮA CÁC FRAME: Sử dụng các từ nối thời gian/logic linh hoạt ở đầu câu (như "Ngay sau đó", "Lúc này", "Không lâu sau", "Bất ngờ", "Không ngoài dự đoán",...) để kết nối mạch lạc với các câu tóm tắt của các frame trước.
- LINH HOẠT GỌI TÊN & XƯNG HÔ: Tuyệt đối không lặp lại tên riêng quá nhiều lần liên tiếp. Hãy linh hoạt sử dụng các đại từ thay thế tự nhiên: "thanh niên", "hắn", "y", "cô gái", "cô ta", "nàng", "ông lão", "ông ta", "bà lão", "bà ta", "kẻ đối địch"...
- CẤM MÔ TẢ NGOẠI HÌNH XA LẠ: Khi dùng đại từ thay thế, TUYỆT ĐỐI KHÔNG đi kèm các cụm từ mô tả màu tóc, màu áo hay đặc điểm nhận dạng vụn vặt. Chỉ cần gọi ngắn gọn: "thanh niên", "hắn", "cô gái", "ông lão"...
- ĐỘ DÀI KHỐNG CHẾ CỨNG: Lời dẫn bắt buộc dài từ **80-150 ký tự** để đảm bảo tính diễn giải trôi chảy và tránh hụt hơi cho TTS.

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
   "emotion": "<cảm xúc frame (TIẾNG VIỆT, vd: phẫn uất, tuyệt vọng, căng thẳng, sợ hãi, đau đớn, bình tĩnh, hy vọng)>",
   "camera_focus": "<camera>",
   "importance_score": <float 0..1>,
   "scene_tension": <float 0..1>,
   "scene_tempo": "<high|medium|low|pause>",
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
        from PIL import Image
        import io
        with Image.open(path) as img:
            if img.mode != 'RGB':
                img = img.convert('RGB')
            max_size = 1024
            w, h = img.size
            if max(w, h) > max_size:
                if w > h:
                    new_w = max_size
                    new_h = int(h * max_size / w)
                else:
                    new_h = max_size
                    new_w = int(w * max_size / h)
                img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=75)
            data = buf.getvalue()
            mime = 'image/jpeg'
    except Exception as exc:
        logger.warning("vision_stream.compress_failed path=%s err=%s, falling back to raw", frame_path, exc)
        try:
            data = path.read_bytes()
            mime = mimetypes.guess_type(frame_path)[0] or 'image/png'
        except OSError as e:
            logger.warning("vision_stream.read_failed path=%s err=%s", frame_path, e)
            return None
    b64 = base64.b64encode(data).decode('ascii')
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
        processed_ocr: str = "",
    ) -> VisionOutput:
        """Call the unified multimodal model to get both visual analysis and narration in a single call."""
        messages = self._build_unified_messages(
            frame_n,
            prev_frames,
            visual_history=visual_history,
            processed_ocr=processed_ocr,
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
        # Fallback: nếu text_elements còn CJK, dùng processed_ocr thay thế
        if processed_ocr and not has_foreign_script(processed_ocr):
            found_cjk = False
            for te in output.text_elements:
                txt = te.get("text", "")
                if has_foreign_script(txt):
                    te["text"] = processed_ocr[:300]
                    found_cjk = True
            if found_cjk:
                logger.info(
                    "vision_stream.text_elements_cjk_fallback frame=%d vi_len=%d",
                    frame_n.index, len(processed_ocr),
                )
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
        processed_ocr: str = "",
    ) -> list[ChatMessage]:
        lines = [f"=== PHÂN TÍCH VÀ BIÊN KỊCH FRAME {frame_n.index} ==="]

        # Tối ưu hóa: Chỉ gửi tối đa 1 frame bối cảnh liền trước để AI tập trung
        prev_frames_to_send = prev_frames[-1:] if prev_frames else []

        if prev_frames_to_send:
            lines.append("Các Frame bối cảnh phía trước làm tham chiếu trực quan:")
            for f in prev_frames_to_send:
                lines.append(f"  - Frame {f.index}")
        else:
            lines.append("(Frame đầu — không có frame trước để tham chiếu)")

        lines.append("")
        lines.append(self._bible.render_for_vision())

        if processed_ocr:
            lines.append("")
            lines.append("=== VĂN BẢN DỊCH TIẾNG VIỆT (REFERENCE) ===")
            lines.append(processed_ocr)
            lines.append("")

        # ── Chapter Context injection (Unified) ────────────────────
        if self._chapter_context:
            lines.append("")
            lines.append(self._chapter_context.render_for_unified(frame_n.index))

        # Loại bỏ hoàn toàn visual_history từ CSV ở đây để tránh trùng lặp thông tin với chapter_context

        # Đánh nhãn danh sách ảnh gửi kèm để tránh AI bị lẫn lộn frame
        lines.append("")
        lines.append("=== DANH SÁCH ẢNH GỬI KÈM TRONG LƯỢT GỌI NÀY ===")
        if prev_frames_to_send:
            lines.append(f"  • Ảnh 1: Bối cảnh của Frame {prev_frames_to_send[0].index}")
            lines.append(f"  • Ảnh 2: Ảnh chính hiện tại của Frame {frame_n.index} (Cần tập trung viết kịch bản)")
        else:
            lines.append(f"  • Ảnh 1: Ảnh chính hiện tại của Frame {frame_n.index} (Cần tập trung viết kịch bản)")

        text = "\n".join(lines)
        images = []
        for f in prev_frames_to_send:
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
            scene_tempo=str(data.get("scene_tempo", "")).strip(),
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
