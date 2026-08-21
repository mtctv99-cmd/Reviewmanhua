"""Vision Analyzer (Trạm 1) & Lookahead Buffer (Tier 1 Vision Reader).

Extracts factual, structured evidence from frames in batch.
Maintains LookaheadBuffer (5-10 frames window) for downstream context.
Does NOT write narration prose — purely objective physical facts to eliminate hallucinations.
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
from app_backend.narration.models import Evidence, FrameEvidence, FrameRef, VisionOutput
from app_backend.narration.text_utils import (
    has_foreign_script,
    parse_json_object,
    scrub_foreign_script,
)

logger = logging.getLogger("MKStudio.Narration.VisionStream")

_VALID_OCR_TYPES = frozenset(
    {"dialogue", "narration", "system", "inner_thought", "sound_effect", "irrelevant"}
)
_PSEUDO_SPEAKERS = {
    "narration": "narrator",
    "system": "system",
    "sound_effect": "sound_effect",
    "irrelevant": "irrelevant",
}


def _normalize_ocr_speaker(kind: str, value: Any) -> str:
    speaker = str(value or "").strip()
    return _PSEUDO_SPEAKERS.get(kind, speaker or "unknown_speaker")


_VISION_BATCH_SYSTEM_PROMPT_3 = """\
Bạn là mắt phân tích ảnh truyện tranh manhwa/webtoon/manhua chuyên nghiệp (Tier 1 Vision Reader).
Nhiệm vụ duy nhất của bạn là trích xuất dữ kiện sự thật vật lý khách quan từ chuỗi ảnh vào cấu trúc JSON chuẩn.
TUYỆT ĐỐI CẤM sáng tác văn xuôi, cấm viết lời kể review/recap, cấm tự bịa đặt bối cảnh/xuất thân nhân vật.

Bạn sẽ nhận 3 ảnh frame liên tiếp (Frame N, N+1, N+2) + Character Bible + Chapter Context.
Với MỖI frame, hãy trích xuất:

1. frame_index: <int>
2. frame_type: "action" | "dialogue_heavy" | "narration_only" | "text_heavy" | "mixed"
3. visual_event: mô tả ngắn hành động/sự kiện vật lý chính (TIẾNG VIỆT, ≤150 ký tự)
4. visual_events: danh sách các hành động/sự kiện cụ thể nhìn thấy trong ảnh (list string)
5. location: bối cảnh / địa điểm hiển thị trực quan (TIẾNG VIỆT, ngắn gọn)
6. characters: [{id, name, reasoning, confidence}] — CHỈ con người/á nhân nhìn thấy, đối chiếu Bible
7. text_elements: tất cả chữ trong ảnh [{text: NỘI DUNG GỐC (giữ nguyên Trung/Anh/Việt), type, speaker_id}]
   - type: dialogue|narration|inner_thought|system|sound_effect|irrelevant
8. dialogue_ocr: danh sách các câu thoại/suy nghĩ trong bong bóng (list string)
9. emotion: cảm xúc/biểu cảm nhân vật (TIẾNG VIỆT)
10. camera_focus: góc máy (close-up, wide-shot, medium, bird-eye...)
11. importance: điểm quan trọng phân cảnh 0.0-1.0 (importance_score)
12. scene_tension: độ căng thẳng 0.0-1.0
13. scene_tempo: "high" | "medium" | "low" | "pause"
14. confidence: độ tự tin trích xuất 0.0-1.0

Output JSON format: {"frames": [{...}, {...}, {...}]}
Mỗi phần tử theo cấu trúc trên. KHÔNG sinh văn xuôi narration_text, KHÔNG bịa đặt thông tin ngoài ảnh.

=== QUAN TRỌNG — PHÂN BIỆT TRANG BỊ/VẬT DỤNG VS TỔN THƯƠNG ===
- Vết nứt/trầy trên mặt nạ, áo giáp, vũ khí → mô tả là hư hại trang bị. KHÔNG suy diễn thành gãy xương/chấn thương.
- Vết nứt trên mặt/đầu → của mặt nạ/kiềng đeo mặt, không phải xương sọ hay cổ trừ khi có dấu hiệu rõ ràng (máu, mô, góc biến dạng).
- Khi không chắc chi tiết thuộc người hay đồ → ghi nhận đúng mức "mặt nạ nứt", không suy luận thương tích.
"""

_VISION_BATCH_SYSTEM_PROMPT_1 = """\
Bạn là mắt phân tích ảnh truyện tranh manhwa/webtoon/manhua chuyên nghiệp (Tier 1 Vision Reader).
Nhiệm vụ duy nhất của bạn là trích xuất dữ kiện sự thật vật lý khách quan từ chuỗi ảnh vào cấu trúc JSON chuẩn.
TUYỆT ĐỐI CẤM sáng tác văn xuôi, cấm viết lời kể review/recap, cấm tự bịa đặt bối cảnh/xuất thân nhân vật.

Bạn sẽ nhận 1 ảnh frame + Character Bible + Chapter Context.
Với frame này, hãy trích xuất:

1. frame_index: <int>
2. frame_type: "action" | "dialogue_heavy" | "narration_only" | "text_heavy" | "mixed"
3. visual_event: mô tả ngắn hành động/sự kiện vật lý chính (TIẾNG VIỆT, ≤150 ký tự)
4. visual_events: danh sách các hành động/sự kiện cụ thể nhìn thấy trong ảnh (list string)
5. location: bối cảnh / địa điểm hiển thị trực quan (TIẾNG VIỆT, ngắn gọn)
6. characters: [{id, name, reasoning, confidence}] — CHỈ con người/á nhân nhìn thấy, đối chiếu Bible
7. text_elements: tất cả chữ trong ảnh [{text: NỘI DUNG GỐC (giữ nguyên Trung/Anh/Việt), type, speaker_id}]
   - type: dialogue|narration|inner_thought|system|sound_effect|irrelevant
8. dialogue_ocr: danh sách các câu thoại/suy nghĩ trong bong bóng (list string)
9. emotion: cảm xúc/biểu cảm nhân vật (TIẾNG VIỆT)
10. camera_focus: góc máy (close-up, wide-shot, medium, bird-eye...)
11. importance: điểm quan trọng phân cảnh 0.0-1.0 (importance_score)
12. scene_tension: độ căng thẳng 0.0-1.0
13. scene_tempo: "high" | "medium" | "low" | "pause"
14. confidence: độ tự tin trích xuất 0.0-1.0

Output JSON format: {"frames": [{...}]}
Mỗi phần tử theo cấu trúc trên. KHÔNG sinh văn xuôi narration_text, KHÔNG bịa đặt thông tin ngoài ảnh.

=== QUAN TRỌNG — PHÂN BIỆT TRANG BỊ/VẬT DỤNG VS TỔN THƯƠNG ===
- Vết nứt/trầy trên mặt nạ, áo giáp, vũ khí → mô tả là hư hại trang bị. KHÔNG suy diễn thành gãy xương/chấn thương.
- Vết nứt trên mặt/đầu → của mặt nạ/kiềng đeo mặt, không phải xương sọ hay cổ trừ khi có dấu hiệu rõ ràng (máu, mô, góc biến dạng).
- Khi không chắc chi tiết thuộc người hay đồ → ghi nhận đúng mức "mặt nạ nứt", không suy luận thương tích.
"""


def _build_image_data_url(frame_path: str) -> str | None:
    if not frame_path:
        return None
    path = Path(frame_path)
    if not (path.exists() and path.is_file()):
        return frame_path
    try:
        import io

        from PIL import Image

        with Image.open(path) as raw_img:
            img = raw_img.convert("RGB") if raw_img.mode != "RGB" else raw_img.copy()
            max_size = 768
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
            img.save(buf, format="JPEG", quality=70)
            data = buf.getvalue()
            mime = "image/jpeg"
    except Exception as exc:
        logger.warning(
            "vision_stream.compress_failed path=%s err=%s, falling back to raw", frame_path, exc
        )
        try:
            data = path.read_bytes()
            mime = mimetypes.guess_type(frame_path)[0] or "image/png"
        except OSError as e:
            logger.warning("vision_stream.read_failed path=%s err=%s", frame_path, e)
            return None
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


# ── LookaheadBuffer (Tier 1 Vision Reader) ──────────────────────────────────


class LookaheadBuffer:
    """Quản lý bộ đệm trượt quét trước 5-10 frames (Tier 1 Vision Reader).

    Cung cấp:
    - Quản lý bộ đệm trượt quét trước 5-10 frames (`get_lookahead_evidences`, `prefetch_window`).
    - Cắt lát ngữ cảnh nối tiếp các bong bóng thoại (`get_dialogue_continuity`) và hành động (`get_action_sequence`).
    - Cung cấp preview window cho Tier 3 Story Planner và Tier 4 Narration Writer để cài phục bút và ghép câu.
    - Quản lý kích thước bộ đệm an toàn, hỗ trợ tỉa frame cũ và serialization.
    """

    def __init__(self, window_size: int = 5, max_buffer_size: int = 50) -> None:
        self._window_size: int = max(1, window_size)
        self._max_buffer_size: int = max(1, max_buffer_size)
        self._buffer: dict[int, FrameEvidence] = {}

    @property
    def window_size(self) -> int:
        return self._window_size

    @window_size.setter
    def window_size(self, size: int) -> None:
        self._window_size = max(1, size)

    def add_evidence(self, evidence: FrameEvidence) -> None:
        """Thêm 1 FrameEvidence vào bộ đệm."""
        if evidence is not None:
            self._buffer[evidence.frame_index] = evidence
            self._enforce_capacity()

    def add_evidences(
        self, evidences: dict[int, FrameEvidence] | list[FrameEvidence]
    ) -> None:
        """Nạp nhiều FrameEvidence vào bộ đệm."""
        if isinstance(evidences, dict):
            for ev in evidences.values():
                if ev is not None:
                    self._buffer[ev.frame_index] = ev
        elif isinstance(evidences, list):
            for ev in evidences:
                if ev is not None:
                    self._buffer[ev.frame_index] = ev
        self._enforce_capacity()

    def get_lookahead_evidences(
        self,
        current_fid: int,
        window_size: int | None = None,
    ) -> dict[int, FrameEvidence]:
        """Trả về dict {frame_index: FrameEvidence} cho window_size frames tiếp theo sau current_fid."""
        size = self._window_size if window_size is None else max(1, window_size)
        result: dict[int, FrameEvidence] = {}
        for fid in range(current_fid + 1, current_fid + 1 + size):
            if fid in self._buffer:
                result[fid] = self._buffer[fid]
        return result

    def get_preview_evidences(
        self,
        current_fid: int,
        window_size: int | None = None,
    ) -> list[FrameEvidence]:
        """Trả về danh sách FrameEvidence của các frame tiếp theo theo thứ tự tăng dần."""
        lookahead = self.get_lookahead_evidences(current_fid, window_size)
        return [lookahead[k] for k in sorted(lookahead.keys())]

    def get_dialogue_continuity(
        self,
        current_fid: int,
        window_size: int | None = None,
    ) -> list[dict[str, Any]]:
        """Trích xuất chuỗi thoại và người nói liền mạch qua các frame kế tiếp để ghép nối câu ngắt quãng."""
        previews = self.get_preview_evidences(current_fid, window_size)
        dialogues: list[dict[str, Any]] = []
        for ev in previews:
            if ev.dialogue_ocr:
                for text in ev.dialogue_ocr:
                    speaker = (
                        ev.characters_visible[0] if ev.characters_visible else "unknown"
                    )
                    dialogues.append(
                        {
                            "frame_index": ev.frame_index,
                            "text": text,
                            "speaker": speaker,
                            "type": "dialogue",
                        }
                    )
            elif ev.ocr_typed:
                for item in ev.ocr_typed:
                    kind = str(item.get("type", "dialogue")).strip().lower()
                    text = str(item.get("text", "")).strip()
                    if kind in ("dialogue", "inner_thought") and text:
                        dialogues.append(
                            {
                                "frame_index": ev.frame_index,
                                "text": text,
                                "speaker": item.get("speaker_id", "unknown"),
                                "type": kind,
                            }
                        )
        return dialogues

    def get_action_sequence(
        self,
        current_fid: int,
        window_size: int | None = None,
    ) -> list[str]:
        """Trích xuất chuỗi hành động trực quan của các frame kế tiếp."""
        previews = self.get_preview_evidences(current_fid, window_size)
        actions: list[str] = []
        for ev in previews:
            if ev.visual_events:
                for act in ev.visual_events:
                    if act and act.strip():
                        actions.append(f"F{ev.frame_index}: {act.strip()}")
            elif ev.visual_event and ev.visual_event.strip():
                actions.append(f"F{ev.frame_index}: {ev.visual_event.strip()}")
        return actions

    def prefetch_window(
        self,
        current_fid: int,
        images_paths: dict[int, str],
        window_size: int | None = None,
    ) -> list[int]:
        """Trả về danh sách frame_index cần prefetch còn thiếu trong buffer."""
        size = self._window_size if window_size is None else max(1, window_size)
        needed: list[int] = []
        for fid in range(current_fid + 1, current_fid + 1 + size):
            if fid in images_paths and fid not in self._buffer:
                needed.append(fid)
        return needed

    def has_frame(self, frame_index: int) -> bool:
        return frame_index in self._buffer

    def get_frame(self, frame_index: int) -> FrameEvidence | None:
        return self._buffer.get(frame_index)

    def prune_before(self, frame_index: int) -> None:
        """Xóa các frame trước frame_index để tối ưu dung lượng RAM."""
        to_delete = [fid for fid in self._buffer if fid < frame_index]
        for fid in to_delete:
            del self._buffer[fid]

    def clear(self) -> None:
        self._buffer.clear()

    def __len__(self) -> int:
        return len(self._buffer)

    def _enforce_capacity(self) -> None:
        if len(self._buffer) > self._max_buffer_size:
            excess = len(self._buffer) - self._max_buffer_size
            sorted_keys = sorted(self._buffer.keys())
            for k in sorted_keys[:excess]:
                del self._buffer[k]

    def to_dict(self) -> dict[int, Any]:
        """Serialize buffer for checkpointing."""
        return {fid: ev for fid, ev in self._buffer.items()}


# ── VisionAnalyzer (Tier 1 Vision Reader) ──────────────────────────────────


class VisionAnalyzer:
    """Tier 1 Vision Analyzer: Factual extraction from frames with Character Bible injection."""

    def __init__(
        self,
        router: ChatRouter,
        profile: CallProfile,
        character_bible: CharacterBible,
        chapter_context: ChapterContext | None = None,
        lookahead_buffer: LookaheadBuffer | None = None,
    ) -> None:
        self._router = router
        self._profile = profile
        self._bible = character_bible
        self._chapter_context = chapter_context
        self._lookahead_buffer = lookahead_buffer or LookaheadBuffer()

    @property
    def lookahead_buffer(self) -> LookaheadBuffer:
        return self._lookahead_buffer

    async def analyze_batch(
        self,
        frames: list[FrameRef],
        *,
        vision_history: list[str] | None = None,
    ) -> list[Evidence]:
        """Phân tích 1-3 frame liên tiếp trong 1 API call. Trả về list Evidence (thuần dữ kiện, không văn xuôi)."""
        if not frames:
            return []

        messages = self._build_batch_messages(frames, vision_history=vision_history)
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._router.complete, messages, profile=self._profile),
                timeout=120,
            )
        except ChatError as exc:
            logger.warning(
                "vision_stream.analyze_batch_failed frames=%s err=%s",
                [f.index for f in frames],
                exc,
            )
            return [FrameEvidence(frame_index=f.index, extraction_failed=True) for f in frames]
        except asyncio.TimeoutError:
            logger.warning(
                "vision_stream.analyze_batch_timeout frames=%s", [f.index for f in frames]
            )
            return [FrameEvidence(frame_index=f.index, extraction_failed=True) for f in frames]

        data = parse_json_object(result.text)
        raw_list = data.get("frames") if isinstance(data, dict) else None

        if not isinstance(raw_list, list) or len(raw_list) == 0:
            import json
            import re

            cleaned = re.sub(
                r"^```(?:json)?|```$", "", result.text.strip(), flags=re.MULTILINE
            ).strip()
            try:
                fallback = json.loads(cleaned)
                if isinstance(fallback, list):
                    raw_list = fallback
                elif isinstance(fallback, dict) and isinstance(fallback.get("frames"), list):
                    raw_list = fallback.get("frames")
            except Exception:
                pass

        if not isinstance(raw_list, list) or len(raw_list) == 0:
            logger.warning("vision_stream.batch_parse_failed text=%.200s", result.text[:200])
            return [FrameEvidence(frame_index=f.index, extraction_failed=True) for f in frames]

        evidences: list[Evidence] = []
        for i, f in enumerate(frames):
            if i < len(raw_list) and isinstance(raw_list[i], dict):
                ev = self._coerce_evidence(raw_list[i], f.index)
            else:
                ev = FrameEvidence(frame_index=f.index, extraction_failed=True)
            evidences.append(ev)
            self._lookahead_buffer.add_evidence(ev)

        ok_count = sum(1 for ev in evidences if not ev.extraction_failed)
        logger.info(
            "vision_stream.batch_ok frames=%d ok=%d/%d", len(frames), ok_count, len(frames)
        )
        return evidences

    def _build_batch_messages(
        self,
        frames: list[FrameRef],
        *,
        vision_history: list[str] | None = None,
    ) -> list[ChatMessage]:
        """Build messages for batch vision: 1-3 frames + Character Bible + vision history context."""
        n = len(frames)
        indices_str = ", ".join(str(f.index) for f in frames)
        lines = [f"=== PHÂN TÍCH {n} FRAME LIÊN TIẾP: {indices_str} ==="]
        lines.append("")
        lines.append(self._bible.render_for_vision())

        # Inject vision_history — diễn biến visual các frame trước
        vh = vision_history or []
        if vh:
            lines.append("")
            lines.append("=== DIỄN BIẾN CÁC FRAME TRƯỚC (VISUAL HISTORY) ===")
            for evt in vh[-9:]:
                lines.append(f"  {evt}")
            lines.append("")

        if self._chapter_context:
            lines.append("")
            lines.append(self._chapter_context.render_for_unified(frames[0].index))
        lines.append("")
        lines.append("=== DANH SÁCH ẢNH GỬI KÈM ===")
        for i, f in enumerate(frames):
            lines.append(f"  • Ảnh {i+1}: Frame {f.index}")

        text = "\n".join(lines)
        images = []
        for f in frames:
            url = _build_image_data_url(f.image_path)
            if url:
                images.append(url)

        return [
            ChatMessage(
                role="system",
                text=(
                    _VISION_BATCH_SYSTEM_PROMPT_3
                    if len(frames) == 3
                    else _VISION_BATCH_SYSTEM_PROMPT_1
                ),
            ),
            ChatMessage(role="user", text=text, image_paths=images),
        ]

    def _coerce_evidence(self, data: dict[str, Any], fallback_index: int) -> FrameEvidence:
        """Parse dict từ batch vision output thành FrameEvidence thuần dữ kiện."""
        raw_idx = data.get("frame_index", fallback_index)
        try:
            frame_index = int(raw_idx)
        except (TypeError, ValueError):
            frame_index = fallback_index

        visual = self._scrub(data.get("visual_event", ""))

        # Visual events list handling
        raw_events = data.get("visual_events")
        visual_events: list[str] = []
        if isinstance(raw_events, list):
            visual_events = [self._scrub(e) for e in raw_events if self._scrub(e)]
        elif raw_events and isinstance(raw_events, str):
            visual_events = [self._scrub(raw_events)]

        if visual and visual not in visual_events:
            visual_events.insert(0, visual)
        elif not visual and visual_events:
            visual = visual_events[0]

        extraction_failed = not visual.strip() and not visual_events

        # OCR typing and dialogue extraction
        raw_te = data.get("text_elements") or data.get("ocr_typed") or []
        ocr_typed = []
        dialogue_ocr: list[str] = []
        for te in raw_te if isinstance(raw_te, list) else []:
            kind = te.get("type", "irrelevant")
            if kind not in _VALID_OCR_TYPES:
                kind = "irrelevant"
            text_val = str(te.get("text", "")).strip()
            speaker_id = _normalize_ocr_speaker(
                kind, te.get("speaker_id") or te.get("speaker")
            )
            ocr_typed.append(
                {
                    "text": text_val,
                    "type": kind,
                    "speaker_id": speaker_id,
                    "speaker_ref": str(te.get("speaker_ref", "")),
                    "speaker_confidence": float(te.get("speaker_confidence", 0.0) or 0.0),
                    "speaker_evidence": str(te.get("speaker_evidence", "")),
                    "speaker_visibility": str(te.get("speaker_visibility", "unknown")),
                }
            )
            if text_val and kind in ("dialogue", "inner_thought"):
                dialogue_ocr.append(text_val)

        # Dialogue OCR from direct list if present
        raw_diag = data.get("dialogue_ocr")
        if isinstance(raw_diag, list):
            for d in raw_diag:
                d_str = str(d).strip()
                if d_str and d_str not in dialogue_ocr:
                    dialogue_ocr.append(d_str)

        # Characters parsing
        raw_chars = data.get("characters") or []
        chars_list: list[dict[str, Any]] = []
        char_ids: list[str] = []
        unmatched: list[dict[str, Any]] = []
        if isinstance(raw_chars, list):
            for c in raw_chars:
                if isinstance(c, dict):
                    chars_list.append(c)
                    cid = c.get("id") or c.get("name")
                    if cid:
                        char_ids.append(str(cid))
                    if (str(cid or "")).startswith("unknown") or not cid:
                        unmatched.append(c)
                elif isinstance(c, str) and c.strip():
                    chars_list.append({"id": c.strip(), "name": c.strip()})
                    char_ids.append(c.strip())

        # Location & scene
        location = self._scrub(data.get("location") or data.get("scene") or "")

        # Importance & tempo
        raw_imp = (
            data.get("importance")
            if data.get("importance") is not None
            else data.get("importance_score", 0.5)
        )
        importance_val = self._clamp(raw_imp)
        scene_tempo = str(data.get("scene_tempo", "")).strip()

        return FrameEvidence(
            frame_index=frame_index,
            frame_type=str(data.get("frame_type", "action")).strip(),
            visual_event=visual,
            visual_events=visual_events,
            scene=location,
            location=location,
            ocr_blocks=[t.get("text", "") for t in ocr_typed],
            ocr_typed=ocr_typed,
            dialogue_ocr=dialogue_ocr,
            characters=chars_list,
            characters_visible=char_ids,
            unmatched_candidates=unmatched,
            emotion=self._scrub(data.get("emotion", "")),
            camera_focus=str(data.get("camera_focus", "")).strip(),
            continuity_type=str(data.get("continuity_type", "none")).strip(),
            continuity_line=self._scrub(data.get("continuity_line", "")),
            importance_score=importance_val,
            importance=importance_val,
            scene_tension=self._clamp(data.get("scene_tension", 0.0)),
            scene_tempo=scene_tempo,
            confidence=self._clamp(data.get("confidence", 0.0)),
            extraction_failed=extraction_failed,
        )

    def _coerce_output(self, data: dict[str, Any], fallback_index: int) -> VisionOutput:
        raw_idx = data.get("frame_index", fallback_index)
        try:
            frame_index = int(raw_idx)
        except (TypeError, ValueError):
            frame_index = fallback_index

        visual = self._scrub(data.get("visual_event", ""))
        raw_imp = (
            data.get("importance")
            if data.get("importance") is not None
            else data.get("importance_score", 0.5)
        )
        return VisionOutput(
            frame_index=frame_index,
            frame_type=str(data.get("frame_type", "action")).strip(),
            visual_event=visual,
            characters=data.get("characters", []),
            text_elements=data.get("text_elements", []),
            emotion=self._scrub(data.get("emotion", "")),
            camera_focus=str(data.get("camera_focus", "")).strip(),
            importance_score=self._clamp(raw_imp),
            scene_tension=self._clamp(data.get("scene_tension", 0.0)),
            scene_tempo=str(data.get("scene_tempo", "")).strip(),
            confidence=self._clamp(data.get("confidence", 0.0)),
            reasoning=self._scrub(data.get("reasoning", "")),
            continuity_type=str(data.get("continuity_type", "none")).strip(),
            continuity_line=self._scrub(data.get("continuity_line", "")),
            extraction_failed=not visual.strip(),
        )

    def to_evidence(self, output: VisionOutput) -> FrameEvidence:
        """Convert VisionOutput to FrameEvidence for downstream compatibility."""
        typed_ocr = []
        dialogue_ocr = []
        for te in output.text_elements:
            kind = te.get("type", "irrelevant")
            if kind not in _VALID_OCR_TYPES:
                kind = "irrelevant"
            text_val = str(te.get("text", "")).strip()
            typed_ocr.append(
                {
                    "text": text_val,
                    "type": kind,
                    "speaker_id": _normalize_ocr_speaker(kind, te.get("speaker_id")),
                    "speaker_ref": str(te.get("speaker_ref", "")),
                    "speaker_confidence": 0.0,
                    "speaker_evidence": "",
                    "speaker_visibility": "unknown",
                }
            )
            if text_val and kind in ("dialogue", "inner_thought"):
                dialogue_ocr.append(text_val)

        char_ids: list[str] = [str(c.get("id")) for c in output.characters if c.get("id")]
        unmatched = [
            c
            for c in output.characters
            if (c.get("id") or "").startswith("unknown") or not c.get("id")
        ]

        visual_events = [output.visual_event] if output.visual_event else []

        return FrameEvidence(
            frame_index=output.frame_index,
            frame_type=output.frame_type,
            visual_event=output.visual_event,
            visual_events=visual_events,
            scene="",
            location="",
            ocr_blocks=[te.get("text", "") for te in output.text_elements],
            ocr_typed=typed_ocr,
            dialogue_ocr=dialogue_ocr,
            characters=output.characters,
            characters_visible=char_ids,
            unmatched_candidates=unmatched,
            emotion=output.emotion,
            camera_focus=output.camera_focus,
            continuity_type=output.continuity_type,
            continuity_line=output.continuity_line,
            importance_score=output.importance_score,
            importance=output.importance_score,
            scene_tension=output.scene_tension,
            scene_tempo=output.scene_tempo,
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


__all__ = [
    "VisionAnalyzer",
    "LookaheadBuffer",
]
