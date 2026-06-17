"""Context Builder (Trạm 2) — Scene & State Manager.

Consumes VisionOutput from vision stream, groups frames into scenes
(every ~10 frames or on scene boundary), builds SceneContext with
summary + energy curve, and manages Character Bible updates.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from app_backend.narration.ai.call_profile import CallProfile
from app_backend.narration.ai.chat_port import ChatMessage
from app_backend.narration.ai.router import ChatRouter
from app_backend.narration.chapter_context import ChapterContext
from app_backend.narration.character_bible import CharacterBible
from app_backend.narration.models import Scene, SceneContext, VisionOutput
from app_backend.narration.text_utils import has_foreign_script, parse_json_object, scrub_foreign_script

logger = logging.getLogger("MKStudio.Narration.ContextBuilder")

_MAX_SCENE_FRAMES = 10
_MIN_SCENE_FRAMES = 3

_SCENE_SUMMARY_PROMPT = """\
Bạn là biên kịch tóm tắt manhwa. Nhận phân tích vision của 1 cảnh
(khoảng {frame_count} frame liên tiếp). Tóm tắt thành 2-3 câu tiếng Việt,
bao gồm:
1. Diễn biến chính
2. Nhân vật nào đang làm gì, cảm xúc/tình trạng hiện tại
3. Không khí/cảm xúm chung của cảnh

Đầu vào: danh sách phân tích từng frame (visual_event + emotion + characters)
Đầu ra: 2-3 câu tiếng Việt, tối đa 200 từ.

Ví dụ:
- "Mục Từ Vân bị Lâm Huyền Bá dồn vào chân tường. Hắn nhặt thanh kiếm gãy, tia máu chảy dài trên má. Cả hai đều kiệt sức, không khí căng như dây đàn."
- "Đám hộ vệ mở đường, một luồng kiếm khí xé toạc không gian. Trận chiến bùng nổ! Bên ngoài, Giang Thái Hằng siết chặt cán cung, mắt lạnh lùng quan sát."

Chỉ trả đoạn văn, không giải thích thêm.
"""


class ContextBuilder:
    """Build scene-level context from vision stream output."""

    def __init__(
        self,
        character_bible: CharacterBible,
        router: ChatRouter | None = None,
        profile: CallProfile | None = None,
        chapter_context: ChapterContext | None = None,
    ):
        self._bible = character_bible
        self._router = router
        self._profile = profile
        self._chapter_context = chapter_context
        self._scene_buffer: list[VisionOutput] = []
        self._scene_counter = 0
        self._all_evidence: list[VisionOutput] = []

    @property
    def all_evidence(self) -> list[VisionOutput]:
        return self._all_evidence

    async def consume(
        self,
        input_queue: asyncio.Queue,
        scene_queue: asyncio.Queue,
        *,
        cancel_check=None,
    ):
        """Consume VisionOutput from input queue, produce SceneContext to scene_queue.

        Groups frames into scenes (every ~10 frames or scene boundary),
        updates Character Bible, pushes SceneContext per scene.
        """
        while True:
            output: VisionOutput | None = await input_queue.get()
            if output is None:
                if self._scene_buffer:
                    ctx = await self._flush_scene()
                    await scene_queue.put(ctx)
                await scene_queue.put(None)
                break

            if cancel_check and cancel_check():
                if self._scene_buffer:
                    ctx = await self._flush_scene()
                    await scene_queue.put(ctx)
                await scene_queue.put(None)
                break

            self._all_evidence.append(output)
            self._update_bible(output)
            self._scene_buffer.append(output)

            is_boundary = self._detect_scene_boundary(output)

            should_flush = (
                len(self._scene_buffer) >= _MAX_SCENE_FRAMES
                or is_boundary
            )

            if should_flush:
                # Scene boundary detected — flush even if below min (just split naturally)
                if len(self._scene_buffer) >= _MIN_SCENE_FRAMES or is_boundary:
                    ctx = await self._flush_scene()
                    await scene_queue.put(ctx)

    def _update_bible(self, output: VisionOutput) -> None:
        """Update Character Bible from vision output."""
        ocr_texts = [
            te.get("text", "")
            for te in output.text_elements
            if te.get("type") in ("dialogue", "narration", "system")
        ]

        # Try unlock từ OCR
        unlocked = self._bible.try_unlock_from_ocr(ocr_texts, output.frame_index)
        if unlocked:
            logger.info("Unlocked characters via OCR: %s", unlocked)

        # Xử lý characters từ vision output
        for char_data in output.characters:
            char_id = char_data.get("id", "")
            if not char_id:
                continue

            entry = self._bible.get(char_id)
            if entry:
                self._bible.update_seen(char_id, output.frame_index)
                continue

            # Normalize ID thành tên đẹp
            display_name = char_id.replace("_", " ").title()
            reasoning = char_data.get("reasoning", "")
            is_name = ("ocr" in reasoning.lower() or "tên" in reasoning.lower()
                       or char_data.get("confidence", 0) > 0.85)

            if char_id.startswith("CHAR"):
                self._bible.add_character(char_id, char_id, role=char_data.get("role", ""))
            elif is_name or "_" not in char_id:
                # Đây là tên thật (vd: "Jiang_Taiheng", "Arthur") — đăng ký + unlock
                self._bible.add_character(char_id, display_name, role=char_data.get("role", ""))
                self._bible.unlock_name(char_id, output.frame_index)
            else:
                # ID dạng mô tả (vd: "thanh_nien_ao_xanh")
                desc = char_data.get("visual_descriptors", [])
                if not isinstance(desc, list) or not desc:
                    desc = [char_id]
                self._bible.add_character(char_id, display_name[:40], visual_descriptors=desc[:3])

        # Tự động đăng ký tên nhân vật từ OCR
        for te in output.text_elements:
            text = te.get("text", "").strip()
            ttype = te.get("type", "")
            sid = te.get("speaker_id", "").strip()
            sref = te.get("speaker_ref", "").strip()

            if sid and not self._bible.get(sid):
                name = sid.replace("_", " ").title()
                self._bible.add_character(sid, name)
                self._bible.unlock_name(sid, output.frame_index)
                logger.info("Auto-registered from speaker_id: %s", sid)

            if sref and sref not in ("", "?"):
                common_refs = {"thanh niên", "cậu ta", "ông ta", "cô gái", "hắn", "gã",
                              "lão", "cô ta", "bà ta", "thiếu nữ", "ông lão", "bà lão",
                              "người đàn ông", "người phụ nữ", "đám đông", "đám người"}
                if sref.lower() not in common_refs and not self._bible.get_by_name(sref):
                    cid = sref.lower().replace(" ", "_")
                    if not self._bible.get(cid):
                        self._bible.add_character(cid, sref)
                        self._bible.unlock_name(cid, output.frame_index)
                        logger.info("Auto-registered from speaker_ref: %s", sref)

        # Quét OCR text để tìm tên riêng (capitalized words, tên Latin)
        import re as _re
        for te in output.text_elements:
            text = te.get("text", "").strip()
            if not text:
                continue
            # Tìm các từ viết hoa đầu câu dài >2 ký tự (tên người)
            candidates = _re.findall(r'\b[A-Z][a-zà-ỹ]{2,}(?:\s+[A-Z][a-zà-ỹ]{2,})?\b', text)
            for cand in candidates:
                cand = cand.strip()
                if len(cand) < 3:
                    continue
                # Bỏ từ common
                common_words = {"Của", "Và", "Là", "Các", "Những", "Một", "Khi", "Với", "Sau", "Trước", "Giữa", "Trong"}
                if cand in common_words:
                    continue
                cid = cand.lower().replace(" ", "_")
                if not self._bible.get(cid) and not self._bible.get_by_name(cand):
                    self._bible.add_character(cid, cand)
                    self._bible.unlock_name(cid, output.frame_index)
                    logger.info("Auto-registered name from OCR text: %s", cand)

    def _detect_scene_boundary(self, output: VisionOutput) -> bool:
        """Check if this frame signals a scene change."""
        if output.continuity_type in ("focus_switch",):
            return True
        if not self._scene_buffer:
            return False
        prev = self._scene_buffer[-1]
        if prev.continuity_type == "focus_switch":
            return True
        return False

    async def _flush_scene(self) -> SceneContext:
        """Flush current buffer into a SceneContext."""
        self._scene_counter += 1
        scene_id = f"scene_{self._scene_counter:03d}"
        frames = [v.frame_index for v in self._scene_buffer]
        energy = [v.importance_score for v in self._scene_buffer]
        avg_energy = sum(energy) / len(energy) if energy else 0.5
        is_end = len(self._scene_buffer) >= _MAX_SCENE_FRAMES
        last = self._scene_buffer[-1]
        boundary_type = (
            "transition" if last.continuity_type == "focus_switch" else "continuous"
        )

        raw_lines = "\n".join(
            f"F{v.frame_index}: {v.visual_event} [{v.emotion}] (tension={v.scene_tension:.1f})"
            for v in self._scene_buffer
        )

        # Strip CJK from fallback summary
        clean_summary = raw_lines[:300]
        if has_foreign_script(clean_summary):
            clean_summary = scrub_foreign_script(clean_summary, replacement="")

        ctx = SceneContext(
            scene_id=scene_id,
            frame_indices=frames,
            vision_outputs=list(self._scene_buffer),
            summary=clean_summary,
            energy_curve=energy,
            boundary_type=boundary_type,
            is_scene_end=is_end or boundary_type == "hard_cut",
        )

        if self._router and self._profile:
            summary = await self._summarize_scene(raw_lines)
            if summary:
                ctx.summary = summary

        self._scene_buffer = []

        if self._chapter_context:
            self._chapter_context.update_from_scene(ctx)

        return ctx

    async def _summarize_scene(self, raw_lines: str) -> str:
        """LLM-based scene summary."""
        try:
            lines = raw_lines.split("\n")
            prompt = _SCENE_SUMMARY_PROMPT.format(frame_count=len(lines))
            user = f"=== PHÂN TÍCH FRAME ===\n{raw_lines}"
            messages = [
                ChatMessage(role="system", text=prompt),
                ChatMessage(role="user", text=user),
            ]
            result = await asyncio.to_thread(
                self._router.complete, messages, profile=self._profile
            )
            summary = (result.text or "").strip()
            if summary:
                return summary
        except Exception as exc:
            logger.warning("scene summary failed for scene: %s", exc)
        return raw_lines[:200]

    def build_scene_summary_only(
        self, outputs: list[VisionOutput]
    ) -> SceneContext:
        """Build a SceneContext without LLM — rule-based merge."""
        if not outputs:
            return SceneContext()
        frames = [v.frame_index for v in outputs]
        energy = [v.importance_score for v in outputs]
        events = [v.visual_event for v in outputs if v.visual_event]
        summary = ". ".join(events[-5:]) if events else ""
        return SceneContext(
            scene_id=f"scene_auto",
            frame_indices=frames,
            summary=summary[:300],
            energy_curve=energy,
        )
