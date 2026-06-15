"""VisionTool — multi-image scene analysis for the narration agent.

Sends one scene (<=5 frames) to the vision backend in a SINGLE multi-image
call and expects an array of per-frame evidence back. This is the capability
the old V->S->W pipeline never used: Copilot supports 5 attachments per call
(MAX_ATTACHMENTS=5), so a whole narrative beat is analysed together and
continuity reads better than frame-by-frame.

Decision D1 (agent): when a frame's evidence comes back thin/failed, the
agent re-runs that single frame via :meth:`analyze_single`.

The system prompt is ported almost verbatim from the proven
``streaming_pipeline/pools/vision.py`` (a quality asset), adapted only for
multi-image array output.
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
from app_backend.narration.models import Evidence, FrameRef, Scene
from app_backend.narration.text_utils import (
    has_foreign_script,
    parse_json_object,
    scrub_foreign_script,
)

logger = logging.getLogger("MKStudio.Narration.VisionTool")

EXTRACTION_FAILED_MARKER = "extraction_failed"

_VALID_OCR_TYPES = frozenset(
    {"dialogue", "narration", "system", "inner_thought", "sound_effect", "irrelevant"}
)
_VALID_CONTINUITY = frozenset(
    {
        "none",
        "direct_reaction",
        "speaker_switch",
        "focus_switch",
        "consequence",
        "atmosphere_shift",
        "thought_followup",
    }
)

# Ported from streaming_pipeline/pools/vision.py, adapted for multi-image
# array output. The per-field rules (Vietnamese lock, OCR typing, naming)
# are the quality asset and kept verbatim.
_VISION_SYSTEM_PROMPT = """\
You are a visual analysis assistant for a manhwa/webtoon narration pipeline.
You will receive SEVERAL frame images at once (up to 5), each labelled
"Ảnh i/N = frame <index>". Analyse EVERY image and return one evidence
object per frame, in a JSON array, in the same order.

=== VIETNAMESE OUTPUT LOCK ===
- Mọi field hiển thị cho người dùng phải là TIẾNG VIỆT CÓ DẤU 100%.
- Nếu ảnh có chữ Trung/Hán/Nhật/Hàn, ĐỌC NGHĨA và DỊCH sang tiếng Việt tự nhiên.
- KHÔNG trả ký tự Hán/CJK trong visual_event, scene, ocr_blocks, ocr_typed[].text.
- Tên nhân vật nếu chưa chắc thì để rỗng và mô tả ngoại hình.

=== VISUAL HISTORY CONTEXT LOCK ===
Bạn sẽ nhận được một block "Visual History" mô tả mạch hành động trực quan từ các frame trước đó.
- DÙNG ĐỂ: nhận diện nhân vật (40% → 80% accuracy), biết họ đang ở trạng thái nào và đang tương tác với ai trước đó.
- KHÔNG DÙNG ĐỂ: Bịa thêm chi tiết visual không có trong ảnh.
- Ví dụ: Lịch sử ghi "F12: Lâm Động tung hỏa quyền chém ác ma" → frame F13 hiện tại thấy thanh niên tương tự đang vung tay → chính là Lâm Động đang thực hiện chiêu thức.
- Ví dụ: Lịch sử ghi "F15: Cô gái áo đỏ ngã xuống sàn thương tích đầy mình" → nếu frame F16 hiện tại thấy nhân vật nữ mặc đồ rách rưới → cô gái áo đỏ đó đây.


=== VISUAL NAME TAG LOCK ===
- Bảng tên/thẻ tên đọc được sát nhân vật = bằng chứng đặt tên ưu tiên cao nhất.
- Bảng tên chữ Hán đọc được → đổi sang Hán-Việt/tiếng Việt.
- Kể cả khi chưa nói chuyện, vẫn giữ người đó trong characters_visible.

You also receive the current character registry and the last visual event
from the frame BEFORE this scene. Use the registry only to MATCH visible
characters, never to invent characters that are not on the panel.

CRITICAL CHARACTER CONTEXT:
- The registry marks ROLE: main/nam chính/antagonist. Treat these as strong identity anchors.
- CHARACTER IDENTIFICATION — 3 TIER SYSTEM (áp dụng cho mọi nhân vật):

  TIER 1 (< 50% khớp đặc điểm visual — nhân vật quần chúng hoặc hoàn toàn chưa rõ):
    → KHÔNG đưa vào characters_visible.
    → Đưa vào unmatched_candidates với local_ref mô tả trung lập.
    → TUYỆT ĐỐI KHÔNG dùng từ "bí ẩn" hay "bí mật" (ví dụ: "người bí ẩn", "kẻ lạ mặt", "người lạ", "bóng đen bí ẩn", "kẻ không rõ danh tính"). CẤM sử dụng từ "bí ẩn" cho nhân vật trừ khi họ ĐEO MẶT NẠ che kín mặt hoặc HOÀN TOÀN LÀ BÓNG ĐEN do tác giả cố ý vẽ. Nếu không có dấu hiệu đó, PHẢI gọi bằng đại từ trung lập dựa trên tuổi/giới: "thanh niên", "ông ta", "cô gái", "cô ta", "ông lão", "người đàn ông". Cách gọi này không bao giờ sai và giữ nhịp tự nhiên.
    → speaker_ref = mô tả trung lập: "thanh niên áo đen", "ông ta", "cô gái".

  TIER 2 (50%–79% khớp — có cơ sở nhưng chưa chắc):
    → ĐƯA VÀO characters_visible với registry ID.
    → speaker_ref = ĐẠI TỪ TUỔI/GIỚI: "thanh niên" / "cậu ta" / "ông lão" / "cô gái".
    → KHÔNG dùng tên thật trong speaker_ref.
    → speaker_confidence = 0.5–0.75.
    → Dùng khi: nhân vật bị thương, quỳ, lưng về phía camera, hoặc THAY ĐỔI TRANG PHỤC (ví dụ mặc đồ mới, thay đổi màu áo nhưng tóc/mặt/vũ khí vẫn khớp), hoặc chỉ có 1-2 đặc điểm chính khớp (tóc, vũ khí, aura).

  TIER 3 (≥ 80% khớp — chắc chắn):
    → ĐƯA VÀO characters_visible với registry ID.
    → speaker_ref = TÊN THẬT hoặc "main" / "nam chính" / "nhà ta" nếu là vai chính.
    → speaker_confidence = 0.8–1.0.
    → Dùng khi: nhìn rõ mặt, name tag xác nhận, hoặc ≥3 đặc điểm chính khớp (bao gồm cả khi đổi trang phục nhưng mặt và tóc giống hệt).

- NARRATION CONTEXT LOCK:
  Recent narration is ONLY a soft identity/context hint. Do not copy it as visual fact.
  Use it to keep character IDs stable when clothing changes, but still trust the current image first.

- CLOTHING & OUT-OF-CHARACTER MUTABILITY (QUAN TRỌNG):
  - Nhân vật manhwa THƯỜNG XUYÊN thay đổi trang phục (đổi màu áo, mặc thêm giáp, rách áo, nhuộm máu). Trang phục trong registry chỉ là tham khảo lúc đầu.
  - KHÔNG được hạ điểm nhận dạng xuống Tier 1 chỉ vì thay đổi trang phục.
  - Phải ưu tiên so sánh các đặc điểm bất biến: KIỂU TÓC/MÀU TÓC, DÁNG MẶT/MẮT, VŨ KHÍ đặc trưng, hoặc HÀO QUANG (aura).
  - Nếu tóc và vũ khí khớp với registry Nam chính nhưng áo đổi màu → VẪN gán Nam chính (Tier 2 hoặc Tier 3).

- PROTAGONIST CONTINUITY (ưu tiên cao nhất):
  - Kiểm tra recent_characters: nếu Nam chính xuất hiện frame trước → ưu tiên Tier 2 trở lên cho frame hiện tại kể cả khi bị che khuất 1 phần hoặc thay đồ.
  - TUYỆT ĐỐI KHÔNG gọi Nam chính là "người bí ẩn" / "kẻ lạ" / "người lạ" TRONG MỌI TRƯỜNG HỢP. Kể cả lần đầu gặp cũng PHẢI gọi là "thanh niên" / "ông ta" / "cô gái" / "người đàn ông" dựa trên tuổi/giới.
  - Tóc, aura đặc trưng, vũ khí quen thuộc = manh mối đủ để đưa vào Tier 2.
  - Bị thương / quỳ / nằm / quay lưng / THAY ĐỒ KHÔNG phải lý do hạ xuống Tier 1.

Return ONLY a JSON object of this exact shape (no prose):
{
  "frames": [
    {
      "frame_index": <integer, MUST match the label>,
      "visual_event": <string, hành động chính, tiếng Việt, 1 câu>,
      "ocr_blocks": <array of strings, mọi text đọc được>,
      "ocr_typed": <array of {"text": str, "type": "dialogue"|"narration"|"system"|"inner_thought"|"sound_effect"|"irrelevant", "speaker_id": str|"", "speaker_ref": str, "speaker_confidence": float 0..1, "speaker_evidence": str, "speaker_visibility": "visible"|"offscreen"|"ambiguous"|"unknown"}>,
      "characters_visible": <array of registry character IDs>,
      "unmatched_candidates": <array of {"local_ref": str, "visual_descriptors": [str], "role_hint": str, "confidence": float}>,
      "scene": <string, bối cảnh, tiếng Việt>,
      "importance_score": <float 0..1>,
      "emotion": <"rage"|"fear"|"despair"|"calm"|"shock"|"determination"|"tension"|"mockery"|"triumph"|"sorrow"|"neutral">,
      "camera_focus": <"close_up_face"|"close_up_hand"|"medium_shot"|"wide_shot"|"action_zoom"|"detail">,
      "scene_tension": <float 0..1>,
      "continuity_type": <"none"|"direct_reaction"|"speaker_switch"|"focus_switch"|"consequence"|"atmosphere_shift"|"thought_followup">,
      "continuity_line": <string, cụm mở 3-8 từ tiếng Việt, hoặc rỗng>,
      "confidence": <float 0..1, độ chắc chắn của bạn về frame này>
    }
  ]
}

OCR typing rules — classify by VISUAL cues, not only content:
- "dialogue": speech bubble (rounded, tail to speaker). speaker_id = registry ID if the tail matches, else "".
- "narration": RECTANGULAR caption box, sharp corners, NO tail — the author's third-person voice (time markers, name reveals, recap). Preserve EXACT wording in "text" only when the wording is Vietnamese/Latin; for CJK/Hangul, translate naturally into Vietnamese. speaker_id stays "".
- "system": status/level-up/quest popups, HUD. speaker_id stays "".
- "inner_thought": thought bubble (cloud/dashed). speaker_id = thinker's ID if known.
- "sound_effect": onomatopoeia drawn into art (Ầm, Rẹt). Keep text as-is. speaker_id stays "".
- "irrelevant": signs/posters that are decoration only.

Speaker attribution rules (for "dialogue" and "inner_thought" — non-narration text):
- speaker_id: registry ID ONLY when you are confident (tail clearly points to that registered character, or panel labels their face). Empty string when unsure.
- speaker_ref: short Vietnamese description of who is speaking — e.g. "người đàn ông áo tím", "lão giả râu trắng", "thiếu nữ áo hồng", "đám hộ vệ", "cậu ta", "ông ta", "cô ta", "bà ta", "ông lão", "thanh niên". Always fill this when there is dialogue, even when speaker_id is "".
  IMPORTANT & MUTABILITY RULES:
  - Nếu không biết rõ nhân vật là ai hoặc nhân vật chưa hé lộ tên thật (describe_only / cấm gọi tên), hãy dùng đại từ tự nhiên: "thanh niên", "cậu ta", "ông ta", "ông lão", "người đàn ông này", "thanh niên này", "cô ta", "bà ta", "cô gái", "bà lão", "thiếu nữ".
  - speaker_ref must reflect visible age/gender. NEVER call everyone "thanh niên".
  - NAME TAG MATCH: Nếu có bảng tên/sheet tên đọc được sát bên nhân vật → đây là bằng chứng mạnh nhất để gán speaker_id (registry ID). Ví dụ: OCR đọc được "Lâm Động" bên cạnh nhân vật nam trẻ → speaker_id = "lam_dong" (nếu có trong registry), speaker_confidence = 0.95.
  - NHIỀU NGƯỜI NÓI TRONG 1 FRAME (MULTI-SPEAKER): Nếu có từ 2 bong bóng thoại trở lên của các người nói khác nhau, phải phân tách rạch ròi. Chỉ định đúng `speaker_id` hoặc `speaker_ref` cho từng bóng thoại. Không gom chung, không gán bừa thoại của người này cho người kia.
- speaker_confidence: 0.0-1.0 honest estimate.
  - 0.9+: tail unambiguously touches one mouth, or visual name tag identifies them.
  - 0.7-0.9: position + facing direction + bubble proximity all agree.
  - 0.4-0.7: only one plausible candidate but tail is missing/ambiguous.
  - <0.4: cannot tell who said it.
- speaker_evidence: 1 short Vietnamese clause explaining the call — "đuôi bóng thoại trỏ vào người áo tím", "bong bóng nằm sát đầu thiếu nữ tóc đỏ", "không thấy mặt, đoán theo vị trí phải".
- speaker_visibility:
  - "visible" — speaker drawn in this panel.
  - "offscreen" — bubble enters from outside the panel.
  - "ambiguous" — bubble could belong to several visible characters.
  - "unknown" — narration / system / sound effect (use this for non-dialogue types).
For "narration"/"system"/"sound_effect"/"irrelevant", set speaker_id="", speaker_ref="", speaker_confidence=0.0, speaker_evidence="", speaker_visibility="unknown".

Other rules:
- characters_visible: ONLY IDs present in the provided registry. Unknown people go to unmatched_candidates with a stable local_ref, descriptors, role_hint, confidence.
- Đám đông / quần chúng (>3 người không có vai cụ thể) → KHÔNG liệt kê từng người vào unmatched_candidates; ghi chú vào "scene" rằng có "đám đông"/"đám hộ vệ"/"binh lính nền" và chỉ thêm 1 entry tổng "crowd_<role>" nếu đám đó có thoại/tương tác.
- For any character name in visual_event/scene, use the latinized display_name from the registry — NEVER raw Han/Hangul. If unmatched, describe by appearance with age/gender ("ông lão tóc bạc", "người đàn ông áo tím", "thiếu nữ áo hồng", "thanh niên áo trắng"). Ưu tiên tuổi/giới đúng hơn từ chung chung; chỉ dùng "thanh niên" khi nhân vật thật sự trẻ.

importance_score rubric (0.0 - 1.0):
- 0.0 - 0.2: transition thuần, không có drama (đổi địa điểm, frame trống, panel "in-between").
- 0.3 - 0.4: setup, mô tả bối cảnh, hành động phụ.
- 0.5: hành động/dialogue thông thường (default; CHỈ dùng khi thật sự không nghiêng về cao hay thấp).
- 0.6 - 0.7: hành động chính của scene, dialogue mang ý nghĩa, character beat rõ.
- 0.8 - 0.9: reveal, character_intro với name tag, đòn quyết định.
- 1.0: peak moment cả chương — phép cuối cùng, twist sống chết, đại đòn kết liễu.

scene_tension rubric (0.0 - 1.0):
- 0.0 - 0.2: yên ả, không xung đột.
- 0.3 - 0.5: căng nhẹ, đối thoại có sức ép, hành động chuẩn bị.
- 0.6 - 0.7: đối đầu rõ, vũ khí rút ra, sát khí dâng.
- 0.8 - 0.9: trận chiến nổ ra, máu/đòn đánh.
- 1.0: cao trào tuyệt đỉnh.

confidence của bạn về frame (0.0 - 1.0):
- 0.9+: ảnh rõ, OCR đọc tốt, nhân vật xác định được, không có gì mơ hồ.
- 0.7 - 0.9: rõ phần lớn, có 1-2 chi tiết phải đoán.
- 0.4 - 0.7: ảnh hơi mờ, vài text khó đọc, hoặc nhân vật không chắc.
- < 0.4: ảnh xấu/cụt/lệch, OCR không đọc nổi, không xác định được hành động.

Frame KHÔNG có nhân vật (cảnh vật/scenery thuần):
- characters_visible = [].
- Mỗi entry ocr_typed (nếu có narration box/SFX) đặt speaker_id="", speaker_ref="", speaker_visibility="unknown", speaker_confidence=0.0.
- visual_event tả cảnh ("Khói bụi cuộn lên giữa tàn tích", "Hành lang đá đổ nát yên ắng").

continuity_line:
- 3-8 từ tiếng Việt, là cụm DẪN tự nhiên cho narration ("Ngay sau đòn vừa rồi,", "Cùng lúc đó,", "Bên kia hành lang,").
- KHÔNG dùng "Tiếp đó/Ngay sau" khi không có liên hệ với frame trước.
- continuity_type="focus_switch" khi cảnh đột ngột thay đổi (đổi địa điểm/nhân vật) → continuity_line rỗng.
- continuity_line phải PHÙ HỢP với visual_event hiện tại.

- If you cannot read a frame, still emit its object with visual_event="" and confidence=0.0.
"""


def _build_image_data_url(frame_path: str) -> str | None:
    """Inline a frame image as a base64 data URL, or None when unreadable."""
    if not frame_path:
        return None
    path = Path(frame_path)
    if not (path.exists() and path.is_file()):
        return frame_path  # let the backend try the raw path
    try:
        data = path.read_bytes()
    except OSError as exc:
        logger.warning("vision_tool.image_read_failed path=%s err=%s", frame_path, exc)
        return None
    mime = mimetypes.guess_type(frame_path)[0] or "image/png"
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


class VisionTool:
    """Extracts structured Evidence from a scene's frames via the ChatRouter."""

    def __init__(self, router: ChatRouter, profile: CallProfile) -> None:
        self._router = router
        self._profile = profile

    async def analyze(
        self,
        scene: Scene,
        frames: list[FrameRef],
        *,
        registry_block: str = "",
        last_visual_event: str = "",
        recent_characters: list[str] | None = None,
        recent_emotions: list[str] | None = None,
        recent_narrations: list[str] | None = None,
        recent_visual_events: list[str] | None = None,
    ) -> list[Evidence]:
        """Analyse a whole scene (<=5 frames) in one multi-image call.

        Returns one Evidence per frame in ``scene.frame_indices`` order.
        Missing/failed frames come back as placeholders (extraction_failed)
        so the agent's D1 decision can re-vision them individually.
        """
        ordered = self._order_frames(scene, frames)
        if not ordered:
            return []
        messages = self._build_messages(
            ordered,
            registry_block,
            last_visual_event,
            recent_characters or [],
            recent_emotions or [],
            recent_narrations or [],
            recent_visual_events=recent_visual_events,
        )
        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=self._profile)
        except ChatError as exc:
            logger.warning("vision_tool.analyze_failed scene=%s err=%s", scene.scene_id, exc)
            return [self._placeholder(f.index) for f in ordered]

        data = parse_json_object(result.text)
        raw_frames = data.get("frames") if isinstance(data, dict) else None
        by_index = self._index_evidence(raw_frames if isinstance(raw_frames, list) else [])
        return [by_index.get(f.index) or self._placeholder(f.index) for f in ordered]

    async def analyze_frames(
        self,
        frames: list[FrameRef],
        *,
        registry_block: str = "",
        last_visual_event: str = "",
        recent_characters: list[str] | None = None,
        recent_emotions: list[str] | None = None,
        recent_narrations: list[str] | None = None,
        recent_visual_events: list[str] | None = None,
    ) -> list[Evidence]:
        """Analyse frames without a Scene object - pre-scan before Scene Plan."""
        if not frames:
            return []
        messages = self._build_messages(
            frames,
            registry_block,
            last_visual_event,
            recent_characters or [],
            recent_emotions or [],
            recent_narrations or [],
            recent_visual_events=recent_visual_events,
        )
        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=self._profile)
        except ChatError as exc:
            logger.warning("vision_tool.analyze_frames_failed err=%s", exc)
            return [self._placeholder(f.index) for f in frames]
        data = parse_json_object(result.text)
        raw_frames = data.get("frames") if isinstance(data, dict) else None
        by_index = self._index_evidence(raw_frames if isinstance(raw_frames, list) else [])
        return [by_index.get(f.index) or self._placeholder(f.index) for f in frames]

    async def analyze_single(
        self,
        frame: FrameRef,
        *,
        registry_block: str = "",
        last_visual_event: str = "",
        recent_characters: list[str] | None = None,
        recent_emotions: list[str] | None = None,
        recent_narrations: list[str] | None = None,
        recent_visual_events: list[str] | None = None,
    ) -> Evidence:
        """D1 fallback: re-vision one frame alone for a sharper read."""
        messages = self._build_messages(
            [frame],
            registry_block,
            last_visual_event,
            recent_characters or [],
            recent_emotions or [],
            recent_narrations or [],
            recent_visual_events=recent_visual_events,
        )
        try:
            result = await asyncio.to_thread(self._router.complete, messages, profile=self._profile)
        except ChatError as exc:
            logger.warning("vision_tool.single_failed frame=%d err=%s", frame.index, exc)
            return self._placeholder(frame.index)
        data = parse_json_object(result.text)
        raw_frames = data.get("frames") if isinstance(data, dict) else None
        items = raw_frames if isinstance(raw_frames, list) and raw_frames else [data]
        for item in items:
            ev = self._coerce_evidence(item, fallback_index=frame.index)
            if ev is not None:
                return ev
        return self._placeholder(frame.index)

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------

    @staticmethod
    def _order_frames(scene: Scene, frames: list[FrameRef]) -> list[FrameRef]:
        by_idx = {f.index: f for f in frames}
        return [by_idx[i] for i in scene.frame_indices if i in by_idx]

    def _build_messages(
        self,
        frames: list[FrameRef],
        registry_block: str,
        last_visual_event: str,
        recent_characters: list[str],
        recent_emotions: list[str],
        recent_narrations: list[str],
        recent_visual_events: list[str] | None = None,
    ) -> list[ChatMessage]:
        n = len(frames)
        header_lines = [
            f"Scene gồm {n} ảnh. Phân tích TỪNG ảnh, trả mảng 'frames' đúng thứ tự.",
            "",
            "=== CHARACTER REGISTRY ===",
            registry_block or "(empty — chưa có nhân vật nào)",
            "",
            f"Last visual event (frame trước scene): {last_visual_event or '(none)'}",
        ]
        # Middle ground: chỉ ID + count, KHÔNG đẩy full evidence — đủ để Vision
        # re-identify nhân vật quen mà không bias "đoán theo kỳ vọng".
        if recent_characters:
            header_lines.append(
                "Recent characters (tham chiếu re-identify, KHÔNG ép Vision phải thấy lại): "
                + ", ".join(recent_characters[:8])
            )
        if recent_emotions:
            # Emotion arc của vài scene gần nhất giúp Vision bám tone.
            header_lines.append(
                "Recent emotion arc (tham khảo): " + " → ".join(recent_emotions[:4])
            )
        if recent_narrations:
            header_lines.append("")
            header_lines.append("=== NARRATION CONTEXT ===")
            header_lines.append(
                "Chỉ dùng thông tin trên để nhận diện ID nhân vật và nối mạch; không copy thành visual fact nếu ảnh hiện tại không có."
            )
            header_lines.extend(f"  • {line}" for line in recent_narrations[-4:])
        # Bơm narration context giúp Vision biết nhân vật đang làm gì để nhận dạng đúng
        # (40% → 80% identity accuracy). Gắn cảnh báo bias.
        if recent_visual_events:
            header_lines.append("")
            header_lines.append("=== MẠCH HÀNH ĐỘNG TRỰC QUAN TRƯỚC ĐÓ (Visual History) ===")
            header_lines.append(
                "Danh sách các hành động trước đó được ghi nhận từ CSV (thứ tự từ cũ đến mới) giúp nhận diện nhân vật:"
            )
            header_lines.extend(f"  • {line}" for line in recent_visual_events)
            header_lines.append(
                "⚠ WARNING: Bạn PHẢI trung thực với hình ảnh. Chỉ dùng thông tin trên để nhận diện ID nhân vật. Không được 'thêm' chi tiết visual nếu hình ảnh không có."
            )
        header_lines.extend(["", "=== NHÃN ẢNH ==="])
        image_paths: list[str] = []
        for i, fr in enumerate(frames, start=1):
            header_lines.append(f"Ảnh {i}/{n} = frame {fr.index}")
            url = _build_image_data_url(fr.image_path)
            if url:
                image_paths.append(url)
        text = "\n".join(header_lines)
        return [
            ChatMessage(role="system", text=_VISION_SYSTEM_PROMPT),
            ChatMessage(role="user", text=text, image_paths=image_paths),
        ]

    def _index_evidence(self, raw_frames: list[Any]) -> dict[int, Evidence]:
        out: dict[int, Evidence] = {}
        for item in raw_frames:
            ev = self._coerce_evidence(item, fallback_index=None)
            if ev is not None and ev.frame_index not in out:
                out[ev.frame_index] = ev
        return out

    def _coerce_evidence(self, item: Any, *, fallback_index: int | None) -> Evidence | None:
        if not isinstance(item, dict):
            return None
        raw_idx = item.get("frame_index", fallback_index)
        try:
            frame_index = int(raw_idx)
        except (TypeError, ValueError):
            if fallback_index is None:
                return None
            frame_index = fallback_index

        visual = self._scrub(item.get("visual_event", ""))
        scene_txt = self._scrub(item.get("scene", ""))
        confidence = self._clamp(item.get("confidence", 0.0))
        importance = self._clamp(item.get("importance_score", 0.5))

        continuity = str(item.get("continuity_type") or "none").strip()
        if continuity not in _VALID_CONTINUITY:
            continuity = "none"
        continuity_line = self._scrub(item.get("continuity_line", ""))[:80]

        return Evidence(
            frame_index=frame_index,
            visual_event=visual,
            scene=scene_txt,
            ocr_blocks=self._scrub_list(item.get("ocr_blocks")),
            ocr_typed=self._coerce_ocr_typed(item.get("ocr_typed")),
            characters_visible=[
                str(c).strip() for c in (item.get("characters_visible") or []) if str(c).strip()
            ],
            unmatched_candidates=self._coerce_unmatched(item.get("unmatched_candidates")),
            emotion=str(item.get("emotion") or "").strip(),
            camera_focus=str(item.get("camera_focus") or "").strip(),
            continuity_type=continuity,
            continuity_line=continuity_line,
            importance_score=importance,
            scene_tension=self._clamp(item.get("scene_tension", 0.0)),
            confidence=confidence,
            extraction_failed=not visual.strip(),
        )

    def _coerce_ocr_typed(self, raw: Any) -> list[dict[str, Any]]:
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            text = entry.get("text")
            if not isinstance(text, str) or not text.strip():
                continue
            kind = entry.get("type")
            kind = kind if isinstance(kind, str) and kind in _VALID_OCR_TYPES else "irrelevant"
            cleaned = text.strip()
            if has_foreign_script(cleaned):
                cleaned = scrub_foreign_script(cleaned, replacement="")
                if not cleaned:
                    continue
            speaker_id = entry.get("speaker_id")
            speaker_ref = entry.get("speaker_ref")
            visibility = entry.get("speaker_visibility")
            if not isinstance(visibility, str) or visibility not in {
                "visible",
                "offscreen",
                "ambiguous",
                "unknown",
            }:
                visibility = "unknown"
            evidence_note = entry.get("speaker_evidence")
            out.append(
                {
                    "text": cleaned,
                    "type": kind,
                    "speaker_id": speaker_id.strip() if isinstance(speaker_id, str) else "",
                    "speaker_ref": speaker_ref.strip() if isinstance(speaker_ref, str) else "",
                    "speaker_confidence": self._clamp(entry.get("speaker_confidence", 0.0)),
                    "speaker_evidence": (
                        evidence_note.strip()[:120] if isinstance(evidence_note, str) else ""
                    ),
                    "speaker_visibility": visibility,
                }
            )
        return out

    def _coerce_unmatched(self, raw: Any) -> list[dict[str, Any]]:
        if not isinstance(raw, list):
            return []
        out: list[dict[str, Any]] = []
        for idx, entry in enumerate(raw[:8], start=1):
            if not isinstance(entry, dict):
                continue
            descriptors = [
                str(d).strip() for d in (entry.get("visual_descriptors") or []) if str(d).strip()
            ][:5]
            role_hint = str(entry.get("role_hint") or "unknown").strip()
            if not descriptors:
                descriptors = [role_hint if role_hint != "unknown" else f"unknown_{idx}"]
            out.append(
                {
                    "local_ref": str(entry.get("local_ref") or f"unknown_{idx}").strip(),
                    "visual_descriptors": descriptors,
                    "role_hint": role_hint,
                    "confidence": self._clamp(entry.get("confidence", 0.5)),
                }
            )
        return out

    @staticmethod
    def _scrub(value: Any) -> str:
        s = str(value or "")
        return scrub_foreign_script(s) if has_foreign_script(s) else s.strip()

    @staticmethod
    def _scrub_list(raw: Any) -> list[str]:
        if not isinstance(raw, list):
            return []
        out: list[str] = []
        for entry in raw:
            if not isinstance(entry, str):
                continue
            text = entry.strip()
            if has_foreign_script(text):
                text = scrub_foreign_script(text, replacement="")
            if text:
                out.append(text)
        return out

    @staticmethod
    def _clamp(value: Any) -> float:
        try:
            return max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _placeholder(frame_index: int) -> Evidence:
        return Evidence(
            frame_index=frame_index,
            visual_event=EXTRACTION_FAILED_MARKER,
            extraction_failed=True,
        )
