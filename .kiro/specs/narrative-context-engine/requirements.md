# Requirements Document

## Introduction

Narrative Context Engine là một lớp trung tâm mới trong pipeline tạo text TTS cho video kể chuyện truyện tranh YouTube của MK Studio. Pipeline hiện tại (`_frame.py`) chỉ có 2 AI calls/frame (Vision/OCR + Writer) với context rất thiếu: Vision không biết story context hay character registry, Writer không có recent_narrations, opener_history, character_reference_lock, frame_role hay must_include. Memory 1 tầng không phân biệt confidence, RAG được build nhưng không được retrieve trong flow chính, và text final được ghép cơ học.

Feature này thiết kế lại pipeline thành 4 bước rõ ràng: **Vision → Evidence → Narrative Context Engine → Writer → Final Check**, với Context Engine là lớp quyết định frame_role, tempo, character resolution, must_include/must_avoid, và continuity. Memory được nâng lên 4 tầng (Hard/Working/Uncertain/Style). Repetition check được mở rộng. continuity_resolver được chuyển sang rule-based. Toàn bộ packets được lưu vào pipeline_state để debug.

App là Electron desktop app, backend Python (FastAPI), frontend React/TypeScript. Pipeline chạy trong `StoryAgentRuntime` (orchestrator) với các Mixin: `VisionMixin`, `NarrationMixin`, `EvidenceMixin`, `DirectorMixin`, `MemoryMixin`, `WorkingStateMixin`, `CharacterRegistryMixin`, `TtsGuardMixin`.

---

## Glossary

- **StoryAgentRuntime**: Orchestrator chính điều phối toàn bộ pipeline xử lý frame trong `story_agent_runtime.py`.
- **FrameProcessor**: Class trong `_frame.py` thực thi `process_single_frame` — luồng xử lý từng frame.
- **Evidence Packet**: JSON schema chuẩn hóa output của Vision/OCR Agent, chứa bằng chứng thô từ ảnh.
- **Context Packet**: JSON schema output của Narrative Context Engine, chứa frame_role, tempo, resolved_characters, must_include, must_avoid, continuity_line.
- **Writer Packet**: JSON schema output của Writer Agent, chứa text_tts cuối cùng.
- **Final Check**: Bước validator (ưu tiên code, AI khi repair) kiểm tra text_tts trước khi lưu.
- **Frame Role**: Phân loại vai trò của frame trong mạch truyện: `action | dialogue | reaction | reveal | bridge | silence | system | transition`.
- **Tempo**: Phân loại độ dài mục tiêu của text: `short` (50–90 ký tự) | `medium` (90–150 ký tự) | `emphasis` (120–190 ký tự, tối đa 2 câu).
- **Hard Memory**: Dữ kiện đã xác nhận (confidence >= 0.75, status="confirmed") — Writer được dùng như sự thật.
- **Working Memory**: Trí nhớ ngắn hạn 5–10 frame gần nhất, current_scene, open_threads.
- **Uncertain Memory**: Giả thuyết chưa chắc (confidence < 0.75, status="hypothesis", allowed_usage="do_not_state_as_fact").
- **Style Memory**: Cấu hình văn phong: forbidden_openers, pronoun_policy, max_chars, tone.
- **Character Reference Lock**: Bảng khóa cách gọi nhân vật theo char_id, gồm first_label, short_label, forbidden_refs.
- **must_include**: Danh sách thông tin bắt buộc Writer phải đưa vào text_tts (thoại high importance, sự kiện chính).
- **must_avoid**: Danh sách khẳng định Writer tuyệt đối không được viết (thông tin chưa chắc, giả thuyết).
- **Safe Mode**: Chế độ mặc định: mỗi frame xử lý tuần tự Vision → Context → Writer → Check → Save.
- **Fast Preset**: Chế độ nhanh: bỏ qua RAG retrieve, bỏ qua AI repair.
- **pipeline_state**: Dict lưu toàn bộ trạng thái và packets của frame sau khi xử lý xong.
- **SSE**: Server-Sent Events — cơ chế UI nhận cập nhật từng frame real-time.
- **RAG**: Retrieval-Augmented Generation — hệ thống retrieve memory docs bằng vector embedding.
- **Opener History**: Danh sách 4 từ đầu của các câu narration gần nhất, dùng để tránh lặp cấu trúc mở đầu.
- **Continuity Line**: Gợi ý nối mạch từ Context Engine cho Writer, không phải text final hoàn chỉnh.
- **Chunk Planner**: Cơ chế nhìn trước 6–10 frame để phân nhịp (phase sau, không thuộc scope hiện tại).
- **image_signature**: Hash SHA256 của ảnh frame, dùng để cache và dedup.
- **project_uid**: Định danh duy nhất của project trong hệ thống.
- **story_id**: Định danh duy nhất của story context trong database.

---

## Requirements

### Requirement 1: Narrative Context Engine — Lớp trung tâm pipeline

**User Story:** As a content creator, I want a dedicated Context Engine layer between Vision and Writer, so that the Writer always receives structured, pre-resolved context instead of raw OCR data.

#### Acceptance Criteria

1. THE `NarrativeContextEngine` SHALL accept an Evidence Packet, Working Memory, Hard Memory, Uncertain Memory, Style Memory, and retrieved RAG docs as input, and produce a Context Packet as output.
2. WHEN `process_single_frame` is called, THE `FrameProcessor` SHALL execute stages in order: Vision/OCR → Evidence Normalization → Context Engine → Writer → Final Check → Save.
3. THE `Context Packet` SHALL contain at minimum: `frame_role`, `tempo`, `story_beat`, `main_event`, `continuity_line`, `resolved_characters`, `must_include`, `must_avoid`, `composition_mode`, `target_text_shape`, and `risk_flags`.
4. THE `NarrativeContextEngine` SHALL NOT write a complete text_tts; THE `Context Packet` SHALL only contain `continuity_line` as a partial suggestion, not a finished sentence.
5. WHEN the pipeline runs in Safe Mode, THE `FrameProcessor` SHALL process each frame sequentially and update the UI via SSE after each frame completes.
6. WHEN the pipeline runs in Fast Preset, THE `FrameProcessor` SHALL skip RAG retrieval and skip AI repair in Final Check.
7. THE `pipeline_state` saved after each frame SHALL include: `evidence_packet`, `context_packet`, `writer_packet`, `final_check`, `memory_updates`, `visual_summary`, `ocr_blocks`, `composition_mode`, `needs_review`, `flags`, `word_count`, `char_count`.
8. IF a memory update step fails, THEN THE `FrameProcessor` SHALL log the error and continue without failing the frame, provided a valid text_tts already exists.
9. THE `FrameProcessor` SHALL preserve `frame.text` as the primary display source for the UI, updated via `ProjectManager.update_row_text` after each frame.

---

### Requirement 2: Vision/OCR Agent — Context đầy đủ cho Call 1

**User Story:** As a developer, I want the Vision/OCR call to receive full story context, so that character matching and scene understanding are accurate from the start.

#### Acceptance Criteria

1. WHEN `_run_comic_ocr_vision` (hoặc `_run_unified_vision_analyzer`) is called, THE `VisionMixin` SHALL include in the prompt: `story_name`, `genre`, known characters from character registry (char_id, alias_safe, visual_signature), recent scene from working_state (`current_scene`, `last_event`), and `frame_index`/`total_frames`.
2. THE `VisionMixin` SHALL produce an Evidence Packet conforming to the schema: `schema_version`, `target_key`, `frame_index`, `image_signature`, `visual_event`, `scene` (setting, mood, camera_focus), `characters_visible` (visual_id, matched_character_id, display_hint, appearance, action, emotion, match_confidence, evidence), `ocr_blocks` (block_id, raw_text, translated_text, type, speaker_visual_id, tone, importance, confidence, order), `visual_only_actions`, `uncertainties`, `flags`.
3. THE `VisionMixin` SHALL only describe what is visible or OCR-readable in the image; THE `VisionMixin` SHALL NOT write text_tts or infer relationships not supported by the image.
4. WHEN OCR text is unclear, THE `VisionMixin` SHALL set `confidence` below 0.75 and add an entry to `uncertainties`.
5. THE `VisionMixin` SHALL use story context only to match known character names, not to alter the content description of the image.
6. IF `story_interpretation.main_visible` is true but `main_confidence` is below 0.75 or no human entity with `is_main_candidate=true` exists, THEN THE `VisionMixin` SHALL set `main_visible` to false and add a warning to `do_not_assume`.

---

### Requirement 3: Frame Role và Tempo

**User Story:** As a content creator, I want each frame to be assigned a role and tempo, so that the narration has natural rhythm variation across the video.

#### Acceptance Criteria

1. THE `NarrativeContextEngine` SHALL assign exactly one `frame_role` to each frame from the set: `action | dialogue | reaction | reveal | bridge | silence | system | transition`.
2. THE `NarrativeContextEngine` SHALL assign exactly one `tempo` to each frame from the set: `short | medium | emphasis`.
3. WHEN `tempo` is `short`, THE `WriterAgent` SHALL produce text_tts with 50–90 characters.
4. WHEN `tempo` is `medium`, THE `WriterAgent` SHALL produce text_tts with 90–150 characters.
5. WHEN `tempo` is `emphasis`, THE `WriterAgent` SHALL produce text_tts with 120–190 characters and at most 2 sentences.
6. THE `NarrativeContextEngine` SHALL assign `frame_role` according to these rules: `action` when clear action with little dialogue; `dialogue` when dialogue is the focus; `reaction` when emotion/expression follows from previous frame; `reveal` when new important information appears; `bridge` when frame connects scenes with little new content; `silence` when no dialogue and little action; `system` when UI/game system panels dominate; `transition` when location or time changes.
7. THE `NarrativeContextEngine` SHALL NOT assign `emphasis` tempo to more than 2 consecutive frames.
8. FOR ALL sequences of 6 frames, THE `NarrativeContextEngine` SHOULD produce a rhythm pattern that includes at least one `short` and one `medium` tempo, avoiding monotone sequences of identical tempo.

---

### Requirement 4: Memory Model 4 tầng

**User Story:** As a developer, I want a 4-tier memory model, so that the Writer can distinguish confirmed facts from hypotheses and avoid stating uncertain information as truth.

#### Acceptance Criteria

1. THE `MemoryMixin` SHALL maintain four distinct memory tiers: Hard Memory, Working Memory, Uncertain Memory, and Style Memory.
2. THE Hard Memory SHALL store facts with `confidence >= 0.75` and `status="confirmed"`; THE `WriterAgent` SHALL be permitted to use Hard Memory facts as truth.
3. THE Working Memory SHALL store the 5–10 most recent frame summaries, `current_scene`, `active_characters`, and `open_threads`.
4. THE Uncertain Memory SHALL store facts with `confidence < 0.75` and `status="hypothesis"` with `allowed_usage="do_not_state_as_fact"`; THE `WriterAgent` SHALL NOT state Uncertain Memory facts as confirmed truth.
5. THE Style Memory SHALL store: `forbidden_openers`, `pronoun_policy`, `max_chars_soft`, `tone`, `avoid_repetition_window`, `tts_notes`.
6. WHEN `_save_episodic_fact` is called, THE `MemoryMixin` SHALL classify the fact into Hard Memory or Uncertain Memory based on the `confidence` value from the Evidence Packet.
7. WHEN the same uncertain fact is confirmed by repeated evidence across 3 or more frames, THE `MemoryMixin` SHALL promote it from Uncertain Memory to Hard Memory.
8. THE Hard Memory schema SHALL include: `type`, `fact_id`, `story_id`, `content`, `entities`, `source` (kind, frame_index, project_uid), `confidence`, `status`, `updated_at`.
9. THE Uncertain Memory schema SHALL include: `type`, `content`, `entities`, `confidence`, `status`, `allowed_usage`, `source_frames`.
10. FOR ALL memory save operations, THE `MemoryMixin` SHALL NOT block frame completion if the save fails; THE `MemoryMixin` SHALL log the failure and continue.

---

### Requirement 5: Character Confidence Enforcement

**User Story:** As a content creator, I want character naming to be enforced by confidence thresholds, so that the narration never calls a character by name when identification is uncertain.

#### Acceptance Criteria

1. WHEN a character's `match_confidence >= 0.75` and `status="confirmed"` in Hard Memory, THE `NarrativeContextEngine` SHALL set `usage_rule="can_name"` and THE `WriterAgent` SHALL use the confirmed name.
2. WHEN a character's `match_confidence` is between 0.55 and 0.75 (exclusive), THE `NarrativeContextEngine` SHALL set `usage_rule="neutral_ref"` and THE `WriterAgent` SHALL use a neutral reference (e.g., "người áo đen", "kẻ kia") and save an Uncertain Memory entry.
3. WHEN a character's `match_confidence < 0.55`, THE `NarrativeContextEngine` SHALL set `usage_rule="describe_only"` and THE `WriterAgent` SHALL only use visual description (e.g., "người đàn ông áo đen", "cô gái tóc bạc").
4. THE `NarrativeContextEngine` SHALL NOT assign a name invented by AI that does not appear in the character registry or OCR text.
5. WHEN the same character has appeared with confirmed name in the 5 most recent frames and the current frame has a visual match, THE `NarrativeContextEngine` SHALL maintain the confirmed name reference for continuity.
6. IF the current frame does not visually show a character, THEN THE `NarrativeContextEngine` SHALL NOT pull that character's name into the main event description.
7. THE `character_reference_lock` in the Context Packet SHALL map each `char_id` to: `display_name`, `narrator_ref`, `pronoun`, `confidence`, `usage_rule`, `first_label`, `short_label`, `forbidden_refs`.
8. FOR ALL frames, THE `FinalCheck` SHALL verify that no name listed in `must_avoid` appears in the text_tts; IF a violation is found, THEN THE `FinalCheck` SHALL mark the frame as `repairable` and trigger AI repair.

---

### Requirement 6: RAG Retrieval trong Flow Chính

**User Story:** As a developer, I want RAG retrieval to be integrated into the main pipeline flow, so that the Writer has access to relevant story facts and character information.

#### Acceptance Criteria

1. WHEN processing a frame in Safe Mode, THE `MemoryMixin` SHALL perform a RAG retrieval before the Writer call, using a query built from `active_char_ids` and `key_event` from the Evidence Packet.
2. THE retrieved documents SHALL be passed to the Writer Agent as `retrieved_docs` in the Writer prompt payload.
3. WHEN the pipeline runs in Fast Preset, THE `MemoryMixin` SHALL skip RAG retrieval entirely.
4. THE `_retrieve_memory` method SHALL support `allowed_doc_types` filtering to retrieve from: `manual_note`, `character_registry`, `story_fact`, `uncertain_fact`, `frame_vision`.
5. WHEN `embedding_model` is None, THE `MemoryMixin` SHALL skip vector-based retrieval and return an empty list without raising an error.
6. THE RAG retrieval query SHALL be built from the combination of `active_char_ids` joined with `key_event` text from the Evidence Packet.
7. THE retrieved documents returned to the Writer SHALL be limited to the top 5 most relevant results.

---

### Requirement 7: Writer Agent — Context Packet đầy đủ

**User Story:** As a developer, I want the Writer to receive a complete Context Packet, so that it can produce consistent, well-paced narration without guessing context.

#### Acceptance Criteria

1. WHEN `_run_comic_text_final_writer` (hoặc `_run_story_narration_writer`) is called, THE `NarrationMixin` SHALL include in the prompt: `recent_narrations` (5–8 câu trước), `opener_history` (4 từ đầu của 6 câu gần nhất), `character_reference_lock`, `frame_role`, `tempo`, `must_include`, `must_avoid`, `max_chars` theo tempo.
2. THE `WriterAgent` SHALL NOT open a sentence with any opener listed in `opener_history` from the last 6 frames.
3. WHEN `must_include` contains a high-importance dialogue, THE `WriterAgent` SHALL include that dialogue verbatim or paraphrase it closely in text_tts.
4. WHEN `must_avoid` contains a prohibition, THE `WriterAgent` SHALL NOT write any statement that asserts the prohibited fact.
5. THE `WriterAgent` SHALL use `narrator_ref` from `resolved_characters` in the Context Packet for each character, not invent new references.
6. THE `WriterAgent` SHALL NOT use technical labels in text_tts: "OCR", "Frame", "[F", "khung hình", "trong ảnh", "text", "nhân vật chính", "nam chính", "nữ chính".
7. THE Writer Packet output SHALL include: `text_tts`, `used_evidence`, `used_character_refs`, `composition_mode`, `writer_confidence`, `reasoning_short`, `flags`.
8. WHEN `composition_mode` is `dialogue`, THE `WriterAgent` SHALL produce a short action cue followed by the direct quote.
9. WHEN `composition_mode` is `action`, THE `WriterAgent` SHALL produce a narration of the main action without requiring a quote.
10. WHEN `composition_mode` is `bridge`, THE `WriterAgent` SHALL produce one short connecting sentence.
11. WHEN `composition_mode` is `reveal`, THE `WriterAgent` SHALL produce 1–2 sentences emphasizing the new information.

---

### Requirement 8: Text Final Composition theo Frame Role

**User Story:** As a content creator, I want the text composition logic to follow frame role rules, so that dialogue frames sound different from action frames and bridge frames.

#### Acceptance Criteria

1. THE `_compose_comic_text_tts` method SHALL be replaced by a role-aware composition function that selects composition strategy based on `frame_role` from the Context Packet.
2. WHEN `frame_role` is `dialogue`, THE composition function SHALL produce: [short action cue] + [direct quote from must_include].
3. WHEN `frame_role` is `action`, THE composition function SHALL produce: [main action description] without requiring a quote.
4. WHEN `frame_role` is `bridge`, THE composition function SHALL produce: one short connecting sentence.
5. WHEN `frame_role` is `reveal`, THE composition function SHALL produce: 1–2 sentences emphasizing the new information.
6. THE composition function SHALL NOT concatenate all OCR blocks mechanically; THE composition function SHALL select only the OCR blocks relevant to the frame_role.
7. WHEN `frame_role` is `silence`, THE composition function SHALL produce a very short sentence (under 60 characters) or return an empty string if no meaningful content exists.
8. WHEN `frame_role` is `system`, THE composition function SHALL produce a sentence formatted as a system announcement.
9. WHEN `frame_role` is `transition`, THE composition function SHALL produce one sentence signaling the location or time change.

---

### Requirement 9: Repetition Check mở rộng

**User Story:** As a content creator, I want repetition detection to cover sentence structure and connector words, so that the narration does not sound monotone across frames.

#### Acceptance Criteria

1. THE `FinalCheck` SHALL check for repeated openers by comparing the first 4 words of text_tts against `opener_history` from the last 8 frames.
2. THE `FinalCheck` SHALL check for repeated sentence structure patterns (e.g., "X vừa Y, Z đã W") across the last 8 frames.
3. THE `FinalCheck` SHALL check for repeated connector words (e.g., "Ngay sau đó", "Lúc này", "Trong khi đó") appearing more than twice in the last 8 frames.
4. WHEN a repetition violation is detected, THE `FinalCheck` SHALL add the violation to `warnings` and mark the frame as `repairable`.
5. THE repetition check window SHALL be configurable and default to 8 frames.
6. FOR ALL repetition checks, THE `FinalCheck` SHALL use case-insensitive comparison.
7. THE `FinalCheck` SHALL check that text_tts does not end with "..." or "…" unless the original OCR source ends with those characters.

---

### Requirement 10: must_avoid Enforcement

**User Story:** As a developer, I want must_avoid constraints to be explicitly enforced at the Final Check layer, so that uncertain facts are never stated as confirmed truth in the output.

#### Acceptance Criteria

1. THE `NarrativeContextEngine` SHALL populate `must_avoid` in the Context Packet from: `do_not_assume` in the Evidence Packet's `story_interpretation`, Uncertain Memory entries with `allowed_usage="do_not_state_as_fact"`, and any character with `usage_rule="describe_only"` or `usage_rule="neutral_ref"`.
2. THE `FinalCheck` SHALL iterate over every item in `must_avoid` and verify that text_tts does not contain a statement asserting that item as fact.
3. WHEN a `must_avoid` violation is found, THE `FinalCheck` SHALL set `valid=false`, add the violation to `errors`, and set `repairable=true`.
4. WHEN `repairable=true`, THE `FrameProcessor` SHALL call the AI repair Writer with the `must_avoid` list and the original text_tts.
5. THE AI repair Writer SHALL NOT add new facts; THE AI repair Writer SHALL only rewrite the violating statement using a neutral or descriptive reference.
6. IF after AI repair the `must_avoid` violation persists, THEN THE `FinalCheck` SHALL set `needs_human_review=true` and save the frame with the best available text.

---

### Requirement 11: continuity_resolver chuyển sang Rule-Based

**User Story:** As a developer, I want the continuity_resolver to be rule-based instead of an AI call, so that pipeline latency is reduced by 2–4 seconds per frame.

#### Acceptance Criteria

1. THE `NarrativeContextEngine` SHALL implement continuity resolution as a deterministic rule-based function, not an AI call.
2. THE rule-based continuity resolver SHALL derive `continuity_line` from: `last_event` in Working Memory, `frame_role` of the current frame, and `main_event` from the Evidence Packet.
3. WHEN `frame_role` is `reaction`, `dialogue`, or `reveal`, THE continuity resolver SHALL generate a `continuity_line` that connects to the previous frame's `last_event`.
4. WHEN `frame_role` is `transition`, THE continuity resolver SHALL generate a `continuity_line` that signals a scene or time change.
5. WHEN `frame_role` is `action`, THE continuity resolver SHALL set `continuity_line` to an empty string, prioritizing strong action verbs in the Writer prompt instead.
6. THE rule-based continuity resolver SHALL NOT make an AI API call; THE resolver SHALL complete in under 50 milliseconds.
7. THE `continuity_state` output (updated working state) SHALL be derived from the Evidence Packet and Context Packet by the rule-based resolver, not by a separate AI call.

---

### Requirement 12: Final Check Validator

**User Story:** As a developer, I want a comprehensive Final Check validator, so that invalid text is caught before being saved to the project.

#### Acceptance Criteria

1. THE `FinalCheck` SHALL validate that `text_tts` is not empty.
2. THE `FinalCheck` SHALL validate that `text_tts` does not contain CJK or Hangul characters.
3. THE `FinalCheck` SHALL validate that `text_tts` does not contain technical tokens: "OCR", "Frame", "[F", "khung hình", "trong ảnh", "text", "nhân vật chính", "nam chính", "nữ chính".
4. THE `FinalCheck` SHALL validate that `text_tts` does not exceed the hard character limit of 240 characters.
5. WHEN `tempo` is not `emphasis`, THE `FinalCheck` SHALL validate that `text_tts` contains at most 2 sentences.
6. THE `FinalCheck` SHALL validate that any quote in `text_tts` has valid opening and closing quote marks and is not truncated.
7. THE `FinalCheck` output SHALL include: `valid` (bool), `errors` (list), `warnings` (list), `repairable` (bool), `quality_score` (float 0–1), `needs_human_review` (bool).
8. WHEN `valid=true` and `repairable=false`, THE `FrameProcessor` SHALL save the text_tts directly without AI repair.
9. WHEN `repairable=true`, THE `FrameProcessor` SHALL attempt AI repair at most once before saving the best available result.
10. WHEN `valid=false` and `repairable=false`, THE `FrameProcessor` SHALL set `needs_human_review=true` and save the frame with `status="needs_review"`.
11. THE `FinalCheck` SHALL be implemented primarily as code (no AI call) for all checks except repair.

---

### Requirement 13: Pipeline State Debug Packets

**User Story:** As a developer, I want all intermediate packets saved in pipeline_state, so that I can debug why the AI produced a specific output without re-running the frame.

#### Acceptance Criteria

1. THE `FrameProcessor` SHALL save the following packets to `pipeline_state` after each completed frame: `evidence_packet`, `context_packet`, `writer_packet`, `final_check`.
2. THE `pipeline_state` SHALL include `pipeline_version` set to the current pipeline version string.
3. THE `pipeline_state` SHALL include `needs_review` (bool) and `flags` (list of string codes).
4. THE `pipeline_state` SHALL include `char_count` (int) and `word_count` (int) computed from the final text_tts.
5. WHEN a frame is re-run, THE `FrameProcessor` SHALL overwrite the existing `pipeline_state` for that frame index.
6. THE `pipeline_state` SHALL be retrievable via `ProjectManager.get_frame_pipeline_state_by_row(row_index)` without loading the full project data.
7. THE `pipeline_state` SHALL NOT store raw image bytes or base64 image data; THE `pipeline_state` SHALL only store `image_signature` (SHA256 hash).

---

### Requirement 14: Story Context Binding — Story Bible

**User Story:** As a content creator, I want the story context to function as a Story Bible with genre, narration style, and character policy, so that all AI calls share a consistent foundation.

#### Acceptance Criteria

1. THE `StoryAgentRuntime` SHALL load story context at the start of each batch run, including: `story_name`, `genre`, `narration_style`, `main_character_hint`, `name_policy`, `pronoun_policy`, `tts_target`.
2. THE story context SHALL be passed to both the Vision/OCR call and the Context Engine call as part of the prompt payload.
3. WHEN a project is created with a new story context, THE system SHALL support a minimal wizard with at minimum `story_name`; other fields SHALL default to safe values.
4. THE story context SHALL support three binding modes: create new context, use existing context, or no context (temporary).
5. WHEN story context is changed on an open project, THE system SHALL NOT delete existing frame text; THE system SHALL warn the user that future AI runs will use the new context.
6. THE story context binding SHALL be stored in `project_settings.story` as a lightweight reference (story_id, story_name, locked, migration_version, context_mode, chapter_index) without embedding full memory into the `.mk` file.
7. THE full memory (character registry, lore docs, story facts) SHALL be stored in `data/story_context/story_context.db`, not in the `.mk` project file.

---

### Requirement 15: UI Real-Time Update per Frame

**User Story:** As a content creator, I want the UI to update each frame's text immediately when it is ready, so that I can see progress during a batch run without waiting for all frames to complete.

#### Acceptance Criteria

1. WHEN a frame completes processing, THE `StoryAgentRuntime` SHALL emit an SSE event `pipeline.frame.updated` containing `frame_index`, `text`, `status`, `needs_review`, `flags`.
2. WHEN the frontend receives `pipeline.frame.updated`, THE React UI SHALL patch `frames[frame_index].text` in the local state without re-fetching the full project data.
3. THE SSE event SHALL be emitted within 500 milliseconds of `ProjectManager.update_row_text` completing for that frame.
4. WHEN `needs_review=true`, THE UI SHALL display a badge (e.g., "Cần xem") on the frame row.
5. THE `frame.text` field in project data SHALL remain the primary display source for the textarea in the editor.
6. WHEN a batch run is cancelled, THE UI SHALL display the text of all frames that completed before cancellation.

---

### Requirement 16: Parser và Serializer cho Packets (Round-Trip)

**User Story:** As a developer, I want all packet schemas to have reliable serialization and deserialization, so that packets saved to pipeline_state can be reloaded and re-used without data loss.

#### Acceptance Criteria

1. THE `EvidencePacket` serializer SHALL serialize all fields to JSON-compatible types (str, int, float, bool, list, dict).
2. THE `ContextPacket` serializer SHALL serialize all fields to JSON-compatible types.
3. THE `WriterPacket` serializer SHALL serialize all fields to JSON-compatible types.
4. FOR ALL valid `EvidencePacket` objects, serializing then deserializing SHALL produce an object equal to the original (round-trip property).
5. FOR ALL valid `ContextPacket` objects, serializing then deserializing SHALL produce an object equal to the original (round-trip property).
6. WHEN a packet field contains a value outside its allowed set (e.g., invalid `frame_role`), THE deserializer SHALL replace it with the default value and log a warning, not raise an exception.
7. THE `FinalCheck` packet SHALL be serializable to JSON and include a `schema_version` field.
8. WHEN `pipeline_state` is loaded from storage and a packet field is missing, THE loader SHALL fill the missing field with its default value without raising a KeyError.

---

### Requirement 17: Character Registry — Confidence-Aware Normalization

**User Story:** As a developer, I want the character registry to enforce confidence caps and reject CJK names, so that the registry only contains reliable, safe-to-use character references.

#### Acceptance Criteria

1. WHEN `_normalize_registry_character` processes a character with `name_source="visual_inference"` and `confidence > 0.85`, THE `CharacterRegistryMixin` SHALL cap `confidence` at 0.75.
2. WHEN `canonical_name` contains CJK or Hangul characters, THE `CharacterRegistryMixin` SHALL clear `canonical_name`, set `name_source="unknown"`, and cap `confidence` at 0.7.
3. THE `alias_safe` field SHALL always be a natural Vietnamese noun phrase (e.g., "người đàn ông áo xám", "cô gái tóc bạc"); THE `CharacterRegistryMixin` SHALL reject any `alias_safe` that is a bare adjective like "trung niên".
4. WHEN `_validate_character_registry` finds duplicate `char_id` values, THE `CharacterRegistryMixin` SHALL append a numeric suffix to make each `char_id` unique.
5. THE character registry SHALL be saved to memory (RAG) after each successful build via `_save_character_registry_memory`.
6. FOR ALL character registry builds, THE `CharacterRegistryMixin` SHALL sample at most `registry_max_frames` frames (default 8) from the full frame list.
7. WHEN the character registry build fails after all retry attempts, THE `CharacterRegistryMixin` SHALL return a fallback registry with empty characters and `error_code="character_registry_skipped"`, not raise an exception.

---

### Requirement 18: Open Threads Tracking trong Working Memory

**User Story:** As a content creator, I want the pipeline to track unresolved story threads across frames, so that the Writer can maintain narrative tension and avoid dropping important plot points.

#### Acceptance Criteria

1. THE `WorkingStateMixin` SHALL maintain an `open_threads` list in Working Memory, containing unresolved story threads (e.g., "thân phận nhân vật chưa lộ", "đám trưởng lão đang gây áp lực").
2. WHEN the Evidence Packet contains a new unresolved event (e.g., a question asked but not answered, a threat not yet resolved), THE `NarrativeContextEngine` SHALL add a corresponding entry to `open_threads`.
3. WHEN an open thread is resolved in a subsequent frame (e.g., the question is answered, the threat is neutralized), THE `NarrativeContextEngine` SHALL remove that thread from `open_threads`.
4. THE `open_threads` list SHALL be capped at 6 entries; WHEN the list exceeds 6, THE oldest entry SHALL be removed.
5. THE `open_threads` SHALL be passed to the Writer Agent as part of the Context Packet so the Writer can reference unresolved tension when appropriate.
6. THE `open_threads` SHALL be persisted in `working_state` via `_save_working_state` after each frame.
7. WHEN `open_threads` is empty, THE `NarrativeContextEngine` SHALL not force the Writer to reference any thread.

---

### Requirement 19: Pronoun Memory Persistence

**User Story:** As a developer, I want pronoun and reference choices for each character to persist across frames and batch runs, so that the narration maintains consistent character references throughout the video.

#### Acceptance Criteria

1. THE `WorkingStateMixin` SHALL maintain a `character_reference_memory` dict mapping `char_id` to the last used reference label (e.g., `{"c_hero_01": "hắn ta", "c_elder_01": "lão ta"}`).
2. WHEN the Writer Agent uses a reference for a character, THE `FrameProcessor` SHALL update `character_reference_memory` with that `char_id` → reference mapping.
3. THE `character_reference_memory` SHALL be persisted in `working_state` via `_save_working_state` and SHALL survive across batch runs (not reset between runs unless the user explicitly clears it).
4. WHEN the Context Engine resolves characters for a frame, THE `NarrativeContextEngine` SHALL check `character_reference_memory` and prefer the previously used reference for continuity, unless the current frame introduces the character for the first time.
5. THE `character_reference_lock` in the Context Packet SHALL incorporate `character_reference_memory` values when available, overriding the default `short_label` with the previously used label.
6. WHEN a character's `usage_rule` changes from `describe_only` to `can_name` (e.g., after user confirmation), THE `character_reference_memory` SHALL be updated to use the confirmed name going forward.

---

### Requirement 20: Vision Cache bằng image_signature

**User Story:** As a developer, I want Vision/OCR results to be cached by image signature, so that re-running a frame does not re-call the Vision AI if the image has not changed.

#### Acceptance Criteria

1. THE `FrameProcessor` SHALL compute `image_signature` (SHA256 hash) for each frame image before calling the Vision/OCR Agent.
2. WHEN a cached Evidence Packet exists for the same `image_signature`, THE `FrameProcessor` SHALL use the cached packet and skip the Vision/OCR AI call.
3. THE cache SHALL be stored in `pipeline_state` keyed by `image_signature`; THE cache SHALL be invalidated when the image file changes (different SHA256).
4. WHEN `force=True` is passed to `process_single_frame`, THE `FrameProcessor` SHALL bypass the cache and re-run the Vision/OCR call.
5. THE cached Evidence Packet SHALL still be passed through the Context Engine and Writer stages (cache only applies to the Vision/OCR call, not the full pipeline).
6. THE `image_signature` SHALL be stored in `pipeline_state` alongside the cached Evidence Packet for traceability.
7. WHEN the cache is used, THE `pipeline_state.flags` SHALL include `"VISION_CACHE_HIT"`.

---

### Requirement 21: Fallback Compose Logic — Tránh lặp cụm cố định

**User Story:** As a content creator, I want the fallback text composition to avoid repeating fixed phrases like "Một giọng nói vang lên", so that the narration sounds natural even when the Writer fails.

#### Acceptance Criteria

1. THE `_compose_comic_text_tts` fallback function SHALL NOT use the fixed phrase "Một giọng nói vang lên" more than once in any 8-frame window.
2. WHEN `speaker` is available in the OCR block, THE fallback function SHALL use the speaker reference directly (e.g., "Lâm Phong cất giọng: ...") instead of a generic phrase.
3. WHEN `speaker` is not available and `frame_role` is `dialogue`, THE fallback function SHALL use a neutral action cue (e.g., "Một câu hỏi vang lên:", "Giọng lạnh lùng cất lên:") varied by `tone` from the OCR block.
4. THE fallback function SHALL select the action cue variant based on `tone` field: "đe dọa" → "Giọng lạnh lùng cất lên:", "hoảng hốt" → "Tiếng kêu vang lên:", "bình thản" → "Một câu nói nhẹ nhàng:", default → "Một giọng nói cất lên:".
5. WHEN multiple OCR blocks exist and `frame_role` is not `dialogue`, THE fallback function SHALL only include OCR blocks with `importance="high"` in the composed text, ignoring `medium` and `low` blocks.
6. THE fallback function SHALL be invoked only when the Writer Agent returns an empty or invalid `text_tts`; THE fallback SHALL NOT replace a valid Writer output.

---

### Requirement 22: Batch Resume và Error Recovery

**User Story:** As a content creator, I want a batch run to be resumable after interruption, so that I don't have to re-process frames that already completed successfully.

#### Acceptance Criteria

1. WHEN a batch run is interrupted (cancelled, provider error, or app crash), THE `StoryAgentRuntime` SHALL preserve `pipeline_state` for all frames that completed before the interruption.
2. WHEN a batch run is restarted without `force=True`, THE `FrameProcessor` SHALL skip frames with `status="completed"` and only process frames with `status` in `{pending, failed, needs_review}`.
3. THE `working_state` SHALL be restored from the last successfully saved state before resuming, not reset to default.
4. WHEN a frame fails after all retry attempts, THE `FrameProcessor` SHALL mark it `status="failed"`, save the error to `pipeline_state.error`, and continue to the next frame without stopping the batch.
5. WHEN a provider blocking error occurs (e.g., rate limit, quota exceeded), THE `StoryAgentRuntime` SHALL pause the batch, emit an SSE event `pipeline.provider_blocked`, and wait for the configured retry interval before resuming.
6. THE AI repair Writer SHALL be called at most once per frame per pipeline run; IF repair fails, THE frame SHALL be saved with `needs_human_review=true` without further retry.
7. WHEN `force=True` is passed to a batch run, THE `FrameProcessor` SHALL re-process all frames regardless of their current `status`.

---

### Requirement 24: Property-Based Correctness Properties

**User Story:** As a developer, I want key pipeline functions to have verifiable correctness properties, so that regressions in context resolution and text validation can be caught automatically.

#### Acceptance Criteria

1. FOR ALL valid Evidence Packets with `frame_role` assigned, THE `NarrativeContextEngine` SHALL produce a Context Packet where `tempo` is one of `{short, medium, emphasis}` (invariant).
2. FOR ALL valid Context Packets with `must_avoid` populated, THE `FinalCheck` SHALL return `valid=false` when text_tts contains any string from `must_avoid` (invariant).
3. FOR ALL valid Context Packets with `tempo="short"`, THE `WriterAgent` SHALL produce text_tts with `len(text_tts) <= 90` characters after Final Check passes (invariant).
4. FOR ALL valid Context Packets with `tempo="emphasis"`, THE `WriterAgent` SHALL produce text_tts with at most 2 sentences (invariant).
5. FOR ALL character entries with `usage_rule="describe_only"`, THE `FinalCheck` SHALL return `valid=false` when text_tts contains the character's `canonical_name` (invariant).
6. FOR ALL Evidence Packets, serializing then deserializing the Evidence Packet SHALL produce an object equal to the original (round-trip property).
7. FOR ALL Context Packets, serializing then deserializing the Context Packet SHALL produce an object equal to the original (round-trip property).
8. FOR ALL text_tts strings passing Final Check, applying `_run_tts_guard` SHALL produce a string with no CJK/Hangul characters and no digit sequences (idempotence: applying guard twice produces the same result as applying it once).
9. FOR ALL frames where `frame_role` is `bridge`, THE `WriterAgent` SHALL produce text_tts with `len(text_tts) <= 90` characters (metamorphic: bridge frames are always short).
10. FOR ALL `opener_history` lists of length >= 6, THE `FinalCheck` SHALL detect a repetition violation when text_tts starts with any of the last 6 openers (invariant).
11. FOR ALL frames where `image_signature` matches a cached Evidence Packet and `force=False`, THE `FrameProcessor` SHALL NOT make a Vision/OCR AI call (cache invariant).
12. FOR ALL `character_reference_memory` entries, WHEN the same `char_id` appears in two consecutive frames, THE `WriterAgent` SHALL use the same reference label as stored in `character_reference_memory` unless `usage_rule` changes (consistency property).
13. FOR ALL fallback `_compose_comic_text_tts` calls within any 8-frame window, the phrase "Một giọng nói vang lên" SHALL appear at most once (repetition invariant).
14. FOR ALL `open_threads` lists, THE length SHALL never exceed 6 entries after any `NarrativeContextEngine` update (size invariant).

---

### Requirement 25: Narrative Director — Bias thay vì Constraint cứng

**User Story:** As a content creator, I want the Context Engine to guide the Writer through narrative pressure and focus signals rather than rigid structural constraints, so that the narration remains cinematic and varied instead of policy-generated.

#### Acceptance Criteria

1. THE `NarrativeContextEngine` SHALL output `narrative_pressure` as one of `{low, medium, high, peak}` to signal emotional intensity to the Writer, not prescribe exact sentence structure.
2. THE `NarrativeContextEngine` SHALL output `focus_subject` (the entity the narration should center on) as a suggestion, not a hard requirement — THE `WriterAgent` MAY deviate if the Evidence Packet supports a different focus.
3. THE `NarrativeContextEngine` SHALL output `reveal_priority` (bool) to signal whether new information should be foregrounded, allowing the Writer to choose how to surface it.
4. THE `NarrativeContextEngine` SHALL output `avoid_absolute_claims` (bool) derived from Uncertain Memory — WHEN true, THE `WriterAgent` SHALL use hedged language ("có vẻ", "dường như") rather than assertive statements for uncertain entities.
5. THE `Context Packet` SHALL distinguish between hard constraints (`must_include`, `must_avoid`, `usage_rule`) and soft guidance (`narrative_pressure`, `focus_subject`, `continuity_line`, `tempo`) — THE `WriterAgent` SHALL treat hard constraints as non-negotiable and soft guidance as probabilistic bias.
6. THE `NarrativeContextEngine` SHALL NOT prescribe exact wording, sentence templates, or fixed composition patterns beyond `composition_mode`; THE Writer SHALL have freedom in language realization within the constraints.
7. WHEN `narrative_pressure` is `peak`, THE `WriterAgent` SHALL prioritize impact over length compliance, allowing up to 210 characters if needed to capture the moment.

---

### Requirement 26: Temporal Memory Layers — Scene, Arc, Theme

**User Story:** As a developer, I want memory organized into temporal layers beyond frame-level, so that the pipeline maintains emotional trajectory and arc-level continuity across long videos.

#### Acceptance Criteria

1. THE `MemoryMixin` SHALL maintain three temporal abstraction layers above frame memory: `scene_memory` (10–30 frames), `arc_memory` (long-term story arc), and `theme_memory` (tone and emotional philosophy of the story).
2. THE `scene_memory` SHALL be updated after every 10–30 frames or when `scene_delta.changed=true` in the Evidence Packet, storing a rolling summary of the current scene's events and emotional state.
3. THE `arc_memory` SHALL store confirmed long-term facts: major plot turns, character relationship changes, power shifts — updated only when a `frame_role=reveal` with high confidence occurs.
4. THE `theme_memory` SHALL store the story's emotional tone profile (e.g., "betrayal arc building", "comedic relief phase", "climax approaching") — updated manually by the user or inferred from arc_memory patterns.
5. WHEN building the Writer prompt, THE `NarrativeContextEngine` SHALL include `scene_memory.summary` and `arc_memory.active_threads` alongside Working Memory, so the Writer has both immediate and long-term context.
6. THE `scene_memory` SHALL be stored in `story_context.db` as a `doc_type="scene_summary"` document, retrievable by `frame_range`.
7. WHEN `scene_memory` exceeds 500 characters, THE `MemoryMixin` SHALL compress it using a lightweight AI summarization call (not the main Writer model) before storing.
8. THE `arc_memory` and `theme_memory` SHALL be editable by the user via the Story Memory Modal without requiring a pipeline re-run.

---

### Requirement 27: Salience System — Importance Hierarchy

**User Story:** As a developer, I want all narrative information to carry an explicit salience score, so that the pipeline prioritizes high-impact events and avoids memory noise from low-importance details.

#### Acceptance Criteria

1. THE `NarrativeContextEngine` SHALL assign a `salience_score` (int 1–10) to each piece of information in the Evidence Packet before passing it to the Writer.
2. THE salience scoring SHALL follow this hierarchy: character death/major reveal = 9–10; dialogue with plot impact = 7–8; emotional expression change = 5–6; camera angle / background detail = 1–3; SFX / decorative text = 1–2.
3. WHEN building the Writer prompt, THE `NarrativeContextEngine` SHALL include only information with `salience_score >= 4`, filtering out low-salience details.
4. WHEN saving to RAG memory, THE `MemoryMixin` SHALL store `salience_score` in the document metadata and use it as a retrieval boost factor alongside vector similarity.
5. THE `must_include` list in the Context Packet SHALL only contain items with `salience_score >= 6`.
6. WHEN `scene_memory` is compressed, THE compression SHALL preserve all items with `salience_score >= 7` verbatim and summarize items with lower scores.
7. FOR ALL RAG retrievals, documents with `salience_score >= 8` SHALL be ranked above documents with higher vector similarity but lower salience (salience override rule).

---

### Requirement 28: Context Distillation — Chống Prompt Bloat

**User Story:** As a developer, I want the Writer prompt to be distilled to a maximum token budget, so that the model does not lose salience as the project grows beyond 100 frames.

#### Acceptance Criteria

1. THE `NarrationMixin` SHALL enforce a maximum prompt token budget for the Writer call, configurable via `runtime_config.writer_max_prompt_tokens` (default: 2000 tokens).
2. WHEN the assembled Writer prompt exceeds the token budget, THE `NarrationMixin` SHALL apply distillation in this priority order: (1) keep hard constraints (must_include, must_avoid, character_reference_lock); (2) keep recent_narrations last 3 frames; (3) keep top-3 RAG docs by salience; (4) truncate scene_memory to 200 characters; (5) drop arc_memory if still over budget.
3. THE distillation SHALL NEVER drop `must_include`, `must_avoid`, or `character_reference_lock` regardless of token budget.
4. WHEN distillation is applied, THE `pipeline_state` SHALL record `context_distilled=true` and `dropped_context_keys` (list of what was removed).
5. THE `NarrationMixin` SHALL log a warning when distillation is triggered, including the original token count and the distilled token count.
6. FOR ALL Writer calls, THE assembled prompt SHALL be validated against the token budget before sending to the AI provider; THE validation SHALL use a fast token estimator (character count / 4) rather than a full tokenizer.
7. WHEN `context_distilled=true` for more than 30% of frames in a batch, THE `StoryAgentRuntime` SHALL emit a warning SSE event recommending the user reduce `writer_max_prompt_tokens` or enable scene memory compression.

---

### Requirement 29: Self-Evaluation Memory — Adaptive Failure Tracking

**User Story:** As a developer, I want the pipeline to track its own failure patterns, so that recurring AI errors can be detected and the orchestration can adapt to avoid them.

#### Acceptance Criteria

1. THE `StoryAgentRuntime` SHALL maintain a `failure_patterns` dict in `working_state` tracking the frequency of specific error types across frames (e.g., `{"overuses_transition_phrases": 3, "hallucinates_elder_names": 2}`).
2. WHEN `FinalCheck` detects a repetition violation, THE `StoryAgentRuntime` SHALL increment the corresponding counter in `failure_patterns`.
3. WHEN `FinalCheck` detects a `must_avoid` violation, THE `StoryAgentRuntime` SHALL increment `failure_patterns["uncertainty_hallucination"]`.
4. WHEN a `failure_patterns` counter exceeds 5 occurrences in a single batch, THE `NarrativeContextEngine` SHALL add the corresponding pattern to `must_avoid` for all subsequent frames in that batch.
5. THE `failure_patterns` SHALL be persisted in `working_state` and survive across batch runs, allowing the system to learn from previous sessions.
6. THE `failure_patterns` SHALL be visible to the user in the Story Memory Modal under a "Lỗi thường gặp" tab, with the option to reset individual counters.
7. WHEN `failure_patterns["overuses_transition_phrases"]` exceeds 5, THE `Style Memory` SHALL automatically add the most-used transition phrase to `forbidden_openers` for the next batch.

---

### Requirement 30: Narrative Energy Model — Tension Curve

**User Story:** As a content creator, I want the pipeline to model narrative energy across a sequence of frames, so that the video has intentional tension peaks, release moments, and pacing variation rather than uniform intensity.

#### Acceptance Criteria

1. THE `WorkingStateMixin` SHALL maintain a `tension_level` (int 1–10) in Working Memory, updated after each frame based on `scene_delta.tension_delta` from the Evidence Packet.
2. THE `NarrativeContextEngine` SHALL use `tension_level` to influence `tempo` assignment: high tension (7–10) biases toward `emphasis`; low tension (1–3) biases toward `short` or `bridge`; medium tension (4–6) biases toward `medium`.
3. THE `NarrativeContextEngine` SHALL track a `tension_curve` (list of last 10 tension_level values) and detect when the curve is flat (all values within ±1 of each other for 5+ frames).
4. WHEN the `tension_curve` is flat for 5 or more consecutive frames, THE `NarrativeContextEngine` SHALL force a `tempo` variation: if current tempo is `medium`, assign `short` or `emphasis` to break the monotony.
5. THE `NarrativeContextEngine` SHALL output `energy_target` as one of `{spike, rise, hold, fall, release}` to signal the intended energy direction for the current frame to the Writer.
6. WHEN `energy_target` is `release`, THE `WriterAgent` SHALL produce a shorter, calmer sentence even if `tension_level` is still elevated — this models the "breath after the peak" pattern.
7. THE `tension_level` SHALL be updated by the rule-based continuity resolver using `scene_delta.tension_delta` from the Evidence Packet, not by a separate AI call.
8. FOR ALL sequences of 10 frames, THE `tension_curve` SHALL contain at least one value <= 4 and one value >= 7 (energy variation invariant — enforced by the forced variation rule in criterion 4).

