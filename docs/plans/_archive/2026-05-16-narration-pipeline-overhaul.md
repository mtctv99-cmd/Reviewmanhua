# Narration Pipeline Overhaul Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild MK Studio's comic narration pipeline so it produces shorter, more coherent Vietnamese story-video narration with stronger character continuity, summary payloads, post-processing, tests, and review gates.

**Architecture:** Keep the existing `StoryAgentRuntime` and job/SSE architecture, but refactor the per-frame path into explicit units: Vision/OCR evidence, Summary Payload, Context Engine, Writer, Narration Post-Processor, FinalCheck, Repair, and Save. New code should be added behind the current runtime path first, then stale legacy writer paths/tests are cleaned only after the new path passes focused tests.

**Tech Stack:** Python 3, FastAPI backend, existing OpenAI-compatible AI client, pytest, flake8, Claude Code subagents, Codex review/rescue.

---

## Execution model

Use **subagent-driven development**. Each task below should be implemented by a fresh focused worker, then reviewed before the next dependent task starts.

Recommended workers:

- Agent A: baseline audit, read-only.
- Agent B: domain contracts.
- Agent C: summary payload builder.
- Agent D: writer prompt/input rewrite.
- Agent E: narration post-processor.
- Agent F: state/context wiring.
- Agent G: legacy cleanup.
- Agent H: progress semantics.
- Agent I: integration tests/evaluation.
- Codex: checkpoint review after Task 1, Task 5, Task 8, and final review.
- Python reviewer: after code-writing tasks.
- Security reviewer: final pass if AI payload or file/image handling changed.

Do not use destructive git operations. Do not commit unless the user explicitly asks. The commit steps below are written for workers running this as a branch workflow; if commits are not authorized, replace commit steps with `git diff --check` and report changed files.

---

## File structure map

### New files

- `app_backend/services/story_agent/_summary.py`
  - Owns deterministic construction and normalization of `SummaryPayload` from vision evidence and context.
  - No API calls.

- `app_backend/services/story_agent/_narration_postprocess.py`
  - Owns final text cleanup: Vietnamese OCR noise cleanup, repeated opener removal, repeated clause collapse, quote-safe trimming, known-name enforcement.
  - No API calls.

- `tests/test_story_agent_summary.py`
  - Unit tests for `SummaryPayload` behavior.

- `tests/test_story_agent_narration_postprocess.py`
  - Unit tests for post-processing behavior.

### Modified files

- `app_backend/core/domain/ai_pipeline_models.py`
  - Add small typed/Pydantic models or dataclasses for summary/writer/postprocess contracts if this file remains the project's domain model home.

- `app_backend/services/story_agent/_frame.py`
  - Wire the new per-frame sequence: vision evidence -> summary -> context -> writer -> postprocess -> final check -> repair/save.

- `app_backend/services/story_agent/_vision.py`
  - Ensure vision receives working state and character registry when available.

- `app_backend/services/story_agent/_narration.py`
  - Update writer payload/prompt to consume `summary_payload` and stronger character constraints.

- `app_backend/services/story_agent/_state.py`
  - Ensure working state update reads nested writer/context/postprocess fields and merges without dropping existing state.

- `app_backend/services/story_agent/_context_engine.py`
  - Use summary payload where useful and remove/resolve duplicate method ambiguity only if required by tests.

- `tests/test_comic_narrate_runtime.py`
  - Update stale runtime expectations to the actual path.

- `tests/test_story_agent_narration.py`
  - Add writer prompt/input tests.

- `tests/test_context_engine.py`
  - Add summary/context interaction tests only if context behavior changes.

---

## Wave 1: Baseline and contracts

### Task 1: Baseline runtime audit

**Owner:** Agent A + Codex read-only review

**Files:**
- Read: `app_backend/services/story_agent/_frame.py`
- Read: `app_backend/services/story_agent/_narration.py`
- Read: `app_backend/services/story_agent/_vision.py`
- Read: `app_backend/services/story_agent/_state.py`
- Read: `app_backend/services/story_agent/_context_engine.py`
- Read: `tests/test_comic_narrate_runtime.py`
- Read: `tests/test_story_agent_narration.py`

- [ ] **Step 1: Identify runtime entry points**

  Report the exact methods called by `StoryAgentRuntime.run_frame()` and `StoryAgentRuntime.run_batch()`, including the current writer method name and final save fields.

  Expected report section:

  ```text
  Runtime path:
  - run_frame -> ...
  - run_batch -> ...
  - per-frame writer -> ...
  - final save field -> text_tts
  ```

- [ ] **Step 2: Identify legacy writer paths**

  Report whether each function is runtime, test-only, or legacy:

  ```text
  _run_writer_with_context: runtime/test-only/legacy
  _run_story_narration_writer: runtime/test-only/legacy
  _run_comic_text_final_writer: runtime/test-only/legacy
  _compose_text_by_role: runtime/test-only/legacy
  ```

- [ ] **Step 3: Identify stale tests**

  Report tests that mock or assert a function/field not used in the runtime path.

  Expected report section:

  ```text
  Stale tests:
  - tests/test_comic_narrate_runtime.py::test_name expects ... but runtime uses ...
  ```

- [ ] **Step 4: Codex baseline review**

  Ask Codex to review the audit for missing runtime paths and risky assumptions.

  Expected: no code changes, no commits.

---

### Task 2: Add pipeline contract models

**Owner:** Agent B

**Files:**
- Modify: `app_backend/core/domain/ai_pipeline_models.py`
- Test: `tests/test_story_agent_summary.py`

- [ ] **Step 1: Write failing tests for `SummaryPayload` normalization**

  Create `tests/test_story_agent_summary.py` with these tests:

  ```python
  from app_backend.core.domain.ai_pipeline_models import SummaryPayload


  def test_summary_payload_defaults_to_action_when_speech_type_missing():
      payload = SummaryPayload(core_message_vi="Nam nhân rút kiếm.")

      assert payload.speech_type == "action"
      assert payload.core_message_vi == "Nam nhân rút kiếm."
      assert payload.flags == []


  def test_summary_payload_rejects_unknown_speech_type_to_action():
      payload = SummaryPayload(speech_type="unknown", core_message_vi="Một luồng sáng lóe lên.")

      assert payload.speech_type == "action"


  def test_summary_payload_keeps_quote_fields():
      payload = SummaryPayload(
          speaker="Dương Trần",
          speech_type="quote",
          emotion="sốt ruột",
          continuity_line="Sau khi bị ép vào đường cùng",
          core_message_vi="Sư thúc tổ, bây giờ ta nên làm gì?",
          source_ocr_quotes=["Sư thúc tổ, bây giờ ta nên làm gì?"],
          confidence=0.87,
      )

      assert payload.speaker == "Dương Trần"
      assert payload.speech_type == "quote"
      assert payload.confidence == 0.87
      assert payload.source_ocr_quotes == ["Sư thúc tổ, bây giờ ta nên làm gì?"]
  ```

- [ ] **Step 2: Run tests and verify they fail**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_summary.py -q
  ```

  Expected: FAIL because `SummaryPayload` is not defined.

- [ ] **Step 3: Add `SummaryPayload`, `WriterOutputPayload`, and `NarrationPostProcessResult`**

  Add this code to `app_backend/core/domain/ai_pipeline_models.py` near the existing pipeline domain models:

  ```python
  from pydantic import BaseModel, Field, field_validator


  ALLOWED_SUMMARY_SPEECH_TYPES = {"quote", "thought", "reaction", "silence", "action"}


  class SummaryPayload(BaseModel):
      speaker: str = ""
      speech_type: str = "action"
      emotion: str = ""
      continuity_line: str = ""
      core_message_vi: str = ""
      tone_hint: str = ""
      character_refs: list[str] = Field(default_factory=list)
      source_ocr_quotes: list[str] = Field(default_factory=list)
      confidence: float = 0.0
      flags: list[str] = Field(default_factory=list)

      @field_validator("speech_type", mode="before")
      @classmethod
      def normalize_speech_type(cls, value: object) -> str:
          speech_type = str(value or "action").strip().lower()
          if speech_type not in ALLOWED_SUMMARY_SPEECH_TYPES:
              return "action"
          return speech_type


  class WriterOutputPayload(BaseModel):
      text_tts: str = ""
      used_character_refs: list[str] = Field(default_factory=list)
      composition_mode: str = ""
      writer_confidence: float = 0.0
      reasoning_short: str = ""
      flags: list[str] = Field(default_factory=list)


  class NarrationPostProcessResult(BaseModel):
      text_tts: str = ""
      changed: bool = False
      fixes: list[str] = Field(default_factory=list)
      flags: list[str] = Field(default_factory=list)
  ```

  If `field_validator` is unavailable because the project uses Pydantic v1, use this compatible form instead:

  ```python
  from pydantic import BaseModel, Field, validator


  ALLOWED_SUMMARY_SPEECH_TYPES = {"quote", "thought", "reaction", "silence", "action"}


  class SummaryPayload(BaseModel):
      speaker: str = ""
      speech_type: str = "action"
      emotion: str = ""
      continuity_line: str = ""
      core_message_vi: str = ""
      tone_hint: str = ""
      character_refs: list[str] = Field(default_factory=list)
      source_ocr_quotes: list[str] = Field(default_factory=list)
      confidence: float = 0.0
      flags: list[str] = Field(default_factory=list)

      @validator("speech_type", pre=True)
      def normalize_speech_type(cls, value: object) -> str:
          speech_type = str(value or "action").strip().lower()
          if speech_type not in ALLOWED_SUMMARY_SPEECH_TYPES:
              return "action"
          return speech_type


  class WriterOutputPayload(BaseModel):
      text_tts: str = ""
      used_character_refs: list[str] = Field(default_factory=list)
      composition_mode: str = ""
      writer_confidence: float = 0.0
      reasoning_short: str = ""
      flags: list[str] = Field(default_factory=list)


  class NarrationPostProcessResult(BaseModel):
      text_tts: str = ""
      changed: bool = False
      fixes: list[str] = Field(default_factory=list)
      flags: list[str] = Field(default_factory=list)
  ```

- [ ] **Step 4: Run contract tests**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_summary.py -q
  ```

  Expected: PASS.

- [ ] **Step 5: Run import smoke tests**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_ai_client.py -q
  ```

  Expected: PASS. If import errors appear, fix the import style to match the repository's Pydantic version.

---

## Wave 2: Summary payload and writer path

### Task 3: Add deterministic summary payload builder

**Owner:** Agent C

**Files:**
- Create: `app_backend/services/story_agent/_summary.py`
- Modify: `app_backend/services/story_agent/_frame.py`
- Test: `tests/test_story_agent_summary.py`

- [ ] **Step 1: Add failing tests for summary construction**

  Append to `tests/test_story_agent_summary.py`:

  ```python
  from app_backend.services.story_agent._summary import build_summary_payload


  def test_build_summary_payload_prefers_high_importance_dialogue():
      evidence = {
          "visual_event": "Dương Trần quay sang hỏi vị sư thúc tổ.",
          "characters_visible": ["Dương Trần"],
          "ocr_blocks": [
              {
                  "translated_text": "Sư thúc tổ, bây giờ ta nên làm gì?",
                  "type": "dialogue",
                  "speaker_hint": "Dương Trần",
                  "tone": "sốt ruột",
                  "importance": "high",
                  "confidence": 0.92,
              }
          ],
          "flags": [],
      }

      payload = build_summary_payload(evidence, {}, [])

      assert payload["speech_type"] == "quote"
      assert payload["speaker"] == "Dương Trần"
      assert payload["core_message_vi"] == "Sư thúc tổ, bây giờ ta nên làm gì?"
      assert payload["source_ocr_quotes"] == ["Sư thúc tổ, bây giờ ta nên làm gì?"]
      assert payload["confidence"] == 0.92


  def test_build_summary_payload_uses_action_when_no_ocr():
      evidence = {
          "visual_event": "Một luồng kiếm khí xé ngang căn phòng.",
          "characters_visible": [],
          "ocr_blocks": [],
          "flags": [],
      }

      payload = build_summary_payload(evidence, {}, [])

      assert payload["speech_type"] == "action"
      assert payload["core_message_vi"] == "Một luồng kiếm khí xé ngang căn phòng."
      assert payload["source_ocr_quotes"] == []


  def test_build_summary_payload_marks_low_confidence_ocr():
      evidence = {
          "visual_event": "Nhân vật lùi lại trong bóng tối.",
          "ocr_blocks": [
              {
                  "translated_text": "Không đọc rõ chữ trong frame này.",
                  "type": "dialogue",
                  "confidence": 0.25,
              }
          ],
          "flags": ["OCR_LOW_CONF"],
      }

      payload = build_summary_payload(evidence, {}, [])

      assert payload["speech_type"] in {"reaction", "action"}
      assert "OCR_LOW_CONF" in payload["flags"]
      assert payload["source_ocr_quotes"] == []
  ```

- [ ] **Step 2: Run tests and verify they fail**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_summary.py -q
  ```

  Expected: FAIL because `_summary.py` does not exist.

- [ ] **Step 3: Create `_summary.py`**

  Create `app_backend/services/story_agent/_summary.py`:

  ```python
  from __future__ import annotations

  from typing import Any

  from app_backend.core.domain.ai_pipeline_models import SummaryPayload


  LOW_CONFIDENCE_THRESHOLD = 0.5
  DIALOGUE_TYPES = {"dialogue", "speech", "quote"}
  THOUGHT_TYPES = {"thought", "inner", "monologue"}
  NOISE_TYPES = {"noise", "sound_effect", "sfx"}


  def build_summary_payload(
      evidence_packet: dict[str, Any],
      working_state: dict[str, Any] | None = None,
      recent_narrations: list[str] | None = None,
  ) -> dict[str, Any]:
      working_state = working_state or {}
      recent_narrations = recent_narrations or []
      ocr_blocks = evidence_packet.get("ocr_blocks") or []
      flags = list(evidence_packet.get("flags") or [])
      best_block = _select_best_ocr_block(ocr_blocks)

      if best_block and _block_is_usable_quote(best_block):
          speech_type = _speech_type_for_block(best_block)
          text = _clean_text(best_block.get("translated_text") or best_block.get("raw_text") or "")
          payload = SummaryPayload(
              speaker=_clean_text(best_block.get("speaker_hint") or ""),
              speech_type=speech_type,
              emotion=_clean_text(best_block.get("tone") or ""),
              continuity_line=_build_continuity_line(evidence_packet, working_state),
              core_message_vi=text,
              tone_hint=_clean_text(best_block.get("tone") or evidence_packet.get("mood") or ""),
              character_refs=_character_refs(evidence_packet, working_state),
              source_ocr_quotes=[text] if speech_type in {"quote", "thought"} else [],
              confidence=float(best_block.get("confidence") or 0.0),
              flags=flags,
          )
          return payload.model_dump() if hasattr(payload, "model_dump") else payload.dict()

      core_message = _clean_text(evidence_packet.get("visual_event") or evidence_packet.get("key_event") or evidence_packet.get("visual_summary") or "")
      if not core_message:
          core_message = "Diễn biến trong cảnh này chưa đủ rõ để khẳng định."
          if "VISUAL_LOW_DETAIL" not in flags:
              flags.append("VISUAL_LOW_DETAIL")

      speech_type = "reaction" if _looks_like_reaction(core_message) else "action"
      payload = SummaryPayload(
          speaker="",
          speech_type=speech_type,
          emotion=_clean_text(evidence_packet.get("mood") or ""),
          continuity_line=_build_continuity_line(evidence_packet, working_state),
          core_message_vi=core_message,
          tone_hint=_clean_text(evidence_packet.get("mood") or ""),
          character_refs=_character_refs(evidence_packet, working_state),
          source_ocr_quotes=[],
          confidence=float(evidence_packet.get("confidence") or 0.0),
          flags=flags,
      )
      return payload.model_dump() if hasattr(payload, "model_dump") else payload.dict()


  def _select_best_ocr_block(blocks: list[dict[str, Any]]) -> dict[str, Any] | None:
      usable = [block for block in blocks if _clean_text(block.get("translated_text") or block.get("raw_text") or "")]
      if not usable:
          return None

      def score(block: dict[str, Any]) -> tuple[int, float, int]:
          importance = str(block.get("importance") or "").lower()
          importance_score = {"high": 3, "medium": 2, "low": 1}.get(importance, 1)
          confidence = float(block.get("confidence") or 0.0)
          text_len = len(_clean_text(block.get("translated_text") or block.get("raw_text") or ""))
          return importance_score, confidence, text_len

      return max(usable, key=score)


  def _block_is_usable_quote(block: dict[str, Any]) -> bool:
      confidence = float(block.get("confidence") or 0.0)
      text = _clean_text(block.get("translated_text") or block.get("raw_text") or "")
      if confidence and confidence < LOW_CONFIDENCE_THRESHOLD:
          return False
      if "Không đọc rõ chữ" in text:
          return False
      block_type = str(block.get("type") or "").lower()
      return block_type not in NOISE_TYPES


  def _speech_type_for_block(block: dict[str, Any]) -> str:
      block_type = str(block.get("type") or "").lower()
      if block_type in THOUGHT_TYPES:
          return "thought"
      if block_type in DIALOGUE_TYPES or block.get("speaker_hint"):
          return "quote"
      return "reaction"


  def _build_continuity_line(evidence_packet: dict[str, Any], working_state: dict[str, Any]) -> str:
      last_event = _clean_text(working_state.get("last_key_event") or working_state.get("current_plot") or "")
      current_scene = _clean_text(evidence_packet.get("scene") or working_state.get("current_scene") or "")
      if last_event and current_scene:
          return f"Tiếp nối {last_event}, bối cảnh chuyển sang {current_scene}."
      if last_event:
          return f"Tiếp nối {last_event}."
      return ""


  def _character_refs(evidence_packet: dict[str, Any], working_state: dict[str, Any]) -> list[str]:
      refs: list[str] = []
      for value in evidence_packet.get("characters_visible") or []:
          text = _clean_text(value)
          if text and text not in refs:
              refs.append(text)
      for value in working_state.get("active_characters") or []:
          text = _clean_text(value)
          if text and text not in refs:
              refs.append(text)
      return refs[:6]


  def _looks_like_reaction(text: str) -> bool:
      lowered = text.lower()
      return any(token in lowered for token in ["ngạc nhiên", "sững", "hoảng", "giật mình", "im lặng", "căng thẳng"])


  def _clean_text(value: object) -> str:
      return " ".join(str(value or "").replace("\n", " ").split()).strip()
  ```

- [ ] **Step 4: Run summary tests**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_summary.py -q
  ```

  Expected: PASS.

- [ ] **Step 5: Wire summary into frame pipeline state without changing writer yet**

  In `app_backend/services/story_agent/_frame.py`, after `evidence_packet` is built and before context engine runs, import and call:

  ```python
  from app_backend.services.story_agent._summary import build_summary_payload
  ```

  Then add:

  ```python
  summary_payload = build_summary_payload(
      evidence_packet=evidence_packet,
      working_state=working_memory,
      recent_narrations=runtime._get_recent_narrations(row_index),
  )
  ```

  Ensure final `pipeline_state` includes:

  ```python
  "summary_payload": summary_payload,
  ```

- [ ] **Step 6: Add runtime test for saved summary payload**

  In `tests/test_comic_narrate_runtime.py`, add or update a focused test that runs one frame with mocked vision/writer and asserts:

  ```python
  assert result["pipeline_state"]["summary_payload"]["speech_type"] in {"quote", "action", "reaction", "thought", "silence"}
  assert "core_message_vi" in result["pipeline_state"]["summary_payload"]
  ```

- [ ] **Step 7: Run focused runtime tests**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_summary.py tests/test_comic_narrate_runtime.py -q
  ```

  Expected: PASS or only failures from tests already identified as stale in Task 1. Update stale assertions only if they target the same runtime path.

---

### Task 4: Update writer to consume summary payload

**Owner:** Agent D + Codex prompt review

**Files:**
- Modify: `app_backend/services/story_agent/_narration.py`
- Modify: `app_backend/services/story_agent/_frame.py`
- Test: `tests/test_story_agent_narration.py`

- [ ] **Step 1: Add failing writer payload test**

  In `tests/test_story_agent_narration.py`, add a test around the runtime/mixin helper that mocks `_chat_json` and captures payload. The assertion must check that the writer call includes `summary_payload` with `core_message_vi` and `speech_type`.

  Use this assertion shape in the test body:

  ```python
  assert captured_payload["summary_payload"]["speech_type"] == "quote"
  assert captured_payload["summary_payload"]["core_message_vi"] == "Sư thúc tổ, bây giờ ta nên làm gì?"
  assert "Mỗi frame chỉ viết 1 câu ngắn" in captured_system_prompt
  ```

- [ ] **Step 2: Run test and verify it fails**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_narration.py -q
  ```

  Expected: FAIL because writer does not include `summary_payload` yet.

- [ ] **Step 3: Change `_run_writer_with_context` signature**

  In `app_backend/services/story_agent/_narration.py`, update `_run_writer_with_context` so it accepts:

  ```python
  summary_payload: dict[str, Any] | None = None,
  ```

  Keep existing arguments backward-compatible by defaulting to `None`.

- [ ] **Step 4: Add summary payload to writer prompt payload**

  In the payload passed to `_chat_json`, add:

  ```python
  "summary_payload": summary_payload or {},
  "writer_rules": [
      "Mỗi frame chỉ viết 1 câu ngắn.",
      "Nếu summary_payload.speech_type là quote, giữ core_message_vi trong ngoặc kép nếu câu cuối dùng thoại.",
      "Nếu summary_payload.speech_type là thought, dùng dạng nghĩ thầm khi phù hợp.",
      "Nếu không có thoại, kể hành động hoặc cảm xúc chính, không bịa câu thoại.",
      "Không nhắc OCR, Frame, khung hình, trong ảnh, text.",
      "Không lặp cách mở câu với recent_narrations.",
      "Không dùng đại từ mơ hồ nếu đã có tên nhân vật đáng tin cậy.",
  ],
  ```

- [ ] **Step 5: Tighten system prompt**

  Ensure the system prompt includes this Vietnamese instruction block exactly once:

  ```text
  Mỗi frame chỉ viết 1 câu ngắn cho video kể truyện.
  Nếu có thoại đáng tin cậy, giữ lõi thoại trong ngoặc kép và thêm trạng thái ngắn của người nói.
  Nếu là độc thoại nội tâm, dùng cách diễn đạt nghĩ thầm tự nhiên.
  Nếu không có thoại, chỉ kể hành động, phản ứng hoặc cảm xúc chính.
  Không nhắc OCR, Frame, khung hình, trong ảnh, text, nhân vật chính, nam chính, nữ chính.
  Không lặp cách mở câu với các câu gần nhất.
  ```

- [ ] **Step 6: Pass summary payload from frame pipeline**

  In `app_backend/services/story_agent/_frame.py`, update the writer call:

  ```python
  writer_packet = runtime._run_writer_with_context(
      evidence_packet=evidence_packet,
      context_packet=context_packet,
      recent_narrations=recent_narrations,
      opener_history=opener_history,
      summary_payload=summary_payload,
  )
  ```

  Preserve the existing argument names/order used in the repository.

- [ ] **Step 7: Run writer tests**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_narration.py -q
  ```

  Expected: PASS.

- [ ] **Step 8: Codex prompt review**

  Ask Codex to review `_run_writer_with_context` for over-constraining, missing quote handling, and whether the prompt can cause duplicated OCR quotes.

---

## Wave 3: Post-processing and final check integration

### Task 5: Add narration post-processor

**Owner:** Agent E

**Files:**
- Create: `app_backend/services/story_agent/_narration_postprocess.py`
- Modify: `app_backend/services/story_agent/_frame.py`
- Test: `tests/test_story_agent_narration_postprocess.py`

- [ ] **Step 1: Write failing postprocess tests**

  Create `tests/test_story_agent_narration_postprocess.py`:

  ```python
  from app_backend.services.story_agent._narration_postprocess import postprocess_narration


  def test_postprocess_removes_repeated_opening():
      result = postprocess_narration(
          text="Dương Trần siết chặt tay, Dương Trần siết chặt tay rồi hỏi: \"Bây giờ ta nên làm gì?\"",
          summary_payload={"speaker": "Dương Trần", "speech_type": "quote"},
          context_packet={},
          recent_narrations=[],
          known_names=["Dương Trần"],
          max_chars=180,
      )

      assert result["text_tts"].count("Dương Trần siết chặt tay") == 1
      assert "dedupe" in result["fixes"]


  def test_postprocess_does_not_break_quotes():
      result = postprocess_narration(
          text="Dương Trần sốt ruột hỏi: \"Sư thúc tổ, bây giờ ta nên làm gì?\"",
          summary_payload={"speaker": "Dương Trần", "speech_type": "quote"},
          context_packet={},
          recent_narrations=[],
          known_names=["Dương Trần"],
          max_chars=80,
      )

      assert result["text_tts"].endswith("?\"")
      assert result["text_tts"].count("\"") == 2


  def test_postprocess_removes_technical_tokens():
      result = postprocess_narration(
          text="Trong ảnh OCR cho thấy Dương Trần đang lùi lại.",
          summary_payload={"speaker": "Dương Trần", "speech_type": "action"},
          context_packet={},
          recent_narrations=[],
          known_names=["Dương Trần"],
          max_chars=180,
      )

      assert "OCR" not in result["text_tts"]
      assert "trong ảnh" not in result["text_tts"].lower()
      assert "technical_token" in result["fixes"]
  ```

- [ ] **Step 2: Run tests and verify they fail**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_narration_postprocess.py -q
  ```

  Expected: FAIL because `_narration_postprocess.py` does not exist.

- [ ] **Step 3: Create postprocess module**

  Create `app_backend/services/story_agent/_narration_postprocess.py`:

  ```python
  from __future__ import annotations

  import re
  from typing import Any

  from app_backend.core.domain.ai_pipeline_models import NarrationPostProcessResult


  TECHNICAL_TOKENS = ["OCR", "Frame", "khung hình", "trong ảnh", "text"]
  OCR_NOISE_REPLACEMENTS = {
      "hihi": "cười khẽ",
      "haha": "cười lớn",
      "hehe": "cười khẽ",
      "khụ khụ": "ho sặc",
      "hộc hộc": "thở dốc",
      "phòngngự": "phòng ngự",
      "phòngự": "phòng ngự",
      "linhlực": "linh lực",
      "kimđan": "kim đan",
  }


  def postprocess_narration(
      text: str,
      summary_payload: dict[str, Any] | None,
      context_packet: dict[str, Any] | None,
      recent_narrations: list[str] | None,
      known_names: list[str] | None,
      max_chars: int = 240,
  ) -> dict[str, Any]:
      original = _clean_spacing(text)
      current = original
      fixes: list[str] = []
      flags: list[str] = []

      current, noise_changed = _replace_ocr_noise(current)
      if noise_changed:
          fixes.append("ocr_noise")

      current, technical_changed = _remove_technical_tokens(current)
      if technical_changed:
          fixes.append("technical_token")

      current, dedupe_changed = _dedupe_repeated_clauses(current)
      if dedupe_changed:
          fixes.append("dedupe")

      current, opener_changed = _remove_repeated_recent_opener(current, recent_narrations or [])
      if opener_changed:
          fixes.append("repeated_opener")

      current, trim_changed = _quote_safe_trim(current, max_chars)
      if trim_changed:
          fixes.append("trim")
          flags.append("TRIMMED_TO_LIMIT")

      current = _clean_spacing(current)
      result = NarrationPostProcessResult(
          text_tts=current,
          changed=current != original,
          fixes=fixes,
          flags=flags,
      )
      return result.model_dump() if hasattr(result, "model_dump") else result.dict()


  def _replace_ocr_noise(text: str) -> tuple[str, bool]:
      current = text
      for source, target in OCR_NOISE_REPLACEMENTS.items():
          current = re.sub(re.escape(source), target, current, flags=re.IGNORECASE)
      return current, current != text


  def _remove_technical_tokens(text: str) -> tuple[str, bool]:
      current = text
      for token in TECHNICAL_TOKENS:
          current = re.sub(re.escape(token), "", current, flags=re.IGNORECASE)
      current = re.sub(r"\s+cho thấy\s+", " ", current, flags=re.IGNORECASE)
      return _clean_spacing(current), current != text


  def _dedupe_repeated_clauses(text: str) -> tuple[str, bool]:
      parts = [part.strip() for part in re.split(r"(,|;| rồi | và )", text) if part.strip()]
      if len(parts) < 3:
          return text, False
      seen: set[str] = set()
      output: list[str] = []
      changed = False
      for part in parts:
          key = _dedupe_key(part)
          if len(key) > 12 and key in seen:
              changed = True
              continue
          if key:
              seen.add(key)
          output.append(part)
      return _clean_spacing(" ".join(output).replace(" ,", ",")), changed


  def _remove_repeated_recent_opener(text: str, recent_narrations: list[str]) -> tuple[str, bool]:
      opener = _first_words(text, 4)
      if not opener:
          return text, False
      for narration in recent_narrations[-3:]:
          if _first_words(narration, 4).lower() == opener.lower():
              comma_index = text.find(",")
              if 0 < comma_index < 80:
                  return _clean_spacing(text[comma_index + 1 :]), True
      return text, False


  def _quote_safe_trim(text: str, max_chars: int) -> tuple[str, bool]:
      if max_chars <= 0 or len(text) <= max_chars:
          return text, False
      quote_count = text.count('"')
      if quote_count >= 2:
          first = text.find('"')
          last = text.rfind('"')
          quoted = text[first : last + 1]
          prefix_budget = max(0, max_chars - len(quoted) - 1)
          prefix = text[:first].strip()
          if len(prefix) > prefix_budget:
              prefix = prefix[:prefix_budget].rsplit(" ", 1)[0].rstrip(" ,")
          return _clean_spacing(f"{prefix} {quoted}"), True
      trimmed = text[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:")
      if trimmed and trimmed[-1] not in ".!?\"”":
          trimmed += "."
      return trimmed, True


  def _first_words(text: str, count: int) -> str:
      return " ".join(_clean_spacing(text).split()[:count])


  def _dedupe_key(text: str) -> str:
      return re.sub(r"[^\wÀ-ỹ]+", "", text.lower())


  def _clean_spacing(text: str) -> str:
      return " ".join(str(text or "").replace("\n", " ").split()).strip()
  ```

- [ ] **Step 4: Run postprocess tests**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_narration_postprocess.py -q
  ```

  Expected: PASS.

- [ ] **Step 5: Wire postprocess before final check**

  In `app_backend/services/story_agent/_frame.py`, after writer text fallback and before `_run_final_check`, import:

  ```python
  from app_backend.services.story_agent._narration_postprocess import postprocess_narration
  ```

  Then call:

  ```python
  known_names = list(summary_payload.get("character_refs") or [])
  postprocess_result = postprocess_narration(
      text=text_tts,
      summary_payload=summary_payload,
      context_packet=context_packet,
      recent_narrations=recent_narrations,
      known_names=known_names,
      max_chars=int(context_packet.get("target_text_shape", {}).get("max_chars") or 240),
  )
  text_tts = postprocess_result["text_tts"] or text_tts
  ```

  Ensure `pipeline_state` includes:

  ```python
  "postprocess_result": postprocess_result,
  ```

- [ ] **Step 6: Run combined tests**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_summary.py tests/test_story_agent_narration_postprocess.py tests/test_story_agent_narration.py -q
  ```

  Expected: PASS.

- [ ] **Step 7: Codex checkpoint review**

  Ask Codex to review summary + writer + postprocess integration for duplicate quote risks and Vietnamese text corruption.

---

## Wave 4: State, character continuity, and progress

### Task 6: Wire working state and character registry into vision/writer

**Owner:** Agent F

**Files:**
- Modify: `app_backend/services/story_agent/_frame.py`
- Modify: `app_backend/services/story_agent/_vision.py`
- Modify: `app_backend/services/story_agent/_state.py`
- Test: `tests/test_comic_narrate_runtime.py`
- Test: `tests/test_story_agent_state_helpers.py`

- [ ] **Step 1: Add failing runtime test for vision receiving state**

  In `tests/test_comic_narrate_runtime.py`, add a test that monkeypatches `_run_comic_ocr_vision` and asserts it receives `working_state` and `character_registry`.

  Assertion shape:

  ```python
  assert captured_kwargs["working_state"]["current_scene"] == "đại điện"
  assert "Dương Trần" in captured_kwargs["character_registry"]
  ```

- [ ] **Step 2: Run focused test and verify failure**

  Run:

  ```powershell
  python -m pytest tests/test_comic_narrate_runtime.py -q
  ```

  Expected: FAIL because current frame path does not pass those keyword arguments.

- [ ] **Step 3: Pass state into vision call**

  In `app_backend/services/story_agent/_frame.py`, change the vision call from the minimal form to:

  ```python
  vision_raw = runtime._run_comic_ocr_vision(
      image_path=image_path,
      frame_index=row_index,
      total_frames=len(rows),
      working_state=working_memory,
      character_registry=character_registry_dict,
  )
  ```

  If `_run_comic_ocr_vision` signature already supports these arguments, no change is needed in `_vision.py`. If not, add optional parameters there and incorporate them into the existing prompt payload.

- [ ] **Step 4: Ensure writer receives locked refs**

  In `_frame.py`, ensure `character_registry_dict`, `summary_payload["character_refs"]`, and `context_packet["character_reference_lock"]` are available in the writer payload. If `_run_writer_with_context` does not already include `character_reference_lock`, add it to the writer payload.

- [ ] **Step 5: Update working state merge**

  In `app_backend/services/story_agent/_state.py`, when updating state from `frame_output`, read nested fields:

  ```python
  writer_packet = frame_output.get("writer_packet") or {}
  context_packet = frame_output.get("context_packet") or {}
  summary_payload = frame_output.get("summary_payload") or {}
  used_refs = writer_packet.get("used_character_refs") or frame_output.get("used_character_refs") or []
  summary_refs = summary_payload.get("character_refs") or []
  ```

  Merge refs without replacing existing memory.

- [ ] **Step 6: Add merge preservation test**

  In `tests/test_story_agent_state_helpers.py`, add a test that starts with existing `character_reference_memory` and asserts a frame update appends a new ref without deleting the existing key.

  Assertion shape:

  ```python
  assert "old-character" in updated_state["character_reference_memory"]
  assert "Dương Trần" in str(updated_state["character_reference_memory"])
  ```

- [ ] **Step 7: Run state/runtime tests**

  Run:

  ```powershell
  python -m pytest tests/test_comic_narrate_runtime.py tests/test_story_agent_state_helpers.py -q
  ```

  Expected: PASS.

---

### Task 7: Simplify progress semantics while preserving technical detail

**Owner:** Agent H

**Files:**
- Modify: `app_backend/services/story_agent/_frame.py`
- Modify: `app_backend/jobs/manager.py` only if frontend-facing labels are derived there
- Test: `tests/test_comic_narrate_runtime.py` or `tests/test_jobs.py`

- [ ] **Step 1: Add progress mapping test**

  Add a focused test that collects progress callback details during a mocked single-frame run and asserts technical stages include at least:

  ```python
  assert "vision" in stages
  assert "summary" in stages
  assert "writer" in stages
  assert "postprocess" in stages
  assert "final_check" in stages
  ```

  Also assert user-facing label mapping if the code exposes it:

  ```python
  assert detail["display_stage"] in {
      "Đang phân tích hình ảnh",
      "Đang viết lời kể",
      "Đang kiểm tra kết quả",
      "Đã hoàn tất frame",
  }
  ```

- [ ] **Step 2: Run test and verify failure**

  Run:

  ```powershell
  python -m pytest tests/test_comic_narrate_runtime.py -q
  ```

  Expected: FAIL because `summary`, `postprocess`, or display labels are absent.

- [ ] **Step 3: Add display stage mapping**

  In `_frame.py` or the existing progress helper, add:

  ```python
  DISPLAY_STAGE_LABELS = {
      "vision": "Đang phân tích hình ảnh",
      "summary": "Đang phân tích hình ảnh",
      "context_engine": "Đang viết lời kể",
      "writer": "Đang viết lời kể",
      "postprocess": "Đang viết lời kể",
      "final_check": "Đang kiểm tra kết quả",
      "repair": "Đang kiểm tra kết quả",
      "save": "Đã hoàn tất frame",
  }
  ```

  Ensure progress detail includes:

  ```python
  "display_stage": DISPLAY_STAGE_LABELS.get(stage, message)
  ```

- [ ] **Step 4: Emit summary and postprocess stages**

  In `_frame.py`, emit progress around the new steps:

  ```python
  runtime._progress_stage(row_index, len(rows), "summary", "Đang tóm tắt nội dung khung truyện", progress_callback)
  runtime._progress_stage(row_index, len(rows), "postprocess", "Đang làm sạch lời kể", progress_callback)
  ```

  Match the actual helper signature in the file.

- [ ] **Step 5: Run progress tests**

  Run:

  ```powershell
  python -m pytest tests/test_comic_narrate_runtime.py tests/test_jobs.py -q
  ```

  Expected: PASS.

---

## Wave 5: Cleanup and integration verification

### Task 8: Clean stale tests and legacy writer paths safely

**Owner:** Agent G + Codex review

**Files:**
- Modify: `app_backend/services/story_agent/_narration.py`
- Modify: `tests/test_comic_narrate_runtime.py`
- Modify: `tests/test_story_agent_narration.py`

- [ ] **Step 1: Search references before cleanup**

  Use search tools to list references to:

  ```text
  _run_comic_text_final_writer
  _run_story_narration_writer
  debug_text
  text_roles
  ```

  Classify each reference as runtime, test, or dead.

- [ ] **Step 2: Update stale tests to runtime path**

  If tests mock `_run_comic_text_final_writer` but runtime uses `_run_writer_with_context`, change the mock to `_run_writer_with_context` and assert fields actually saved in `pipeline_state`:

  ```python
  assert "summary_payload" in pipeline_state
  assert "writer_packet" in pipeline_state
  assert "postprocess_result" in pipeline_state
  assert "final_check" in pipeline_state
  assert pipeline_state["text_tts"]
  ```

- [ ] **Step 3: Do not delete legacy functions until tests pass**

  First run:

  ```powershell
  python -m pytest tests/test_comic_narrate_runtime.py tests/test_story_agent_narration.py -q
  ```

  Expected: PASS.

- [ ] **Step 4: Remove only provably dead functions**

  If a function has zero runtime and zero test references after Step 2, delete it. If uncertain, keep it and add a short deprecation note in the audit report, not a code comment.

- [ ] **Step 5: Run focused tests after cleanup**

  Run:

  ```powershell
  python -m pytest tests/test_comic_narrate_runtime.py tests/test_story_agent_narration.py tests/test_story_agent_summary.py tests/test_story_agent_narration_postprocess.py -q
  ```

  Expected: PASS.

- [ ] **Step 6: Codex cleanup review**

  Ask Codex to review cleanup for accidental deletion of runtime paths or stale tests that still assert old behavior.

---

### Task 9: Integration test suite for narration quality invariants

**Owner:** Agent I

**Files:**
- Modify: `tests/test_comic_narrate_runtime.py`
- Modify: `tests/test_story_agent_narration.py`
- Modify: `tests/test_story_agent_narration_postprocess.py`

- [ ] **Step 1: Add quote non-duplication test**

  Add a test where writer returns text already containing the OCR quote and assert final `text_tts` contains the quote only once:

  ```python
  quote = "Sư thúc tổ, bây giờ ta nên làm gì?"
  assert result["pipeline_state"]["text_tts"].count(quote) == 1
  ```

- [ ] **Step 2: Add no-dialogue no-fake-quote test**

  Add a test where vision has no OCR blocks and writer output should not contain `"`:

  ```python
  assert '"' not in result["pipeline_state"]["text_tts"]
  ```

- [ ] **Step 3: Add repeated opener invariant**

  Simulate recent narrations with the same first four words and assert final text changes opener or removes repeated lead:

  ```python
  assert not result["pipeline_state"]["text_tts"].startswith("Dương Trần siết chặt")
  ```

- [ ] **Step 4: Add technical token invariant**

  Assert final text does not contain:

  ```python
  forbidden = ["OCR", "Frame", "khung hình", "trong ảnh", "text"]
  assert not any(token.lower() in text.lower() for token in forbidden)
  ```

- [ ] **Step 5: Add low-confidence caution invariant**

  When vision returns `OCR_LOW_CONF`, assert summary flags preserve it and final text does not quote the low-confidence OCR string:

  ```python
  assert "OCR_LOW_CONF" in result["pipeline_state"]["summary_payload"]["flags"]
  assert "Không đọc rõ chữ" not in result["pipeline_state"]["text_tts"]
  ```

- [ ] **Step 6: Run focused integration tests**

  Run:

  ```powershell
  python -m pytest tests/test_comic_narrate_runtime.py tests/test_story_agent_narration.py tests/test_story_agent_narration_postprocess.py -q
  ```

  Expected: PASS.

---

### Task 10: Final verification and review gate

**Owner:** Main session + Codex + reviewers

**Files:**
- All files changed in previous tasks.

- [ ] **Step 1: Run focused narration suite**

  Run:

  ```powershell
  python -m pytest tests/test_story_agent_summary.py tests/test_story_agent_narration_postprocess.py tests/test_story_agent_narration.py tests/test_comic_narrate_runtime.py tests/test_story_agent_state_helpers.py -q
  ```

  Expected: PASS.

- [ ] **Step 2: Run backend regression tests**

  Run:

  ```powershell
  python -m pytest tests -q
  ```

  Expected: PASS. If unrelated existing failures appear, record exact failing tests and confirm whether they existed before this plan.

- [ ] **Step 3: Run lint**

  Run:

  ```powershell
  python -m flake8 app_backend tests
  ```

  Expected: PASS.

- [ ] **Step 4: Run Codex final review**

  Ask Codex to review all narration pipeline changes with this checklist:

  ```text
  - Runtime path is exactly Vision -> Summary -> Context -> Writer -> Postprocess -> FinalCheck -> Repair/Save.
  - No duplicate OCR quote behavior.
  - Low-confidence OCR is not quoted as fact.
  - State merge preserves continuity.
  - Tests target the actual runtime path.
  - Progress labels are user-friendly while technical stages remain available.
  - No dead legacy path still confuses runtime tests.
  ```

- [ ] **Step 5: Run Python reviewer**

  Ask Python reviewer to check typing, Pydantic compatibility, mutation/merge behavior, and test quality.

- [ ] **Step 6: Run security reviewer**

  Ask security reviewer to check AI payload handling, image path handling, untrusted OCR text handling, and prompt/data leakage risks.

- [ ] **Step 7: Report final status**

  Report:

  ```text
  Changed files:
  - ...

  Tests run:
  - ... PASS

  Review results:
  - Codex: ...
  - Python reviewer: ...
  - Security reviewer: ...

  Known follow-ups:
  - ...
  ```

---

## Self-review checklist

- Spec coverage:
  - Summary payload: Task 2, Task 3.
  - Writer prompt rewrite: Task 4.
  - Narration post-process: Task 5.
  - Character/working state wiring: Task 6.
  - Progress simplification: Task 7.
  - Legacy cleanup: Task 8.
  - Integration/eval: Task 9, Task 10.
  - Codex/reviewer gates: Task 1, Task 4, Task 5, Task 8, Task 10.

- Placeholder scan:
  - No task says TBD/TODO/implement later.
  - Each code-writing task includes concrete file paths, code, commands, and expected results.

- Type consistency:
  - `SummaryPayload`, `WriterOutputPayload`, and `NarrationPostProcessResult` are defined in Task 2 before use.
  - `build_summary_payload` returns `dict[str, Any]` and is used consistently as `summary_payload`.
  - `postprocess_narration` returns `dict[str, Any]` and stores `postprocess_result` in `pipeline_state`.

---

## Handoff recommendation

Use **Subagent-Driven execution**. Dispatch one worker per task, review after each task, and only run cleanup after the new runtime path has passing focused tests.
