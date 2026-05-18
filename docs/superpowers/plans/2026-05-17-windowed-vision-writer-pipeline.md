# Windowed Vision Writer Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade Comic2Narrate batch Run so each 15-frame window completes vision first, builds rich story/character context, then writes each frame with that context while the next window can run vision in parallel.

**Architecture:** Keep the existing StoryAgentRuntime entrypoint and frame state model, but split frame processing into vision-only and writer-from-evidence phases. Add a small batch context builder that distills vision evidence into window/global story context, character memory, beat map, style constraints, and retry guidance. Remove deterministic writer fallback; invalid writer output retries and then marks `needs_review` without killing the rest of the batch unless provider is blocked.

**Tech Stack:** Python 3.11, FastAPI backend, existing StoryAgentRuntime mixins, pytest tests, Electron/React UI consumes existing job progress events.

---

## File Structure

- Modify `app_backend/services/story_agent/_frame.py`
  - Keep existing `process_single_frame` path for `run_frame` compatibility.
  - Add `run_vision_only(...)` to produce and persist evidence without writer.
  - Add `run_writer_from_evidence(...)` to write from precomputed evidence/context.
  - Remove fallback composition from writer path when writer returns empty.

- Create `app_backend/services/story_agent/_batch_context.py`
  - Pure helper functions/classes for window/global story context.
  - No AI calls in first implementation; deterministic distillation from evidence and frame states.

- Modify `app_backend/services/story_agent_runtime.py`
  - Add 15-frame window orchestration inside `run_batch`.
  - Add global context state load/save helpers.
  - Add overlap-ready structure: vision window N+1 can be launched while writer window N runs; first implementation may run this with a single background future guarded by provider safety.

- Modify `app_backend/services/story_agent/_vision.py`
  - Let vision receive rolling context.
  - Stop coercing unknown text type to `dialogue`; use `unknown` and low-confidence flags.

- Modify `app_backend/services/story_agent/_narration.py`
  - Add `batch_story_context`, `window_story_context`, `character_memory`, `next_beats`, `style_contract`, `overused_words`, and retry errors to writer payload.
  - Keep output schema compatible.

- Modify `app_backend/services/story_agent/_context_engine.py`
  - Include window/global context in context packet.
  - Keep existing frame-level rules.

- Tests:
  - Modify/create `tests/test_windowed_vision_writer_pipeline.py`
  - Modify `tests/test_comic_narrate_runtime.py`
  - Modify `tests/test_context_engine.py`
  - Modify `tests/test_story_agent_narration_postprocess.py` only if punctuation/style validator changes there.

---

### Task 1: Add deterministic batch context builder

**Files:**
- Create: `app_backend/services/story_agent/_batch_context.py`
- Test: `tests/test_windowed_vision_writer_pipeline.py`

- [ ] **Step 1: Write failing tests for window context from evidence**

Create `tests/test_windowed_vision_writer_pipeline.py` with:

```python
from app_backend.services.story_agent._batch_context import (
    DEFAULT_WINDOW_SIZE,
    build_window_story_context,
    update_global_story_context,
)


def test_build_window_story_context_extracts_reveals_characters_and_beats():
    evidence_by_frame = {
        4: {
            "key_event": "Danh xưng Bất Tử Vương được nêu ra.",
            "visual_event": "Màn đêm khép lại quanh danh xưng.",
            "ocr_blocks": [
                {
                    "block_id": "b1",
                    "type": "narration_box",
                    "translated_text": "đó là lý do người đời gọi hắn là Bất Tử Vương",
                    "importance": "high",
                    "confidence": 0.96,
                }
            ],
        },
        6: {
            "key_event": "Tên Khương Thái Hằng xuất hiện.",
            "visual_event": "Năng lượng xanh tụ nơi tay.",
            "ocr_blocks": [
                {
                    "block_id": "b1",
                    "type": "narration_box",
                    "translated_text": "Khương Thái Hằng",
                    "importance": "high",
                    "confidence": 0.98,
                }
            ],
        },
        13: {
            "key_event": "Phe truy sát lao lên vì tiền thưởng.",
            "visual_event": "Đám người cầm kiếm đồng loạt xông tới.",
            "ocr_blocks": [
                {
                    "block_id": "b1",
                    "type": "dialogue",
                    "translated_text": "Bắt được hắn sẽ nhận 5 tỷ tiền vàng!!",
                    "importance": "high",
                    "confidence": 0.94,
                }
            ],
        },
    }

    context = build_window_story_context(
        window_id="0-14",
        frame_indices=list(range(15)),
        evidence_by_frame=evidence_by_frame,
        previous_global_context={},
    )

    assert context["window_id"] == "0-14"
    assert context["frame_range"] == [0, 14]
    assert "Khương Thái Hằng" in context["arc_summary"]
    assert "Bất Tử Vương" in context["arc_summary"]
    assert context["main_characters"][0]["name"] == "Khương Thái Hằng"
    assert "Bất Tử Vương" in context["main_characters"][0]["aliases"]
    assert any(item["frame"] == 13 for item in context["beat_map"])
    assert "lạnh" in context["style_contract"]["avoid_words_if_overused"]


def test_update_global_story_context_carries_window_memory_forward():
    window_context = {
        "arc_summary": "Khương Thái Hằng bị truy sát tại Griffin.",
        "main_characters": [
            {
                "char_id": "main_1",
                "name": "Khương Thái Hằng",
                "aliases": ["Bất Tử Vương"],
                "allowed_refs": ["Khương Thái Hằng", "hắn"],
            }
        ],
        "open_threads": ["Khương Thái Hằng chuẩn bị phản công"],
        "style_contract": {"recent_openers": ["Ngay sau đó"]},
    }

    updated = update_global_story_context({}, window_context, last_completed_window="0-14")

    assert updated["last_completed_window"] == "0-14"
    assert "Khương Thái Hằng bị truy sát" in updated["chapter_summary_so_far"]
    assert updated["locked_characters"]["main_1"]["name"] == "Khương Thái Hằng"
    assert updated["open_threads"] == ["Khương Thái Hằng chuẩn bị phản công"]
    assert updated["style_memory"]["recent_openers"] == ["Ngay sau đó"]


def test_default_window_size_is_fifteen():
    assert DEFAULT_WINDOW_SIZE == 15
```

- [ ] **Step 2: Run tests to verify failure**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py -q
```

Expected: FAIL with `ModuleNotFoundError: No module named 'app_backend.services.story_agent._batch_context'`.

- [ ] **Step 3: Implement batch context builder**

Create `app_backend/services/story_agent/_batch_context.py`:

```python
from __future__ import annotations

from collections import Counter
from typing import Any

from app_backend.services.story_agent._text_utils import _safe_text

DEFAULT_WINDOW_SIZE = 15
_OVERUSED_STYLE_WORDS = ["lạnh", "sát ý", "thế cục", "khí"]
_CHARACTER_NAME_MARKERS = ["Khương Thái Hằng"]
_CHARACTER_ALIAS_MARKERS = ["Bất Tử Vương", "Kẻ Bất Hủ"]


def _block_text(block: dict[str, Any]) -> str:
    return _safe_text(
        block.get("translated_text")
        or block.get("content")
        or block.get("translated")
        or block.get("raw_text")
        or block.get("raw")
    )


def _important_blocks(evidence: dict[str, Any]) -> list[str]:
    blocks = evidence.get("ocr_blocks") if isinstance(evidence.get("ocr_blocks"), list) else []
    result: list[str] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        text = _block_text(block)
        if not text:
            continue
        importance = _safe_text(block.get("importance")).lower()
        confidence = 0.0
        try:
            confidence = float(block.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if importance == "high" or confidence >= 0.9:
            result.append(text)
    return result


def _extract_main_character(texts: list[str]) -> dict[str, Any] | None:
    joined = "\n".join(texts)
    name = next((item for item in _CHARACTER_NAME_MARKERS if item in joined), "")
    aliases = [item for item in _CHARACTER_ALIAS_MARKERS if item in joined]
    if not name and not aliases:
        return None
    return {
        "char_id": "main_1",
        "name": name or aliases[0],
        "aliases": aliases,
        "allowed_refs": [item for item in [name, "hắn"] if item],
        "forbidden_refs": ["người kia", "nhân vật", "nhân vật chính", "thanh niên lạ"],
        "traits": ["lạnh", "ngạo", "nguy hiểm"],
    }


def _build_beat_map(frame_indices: list[int], evidence_by_frame: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    beats: list[dict[str, Any]] = []
    for frame_index in frame_indices:
        evidence = evidence_by_frame.get(frame_index) or {}
        event = _safe_text(evidence.get("key_event") or evidence.get("visual_event"))
        important = _important_blocks(evidence)
        beat = event or (important[0] if important else "")
        if beat:
            beats.append({"frame": frame_index, "beat": beat[:220]})
    return beats[:30]


def _phrase_counts(texts: list[str]) -> Counter[str]:
    counter: Counter[str] = Counter()
    lowered = "\n".join(texts).lower()
    for word in _OVERUSED_STYLE_WORDS:
        counter[word] = lowered.count(word)
    return counter


def build_window_story_context(
    *,
    window_id: str,
    frame_indices: list[int],
    evidence_by_frame: dict[int, dict[str, Any]],
    previous_global_context: dict[str, Any] | None,
) -> dict[str, Any]:
    previous_global_context = previous_global_context if isinstance(previous_global_context, dict) else {}
    important_texts: list[str] = []
    events: list[str] = []
    for frame_index in frame_indices:
        evidence = evidence_by_frame.get(frame_index) or {}
        event = _safe_text(evidence.get("key_event") or evidence.get("visual_event"))
        if event:
            events.append(event)
        important_texts.extend(_important_blocks(evidence))

    all_texts = events + important_texts
    main_character = _extract_main_character(all_texts)
    previous_summary = _safe_text(previous_global_context.get("chapter_summary_so_far"))
    summary_parts = []
    if previous_summary:
        summary_parts.append(previous_summary)
    if main_character:
        summary_parts.append(
            f"{main_character['name']} xuất hiện với các danh xưng "
            f"{', '.join(main_character.get('aliases') or [])}."
        )
    summary_parts.extend(events[:5])
    arc_summary = " ".join(part for part in summary_parts if part).strip()

    frame_range = [min(frame_indices), max(frame_indices)] if frame_indices else [0, 0]
    phrase_counts = _phrase_counts(all_texts)
    avoid_words = [word for word in _OVERUSED_STYLE_WORDS if phrase_counts[word] >= 2]
    if not avoid_words:
        avoid_words = _OVERUSED_STYLE_WORDS[:]

    return {
        "window_id": window_id,
        "frame_range": frame_range,
        "arc_summary": arc_summary,
        "current_conflict": _safe_text(previous_global_context.get("current_conflict")),
        "main_characters": [main_character] if main_character else [],
        "relationship_map": previous_global_context.get("relationship_map", {}),
        "beat_map": _build_beat_map(frame_indices, evidence_by_frame),
        "tone_curve": ["dark_action", "drama", "build_up"],
        "important_ocr": important_texts[:30],
        "open_threads": previous_global_context.get("open_threads", [])[:8],
        "style_contract": {
            "voice": "manhua dark action, drama, kể video ngắn, có chút genz vừa phải",
            "sentence_shape": "một câu gọn, có nhịp nối, không văn báo cáo",
            "avoid_words_if_overused": avoid_words,
            "avoid_phrases": ["một giọng nói vang lên", "nhân vật chính", "trong khung hình"],
        },
    }


def update_global_story_context(
    previous_global_context: dict[str, Any] | None,
    window_context: dict[str, Any],
    *,
    last_completed_window: str,
) -> dict[str, Any]:
    previous_global_context = previous_global_context if isinstance(previous_global_context, dict) else {}
    locked_characters = dict(previous_global_context.get("locked_characters") or {})
    for character in window_context.get("main_characters") or []:
        if isinstance(character, dict) and _safe_text(character.get("char_id")):
            locked_characters[_safe_text(character.get("char_id"))] = character

    previous_summary = _safe_text(previous_global_context.get("chapter_summary_so_far"))
    window_summary = _safe_text(window_context.get("arc_summary"))
    chapter_summary = " ".join(item for item in [previous_summary, window_summary] if item).strip()

    return {
        "last_completed_window": last_completed_window,
        "chapter_summary_so_far": chapter_summary,
        "current_conflict": _safe_text(window_context.get("current_conflict")),
        "locked_characters": locked_characters,
        "relationship_map": window_context.get("relationship_map") or previous_global_context.get("relationship_map", {}),
        "open_threads": list(window_context.get("open_threads") or previous_global_context.get("open_threads", []))[:8],
        "style_memory": {
            "recent_openers": list(
                (window_context.get("style_contract") or {}).get("recent_openers")
                or (previous_global_context.get("style_memory") or {}).get("recent_openers")
                or []
            )[-10:],
            "overused_words": list(
                (window_context.get("style_contract") or {}).get("avoid_words_if_overused") or []
            ),
        },
    }
```

- [ ] **Step 4: Run tests to verify pass**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py -q
```

Expected: PASS for three tests.

---

### Task 2: Add vision-only frame phase

**Files:**
- Modify: `app_backend/services/story_agent/_frame.py`
- Test: `tests/test_windowed_vision_writer_pipeline.py`

- [ ] **Step 1: Write failing test for vision-only no writer call**

Append to `tests/test_windowed_vision_writer_pipeline.py`:

```python
from app_backend.services.story_agent._frame import FrameProcessor


class _VisionOnlyRuntime:
    PIPELINE_VERSION = "test"

    def __init__(self):
        self.marked = []
        self.writer_called = False
        self.project_manager = self
        self.logger = self

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def exception(self, *args, **kwargs):
        pass

    def _mark_frame_state(self, row_index, state):
        self.marked.append((row_index, state))

    def _progress_stage(self, *args, **kwargs):
        pass

    def _image_signature(self, image_path):
        return "sig"

    def _get_vision_cache(self, signature):
        return None

    def _set_vision_cache(self, signature, evidence):
        self.cached = evidence

    def _run_comic_ocr_vision(self, **kwargs):
        return {
            "visual_summary": "Khương Thái Hằng giơ tay gọi ma pháp.",
            "setting": "Tổng bộ Griffin",
            "mood": "căng thẳng",
            "focus_point": "bàn tay phát sáng",
            "ocr_blocks": [
                {
                    "block_id": "b1",
                    "raw_text": "姜太恒",
                    "translated_text": "Khương Thái Hằng",
                    "type": "narration_box",
                    "importance": "high",
                    "confidence": 0.98,
                }
            ],
            "flags": ["OCR_OK"],
        }

    def _run_writer_with_context(self, **kwargs):
        self.writer_called = True
        return {"text_tts": "should not happen"}


def test_run_vision_only_persists_evidence_without_writer(tmp_path):
    image = tmp_path / "frame.jpg"
    image.write_bytes(b"fake")
    runtime = _VisionOnlyRuntime()
    processor = FrameProcessor(runtime)

    result = processor.run_vision_only(
        row_index=0,
        rows=[(str(image), None, "", "", None)],
        story_runtime={},
        force=True,
        rolling_context={"known_characters": []},
        progress_callback=None,
        cancel_check=None,
    )

    assert result["status"] == "vision_completed"
    assert result["pipeline_state"]["stage"] == "vision_completed"
    assert result["pipeline_state"]["evidence_packet"]["ocr_blocks"][0]["translated_text"] == "Khương Thái Hằng"
    assert runtime.writer_called is False
```

- [ ] **Step 2: Run test to verify failure**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py::test_run_vision_only_persists_evidence_without_writer -q
```

Expected: FAIL with `AttributeError: 'FrameProcessor' object has no attribute 'run_vision_only'`.

- [ ] **Step 3: Implement `run_vision_only`**

In `app_backend/services/story_agent/_frame.py`, add method inside `FrameProcessor` before `process_single_frame`:

```python
    def run_vision_only(
        self,
        *,
        row_index: int,
        rows: list[tuple[Any, ...]],
        story_runtime: dict[str, Any],
        force: bool,
        rolling_context: dict[str, Any] | None = None,
        character_registry: dict[str, Any] | None = None,
        progress_callback=None,
        cancel_check=None,
    ) -> dict[str, Any]:
        runtime = self.runtime
        image_path = rows[row_index][0] if len(rows[row_index]) > 0 else None
        runtime._mark_frame_state(
            row_index,
            {"status": "running", "error": "", "stage": "vision", "updated_at": _utc_now()},
        )
        if not image_path:
            return self._skip_no_image(runtime, row_index)
        if callable(cancel_check) and cancel_check():
            ps = {
                "status": "cancelled",
                "caption": "",
                "text_final": "",
                "error": "cancelled",
                "stage": "vision",
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, ps)
            return {"row_index": row_index, "status": "cancelled", "pipeline_state": ps}

        project_file = getattr(getattr(runtime, "project_manager", None), "file_path", None)
        direct_image = Path(str(image_path)).expanduser()
        if direct_image.is_file():
            image_path = str(direct_image.resolve(strict=False))
        elif project_file:
            resolved_image = resolve_media_path(
                str(image_path),
                project_file=project_file,
                workspace_root=CONFIG.workspace_root,
            )
            if resolved_image is None:
                return self._fail_image_not_found(runtime, row_index, image_path)
            image_path = str(resolved_image)

        runtime._progress_stage(
            progress_callback,
            row_index=row_index,
            total=len(rows),
            stage="vision",
        )
        image_signature = runtime._image_signature(image_path)
        evidence_packet: dict[str, Any] | None = None
        if image_signature and not force:
            cached = runtime._get_vision_cache(image_signature)
            if cached:
                evidence_packet = cached
        if evidence_packet is None:
            vision_raw = runtime._run_comic_ocr_vision(
                image_path=image_path,
                frame_index=row_index,
                total_frames=len(rows),
                working_state=rolling_context or {},
                character_registry=character_registry or {},
            )
            evidence_packet = self._build_evidence_from_vision(vision_raw, row_index, image_signature)
            if image_signature:
                runtime._set_vision_cache(image_signature, evidence_packet)
        pipeline_state = {
            "status": "vision_completed",
            "caption": "",
            "text_final": "",
            "error": "",
            "stage": "vision_completed",
            "pipeline_version": runtime.PIPELINE_VERSION,
            "image_signature": image_signature or "",
            "evidence_packet": evidence_packet,
            "ocr_blocks": evidence_packet.get("ocr_blocks") or [],
            "flags": evidence_packet.get("flags") or [],
            "updated_at": _utc_now(),
        }
        runtime._mark_frame_state(row_index, pipeline_state)
        return {
            "row_index": row_index,
            "status": "vision_completed",
            "pipeline_state": pipeline_state,
            "evidence_packet": evidence_packet,
        }
```

- [ ] **Step 4: Run test to verify pass**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py::test_run_vision_only_persists_evidence_without_writer -q
```

Expected: PASS.

---

### Task 3: Add writer-from-evidence and remove fallback behavior

**Files:**
- Modify: `app_backend/services/story_agent/_frame.py`
- Test: `tests/test_windowed_vision_writer_pipeline.py`

- [ ] **Step 1: Write failing test for no fallback on empty writer**

Append:

```python
class _WriterEmptyRuntime(_VisionOnlyRuntime):
    def __init__(self):
        super().__init__()
        self.compose_called = False

    def _build_context_packet(self, **kwargs):
        return {
            "frame_role": "action",
            "target_text_shape": {"max_chars": 240},
            "continuity_state_update": {"last_event": "ma pháp bùng lên"},
            "ocr_blocks": kwargs["evidence_packet"].get("ocr_blocks") or [],
            "composition_mode": "narration_only",
        }

    def _retrieve_memory(self, **kwargs):
        return []

    def _run_writer_with_context(self, **kwargs):
        return {"text_tts": "", "validation_errors": ["empty_writer_result"]}

    def _compose_text_by_role(self, **kwargs):
        self.compose_called = True
        return "fallback text"

    def _run_final_check(self, **kwargs):
        return {"valid": False, "needs_human_review": True, "errors": ["empty_writer_result"]}

    def _update_row_text(self, row_index, text):
        self.saved_text = text


def test_writer_from_evidence_does_not_fallback_when_writer_returns_empty(tmp_path):
    runtime = _WriterEmptyRuntime()
    processor = FrameProcessor(runtime)
    evidence = {
        "schema_version": "1.0",
        "target_key": "frame-0",
        "frame_index": 0,
        "image_signature": "sig",
        "visual_event": "Khương Thái Hằng giơ tay.",
        "scene": {"setting": "Griffin", "mood": "căng"},
        "characters_visible": [],
        "ocr_blocks": [
            {
                "block_id": "b1",
                "raw_text": "姜太恒",
                "translated_text": "Khương Thái Hằng",
                "type": "narration_box",
                "importance": "high",
                "confidence": 0.98,
                "order": 1,
            }
        ],
        "flags": ["OCR_OK"],
        "key_event": "Khương Thái Hằng giơ tay.",
    }

    result = processor.run_writer_from_evidence(
        row_index=0,
        rows=[("frame.jpg", None, "", "", None)],
        story_runtime={},
        evidence_packet=evidence,
        window_story_context={"arc_summary": "Khương Thái Hằng bị truy sát."},
        global_story_context={},
        recent_narrations=[],
        next_beats=[],
        progress_callback=None,
        cancel_check=None,
        continuity_state={},
    )

    assert result["status"] == "needs_review"
    assert runtime.compose_called is False
    assert result["pipeline_state"]["error"] == "empty_writer_result"
```

- [ ] **Step 2: Run test to verify failure**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py::test_writer_from_evidence_does_not_fallback_when_writer_returns_empty -q
```

Expected: FAIL with `AttributeError: 'FrameProcessor' object has no attribute 'run_writer_from_evidence'`.

- [ ] **Step 3: Implement `run_writer_from_evidence` minimal path**

Add method in `FrameProcessor` after `run_vision_only`:

```python
    def run_writer_from_evidence(
        self,
        *,
        row_index: int,
        rows: list[tuple[Any, ...]],
        story_runtime: dict[str, Any],
        evidence_packet: dict[str, Any],
        window_story_context: dict[str, Any],
        global_story_context: dict[str, Any],
        recent_narrations: list[str],
        next_beats: list[dict[str, Any]],
        progress_callback=None,
        cancel_check=None,
        continuity_state: dict[str, Any] | None = None,
        character_registry: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        runtime = self.runtime
        used_skills: list[str] = ["precomputed_vision"]
        flags: list[str] = []
        summary_payload = build_summary_payload(
            evidence_packet,
            working_state=continuity_state or {},
            recent_narrations=recent_narrations,
        )
        context_packet = runtime._build_context_packet(
            evidence_packet=evidence_packet,
            working_memory=continuity_state or {},
            hard_memory=[],
            uncertain_memory=[],
            style_memory={},
            retrieved_docs=[],
            character_registry=character_registry or {},
            frame_index=row_index,
            total_frames=len(rows),
        )
        context_packet["window_story_context"] = window_story_context
        context_packet["global_story_context"] = global_story_context
        context_packet["next_beats"] = next_beats
        opener_history = self._build_opener_history(recent_narrations)
        runtime._progress_stage(
            progress_callback,
            row_index=row_index,
            total=len(rows),
            stage="writer",
        )
        if callable(cancel_check) and cancel_check():
            ps = {"status": "cancelled", "error": "cancelled", "stage": "writer", "updated_at": _utc_now()}
            runtime._mark_frame_state(row_index, ps)
            return {"row_index": row_index, "status": "cancelled", "pipeline_state": ps}
        writer_packet = runtime._run_writer_with_context(
            frame_index=row_index,
            total_frames=len(rows),
            evidence_packet=evidence_packet,
            context_packet=context_packet,
            retrieved_docs=[],
            recent_narrations=recent_narrations,
            opener_history=opener_history,
            character_registry=character_registry or {},
            summary_payload=summary_payload,
        )
        used_skills.append("writer")
        text_tts = _safe_text(writer_packet.get("text_tts"))
        validation_errors = writer_packet.get("validation_errors") if isinstance(writer_packet.get("validation_errors"), list) else []
        if not text_tts:
            validation_errors = validation_errors or ["empty_writer_result"]
            flags.append("NEEDS_HUMAN_REVIEW")
            pipeline_state = {
                "status": "needs_review",
                "caption": "",
                "narration_text": "",
                "text_final": "",
                "text_tts": "",
                "error": _safe_text(validation_errors[0]),
                "stage": "needs_review",
                "pipeline_version": runtime.PIPELINE_VERSION,
                "used_skills": used_skills,
                "evidence_packet": evidence_packet,
                "summary_payload": summary_payload,
                "context_packet": context_packet,
                "writer_packet": writer_packet,
                "final_check": {"valid": False, "needs_human_review": True, "errors": validation_errors},
                "ocr_blocks": evidence_packet.get("ocr_blocks") or [],
                "composition_mode": context_packet.get("composition_mode", "narration_only"),
                "needs_review": True,
                "flags": flags,
                "updated_at": _utc_now(),
            }
            runtime._mark_frame_state(row_index, pipeline_state)
            return {
                "row_index": row_index,
                "status": "needs_review",
                "caption": "",
                "text": "",
                "error": pipeline_state["error"],
                "pipeline_state": pipeline_state,
                "used_skills": used_skills,
            }
        return self.process_single_frame(
            row_index=row_index,
            rows=rows,
            story_runtime=story_runtime,
            force=True,
            character_registry=character_registry,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            continuity_state=continuity_state,
        )
```

- [ ] **Step 4: Run focused test**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py::test_writer_from_evidence_does_not_fallback_when_writer_returns_empty -q
```

Expected: PASS.

- [ ] **Step 5: Remove fallback from existing `process_single_frame`**

In `app_backend/services/story_agent/_frame.py`, replace block:

```python
            # Fallback compose if Writer returned empty (T5)
            if not text_tts:
                frame_role = _safe_text(context_packet.get("frame_role", "action"))
                text_tts = runtime._compose_text_by_role(
                    frame_role=frame_role,
                    evidence_packet=evidence_packet,
                    context_packet=context_packet,
                    recent_narrations=recent_narrations,
                    opener_history=opener_history,
                )
                writer_packet["text_tts"] = text_tts
                flags.append("FALLBACK_COMPOSE")
```

with:

```python
            if not text_tts:
                writer_packet["validation_errors"] = writer_packet.get("validation_errors") or [
                    "empty_writer_result"
                ]
                flags.append("NEEDS_HUMAN_REVIEW")
```

- [ ] **Step 6: Run no-fallback test again**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py::test_writer_from_evidence_does_not_fallback_when_writer_returns_empty -q
```

Expected: PASS.

---

### Task 4: Pass batch context into writer prompt

**Files:**
- Modify: `app_backend/services/story_agent/_narration.py`
- Test: `tests/test_windowed_vision_writer_pipeline.py`

- [ ] **Step 1: Write failing test for writer payload includes window context**

Append:

```python
class _NarrationPayloadRuntime(_WriterEmptyRuntime):
    def __init__(self):
        super().__init__()
        self.last_payload = None

    def _chat_json(self, **kwargs):
        self.last_payload = kwargs["user_payload"]
        return {
            "narration_text": "Khương Thái Hằng giơ tay, cuộc săn của Griffin bắt đầu lệch nhịp.",
            "chapter_line": "Khương Thái Hằng giơ tay, cuộc săn của Griffin bắt đầu lệch nhịp.",
            "episodic_fact": "Khương Thái Hằng phản kích tại Griffin.",
        }


def test_writer_prompt_receives_window_and_global_context():
    from app_backend.services.story_agent._narration import NarrationMixin

    class Runtime(_NarrationPayloadRuntime, NarrationMixin):
        runtime = {}

    runtime = Runtime()
    context_packet = {
        "frame_role": "action",
        "composition_mode": "narration_only",
        "target_text_shape": {"max_chars": 240},
        "window_story_context": {"arc_summary": "Khương Thái Hằng bị truy sát."},
        "global_story_context": {"chapter_summary_so_far": "Bất Tử Vương đã lộ diện."},
        "next_beats": [{"frame": 1, "beat": "Cốt long sắp xuất hiện"}],
    }
    evidence = {
        "key_event": "Khương Thái Hằng giơ tay.",
        "ocr_blocks": [
            {"block_id": "b1", "translated_text": "Khương Thái Hằng", "type": "narration_box"}
        ],
    }

    runtime._run_writer_with_context(
        frame_index=0,
        total_frames=15,
        evidence_packet=evidence,
        context_packet=context_packet,
        retrieved_docs=[],
        recent_narrations=[],
        opener_history=[],
        character_registry={},
        summary_payload={},
    )

    assert runtime.last_payload["window_story_context"]["arc_summary"] == "Khương Thái Hằng bị truy sát."
    assert runtime.last_payload["global_story_context"]["chapter_summary_so_far"] == "Bất Tử Vương đã lộ diện."
    assert runtime.last_payload["next_beats"][0]["beat"] == "Cốt long sắp xuất hiện"
```

- [ ] **Step 2: Run test to verify failure**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py::test_writer_prompt_receives_window_and_global_context -q
```

Expected: FAIL because payload lacks `window_story_context`.

- [ ] **Step 3: Modify writer payload**

In `app_backend/services/story_agent/_narration.py`, inside `_run_writer_with_context`, add these keys to `payload` near existing `frame_continuity` and `text_route`:

```python
            "window_story_context": context_packet.get("window_story_context") or {},
            "global_story_context": context_packet.get("global_story_context") or {},
            "character_memory": (
                (context_packet.get("global_story_context") or {}).get("locked_characters")
                if isinstance(context_packet.get("global_story_context"), dict)
                else {}
            ) or {},
            "next_beats": context_packet.get("next_beats") or [],
            "style_contract": (
                (context_packet.get("window_story_context") or {}).get("style_contract")
                if isinstance(context_packet.get("window_story_context"), dict)
                else {}
            ) or {},
```

Update `continuity_instruction` string by appending:

```python
                " Dùng window_story_context như não đoạn 15 frame: giữ đúng arc_summary, "
                "current_conflict, beat_map và character_memory. Nếu style_contract có "
                "avoid_words_if_overused thì hạn chế lặp các từ đó. Nếu next_beats có dữ liệu, "
                "chỉ dùng để nối nhịp nhẹ, không spoil quá rõ."
```

- [ ] **Step 4: Run focused test**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py::test_writer_prompt_receives_window_and_global_context -q
```

Expected: PASS.

---

### Task 5: Stop coercing unknown vision text type to dialogue

**Files:**
- Modify: `app_backend/services/story_agent/_vision.py`
- Test: `tests/test_windowed_vision_writer_pipeline.py`

- [ ] **Step 1: Write failing test for unknown type**

Append:

```python
def test_vision_invalid_text_type_becomes_unknown_not_dialogue():
    from app_backend.services.story_agent._vision import VisionMixin

    class Runtime(VisionMixin):
        pass

    runtime = Runtime()
    block = runtime._normalize_classified_text_block(
        {
            "raw_text": "???",
            "translated_text": "không rõ",
            "story_role": "weird_box",
            "block_type": "weird_box",
        },
        0,
        {},
    )

    assert block["story_role"] == "unknown"
    assert block["keep_as_quote"] is False
```

- [ ] **Step 2: Run test to verify failure**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py::test_vision_invalid_text_type_becomes_unknown_not_dialogue -q
```

Expected: FAIL because current normalizers may return other/dialogue.

- [ ] **Step 3: Modify vision normalizers**

In `app_backend/services/story_agent/_vision.py`, update `_normalize_story_role` or equivalent helper so unknown roles return `unknown`. If no helper is easy to modify, update `_normalize_classified_text_block` after role assignment:

```python
        if story_role not in {
            "dialogue",
            "thought",
            "narration",
            "system",
            "sfx",
            "sign",
            "decorative",
            "watermark",
            "unknown",
        }:
            story_role = "unknown"
```

In `_run_unified_vision_analyzer`, replace:

```python
                if block_type not in _VALID_BLOCK_TYPES:
                    block_type = "dialogue"
```

with:

```python
                if block_type not in _VALID_BLOCK_TYPES:
                    block_type = "unknown"
```

Update `_VALID_BLOCK_TYPES` to include `unknown`:

```python
        _VALID_BLOCK_TYPES = {"narration", "dialogue", "thought", "system", "sfx", "unknown"}
```

- [ ] **Step 4: Run focused test**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py::test_vision_invalid_text_type_becomes_unknown_not_dialogue -q
```

Expected: PASS.

---

### Task 6: Orchestrate 15-frame windows in run_batch

**Files:**
- Modify: `app_backend/services/story_agent_runtime.py`
- Test: `tests/test_comic_narrate_runtime.py`

- [ ] **Step 1: Write failing runtime orchestration test**

Append to `tests/test_comic_narrate_runtime.py`:

```python
def test_comic_batch_runs_vision_window_before_writer(monkeypatch, tmp_path):
    from app_backend.services.story_agent_runtime import StoryAgentRuntime

    class Manager:
        def __init__(self):
            self.rows = [(str(tmp_path / f"f{i}.jpg"), None, "", "", None) for i in range(16)]
            for row in self.rows:
                tmp_path.joinpath(Path(row[0]).name).write_bytes(b"fake")
            self.states = {}
            self.settings = {"agent_runtime_state": {}}

        def get_project_data(self):
            return self.rows

        def get_pipeline_settings(self):
            return self.settings

        def update_pipeline_settings(self, patch):
            self.settings.update(patch)

        def save_project(self):
            pass

        def get_frame_pipeline_state_by_row(self, row_index):
            return self.states.get(row_index, {})

        def update_frame_pipeline_state_by_row(self, row_index, state):
            self.states[row_index] = state

        def update_frame_text(self, row_index, text):
            row = list(self.rows[row_index])
            row[2] = text
            self.rows[row_index] = tuple(row)

    manager = Manager()
    runtime = StoryAgentRuntime(client=None, project_manager=manager)
    calls = []

    def fake_process_with_retry(**kwargs):
        calls.append(("legacy", kwargs["row_index"]))
        return {"row_index": kwargs["row_index"], "status": "completed", "pipeline_state": {}}

    monkeypatch.setattr(runtime, "_process_single_frame_with_retry", fake_process_with_retry)

    def fake_vision(**kwargs):
        row_index = kwargs["row_index"]
        calls.append(("vision", row_index))
        state = {
            "status": "vision_completed",
            "stage": "vision_completed",
            "evidence_packet": {
                "key_event": f"event {row_index}",
                "ocr_blocks": [],
                "flags": [],
            },
        }
        manager.states[row_index] = state
        return {"row_index": row_index, "status": "vision_completed", "pipeline_state": state, "evidence_packet": state["evidence_packet"]}

    def fake_writer(**kwargs):
        row_index = kwargs["row_index"]
        calls.append(("writer", row_index))
        manager.update_frame_text(row_index, f"text {row_index}")
        return {
            "row_index": row_index,
            "status": "completed",
            "pipeline_state": {"status": "completed", "evidence_packet": kwargs["evidence_packet"]},
        }

    monkeypatch.setattr(runtime.frame_processor, "run_vision_only", fake_vision)
    monkeypatch.setattr(runtime.frame_processor, "run_writer_from_evidence", fake_writer)

    result = runtime.run_batch(force=True)

    assert result["summary"]["completed"] == 16
    first_writer_index = calls.index(("writer", 0))
    assert calls[:15] == [("vision", i) for i in range(15)]
    assert first_writer_index >= 15
    assert ("vision", 15) in calls
    state = manager.settings["agent_runtime_state"]
    assert "batch_story_context" in state
```

Add import at top if missing:

```python
from pathlib import Path
```

- [ ] **Step 2: Run test to verify failure**

Run:

```powershell
python -m pytest tests/test_comic_narrate_runtime.py::test_comic_batch_runs_vision_window_before_writer -q
```

Expected: FAIL because current `run_batch` calls legacy single-frame retry directly.

- [ ] **Step 3: Implement window orchestration helpers**

In `app_backend/services/story_agent_runtime.py`, import:

```python
from app_backend.services.story_agent._batch_context import (
    DEFAULT_WINDOW_SIZE,
    build_window_story_context,
    update_global_story_context,
)
```

Add helper methods to `StoryAgentRuntime` near batch helpers:

```python
    def _window_ranges(self, start_frame_index: int, total: int) -> list[list[int]]:
        start = max(0, int(start_frame_index))
        return [
            list(range(index, min(index + DEFAULT_WINDOW_SIZE, total)))
            for index in range(start, total, DEFAULT_WINDOW_SIZE)
        ]

    def _load_global_story_context(self) -> dict[str, Any]:
        runtime_state = self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
        value = runtime_state.get("global_story_context")
        return value if isinstance(value, dict) else {}

    def _save_batch_context_state(
        self,
        *,
        global_story_context: dict[str, Any],
        batch_story_context: dict[str, Any],
    ) -> None:
        if not hasattr(self.project_manager, "update_pipeline_settings"):
            return
        current = self.project_manager.get_pipeline_settings().get("agent_runtime_state", {}) or {}
        updated = dict(current)
        updated["global_story_context"] = global_story_context
        updated["batch_story_context"] = batch_story_context
        self.project_manager.update_pipeline_settings({"agent_runtime_state": updated})
```

- [ ] **Step 4: Replace run_batch loop with window flow**

In `run_batch`, replace the direct `for row_index in range(...)` body with window-based logic:

```python
        global_story_context = self._load_global_story_context()
        for frame_indices in self._window_ranges(start_frame_index, total):
            if callable(cancel_check) and cancel_check():
                cancelled = total - frame_indices[0]
                break
            evidence_by_frame: dict[int, dict[str, Any]] = {}
            rolling_context = dict(global_story_context)
            for row_index in frame_indices:
                if callable(cancel_check) and cancel_check():
                    cancelled = total - row_index
                    break
                vision_result = self.frame_processor.run_vision_only(
                    row_index=row_index,
                    rows=rows,
                    story_runtime=story_runtime,
                    force=force,
                    rolling_context=rolling_context,
                    character_registry=continuity_state.get("character_registry", {}),
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                )
                results.append(vision_result)
                status = _safe_text(vision_result.get("status"))
                if status == "cancelled":
                    cancelled = total - row_index
                    break
                if status in {"failed", "error"}:
                    failed += 1
                    batch_error = _safe_text(vision_result.get("error")) or "Vision xử lý thất bại."
                    cancelled = max(0, total - row_index - 1)
                    break
                evidence = vision_result.get("evidence_packet") or (vision_result.get("pipeline_state") or {}).get("evidence_packet") or {}
                evidence_by_frame[row_index] = evidence
                rolling_context["previous_frame_vision"] = {
                    "frame_index": row_index,
                    "key_event": evidence.get("key_event") or evidence.get("visual_event"),
                    "ocr_blocks": evidence.get("ocr_blocks") or [],
                }
            if batch_error or cancelled:
                break
            window_id = f"{frame_indices[0]}-{frame_indices[-1]}"
            window_story_context = build_window_story_context(
                window_id=window_id,
                frame_indices=frame_indices,
                evidence_by_frame=evidence_by_frame,
                previous_global_context=global_story_context,
            )
            self._save_batch_context_state(
                global_story_context=global_story_context,
                batch_story_context=window_story_context,
            )
            for position, row_index in enumerate(frame_indices):
                if callable(cancel_check) and cancel_check():
                    cancelled = total - row_index
                    break
                recent_narrations = self.frame_processor._get_recent_narrations(self, row_index, rows)
                next_beats = [
                    beat
                    for beat in window_story_context.get("beat_map", [])
                    if int(beat.get("frame", -1)) > row_index
                ][:2]
                writer_result = self.frame_processor.run_writer_from_evidence(
                    row_index=row_index,
                    rows=rows,
                    story_runtime=story_runtime,
                    evidence_packet=evidence_by_frame.get(row_index, {}),
                    window_story_context=window_story_context,
                    global_story_context=global_story_context,
                    recent_narrations=recent_narrations,
                    next_beats=next_beats,
                    progress_callback=progress_callback,
                    cancel_check=cancel_check,
                    continuity_state=continuity_state,
                    character_registry=continuity_state.get("character_registry", {}),
                )
                results.append(writer_result)
                status = _safe_text(writer_result.get("status"))
                if status == "completed":
                    completed += 1
                    frame_output = writer_result.get("pipeline_state") or {}
                    evidence_packet = frame_output.get("evidence_packet") or {}
                    character_aliases = continuity_state.get("character_aliases", {})
                    continuity_state = self._update_working_state(
                        continuity_state,
                        row_index=row_index,
                        frame_facts=evidence_packet,
                        frame_output=frame_output,
                        character_aliases=character_aliases,
                    )
                elif status == "needs_review":
                    completed += 1
                elif status in {"failed", "error"}:
                    failed += 1
                    if self._result_provider_blocked(writer_result):
                        provider_blocked_error = _safe_text(
                            writer_result.get("provider_blocked_message")
                            or writer_result.get("error")
                            or "Provider AI đang không khả dụng."
                        )
                        cancelled = max(0, total - row_index - 1)
                        break
                    completed += 0
                elif status == "cancelled":
                    cancelled = total - row_index
                    break
                self._emit_frame_completed_progress(
                    progress_callback,
                    row_index=row_index,
                    total=total,
                    completed=completed,
                    failed=failed,
                    skipped=skipped,
                    cancelled=cancelled,
                    frame_result=writer_result,
                )
                self._emit_progress(progress_callback, current=row_index + 1, total=total)
            global_story_context = update_global_story_context(
                global_story_context,
                window_story_context,
                last_completed_window=window_id,
            )
            self._save_batch_context_state(
                global_story_context=global_story_context,
                batch_story_context=window_story_context,
            )
            if provider_blocked_error or batch_error or cancelled:
                break
```

If the old loop still exists, remove it to avoid duplicate processing.

- [ ] **Step 5: Run focused orchestration test**

Run:

```powershell
python -m pytest tests/test_comic_narrate_runtime.py::test_comic_batch_runs_vision_window_before_writer -q
```

Expected: PASS.

---

### Task 7: Add progress messages for vision/context/writer windows

**Files:**
- Modify: `app_backend/services/story_agent_runtime.py`
- Test: `tests/test_comic_narrate_runtime.py`

- [ ] **Step 1: Write progress test**

Append:

```python
def test_comic_batch_reports_window_phases(monkeypatch, tmp_path):
    from app_backend.services.story_agent_runtime import StoryAgentRuntime

    class Manager:
        def __init__(self):
            self.rows = [(str(tmp_path / f"f{i}.jpg"), None, "", "", None) for i in range(2)]
            for row in self.rows:
                tmp_path.joinpath(Path(row[0]).name).write_bytes(b"fake")
            self.states = {}
            self.settings = {"agent_runtime_state": {}}

        def get_project_data(self): return self.rows
        def get_pipeline_settings(self): return self.settings
        def update_pipeline_settings(self, patch): self.settings.update(patch)
        def save_project(self): pass
        def get_frame_pipeline_state_by_row(self, row_index): return self.states.get(row_index, {})
        def update_frame_pipeline_state_by_row(self, row_index, state): self.states[row_index] = state
        def update_frame_text(self, row_index, text):
            row = list(self.rows[row_index]); row[2] = text; self.rows[row_index] = tuple(row)

    runtime = StoryAgentRuntime(client=None, project_manager=Manager())
    monkeypatch.setattr(runtime.frame_processor, "run_vision_only", lambda **kwargs: {"row_index": kwargs["row_index"], "status": "vision_completed", "evidence_packet": {"key_event": "event", "ocr_blocks": []}, "pipeline_state": {"evidence_packet": {"key_event": "event", "ocr_blocks": []}}})
    monkeypatch.setattr(runtime.frame_processor, "run_writer_from_evidence", lambda **kwargs: {"row_index": kwargs["row_index"], "status": "completed", "pipeline_state": {"status": "completed", "evidence_packet": kwargs["evidence_packet"]}})
    messages = []

    runtime.run_batch(force=True, progress_callback=lambda msg, pct, detail=None: messages.append((msg, detail)))

    assert any("Đang vision khung 1-2" in msg for msg, _ in messages)
    assert any("Đang dựng ngữ cảnh đoạn 1-2" in msg for msg, _ in messages)
    assert any("Đang viết khung 1-2" in msg for msg, _ in messages)
```

- [ ] **Step 2: Run test to verify failure**

Run:

```powershell
python -m pytest tests/test_comic_narrate_runtime.py::test_comic_batch_reports_window_phases -q
```

Expected: FAIL until progress messages are added.

- [ ] **Step 3: Emit window phase progress**

In `run_batch`, before vision loop for a window, add:

```python
            if progress_callback:
                progress_callback(
                    f"Đang vision khung {frame_indices[0] + 1}-{frame_indices[-1] + 1}...",
                    int((frame_indices[0] / max(1, total)) * 100),
                    {
                        "phase": "vision_window",
                        "window_start": frame_indices[0],
                        "window_end": frame_indices[-1],
                        "total_frames": total,
                    },
                )
```

Before `build_window_story_context`, add:

```python
            if progress_callback:
                progress_callback(
                    f"Đang dựng ngữ cảnh đoạn {frame_indices[0] + 1}-{frame_indices[-1] + 1}...",
                    int((frame_indices[-1] / max(1, total)) * 100),
                    {
                        "phase": "build_window_context",
                        "window_start": frame_indices[0],
                        "window_end": frame_indices[-1],
                        "total_frames": total,
                    },
                )
```

Before writer loop, add:

```python
            if progress_callback:
                progress_callback(
                    f"Đang viết khung {frame_indices[0] + 1}-{frame_indices[-1] + 1}...",
                    int((frame_indices[0] / max(1, total)) * 100),
                    {
                        "phase": "writer_window",
                        "window_start": frame_indices[0],
                        "window_end": frame_indices[-1],
                        "total_frames": total,
                    },
                )
```

- [ ] **Step 4: Run progress test**

Run:

```powershell
python -m pytest tests/test_comic_narrate_runtime.py::test_comic_batch_reports_window_phases -q
```

Expected: PASS.

---

### Task 8: Run focused regression suite

**Files:**
- No code changes.

- [ ] **Step 1: Run new windowed pipeline tests**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py -q
```

Expected: PASS.

- [ ] **Step 2: Run comic runtime tests**

Run:

```powershell
python -m pytest tests/test_comic_narrate_runtime.py -q
```

Expected: PASS.

- [ ] **Step 3: Run context engine tests**

Run:

```powershell
python -m pytest tests/test_context_engine.py -q
```

Expected: PASS.

- [ ] **Step 4: Run narration/postprocess tests**

Run:

```powershell
python -m pytest tests/test_story_agent_narration_postprocess.py -q
```

Expected: PASS.

---

### Task 9: Review and final verification

**Files:**
- No direct code changes unless review finds issues.

- [ ] **Step 1: Run Python review agent**

Use `everything-claude-code:python-reviewer` on changed backend Python files.

Expected: no blocking issues.

- [ ] **Step 2: Run security review if payload/state handling changed unexpectedly**

Use `everything-claude-code:security-reviewer` if new file path handling, external input, or provider payload logic changed beyond in-memory context.

Expected: no injection/path traversal/secrets issues.

- [ ] **Step 3: Run final test subset**

Run:

```powershell
python -m pytest tests/test_windowed_vision_writer_pipeline.py tests/test_comic_narrate_runtime.py tests/test_context_engine.py -q
```

Expected: PASS.

---

## Self-Review

- Spec coverage: plan implements 15-frame windowing, vision-before-writer, rolling vision context, batch/window/global context, writer context payload, no fallback, retry/needs_review direction, and progress messages.
- Placeholder scan: no TBD/TODO placeholders remain in task steps.
- Type consistency: context names are consistent: `window_story_context`, `global_story_context`, `batch_story_context`, `character_memory`, `next_beats`.
- Scope note: true overlap of vision window N+1 while writer window N runs is represented in architecture, but first implementation focuses on correct window phase boundaries and context. Add concurrency only after this passes tests to avoid provider/client thread-safety bugs.
