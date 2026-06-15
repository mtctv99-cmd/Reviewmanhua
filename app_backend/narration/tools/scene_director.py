"""SceneDirectorTool — AI per-scene Director (Narrative Brain) layer.

Nhận Brain + Scene + Evidence của toàn scene, trả về chỉ đạo sản xuất chi tiết cho từng frame.
Chạy 1 LLM call duy nhất cho toàn bộ phân cảnh.
"""

from __future__ import annotations

import json
import logging

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.models import CharLocks, DirectorPlan, Evidence, Scene
from app_backend.narration.text_utils import parse_json_object

logger = logging.getLogger("MKStudio.Narration.SceneDirector")

_DIRECTOR_SYSTEM_PROMPT = """\
Bạn là Đạo diễn Phân cảnh (Scene Director) kiêm Bộ não Cốt truyện (Narrative Brain) cho kênh YouTube manhwa review.
Nhiệm vụ của bạn là nhận thông tin của toàn bộ phân cảnh (Scene) gồm mô tả từ Vision và các khung chữ OCR đọc được từ hình ảnh, kết hợp với cốt truyện tổng thể (Brain).
Sau đó, bạn phải đưa ra chỉ đạo sản xuất (DirectorPlan) chi tiết cho từng frame để biên kịch (Writer) viết tiếp, nhằm đảm bảo:
1. Nhịp phim (Pacing) đúng ý đồ (tension cao thì dồn dập, tension thấp thì lắng đọng).
2. OCR thoại/system được giữ NGUYÊN VĂN 100% khi đi vào lời dẫn, tránh bị Writer tự ý dịch lại hoặc tóm tắt mất ý.
3. Không bị lặp ý hay đi sai mạch logic.

BẠN KHÔNG ĐƯỢC VIẾT NARRATION HOÀN CHỈNH.
Bạn chỉ đưa ra chỉ đạo dạng từ khóa/ý chính cực ngắn.

QUY TẮC PHÒNG CHỐNG SPOIL TÊN (Quan trọng):
- Ở mỗi frame, bạn sẽ được cung cấp Allowed Names (Tên được gọi) và Forbidden Names (Tên cấm gọi).
- TUYỆT ĐỐI không sử dụng tên thật của nhân vật nằm trong Forbidden Names để chỉ đạo trong field 'beat' và 'must_mention'. Nếu nhân vật bị cấm gọi tên, bạn PHẢI dùng các danh xưng trung lập mô tả ngoại hình/vị trí (ví dụ: "thanh niên áo trắng", "ông lão", "người đàn ông") giống như trong speaker_ref.
- Việc này để đảm bảo câu chuyện diễn ra bất ngờ và không bị Writer vô ý spoil tên nhân vật trước khi họ tự giới thiệu.

HƯỚNG DẪN ĐỊNH HƯỚNG NHỊP PHIM (story_function & writer_intent):
- buildup: Khi tension đang tăng nhẹ, chuẩn bị có biến. (Writer intent: câu dồn nén, tập trung hành động chuẩn bị. TTS: câu 40-80 ký tự, nhịp vừa phải).
- climax: Khoảnh khắc đòn quyết định hoặc câu thoại bùng nổ của nhân vật. (Writer intent: dồn dập, giữ nguyên thoại trong dấu nháy đôi. TTS: 3-5 câu ngắn 20-60 ký tự, xen dialogue → reaction).
- impact: Khoảnh khắc nổ ra của ma pháp/vũ khí, nổ ầm ầm. (Writer intent: mô tả âm thanh, chấn động dữ dội, câu ngắn. TTS: câu 15-40 ký tự, dồn nhịp, sound effect paraphrase).
- aftermath: Khói bụi tan dần, kết quả chiến trường. (Writer intent: lắng lại, câu kể chậm, tả biểu cảm. TTS: 1-2 câu 40-80 ký tự, chậm rãi).
- dialogue: Trao đổi thoại giữa các nhân vật. (Writer intent: tách rõ nhịp nói từng người, giữ nguyên câu thoại trong dấu nháy. TTS: mỗi speaker 1 câu riêng, có tên/đại từ rõ).
- setup / transition: Mở cảnh hoặc chuyển cảnh. (Writer intent: câu kể mượt dẫn mạch, không tả tranh lan man. TTS: connector ngắn 3-6 từ, câu 40-80 ký tự).

YÊU CẦU OUTPUT FORMAT:
Chỉ trả về JSON một dòng duy nhất theo schema:
{"frame_plans": [{"frame_index": int, "story_function": str, "beat": str, "must_mention": [str], "must_keep_ocr": [str], "avoid": [str], "writer_intent": str}]}

=== VÍ DỤ MẪU (THAM CHIẾU) ===

# Ví dụ 1 — Scene có dialogue đối chất căng thẳng
INPUT:
  Scene: purpose=dialogue_exchange | tempo=high | core_message: Lão trùm giễu cợt võ công của Aster nhưng Aster rút kiếm phản công.
  Frame 1: visual='Lão trùm ngồi trên ngai cười ngạo nghễ, Aster đứng rút kiếm gãy' | AllowedNames=['Aster'] | ForbiddenNames=['Roderick'] | OCR=['[dialogue]: Kiếm gãy thế kia cũng đòi đấu với ta?']
  Frame 2: visual='Aster xé gió lao lên, ánh mắt đầy sát khí' | AllowedNames=['Aster'] | ForbiddenNames=['Roderick'] | OCR=['[dialogue]: Đủ để lấy đầu ngươi.']
OUTPUT:
{"frame_plans": [
  {"frame_index": 1, "story_function": "buildup", "beat": "Lão trùm chế nhạo thanh kiếm gãy", "must_mention": ["lão trùm", "Aster"], "must_keep_ocr": ["Kiếm gãy thế kia cũng đòi đấu với ta?"], "avoid": ["Roderick"], "writer_intent": "câu dẫn kể về vẻ ngạo nghễ của lão trùm rồi dẫn thoại trích quote"},
  {"frame_index": 2, "story_function": "climax", "beat": "Aster phản công chém tới tấp", "must_mention": ["Aster"], "must_keep_ocr": ["Đủ để lấy đầu ngươi."], "avoid": ["Roderick"], "writer_intent": "dồn nhịp kể về đòn tấn công xé gió và lời đáp lạnh lùng"}
]}

# Ví dụ 2 — Scene có system notification trong game
INPUT:
  Scene: purpose=impact | tempo=high | core_message: Boss SSS xuất hiện kèm theo cảnh báo hệ thống đếm ngược.
  Frame 3: visual='Boss khổng lồ phát sáng xanh bùng nổ, có chuông cảnh báo' | AllowedNames=[] | ForbiddenNames=[] | OCR=['[system]: CẢNH BÁO: Boss SSS xuất hiện.', '[sound_effect]: BENG']
OUTPUT:
{"frame_plans": [
  {"frame_index": 3, "story_function": "impact", "beat": "Boss SSS bùng nổ sức mạnh ma quái", "must_mention": ["Boss cấp SSS"], "must_keep_ocr": ["Boss SSS xuất hiện"], "avoid": [], "writer_intent": "mô tả tiếng chuông Beng rền rĩ và thông tin hệ thống cảnh báo boss"}
]}
"""


class SceneDirectorTool:
    def __init__(self, router: ChatRouter, profile: CallProfile) -> None:
        self._router = router
        self._profile = profile

    async def direct(
        self,
        scene: Scene,
        evidence_list: list[Evidence],
        *,
        char_locks_map: dict[int, CharLocks] | None = None,
        brain_block: str = "",
        recent_narrations: list[str] | None = None,
    ) -> dict[int, DirectorPlan]:
        """Tạo chỉ đạo cho từng frame trong Scene. Trả về dict map frame_index -> DirectorPlan."""
        if not evidence_list:
            return {}

        import asyncio

        # Xây dựng User Prompt
        parts: list[str] = []
        if brain_block:
            parts.append(brain_block)

        parts.append(
            f"=== SCENE HIỆN TẠI ===\n"
            f"scene_id={scene.scene_id} | purpose={scene.purpose} | tempo={scene.tempo}\n"
            f"core_message: {scene.core_message_vi or 'Không có'}"
        )

        parts.append("=== DIỄN BIẾN EVIDENCE & OCR TỪ CÁC FRAME ===")
        for ev in evidence_list:
            ev_parts = [f"  frame {ev.frame_index}:"]
            if ev.visual_event:
                ev_parts.append(f"visual='{ev.visual_event}'")
            if ev.emotion:
                ev_parts.append(f"emotion='{ev.emotion}'")
            ev_parts.append(f"tension={ev.scene_tension:.2f} | importance={ev.importance_score:.2f}")

            # Bơm naming policy để Director không spoil tên
            if char_locks_map and ev.frame_index in char_locks_map:
                cl = char_locks_map[ev.frame_index]
                if cl.allowed_names:
                    ev_parts.append(f"AllowedNames={cl.allowed_names}")
                if cl.forbidden_names:
                    ev_parts.append(f"ForbiddenNames={cl.forbidden_names}")
                if cl.speaker_ref:
                    ev_parts.append(f"speaker_ref='{cl.speaker_ref}'")

            # Đưa OCR vào để Director chỉ định keep
            ocr_texts = []
            for o in (ev.ocr_typed or []):
                if isinstance(o, dict) and o.get("text"):
                    ocr_texts.append(f"[{o.get('type')}]: {o.get('text')}")
            if ocr_texts:
                ev_parts.append(f"OCR={ocr_texts}")
            parts.append(" | ".join(ev_parts))

        if recent_narrations:
            parts.append("=== NARRATION CÁC FRAME VỪA KỂ ===")
            for n in recent_narrations[-3:]:
                parts.append(f"  • {n}")

        parts.append(
            "Hãy tạo list frame_plans cho các frame: "
            + ", ".join(str(ev.frame_index) for ev in evidence_list)
        )

        messages = [
            ChatMessage(role="system", text=_DIRECTOR_SYSTEM_PROMPT),
            ChatMessage(role="user", text="\n\n".join(parts)),
        ]

        plans: dict[int, DirectorPlan] = {}
        try:
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._profile
            )
            data = parse_json_object(result.text) or json.loads(result.text)
            plans_raw = data.get("frame_plans") or []
            for p in (plans_raw if isinstance(plans_raw, list) else []):
                idx = int(p.get("frame_index", 0))
                plans[idx] = DirectorPlan(
                    story_function=str(p.get("story_function") or "setup"),
                    beat=str(p.get("beat") or ""),
                    must_mention=list(p.get("must_mention") or []),
                    must_keep_ocr=list(p.get("must_keep_ocr") or []),
                    avoid=list(p.get("avoid") or []),
                    writer_intent=str(p.get("writer_intent") or ""),
                )
        except Exception as exc:
            logger.warning("scene_director.direct_failed -> fallback empty: %s", exc)

        # Đảm bảo fallback trống cho các frame thiếu
        for ev in evidence_list:
            if ev.frame_index not in plans:
                plans[ev.frame_index] = DirectorPlan(
                    story_function=scene.purpose,
                    beat=scene.core_message_vi or ev.visual_event,
                )

        return plans
