# Roadmap: nâng cấp narration pipeline

Mục tiêu: chuyển từ "AI frame captioning" → "AI storytelling engine" cho video TTS manhwa/webtoon. Đo bằng chất lượng narration trên `test4.mk` (40 frame).

**Nguyên tắc**:
- Bắt đầu từ ROI cao nhất, verify trên test4 trước khi sang phase tiếp.
- KHÔNG agentize sớm — giữ orchestration deterministic.
- KHÔNG nhồi prompt thêm — refactor cho focus hơn.

---

## Phase 1 — Scene segmentation + Beat narration (ROI cao nhất)

Fix gốc rễ "robotic captioning". 40 frame → ~15-18 narration thay vì 40.

### Task 1: Pool_S xuất `scene_chunks` + `beat_plan`
- Mở rộng schema response Pool_S: thêm `scene_chunks: [{frame_indices:[0..3], purpose:"setup|tension_rise|reveal|impact|aftermath", emotion:"unease|fear|shock|...", primary_beat_frame:0, narration_density:"sparse|normal|dense"}]`
- Validate: mọi frame trong batch phải thuộc đúng 1 scene chunk; `primary_beat_frame` nằm trong `frame_indices`
- Update `_SUMMARY_SYSTEM_PROMPT`: hướng dẫn LLM phân nhóm theo beat narrative thay vì chỉ tempo per-frame
- Persist `scene_chunks` vào `permanent.json` hoặc `batch_local.json` để Pool_W đọc
- File: `app_backend/streaming_pipeline/pools/summary.py`, `validation/summary_response.py`, `models.py`

### Task 2: Pool_W mode beat-narration
- Pool_W check: nếu frame đang xử lý là `primary_beat_frame` → generate narration full
- Frame non-primary trong cùng scene chunk → check verbatim caption (giữ nếu có), nếu không thì append "" (empty cell)
- Bỏ tempo per-frame hint, thay bằng beat purpose + emotion + density của scene chunk
- Update `_build_messages`: inject `scene_chunk_info` thay cho `tempo`
- File: `app_backend/streaming_pipeline/pools/writer.py`, `orchestrator.py`

### Task 3: UI indicator cho frame "merged"
- Editor frame list: frame thuộc cùng scene chunk hiển thị color band cùng màu (vd nhạt) ở left edge
- Frame trống (non-primary) hiển thị tooltip "Gộp với khung X" + icon link
- File: `app_desktop/src/pages/editor/EditorWorkspacePage.tsx`, `editorTypes.ts`

### Task 4: Backward compat scene_chunks legacy
- Settings flag `narration_mode: "per_frame" | "scene_beat"` (default scene_beat)
- Per_frame mode bypass scene_chunks logic, giữ behavior cũ
- File: `app_backend/streaming_pipeline/models.py`, `settings.py`

---

## Phase 2 — Narrative Critic loop

Lọc câu AI-sounding, generic, sến mà validation technical không bắt được.

### Task 5: Pool_C (Critic) per-batch
- Worker mới `CriticPoolWorker` chạy sau Pool_W per-batch
- Input: list narrations + scene_chunks + style bible
- Output JSON: `{verdicts: [{frame_index, score:0-10, issues:["ai_prose","generic","sến","repetition","weak_opener","poor_cadence"], suggestion:"..."}]}`
- Cutoff threshold: score < 6 → flag rewrite
- File: `app_backend/streaming_pipeline/pools/critic.py` (mới)

### Task 6: Critic rewrite loop trong orchestrator
- Sau khi w_pipeline xong batch, trước khi commit narration:
  - Gọi critic
  - Frame nào bị flag → Pool_W rewrite với critic feedback (1 vòng cap)
  - Update narration cuối + persist
- Cap 1 critic vòng / batch để tránh loop vô tận
- File: `app_backend/streaming_pipeline/orchestrator.py`

### Task 7: Pool_C client + account
- Critic dùng chung writer's Copilot account hoặc account riêng (settings)
- Add `pools.critic.browser_profile` vào StreamingPipelineSettings
- File: `app_backend/streaming_pipeline/settings.py`, `service.py`

---

## Phase 3 — Style bible + narrator persona

Video có brand voice nhất quán cho cả project.

### Task 8: Style bible schema + presets
- Settings project thêm `narrator_style: { id, system_prompt_addon, preferred_openers, banned_openers, cadence_hint, sample_narrations[] }`
- 4 preset cứng: `cinematic_dark`, `dramatic_recap`, `cold_observer`, `epic_battle`
- File: `app_backend/streaming_pipeline/models.py`, `settings.py`

### Task 9: Style bible inject vào Pool_W prompt
- `_WRITER_SYSTEM_PROMPT` tách phần "TONE" thành dynamic load từ style bible
- 3-5 sample narrations của style được include trong context message
- File: `app_backend/streaming_pipeline/pools/writer.py`

### Task 10: UI chọn narrator style
- Editor settings panel: dropdown chọn 1 trong 4 preset + preview sample narrations
- Save vào project settings
- File: `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx`, components mới

---

## Phase 4 — Storytelling-oriented prompt rewrite

Pool_W prompt thoát khỏi "data transformation" framing.

### Task 11: Refactor Pool_W system prompt
- Mở đầu: "You are narrating a continuous dramatic visual story for Vietnamese YouTube viewers listening through TTS..."
- Cắt 60% rules thừa, gộp 8 nhóm hiện tại → 4 nguyên tắc lõi: (1) length & rhythm (2) narrative continuity (3) Hán-Việt translation (4) anti-repeat
- Thêm 8-10 BAD vs GOOD exemplar mạnh từ test4 thật (có dấu, đúng tone)
- Test prompt mới với cùng evidence để so sánh trước/sau
- File: `app_backend/streaming_pipeline/pools/writer.py`

### Task 12: Tone hint per-tempo refactor
- Tone hint hiện tại quá chi tiết → đơn giản còn 2-3 dòng cho mỗi tempo
- Focus "spoken rhythm" thay vì "text quality": câu phải đọc lên nghe được, không phải đọc-mắt mới hiểu
- File: `app_backend/streaming_pipeline/pools/writer.py`

---

## Phase 5 — TTS-aware (chỉ làm sau khi 1-4 ổn)

### Task 13: SSML enhancer pool
- Pool mới `Pool_X` (eXpressive) chạy sau Pool_C: input narration text + scene chunk emotion → output SSML với `<break>`, `<prosody rate>`, `<emphasis>`
- Optional pool, fallback plain text nếu disabled
- File: `app_backend/streaming_pipeline/pools/ssml.py` (mới)

### Task 14: TTS service support SSML
- Check current `app_backend/services/tts_service.py` support SSML hay chưa
- Update F5/Vbee adapter để pass SSML tags
- File: `app_backend/services/tts_service.py`

### Task 15: TTS Director — chọn voice/style per-beat
- Mapping `{beat_purpose: tts_preset}`: reveal→whisper+slow, battle→fast+intense, emotional→softer, etc.
- Inject vào TTS render request
- File: `app_backend/services/tts_service.py`, render service

### Task 16: Audio continuity pass
- Sau render TTS từng đoạn: check transition abruptness (dB jump), energy spike, silence placement
- Insert silence padding hợp lý giữa scene chunks
- File: `app_backend/services/render_video_service.py`

---

## Phase 6 (optional) — Memory + selectivity

### Task 17: Emotion memory per character
- `permanent_ctx.character_registry[char_id]` thêm `current_emotion`, `relationships`, `recent_actions`
- Pool_S update mỗi batch dựa trên hành động trong batch
- Pool_W đọc khi build prompt
- File: `models.py`, `summary.py`, `writer.py`

### Task 18: Frame importance scoring + skip
- Pool_V xuất thêm `importance_score: 0-1` (duplicate pose, transition only → 0.2; reaction shot, reveal → 0.9)
- Pool_S override scene_chunks dựa trên score (frame importance < 0.3 không phải primary_beat)
- File: `vision.py`, `summary.py`

### Task 19: Adaptive narration density theo genre
- Settings project: `genre: action|drama|comedy|horror|slice_of_life`
- Mỗi genre có narration_density profile khác (action=sparse, drama=dense)
- File: `settings.py`, integrate vào Pool_S prompt

### Task 20: Tests + verify trên test4
- Unit tests cho mỗi pool mới (critic, ssml)
- Integration test full pipeline E2E với fake responses
- Manual verify trên test4.mk + 1 project khác (vd Bất Tử Vương 1-50)
- Acceptance: 40 frame test4 → 12-18 narration, không có câu "AI prose generic", TTS đọc lên nghe cinematic
- File: `tests/streaming_pipeline/`

---

## Acceptance criteria tổng

Phase 1 done khi:
- test4.mk 40 frame → 12-18 primary beat narrations
- Frame non-primary có verbatim caption hoặc empty
- UI hiển thị scene grouping rõ ràng

Phase 2 done khi:
- Critic flag được ≥80% câu sến/AI-prose mà human review thấy tệ
- Rewrite improve narration đáng kể (subjective review)

Phase 3 done khi:
- 4 narrator style preset hoạt động, mỗi style cho output khác biệt rõ
- User chọn style → toàn project áp dụng

Phase 4 done khi:
- Pool_W prompt < 60% kích thước hiện tại
- Output trên test4 nghe "human storyteller", không "AI captioning"

Phase 5 done khi:
- TTS render với SSML có break/prosody, audio nghe cinematic
- Transition giữa scene chunks mượt

Phase 6 done khi:
- Character emotion memory ảnh hưởng narration rõ ràng (vd nhân vật vừa bị phản bội → narration thể hiện distrust)
- Genre profile thay đổi narration density đo đếm được
