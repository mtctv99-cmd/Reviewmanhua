"""Pool_V worker — processes frames sequentially, extracting visual evidence."""

from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Any, Callable

from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.models import (
    BatchLocalContext,
    Evidence,
    PermanentContext,
)
from app_backend.streaming_pipeline.pools.base import BasePoolWorker, PoolCallError, PoolPausedError
from app_backend.streaming_pipeline.validation.evidence import validate_evidence

logger = logging.getLogger(__name__)

# Marker stored in Evidence.visual_event when Pool_V fails to extract a frame
# after retries. Downstream pools (Summary, Writer) detect this marker and skip
# the frame so the placeholder does not leak into prompts or narrations.
EXTRACTION_FAILED_MARKER: str = "extraction_failed"

# System prompt instructing the AI to extract structured evidence from a frame image.
_VISION_SYSTEM_PROMPT = """\
You are a visual analysis assistant for a manhwa/webtoon narration pipeline.
Analyze the provided frame image and extract structured evidence.

=== VIETNAMESE OUTPUT LOCK ===
- Tất cả field hiển thị cho người dùng phải là TIẾNG VIỆT CÓ DẤU 100%.
- Nếu ảnh có chữ Trung/Hán/Nhật/Hàn, hãy ĐỌC NGHĨA và DỊCH sang tiếng Việt tự nhiên.
- KHÔNG trả về ký tự Hán/CJK trong visual_event, scene, ocr_blocks, ocr_typed[].text.
- Tên nhân vật nếu chưa có tên Việt/Latin chắc chắn thì để name rỗng và dùng fallback_label/mô tả.

=== CHARACTER CROP LOCK ===
- Khi xác định nhân vật, ưu tiên vùng mặt + tóc + vai/ngực trên.
- Không gom nhân vật bên cạnh, không lấy tay/chân riêng, không dùng bóng thoại làm crop reference.

=== VISUAL NAME TAG LOCK ===
- Nếu panel có bảng tên, thẻ tên đọc được, khung giới thiệu nhân vật, ô chữ đứng/nằm sát nhân vật...
  → coi đó là bằng chứng đặt tên ưu tiên cao nhất.
- Nếu bảng tên là chữ Hán/CJK mà đọc được, hãy đổi sang Hán-Việt/tiếng Việt.
- Nhiều bảng tên → map từng tên vào đúng người gần nhất.
- Kể cả khi chưa nói chuyện, vẫn giữ người đó trong characters_visible.

You will receive:
- The frame image
- The current character registry (known characters with visual descriptors)
- The last visual event from the previous frame
- The current running scene description

Your task is to extract the following from the image and respond with ONLY a JSON object:

{
  "frame_index": <integer>,
  "visual_event": <string, mô tả hành động chính, tiếng Việt, 1 câu>,
  "ocr_blocks": <array of strings, all visible text>,
  "ocr_typed": <array of {"text": string, "type": "dialogue"|"narration"|"system"|"inner_thought"|"sound_effect"|"irrelevant", "speaker_id": string | ""}>,
  "characters_visible": <array of strings, character IDs from registry>,
  "unmatched_candidates": <array of {"local_ref": string, "visual_descriptors": array of strings, "role_hint": string, "confidence": float 0.0..1.0} for visible people NOT in registry>,
  "scene": <string, bối cảnh>,
  "importance_score": <float 0.0..1.0>,
  "emotion": <string, cảm xúc chủ đạo: "rage"|"fear"|"despair"|"calm"|"shock"|"determination"|"tension"|"mockery"|"triumph"|"sorrow"|"neutral">,
  "camera_focus": <string, góc nhìn: "close_up_face"|"close_up_hand"|"medium_shot"|"wide_shot"|"action_zoom"|"detail">,
  "scene_tension": <float 0.0..1.0, mức căng thẳng của khung hình>,
  "transition_type": <string, kiểu chuyển cảnh: "continuous"|"reveal"|"location_shift"|"time_jump"|"dramatic_cut"|"match_cut"|"none">,
  "continuity_type": <string, mối liên kết với frame trước: "none"|"direct_reaction"|"speaker_switch"|"focus_switch"|"consequence"|"atmosphere_shift"|"thought_followup">,
  "continuity_line": <string, cụm mở gợi ý 3-8 từ tiếng Việt (vd "Vừa nghe tới đây,", "Sau lời ấy,", "Đúng lúc ấy,") hoặc rỗng nếu continuity_type="none">
}

=== CONTINUITY DETECTION ===
- continuity_type: xác định mối liên kết giữa frame này và frame trước.
  - "direct_reaction": nhân vật phản ứng trực tiếp với sự kiện frame trước.
  - "speaker_switch": người nói/nhân vật trung tâm đã chuyển.
  - "focus_switch": góc nhìn chuyển sang nhân vật/nhóm khác.
  - "consequence": hậu quả trực tiếp của hành động frame trước.
  - "atmosphere_shift": thay đổi bầu không khí (trời tối, chuyển cảnh).
  - "thought_followup": tiếp nối dòng suy nghĩ của nhân vật.
  - "none": không có liên kết đặc biệt — frame mở cảnh mới hoặc đứng độc lập.
- continuity_line: nếu continuity_type ≠ "none", đề xuất 1 cụm mở ngắn (3-8 từ) phù hợp.
  Để rỗng nếu Pool_W tự chọn opener thoải mái.

OCR typing rules — classify each text block by visual cues, not just by content:
- "dialogue": speech inside a regular speech bubble (rounded outline, tail pointing to speaker). Set speaker_id to the registry ID of the speaker if you can match the bubble's tail; otherwise leave it empty.
- "narration": caption / NARRATION BOX. CRITICAL — this is the author's third-person voice telling the story, NOT a character speaking. Visual signature: a RECTANGULAR / square panel (sharp 90° corners, NOT rounded), usually with a solid background that contrasts with the artwork (white-on-black, yellow paper, parchment, beige strip). It has NO tail pointing at a character. Often sits at the TOP-LEFT, TOP-RIGHT, or BOTTOM corner of the panel. Content reads like prose — past tense, world-building, time markers ("Sau 3 năm…", "Đêm đó…", "Lúc này hắn đã trở thành…"), name reveals ("Đây cũng là lý do người đời gọi hắn là 'Bất Tử Vương'"), or dramatic recap. When in doubt between dialogue vs narration: if the box is rectangular AND has no tail AND reads like a narrator's voice, it is narration. speaker_id stays empty.
- "system": status popups, level-up windows, quest logs, system messages, HUD elements. Usually framed in a tech/UI border. speaker_id stays empty.
- "inner_thought": thought bubbles (cloud-shaped or dashed outline), monologue without an external speaker. speaker_id is the thinker's registry ID if known.
- "sound_effect": onomatopoeia drawn into the artwork (BANG, CRASH, woosh, vù vù, ầm). speaker_id stays empty.
- "irrelevant": shop signs, billboards, posters that are decoration only. speaker_id stays empty.

NARRATION DETECTION — extra heuristics (apply BEFORE falling back to "dialogue"):
- A standalone rectangular box with NO tail and NO character drawn next to it = "narration".
- Text that names the protagonist in third person ("hắn", "anh ấy", "Khương Thái Hằng đã…") = "narration".
- Text that introduces a setting/time ("Tại tổng bộ Griffin", "6 tháng sau", "Năm 2087") = "narration".
- A long block (≥ 12 từ) sitting in a flat-edge box with no bubble shape = almost always "narration".
- When tagging "narration", preserve the EXACT original wording in the ``text`` field (only translate if foreign-script). Do NOT paraphrase. The Writer pool uses this verbatim.

Other rules:
- For characters_visible, ONLY use character IDs that exist in the provided character registry.
- If you see a character not in the registry, do NOT add them to characters_visible. Add them to unmatched_candidates with a stable local_ref (e.g. "unknown_1"), clear visual_descriptors, role_hint ("possible_protagonist", "enemy", "bystander", "unknown"), and confidence.
- If an unknown person appears repeatedly or dominates the panel, include them in unmatched_candidates even when unsure. Pool_S cannot create or match characters without this field.
- ocr_blocks should remain the raw, unclassified list of every readable text block (dialogue, sound effects, signs — everything). ocr_typed adds the classification on top.
- visual_event should be a single concise sentence describing what is happening.
- scene should describe the physical setting/environment.
- LANGUAGE: respond in Vietnamese for visual_event and scene. For any character name appearing in visual_event/scene/dialogue/inner_thought, ALWAYS use the latinized ``display_name`` from the registry — NEVER copy raw Han/Hangul/Kana characters from the panel. If a character has no registry entry yet (registry empty or unmatched), describe them ONLY by visual descriptor in Vietnamese (e.g. "kẻ áo đen", "người tóc bạc", "người đeo mặt nạ", "thiếu niên áo trắng") — do NOT fall back to the raw foreign script even if the panel shows it. Hạn chế từ "gã" trong evidence vì Writer dễ gọi sai nhân vật; ưu tiên "thanh niên", "người đàn ông", "kẻ áo đen" hoặc mô tả ngoại hình cụ thể.
- Translate any Vietnamese-readable OCR (dialogue/narration/system/inner_thought) into Vietnamese for the ``text`` field. Keep ``sound_effect`` text as-is (BANG, vù vù...).

importance_score rubric (downstream uses this to decide which frame becomes the narration anchor for a scene):
- 0.0–0.2: pure transition (camera pan, sky, blank panel, duplicate pose)
- 0.3–0.4: routine action (walking, generic background, no new info)
- 0.5: default / unsure
- 0.6–0.7: meaningful beat (reaction shot, dialogue start, scene transition entry)
- 0.8–0.9: reveal, big visual event, character entrance, emotional pivot
- 1.0: peak moment (the climactic shot that defines the scene)
Be honest — over-scoring breaks the storytelling pacing downstream.

- Respond with ONLY the JSON object, no additional text.
"""


class VisionPoolWorker(BasePoolWorker):
    """Processes frames sequentially within a batch, extracting visual evidence.

    Each frame is sent as a single image + context to the Copilot client.
    On failure after retry, a placeholder Evidence with visual_event="extraction_failed"
    is recorded so the batch can continue.
    """

    def __init__(
        self,
        copilot_client: Any,
        event_hub: EventHub,
        pool_name: str = "pool_v",
    ) -> None:
        super().__init__(copilot_client, event_hub, pool_name)

    async def process_batch(
        self,
        frames: list[dict],
        permanent_ctx: PermanentContext,
        batch_local_ctx: BatchLocalContext,
        cancel_check: Callable[[], bool] | None = None,
    ) -> BatchLocalContext:
        """Process all frames in a batch sequentially.

        Args:
            frames: List of frame dicts, each with "path" (image file path)
                and "index" (frame number).
            permanent_ctx: Current permanent context (read-only for this pool).
            batch_local_ctx: Batch-local context to append evidence to.
            cancel_check: Async or sync callable returning True if cancelled.

        Returns:
            The updated batch_local_ctx with all evidence appended.
        """
        for frame in frames:
            # Check for cancellation between frames
            if cancel_check is not None:
                cancelled = cancel_check()
                if cancelled:
                    logger.info(
                        "pool.%s.cancelled after %d frames",
                        self._pool_name,
                        len(batch_local_ctx.evidence_buffer),
                    )
                    break

            evidence = await self._process_frame(frame, permanent_ctx, batch_local_ctx)
            batch_local_ctx.append_evidence(evidence)

            # Check for unmatched characters and add to buffer
            self._check_unmatched_characters(evidence, permanent_ctx, batch_local_ctx, frame)

        return batch_local_ctx

    async def _process_frame(
        self,
        frame: dict,
        permanent_ctx: PermanentContext,
        batch_local_ctx: BatchLocalContext,
    ) -> Evidence:
        """Process a single frame: send image + context, validate response.

        Args:
            frame: Dict with "path" (image file path) and "index" (frame number).
            permanent_ctx: Current permanent context for character registry.
            batch_local_ctx: Current batch context for last_visual_event and running_scene.

        Returns:
            Validated Evidence object, or placeholder on failure.
        """
        frame_index = frame.get("index", 0)

        messages = self._build_messages(frame, permanent_ctx, batch_local_ctx)

        try:
            validated_evidence, was_retried = await self._call_with_retry(
                messages,
                lambda response: self._validate_with_frame_index(response, frame_index),
                max_retries=1,
            )

            if was_retried:
                logger.info(
                    "pool.%s.frame_%d.succeeded_on_retry",
                    self._pool_name,
                    frame_index,
                )

            return validated_evidence

        except PoolPausedError:
            raise
        except PoolCallError as exc:
            logger.warning(
                "pool.%s.frame_%d.extraction_failed error=%s",
                self._pool_name,
                frame_index,
                str(exc),
            )
            # Return placeholder evidence on failure
            return Evidence(
                frame_index=frame_index,
                visual_event=EXTRACTION_FAILED_MARKER,
                ocr_blocks=[],
                characters_visible=[],
                scene="",
            )

    def _validate_with_frame_index(self, response: Any, frame_index: int) -> Evidence | None:
        """Validate response and inject frame_index if missing.

        The AI may or may not include frame_index in its response.
        We ensure it's set correctly regardless.
        """
        if not isinstance(response, dict):
            return None

        # Inject the correct frame_index
        response["frame_index"] = frame_index

        return validate_evidence(response)

    def _build_messages(
        self,
        frame: dict,
        permanent_ctx: PermanentContext,
        batch_local_ctx: BatchLocalContext,
    ) -> list[dict]:
        """Build the message list for a single frame Copilot call.

        Includes: system prompt, context (registry, last event, scene), and the image.
        Image is sent as a multimodal content array (``image_url`` part)
        — the Copilot engine attaches data: URLs / file paths declared this
        way as real file uploads. Plain ``[IMAGE: ...]`` strings would just
        appear as text in the prompt and the model never sees the image.
        """
        frame_index = frame.get("index", 0)
        # Frame dicts coming from ProjectService.list_frames() use ``image`` as
        # the canonical key for the on-disk path. Older mocks/tests sometimes
        # populate ``path`` instead, so fall back to that for compatibility.
        # Without this fallback the runtime pipeline silently sent text-only
        # messages and Copilot replied "No image provided." for every frame.
        frame_path = frame.get("image") or frame.get("path") or ""

        # Build context information for the AI
        registry_info = self._format_character_registry(permanent_ctx)
        context_block = (
            f"Frame index: {frame_index}\n"
            f"Character Registry:\n{registry_info}\n"
            f"Last Visual Event: {batch_local_ctx.last_visual_event or '(none — first frame)'}\n"
            f"Running Scene: {batch_local_ctx.running_scene or '(none — first frame)'}"
        )

        image_url = self._build_image_url(frame_path)
        user_content: list[dict] = [{"type": "text", "text": context_block}]
        if image_url:
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": image_url},
                }
            )

        return [
            {"role": "system", "content": _VISION_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

    def _format_character_registry(self, permanent_ctx: PermanentContext) -> str:
        """Format the character registry as a readable string for the AI."""
        if not permanent_ctx.character_registry:
            return "(empty — no characters registered yet)"

        lines = []
        for char_id, entry in permanent_ctx.character_registry.items():
            descriptors = (
                ", ".join(entry.visual_descriptors) if entry.visual_descriptors else "none"
            )
            relationship_bits: list[str] = []
            for key in ("role", "aliases", "relationship_notes"):
                value = (entry.relationships or {}).get(key)
                if value:
                    relationship_bits.append(f"{key}: {value}")
            relationships = " | " + " | ".join(relationship_bits) if relationship_bits else ""
            lines.append(
                f"- {char_id}: {entry.display_name} | "
                f"descriptors: [{descriptors}] | "
                f"usage_rule: {entry.usage_rule} | "
                f"lock: {entry.character_reference_lock or '(none)'}"
                f"{relationships}"
            )
        return "\n".join(lines)

    def _build_image_url(self, frame_path: str) -> str | None:
        """Build a data URL or file path the Copilot engine can attach.

        Returns ``None`` when the frame has no usable image so the caller
        can fall back to a text-only message instead of sending a broken
        ``image_url`` part. The Copilot engine accepts ``data:`` URLs,
        ``file://`` URLs, raw paths, and ``http(s)://`` URLs — we prefer
        an inline base64 data URL so the upload works regardless of where
        the project files live.
        """
        if not frame_path:
            return None

        path = Path(frame_path)
        if path.exists() and path.is_file():
            try:
                image_data = path.read_bytes()
                encoded = base64.b64encode(image_data).decode("utf-8")
                suffix = path.suffix.lower().lstrip(".")
                mime_type = {
                    "png": "image/png",
                    "jpg": "image/jpeg",
                    "jpeg": "image/jpeg",
                    "webp": "image/webp",
                    "gif": "image/gif",
                }.get(suffix, "image/png")
                return f"data:{mime_type};base64,{encoded}"
            except (OSError, IOError) as exc:
                logger.warning(
                    "pool.%s.image_read_failed path=%s error=%s",
                    self._pool_name,
                    frame_path,
                    str(exc),
                )

        # Fallback: let the engine read the path directly.
        return frame_path

    def _check_unmatched_characters(
        self,
        evidence: Evidence,
        permanent_ctx: PermanentContext,
        batch_local_ctx: BatchLocalContext,
        frame: dict,
    ) -> None:
        """Check if the AI response mentions characters not in the registry.

        Since the AI is instructed to only use known character IDs in
        characters_visible, unmatched characters are detected by checking
        if any returned IDs don't exist in the registry.
        """
        if evidence.visual_event == "extraction_failed":
            return

        for candidate in getattr(evidence, "unmatched_candidates", []) or []:
            if not isinstance(candidate, dict):
                continue
            descriptors = candidate.get("visual_descriptors") or []
            if descriptors:
                batch_local_ctx.unmatched_chars_buffer.append(
                    {
                        "local_ref": candidate.get("local_ref") or "unknown",
                        "visual_descriptors": list(descriptors)[:5],
                        "role_hint": candidate.get("role_hint") or "unknown",
                        "confidence": candidate.get("confidence", 0.5),
                        "frame_index": frame.get("index", 0),
                    }
                )

        registry_ids = set(permanent_ctx.character_registry.keys())

        for char_id in evidence.characters_visible:
            if char_id not in registry_ids:
                # This character ID was returned but doesn't exist in registry
                batch_local_ctx.unmatched_chars_buffer.append(
                    {
                        "visual_descriptors": [char_id],
                        "frame_index": frame.get("index", 0),
                    }
                )
                logger.info(
                    "pool.%s.unmatched_character char_id=%s frame=%d",
                    self._pool_name,
                    char_id,
                    frame.get("index", 0),
                )
