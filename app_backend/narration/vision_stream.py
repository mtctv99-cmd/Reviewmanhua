"""Vision Analyzer (Trạm 1) — batch 3-frame vision with context injection.

Extracts structured evidence from 3 consecutive frames in one API call.
Does NOT write narration — that's the Writer's job.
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
Bạn là mắt phân tích ảnh truyện tranh manhwa/webtoon chuyên nghiệp.
Nhiệm vụ duy nhất của bạn là trích xuất dữ kiện sự thật vật lý từ chuỗi ảnh.
TUYỆT ĐỐI CẤM sáng tác văn xuôi, cấm viết lời kể recap, cấm tự bịa đặt tình tiết không xuất hiện trực quan.

Bạn sẽ nhận 3 ảnh frame liên tiếp (Frame N, N+1, N+2) + Character Bible + Chapter Context.
Với MỖI frame, hãy trích xuất:

1. frame_index: <int>
2. frame_type: "action" | "dialogue_heavy" | "narration_only" | "text_heavy" | "mixed"
3. visual_event: mô tả ngắn hành động/sự kiện chính (TIẾNG VIỆT, ≤150 ký tự)
4. characters: [{id, reasoning, confidence}] — CHỈ con người/á nhân, đối chiếu Bible
5. text_elements: tất cả chữ trong ảnh [{text: NỘI DUNG GỐC (giữ nguyên Trung/Anh), type, speaker_id}]
   - type: dialogue|narration|inner_thought|system|sound_effect|irrelevant
6. emotion: cảm xúc frame (TIẾNG VIỆT)
7. camera_focus: góc máy (TIẾNG VIỆT)
8. importance_score: 0.0-1.0
9. scene_tension: 0.0-1.0
10. scene_tempo: high|medium|low|pause
11. confidence: 0.0-1.0

Output JSON: {"frames": [{...}, {...}, {...}]}
Mỗi phần tử theo cấu trúc trên. KHÔNG narration_text, KHÔNG compressed_summary.

=== QUAN TRỌNG — PHÂN BIỆT TRANG BỤC/VẬT DỤNG VS TỔN THƯƠNG ===
- Vết nứt/trầy trên mặt nạ, áo giáp, vũ khí → mô tả là hư hại trang bị. KHÔNG suy diễn thành gãy xương/chấn thương.
- Vết nứt trên mặt/đầu → của mặt nạ/kiềng đeo mặt, không phải xương sọ hay cổ trừ khi có dấu hiệu rõ ràng (máu, mô, góc biến dạng).
- Khi không chắc chi tiết thuộc người hay đồ → ghi nhận đúng mức "mặt nạ nứt", không suy luận thương tích.
"""

_VISION_BATCH_SYSTEM_PROMPT_1 = """\
Bạn là mắt phân tích ảnh truyện tranh manhwa/webtoon chuyên nghiệp.
Nhiệm vụ duy nhất của bạn là trích xuất dữ kiện sự thật vật lý từ chuỗi ảnh.
TUYỆT ĐỐI CẤM sáng tác văn xuôi, cấm viết lời kể recap, cấm tự bịa đặt tình tiết không xuất hiện trực quan.

Bạn sẽ nhận 1 ảnh frame + Character Bible + Chapter Context.
Với frame này, hãy trích xuất:

1. frame_index: <int>
2. frame_type: "action" | "dialogue_heavy" | "narration_only" | "text_heavy" | "mixed"
3. visual_event: mô tả ngắn hành động/sự kiện chính (TIẾNG VIỆT, ≤150 ký tự)
4. characters: [{id, reasoning, confidence}] — CHỈ con người/á nhân, đối chiếu Bible
5. text_elements: tất cả chữ trong ảnh [{text: NỘI DUNG GỐC (giữ nguyên Trung/Anh), type, speaker_id}]
   - type: dialogue|narration|inner_thought|system|sound_effect|irrelevant
6. emotion: cảm xúc frame (TIẾNG VIỆT)
7. camera_focus: góc máy (TIẾNG VIỆT)
8. importance_score: 0.0-1.0
9. scene_tension: 0.0-1.0
10. scene_tempo: high|medium|low|pause
11. confidence: 0.0-1.0

Output JSON: {"frames": [{...}]}
Mỗi phần tử theo cấu trúc trên. KHÔNG narration_text, KHÔNG compressed_summary.

=== QUAN TRỌNG — PHÂN BIỆT TRANG BỤC/VẬT DỤNG VS TỔN THƯƠNG ===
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

        with Image.open(path) as img:
            if img.mode != "RGB":
                img = img.convert("RGB")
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

    # Hàm analyze_pair, analyze_unified, _build_unified_messages đã bị xóa.
    # Chỉ còn analyze_batch() cho Vision Trạm 1.

    async def analyze_batch(
        self,
        frames: list[FrameRef],
        *,
        vision_history: list[str] | None = None,
    ) -> list[Evidence]:
        """Phân tích 3 frame liên tiếp trong 1 API call. Trả về list Evidence (không narration)."""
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
            return [Evidence(frame_index=f.index, extraction_failed=True) for f in frames]
        except asyncio.TimeoutError:
            logger.warning(
                "vision_stream.analyze_batch_timeout frames=%s", [f.index for f in frames]
            )
            return [Evidence(frame_index=f.index, extraction_failed=True) for f in frames]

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
            return [Evidence(frame_index=f.index, extraction_failed=True) for f in frames]

        evidences: list[Evidence] = []
        for i, f in enumerate(frames):
            if i < len(raw_list) and isinstance(raw_list[i], dict):
                ev = self._coerce_evidence(raw_list[i], f.index)
            else:
                ev = Evidence(frame_index=f.index, extraction_failed=True)
            evidences.append(ev)

        ok_count = sum(1 for ev in evidences if not ev.extraction_failed)
        logger.info("vision_stream.batch_ok frames=%d ok=%d/%d", len(frames), ok_count, len(frames))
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

    def _coerce_evidence(self, data: dict[str, Any], fallback_index: int) -> Evidence:
        """Parse dict từ batch vision output thành Evidence."""
        raw_idx = data.get("frame_index", fallback_index)
        try:
            frame_index = int(raw_idx)
        except (TypeError, ValueError):
            frame_index = fallback_index

        visual = self._scrub(data.get("visual_event", ""))
        extraction_failed = not visual.strip()

        raw_te = data.get("text_elements") or []
        ocr_typed = []
        for te in raw_te if isinstance(raw_te, list) else []:
            kind = te.get("type", "irrelevant")
            if kind not in _VALID_OCR_TYPES:
                kind = "irrelevant"
            ocr_typed.append(
                {
                    "text": str(te.get("text", "")),
                    "type": kind,
                    "speaker_id": _normalize_ocr_speaker(kind, te.get("speaker_id")),
                    "speaker_ref": str(te.get("speaker_ref", "")),
                    "speaker_confidence": 0.0,
                    "speaker_evidence": "",
                    "speaker_visibility": "unknown",
                }
            )

        char_ids = [c.get("id") for c in (data.get("characters") or []) if c.get("id")]
        unmatched = [
            c
            for c in (data.get("characters") or [])
            if (c.get("id") or "").startswith("unknown") or not c.get("id")
        ]

        return Evidence(
            frame_index=frame_index,
            frame_type=str(data.get("frame_type", "action")).strip(),
            visual_event=visual,
            scene="",
            ocr_blocks=[t.get("text", "") for t in ocr_typed],
            ocr_typed=ocr_typed,
            characters_visible=char_ids,
            unmatched_candidates=unmatched,
            emotion=self._scrub(data.get("emotion", "")),
            camera_focus=str(data.get("camera_focus", "")).strip(),
            continuity_type=str(data.get("continuity_type", "none")).strip(),
            continuity_line=self._scrub(data.get("continuity_line", "")),
            importance_score=self._clamp(data.get("importance_score", 0.5)),
            scene_tension=self._clamp(data.get("scene_tension", 0.0)),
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
                    "speaker_id": _normalize_ocr_speaker(kind, te.get("speaker_id")),
                    "speaker_ref": te.get("speaker_ref", ""),
                    "speaker_confidence": 0.0,
                    "speaker_evidence": "",
                    "speaker_visibility": "unknown",
                }
            )

        # All character IDs from vision — both known (CHAR_xxx) and unknown
        char_ids = [c.get("id") for c in output.characters if c.get("id")]
        unmatched = [
            c
            for c in output.characters
            if (c.get("id") or "").startswith("unknown") or not c.get("id")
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
