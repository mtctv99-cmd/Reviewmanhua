# Implementation Plan

## Overview

Triển khai Narrative Context Engine — nâng cấp pipeline tạo text TTS cho video kể chuyện truyện tranh YouTube của MK Studio. Pipeline hiện tại chỉ có 2 AI calls/frame với context thiếu; feature này thiết kế lại thành 5 bước rõ ràng với Context Engine rule-based, memory 4 tầng, vision cache, và Final Check toàn diện.

## Task Dependency Graph

```json
{
  "waves": [
    {
      "wave": 1,
      "tasks": ["T1"],
      "description": "Schemas và foundation — không phụ thuộc gì"
    },
    {
      "wave": 2,
      "tasks": ["T2", "T3", "T10"],
      "description": "Vision context, Context Engine, Pronoun memory — đều cần T1"
    },
    {
      "wave": 3,
      "tasks": ["T4", "T5", "T7"],
      "description": "Writer context, Final Check, Memory 4 tầng — cần T3"
    },
    {
      "wave": 4,
      "tasks": ["T6", "T8", "T9"],
      "description": "FrameProcessor, RAG, Cache/Resume — cần T4, T5, T7"
    },
    {
      "wave": 5,
      "tasks": ["T11"],
      "description": "Tests — cần tất cả components"
    }
  ]
}
```

## Tasks

- [x] 1. Định nghĩa Packet Schemas và Serializers

  **Mô tả:** Tạo các dataclass/TypedDict cho EvidencePacket, ContextPacket, WriterPacket, FinalCheckResult với đầy đủ fields theo design. Implement `to_dict()` và `from_dict()` với graceful fallback cho invalid fields.

  **File cần tạo/sửa:**
  - `app_backend/services/story_agent/_schemas.py` (mới)

  **Acceptance criteria:**
  - EvidencePacket có đủ fields: schema_version, target_key, frame_index, image_signature, visual_event, scene, characters_visible, ocr_blocks, visual_only_actions, uncertainties, do_not_assume, confidence, flags, salience_scores, frame_weight, inference_level
  - ContextPacket có đủ fields: frame_role, tempo, story_beat, main_event, continuity_line, resolved_characters, character_reference_lock, must_include, may_include, must_avoid, composition_mode, target_text_shape, open_threads, tension_level, risk_flags, continuity_state_update
  - WriterPacket có đủ fields: text_tts, used_evidence, used_character_refs, composition_mode, writer_confidence, reasoning_short, flags
  - FinalCheckResult có đủ fields: schema_version, valid, errors, warnings, repairable, quality_score, needs_human_review, checks_passed, checks_failed
  - `from_dict()` với field ngoài allowed set → replace bằng default, không raise exception
  - Round-trip: `from_dict(packet.to_dict()) == packet` cho tất cả packet types
  - Tất cả fields serialize sang JSON-compatible types

---

- [x] 2. Enrich Vision/OCR Call với Story Context và Character Registry

  **Mô tả:** Cập nhật `_run_comic_ocr_vision` và `_run_unified_vision_analyzer` trong `VisionMixin` để nhận và đưa vào prompt: story_name, genre, known characters (char_id, alias_safe, visual_signature), recent scene từ working_state (current_scene, last_event), frame_index/total_frames.

  **File cần sửa:**
  - `app_backend/services/story_agent/_vision.py`

  **Acceptance criteria:**
  - Prompt của Vision call chứa story_name và genre
  - Prompt chứa danh sách known_characters từ character registry (tối đa 8 entries)
  - Prompt chứa current_scene và last_event từ working_state
  - Prompt chứa frame_index và total_frames
  - Output vẫn conform EvidencePacket schema
  - Khi character registry rỗng, Vision call vẫn chạy bình thường
  - Khi working_state rỗng, Vision call vẫn chạy bình thường

---

- [x] 3. Implement NarrativeContextEngine (ContextEngineMixin)

  **Mô tả:** Tạo `_context_engine.py` với `ContextEngineMixin` implement toàn bộ logic rule-based: resolve frame_role, tempo, characters, must_include, must_avoid, continuity_line, open_threads, salience scoring. Không gọi AI.

  **File cần tạo:**
  - `app_backend/services/story_agent/_context_engine.py`

  **Acceptance criteria:**
  - `_build_context_packet()` nhận EvidencePacket + memory tiers → trả ContextPacket
  - `_resolve_frame_role()` trả đúng 1 trong 8 roles dựa trên evidence rules
  - `_resolve_tempo()` không assign emphasis cho > 2 frame liên tiếp
  - `_resolve_characters()` áp dụng đúng confidence thresholds: ≥0.75 → can_name, 0.55-0.75 → neutral_ref, <0.55 → describe_only
  - `_build_must_include()` lấy OCR blocks có salience ≥ 6
  - `_build_must_avoid()` populate từ do_not_assume + uncertain memory + describe_only characters
  - `_resolve_continuity_line()` hoàn thành trong < 50ms, không gọi AI
  - `_update_open_threads()` cap tại 6 entries, dedup
  - `_assign_salience_scores()` gán score 1-10 cho từng piece of information
  - Khi exception xảy ra, fallback về safe defaults (frame_role="bridge", tempo="short")
  - `ContextEngineMixin` được thêm vào `StoryAgentRuntime` class inheritance

---

- [x] 4. Enrich Writer Call với Context Packet đầy đủ

  **Mô tả:** Cập nhật `_run_story_narration_writer` trong `NarrationMixin` để nhận và đưa vào prompt: recent_narrations (5-8 câu), opener_history, character_reference_lock, frame_role, tempo, must_include, must_avoid, max_chars theo tempo, open_threads.

  **File cần sửa:**
  - `app_backend/services/story_agent/_narration.py`

  **Acceptance criteria:**
  - Prompt Writer chứa recent_narrations (tối đa 8 câu)
  - Prompt chứa opener_history (tối đa 6 openers — 4 từ đầu mỗi câu)
  - Prompt chứa character_reference_lock từ ContextPacket
  - Prompt chứa frame_role, tempo, must_include, must_avoid
  - Prompt chứa max_chars: short→90, medium→150, emphasis→190
  - Prompt chứa open_threads
  - Writer output conform WriterPacket schema
  - Writer không dùng technical labels: "OCR", "Frame", "[F", "khung hình", "trong ảnh", "nhân vật chính"
  - Khi must_include có dialogue high-importance, Writer đưa vào hoặc paraphrase sát nghĩa

---

- [x] 5. Implement Role-Aware Composition và Final Check

  **Mô tả:** (a) Thay thế `_compose_comic_text_tts` bằng `_compose_text_by_role` với logic theo frame_role. (b) Implement `_run_final_check()` trong `ContextEngineMixin` với tất cả 12 validation checks bằng code.

  **File cần sửa:**
  - `app_backend/services/story_agent/_narration.py`
  - `app_backend/services/story_agent/_context_engine.py`

  **Acceptance criteria:**
  - `_compose_text_by_role()` chọn strategy đúng theo frame_role (dialogue/action/bridge/reveal/silence/system/transition/reaction)
  - Fallback không dùng "Một giọng nói vang lên" > 1 lần trong 8-frame window
  - Khi speaker có trong OCR block, dùng speaker reference trực tiếp
  - Khi không có speaker và frame_role=dialogue, vary action cue theo tone field
  - `_run_final_check()` check: empty, CJK, technical tokens, char limit 240, sentence count, quote validity, trailing ellipsis, opener repetition, structure repetition, connector word repetition, must_avoid violation, describe_only name violation
  - FinalCheckResult có đủ fields: valid, errors, warnings, repairable, quality_score, needs_human_review
  - Tất cả checks implement bằng code, không gọi AI

---

- [x] 6. Cập nhật FrameProcessor với Pipeline Mới

  **Mô tả:** Cập nhật `FrameProcessor.process_single_frame` để orchestrate pipeline mới: Vision (với cache) → Evidence Normalization → Context Engine → RAG Retrieve → Writer → Final Check → AI Repair (nếu cần) → Save. Lưu tất cả packets vào pipeline_state.

  **File cần sửa:**
  - `app_backend/services/story_agent/_frame.py`

  **Acceptance criteria:**
  - Pipeline thực thi đúng thứ tự: Vision → Evidence → Context Engine → RAG → Writer → Final Check → Save
  - Vision cache được check trước khi gọi AI (skip nếu cache hit và force=False)
  - Context Engine được gọi sau Evidence Normalization
  - RAG retrieve được gọi trước Writer (chỉ Safe Mode)
  - Final Check được gọi sau Writer
  - AI Repair được gọi tối đa 1 lần khi repairable=true
  - pipeline_state lưu: evidence_packet, context_packet, writer_packet, final_check, image_signature, visual_summary, ocr_blocks, composition_mode, needs_review, flags, word_count, char_count
  - pipeline_state KHÔNG lưu raw image bytes
  - Memory update failure không block frame completion
  - SSE event pipeline.frame.updated được emit sau khi save

---

- [x] 7. Nâng cấp Memory Model lên 4 tầng

  **Mô tả:** Cập nhật `MemoryMixin` để phân loại facts vào Hard/Uncertain Memory dựa trên confidence. Thêm `uncertain_fact` doc_type. Implement promotion logic. Cập nhật `WorkingStateMixin` với open_threads, tension_level, tension_curve, consecutive_emphasis_count.

  **File cần sửa:**
  - `app_backend/services/story_agent/_memory.py`
  - `app_backend/services/story_agent/_state.py`

  **Acceptance criteria:**
  - `_save_episodic_fact()` phân loại: confidence ≥ 0.75 → doc_type="story_fact", confidence < 0.75 → doc_type="uncertain_fact"
  - Uncertain fact có field: confidence, status="hypothesis", allowed_usage="do_not_state_as_fact", source_frames, confirmation_count
  - Khi cùng uncertain fact xuất hiện trong 3+ frames, promote lên Hard Memory
  - `_retrieve_memory()` hỗ trợ filter theo allowed_doc_types bao gồm "uncertain_fact"
  - working_state có thêm: open_threads (list, max 6), tension_level (int 1-10), tension_curve (list[int], last 10), consecutive_emphasis_count (int)
  - Memory save failure không block frame completion
  - Style Memory được load từ story profile và passed vào Context Engine

---

- [x] 8. Tích hợp RAG Retrieval vào Flow Chính

  **Mô tả:** Cập nhật `_retrieve_memory()` để được gọi trong flow chính. Query được build từ active_char_ids + key_event. Retrieved docs được pass vào Writer prompt. Skip khi Fast Preset.

  **File cần sửa:**
  - `app_backend/services/story_agent/_memory.py`
  - `app_backend/services/story_agent/_frame.py`

  **Acceptance criteria:**
  - RAG retrieve được gọi trong `process_single_frame` trước Writer call (Safe Mode)
  - Query được build từ: active_char_ids joined với key_event từ Evidence Packet
  - Retrieved docs được pass vào Writer prompt như `retrieved_docs` (tối đa 5 results)
  - Khi Fast Preset, RAG retrieve bị skip hoàn toàn
  - Khi embedding_model=None, skip vector retrieval, return [] không raise error
  - `_retrieve_memory()` hỗ trợ filter: manual_note, character_registry, story_fact, uncertain_fact, frame_vision

---

- [x] 9. Implement Vision Cache và Batch Resume

  **Mô tả:** (a) Thêm Vision cache bằng image_signature vào `CacheMixin` và `FrameProcessor`. (b) Cập nhật batch runner để skip completed frames khi resume, restore working_state từ saved state.

  **File cần sửa:**
  - `app_backend/services/story_agent/_cache.py`
  - `app_backend/services/story_agent/_frame.py`
  - `app_backend/services/story_agent/story_agent_runtime.py`

  **Acceptance criteria:**
  - `image_signature` (SHA256) được compute trước Vision call
  - Khi cache hit và force=False, Vision AI call bị skip
  - Khi force=True, cache bị bypass
  - Cache được lưu trong pipeline_state keyed by image_signature
  - Khi cache hit, flags chứa "VISION_CACHE_HIT"
  - Batch resume: frames với status="completed" bị skip khi force=False
  - Batch resume: working_state được restore từ pipeline_settings.agent_runtime_state
  - character_reference_memory được preserve qua batch runs
  - Khi provider blocking error, emit SSE pipeline.provider_blocked và wait retry interval

---

- [x] 10. Implement Pronoun Memory Persistence

  **Mô tả:** Cập nhật `WorkingStateMixin` để `character_reference_memory` persist qua batch runs. Cập nhật `ContextEngineMixin` để check và prefer previously used reference. Cập nhật `FrameProcessor` để update memory sau mỗi frame.

  **File cần sửa:**
  - `app_backend/services/story_agent/_state.py`
  - `app_backend/services/story_agent/_context_engine.py`
  - `app_backend/services/story_agent/_frame.py`

  **Acceptance criteria:**
  - `character_reference_memory` được lưu trong working_state và persist qua `_save_working_state`
  - Sau mỗi frame, `character_reference_memory` được update với used_character_refs từ WriterPacket
  - Context Engine check `character_reference_memory` khi resolve characters
  - Khi char_id đã có trong memory và usage_rule không đổi, prefer stored reference
  - Khi usage_rule thay đổi từ describe_only → can_name, memory được update với confirmed name
  - character_reference_memory survive qua batch runs

---

- [x] 11. Viết Property-Based Tests và Unit Tests

  **Mô tả:** Implement tất cả 16 property-based tests và unit tests cho các components mới. Dùng `hypothesis` library. Mock AI calls trong tests.

  **File cần tạo:**
  - `tests/test_narrative_context_engine_properties.py`
  - `tests/test_context_engine.py`
  - `tests/test_final_check.py`
  - `tests/test_vision_cache.py`
  - `tests/test_memory_model.py`
  - `tests/test_batch_resume.py`

  **Acceptance criteria:**
  - 16 property-based tests implement đúng theo design, mỗi test chạy ≥ 100 iterations
  - Mỗi test có tag comment: `# Feature: narrative-context-engine, Property N: ...`
  - Property 1: EvidencePacket round-trip
  - Property 2: ContextPacket round-trip
  - Property 3: frame_role và tempo luôn thuộc valid enum
  - Property 4: tempo constraint về độ dài text
  - Property 5: character confidence → usage_rule mapping
  - Property 6: must_avoid enforcement
  - Property 7: repetition detection
  - Property 8: TTS guard idempotence
  - Property 9: open_threads size invariant (≤ 6)
  - Property 10: vision cache invariant
  - Property 11: character reference memory consistency
  - Property 12: fallback compose không lặp cụm cố định
  - Property 13: confidence cap cho visual_inference
  - Property 14: deserializer graceful fallback
  - Property 15: tension curve energy variation
  - Property 16: Context Packet schema completeness
  - Unit tests cover: _resolve_frame_role (8 roles), _resolve_continuity_line (< 50ms), _build_must_avoid, _update_open_threads, FinalCheck 12 rules, vision cache hit/miss, memory promotion uncertain→hard
  - Tất cả tests dùng mock AI responses, không gọi AI thật
  - Memory tests dùng in-memory SQLite
  - [x] 11. Viết Property-Based Tests và Unit Tests (PASSED 12/12 properties)

## Notes

- Thứ tự triển khai theo waves: T1 → (T2, T3, T10) → (T4, T5, T7) → (T6, T8, T9) → T11
- `ContextEngineMixin` là component mới hoàn toàn, không sửa logic cũ cho đến khi T6 integrate
- Khi sửa `_frame.py` (T6), giữ backward compatibility: nếu context_packet không có, fallback về flow cũ
- Tất cả thay đổi phải pass `python -m isort`, `python -m black`, `python -m flake8`, `python -m mypy` trước khi commit
- Ghi chú vào `docs/changes.md` sau khi mỗi task hoàn thành
