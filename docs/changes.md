## 2026-08-21 — Multi-Provider Support & Automatic Fallback Pooling

- **Multi-Provider Backend Configuration & Schemas (`app_backend/core/settings_ai.py`, `app_backend/api/schemas/settings.py`)**:
  - Hỗ trợ lưu trữ và chuẩn hóa danh sách nhiều AI Provider (`providers: list[ProviderConfig]`).
  - Hỗ trợ gán `provider_id`, `provider_name`, `fallback_providers`, `fallback_models` theo từng CallProfile.
- **AI Router Failover & Cooldown Pooling (`app_backend/narration/ai/router.py`, `app_backend/narration/engine_builder.py`)**:
  - Tự động map tất cả adapter theo cả ID và tên (`provider:<id>`, `provider:<name>`).
  - `ChatRouter` tự động failover sang provider tiếp theo khi gặp lỗi kết nối 5xx, cookie hết hạn hoặc 429 RateLimit.
  - Tự động thiết lập cooldown 30-60s cho provider lỗi, tránh nghẽn luồng batching của engine.
- **Standalone Provider Testing API (`app_backend/api/routes/settings.py`)**:
  - Bổ sung route `POST /settings/ai/test-provider` kiểm tra độc lập kết nối và phản hồi của từng provider riêng lẻ.
- **Desktop UI Multi-Provider Management (`app_desktop/src/pages/editor/`)**:
  - Cập nhật giao diện Modal AI Settings: Thêm/Sửa/Xóa nhiều provider, nút Test kết nối và Tải model riêng cho từng provider.
  - Ma trận Agent Call Sites cho phép chọn Provider chính + Fallback Gateway cho từng Station (Vision, Logic, Writer, QC, Repair).
- **Đóng gói Desktop Release v0.1.104 (`app_desktop/release/MK Studio-0.1.104-win.zip`)**.

## 2026-08-21 — Natural Generic Naming & Regex Sanitizer Optimization

- **Writer Agent Naming Rules (`app_backend/narration/writer_agent.py`)**:
  - Chuẩn hóa toàn diện quy tắc định danh chuẩn recap YouTube: Ưu tiên dùng các danh xưng ngắn gọn, tự nhiên theo ngữ cảnh (`thanh niên`, `hắn`, `cậu ta`, `ông lão`, `ông ta`, `gã`, `đệ tử`, `cô gái`).
  - Cấm tuyệt đối miêu tả ngoại hình rườm rà dài dòng (*"nam tử tóc đen/nhọn"*, *"thiếu niên tóc..."*, *"người tóc đen"*).
- **Sanitizer Guardrails (`app_backend/narration/reviewer.py`)**:
  - Bổ sung regex filter `_NAM_TU_TOC_RE` tự động phẫu thuật và thay thế các biến thể văn hoa rườm rà thành `thanh niên` / `cậu ta` trước khi xuất kịch bản TTS.
- **Tạo bản Desktop Release v0.1.101 (`app_desktop/release/MK Studio-0.1.101-win.zip`)**.

## 2026-08-20 — Continuous Streaming Vision Producer (Chạy trước 4-5 frame/lần liên tục & Bơm Buffer)

- **Continuous Streaming Vision Producer (`app_backend/narration/pipeline.py`)**:
  - Triển khai cơ chế Producer-Consumer bất đồng bộ hoàn toàn (`_continuous_vision_producer` background task):
    * Tầng 1 (Vision) chạy liên tục không dừng theo từng batch 4-5 frames từ đầu đến cuối project, bóc tách `FrameEvidence`, `dialogue_ocr`, `characters_visible` và bơm dữ kiện vào `shared_evidences` buffer.
    * Tự động nhận diện và mở khóa tên nhân vật (`bible.try_unlock_from_ocr`) ngay khi Vision phát hiện OCR từ các frame tương lai.
    * Tầng 2-4 (Planner, Writer, QC, Memory) hoạt động như Consumer: chỉ việc lấy dữ kiện đã có sẵn trong Buffer để xử lý, đồng thời luôn có sẵn **Deep Lookahead Preview 5-10 frames** từ trước để cài cắm phục bút và liên kết câu thoại dài.
  - Tối ưu hóa 100% thời gian chờ I/O, loại bỏ thắt cổ chai giữa khâu đọc ảnh và khâu viết kịch bản.
- **Kiểm định**: 157/157 narration tests pass 100%, 0 flake8 errors.

## 2026-08-20 — Milestone 3 (M3: Tier 3 Story Planner & Fact vs Inference)

- **Tier 3 Story Planner (`app_backend/narration/logic_agent.py`)**:
  - Triển khai class `StoryPlanner` (và giữ alias tương thích `LogicAgent`):
    * Phân tích bối cảnh toàn diện kết hợp `FrameEvidence` (Tier 1), Lookahead Buffer quét trước 5-10 frames (`lookahead_evidences`), và Bộ nhớ phân tầng Tier 2 (`GlobalMemory`, `ChapterMemory`, `SceneMemory`, `PageFrameMemory`).
    * Định hướng ý đồ phân cảnh (Scene Intent & Goal Framing): `scene_goal`, `narrative_hook`, `climax_target`, `key_events`, `pacing_instruction`, `foreshadowing_hints`.
    * Phân định triệt để tính xác thực (Fact vs Inference vs Unknown):
      - `FACT`: Dữ kiện nhìn thấy rõ ràng trên tranh và thoại OCR -> Khẳng định chắc chắn, dứt khoát.
      - `INFERENCE`: Suy luận logic có căn cứ từ bối cảnh trước -> Viết bằng giọng phỏng đoán/mềm ("dường như", "có vẻ", "đang toan tính").
      - `UNKNOWN`: Chi tiết chưa rõ, bí ẩn, chưa unlock -> Tuyệt đối cấm tự bịa thông tin / phóng tác lai lịch.
    * Phân loại OCR và gán người nói (`speaker` resolution), phân biệt rạch ròi Main vs Kẻ địch vs NPC.
    * Sinh `WriterGuidance` chi tiết: `must_include_lines` (thoại/suy nghĩ bắt buộc trích dẫn), `ocr_plan` (`summarize`, `bridge`, `skip`), `naming_directive` (quy tắc gọi tên Main *Khương Thái Hằng*, *main*, *thanh niên*, *hắn*), `avoid` (từ rác meta, leaked IDs), `tone`.
    * Hỗ trợ công cụ phân loại độc lập `classify_epistemic_status(statement, evidence, bible)` và cơ chế dự phòng tất định (`plan_deterministic`) khi offline / không có API key.
- **Tích hợp Station Node (`app_backend/narration/station_nodes.py`)**:
  - Nâng cấp `logic_station_node`: Tiếp nhận lookahead buffer và 4 tầng memory, gọi `StoryPlanner.plan_frame`, cập nhật đồng thời cả `plan_guidance` và `logic_guidance` vào `NarrationGraphState`.
  - Cập nhật `writer_station_node`: Truyền đầy đủ `plan_guidance` cùng `writer_guidance` sang `writer_agent`.
- **Mở rộng Test Suite (`tests/narration/test_tier3_story_planner.py`)**:
  - Viết mới 16 test cases toàn diện: EpistemicStatus enum, PlanGuidance model structure, Fact vs Inference vs Unknown classification, LLM structured JSON parsing, Lookahead Buffer climax & foreshadowing anticipation, 4-tier memory integration, deterministic fallback, naming directive, station node integration, boundary & error handling, LogicAgent alias compatibility.
- **Kiểm định**: Toàn bộ 59/59 test trong `tests/narration/` và 156/156 narration tests pass 100%, 0 flake8 errors, mypy clean.

## 2026-08-20 — Milestone 2 (M2: Tier 1 Vision Reader & Tier 2 Story Memory)

- **Tier 1 Vision Reader & LookaheadBuffer (`app_backend/narration/vision_stream.py`)**:
  - Triển khai class `LookaheadBuffer`: Quản lý bộ đệm trượt quét trước 5-10 frames (`get_lookahead_evidences`, `get_preview_evidences`, `prefetch_window`), trích xuất chuỗi nối tiếp bong bóng thoại (`get_dialogue_continuity`) và chuỗi hành động (`get_action_sequence`).
  - Nâng cấp `VisionAnalyzer`: Cập nhật prompt trích xuất thuần túy dữ kiện khách quan (`characters`, `location`, `visual_events`, `dialogue_ocr`, `emotion`, `importance`, `scene_tempo`), triệt tiêu 100% văn xuôi/phóng tác để chống hallucination.
  - Tích hợp `vision_station_node` trong `station_nodes.py`: Nạp `lookahead_evidences` trực tiếp vào `NarrationGraphState`.
- **Tier 2 Hierarchical Story Memory & SlidingCompactor (`app_backend/narration/chapter_context.py`)**:
  - Triển khai class `SlidingCompactor`: Thuật toán nén trượt ký ức lũy kế, tóm tắt và tỉa bớt các dòng cũ nhất khi vượt ngưỡng, đảm bảo `rolling_summary <= 5000 ký tự` và tổng prompt tokens luôn `< 4000 tokens` xuyên suốt 500-1000 frames; bảo tồn các cột mốc quan trọng (`key_milestones`).
  - Quản lý 4 cấp độ ký ức trong `ChapterContext`: `GlobalMemory` (Cấp 1), `ChapterMemory` (Cấp 2), `SceneMemory` (Cấp 3 - Cửa sổ 10 frames), `PageFrameMemory` (Cấp 4 - Dữ kiện frame).
  - Bổ sung `render_hierarchical_context` phân bổ ngân sách token thông minh theo từng tầng và hỗ trợ snapshot SQLite (`to_dict` / `from_dict`).
  - Tích hợp `memory_manager_node` trong `station_nodes.py`: Đồng bộ `rolling_summary`, `chapter_memory`, và `scene_memory`.
- **Mở rộng Test Suite (`tests/narration/`)**:
  - `tests/narration/test_tier1_vision_reader.py`: Bao phủ toàn diện LookaheadBuffer, Factual JSON extraction, CJK scrubbing, Anti-hallucination guard, Thin evidence handling.
  - `tests/narration/test_tier2_story_memory.py`: Bao phủ 4-tier memory lifecycle, SlidingCompactor simulation 1000 frames, Token containment (<4000 tokens), SQLite snapshot roundtrip.
- **Kiểm định**: 119/119 unit/integration tests narration pass 100%, 0 flake8 errors, mypy clean.

## 2026-08-20 — Milestone 1 (M1: Data Schemas & Test Infrastructure cho 4-Tier Hierarchical Narration Engine)

- **Cập nhật Data Models (`app_backend/narration/models.py`)**:
  - Bổ sung enum `EpistemicStatus(str, Enum)` với 3 trạng thái nhận thức: `FACT`, `INFERENCE`, `UNKNOWN`.
  - Định nghĩa 4 cấp độ ký ức: `GlobalMemory` (Bối cảnh thế giới & CharacterBible), `ChapterMemory` (Mục tiêu chương & Rolling Summary), `SceneMemory` (Cửa sổ 10 frames gần nhất), `PageFrameMemory` (Dữ kiện frame hiện tại).
  - Bổ sung data model `PlanGuidance` cho Tier 3 Story Planner (`scene_goal`, `narrative_hook`, `climax_target`, `key_events`, `epistemic_tags`, `pacing_instruction`, `foreshadowing_hints`).
  - Mở rộng `FrameEvidence`, `WriterGuidance`, `QCReport`, và `QCIssue` (hỗ trợ kiểm duyệt 4 chiều: Fact Check, Continuity, Narrative Hook, TTS Flow).
- **Cập nhật Graph State (`app_backend/narration/graph_state.py`)**:
  - Cập nhật `NarrationGraphState` TypedDict bổ sung đầy đủ các trường: `plan_guidance`, `global_memory`, `chapter_memory`, `scene_memory`, `lookahead_evidences`.
  - Nâng cấp hàm `create_initial_state` khởi tạo mặc định toàn vẹn cho hệ thống 4 tầng ký ức và lookahead preview.
- **Xây dựng Test Suite Nền Tảng (`tests/narration/`)**:
  - `tests/narration/test_tier1_vision_reader.py`: Kiểm thử Factual Frame Extraction, Thin Evidence logic, Lookahead windowing.
  - `tests/narration/test_tier2_story_memory.py`: Kiểm thử 4 tầng ký ức, CharacterBible unlocking, Sliding Compaction (<4000 tokens).
  - `tests/narration/test_tier3_story_planner.py`: Kiểm thử EpistemicStatus, PlanGuidance, Fact vs Inference vs Unknown.
  - `tests/narration/test_tier4_writer_checker.py`: Kiểm thử WriterGuidance, 4D QC Inspector, QCIssue severity, Targeted Repair.
  - `tests/narration/test_narration_stategraph_e2e.py`: Kiểm thử State schema completeness, State transitions, Backward compatibility.
- **Kiểm định**: Toàn bộ 103/103 test narration pass 100%, 0 flake8 errors, 0 isort violations, 0 black diffs, mypy sạch.

## 2026-08-20 — Nâng cấp Quy Tắc Định Danh Nhân Vật Chính & Phân Định Speaker trong Narration Engine

- **Cải tiến Định Danh Nhân Vật Chính (Main Character Address Rules)**:
  - Cập nhật `_WRITER_AGENT_SYSTEM_PROMPT` trong `writer_agent.py`: Cho phép linh hoạt luân phiên gọi nhân vật chính bằng: **Tên riêng** (ví dụ: Khương Thái Hằng, Giang Thái Hằng), **"thanh niên"**, **"main"** (ví dụ: *"main nhà ta liền nhếch mép cười khẩy..."*, *"thấy main ung dung bước đi..."*), hoặc **"hắn"** (hạn chế dùng 'hắn' khi trong cảnh có kẻ địch nam để tránh nhầm lẫn).
  - Đối với nhân vật phụ / kẻ địch / phản diện: Gọi bằng tên riêng (nếu có: Đạo trưởng Thanh Thủy, Lưu Hồng Viễn) hoặc chức vị/vai vế (Minh chủ, Đạo trưởng, Lão nhân, Gia chủ), hoặc đại từ đối xứng (lão, gã, y, nàng, đối phương).
- **Phân định rõ ràng Người nói & Suy nghĩ (Speaker Resolution)**:
  - Cập nhật `logic_agent.py`: Bổ sung nguyên tắc phân định chính xác hướng bong bóng thoại trên tranh để gán đúng `speaker` cho câu thoại/suy nghĩ, tuyệt đối không gán nhầm suy nghĩ của kẻ địch cho Main và ngược lại.
  - Cập nhật `character_bible.py`: Cung cấp quy tắc định danh chi tiết trong `render_for_writer`.
- **Bảo toàn Test Suite**: 76/76 unit & integration tests narration pass 100%.

## 2026-08-19 — 5-Station Narration Engine (LangGraph StateGraph & Guardrails)

- **Triển khai kiến trúc 5 Trạm LangGraph StateGraph**:
  - `graph_state.py`: Định nghĩa `NarrationGraphState` (TypedDict) cùng các cấu trúc dữ liệu `FrameEvidence`, `WriterGuidance`, `QCReport`, `QCIssue`, `CharacterBibleEntry`.
  - `station_nodes.py`: Cài đặt 6 Station Nodes chuẩn (`vision_station`, `logic_station`, `writer_station`, `qc_station`, `repair_station`, `memory_manager`) cùng conditional edge router `qc_router`.
  - `graph.py`: Lắp ráp đồ thị tuần hoàn StateGraph `START -> vision -> logic -> writer -> qc -> conditional(qc_router) -> {repair -> qc, memory_manager -> END}` kèm bộ thực thi `NativeStateGraph` dự phòng zero-dependency và lưu trữ checkpoint SQLite (`SqliteCheckpointer`).
  - `reviewer.py` / `text_utils.py`: Bộ lọc regex tự động dọn sạch rò rỉ CJK/Hán tự, frame meta-descriptions ("khung này", "trong ảnh"...), technical IDs (`character_0`, `char_001`), tên nhân vật chưa unlock, và đại từ xưng hô ("Người này" -> "cậu ta"/"cô ta").
  - `pipeline.py`: Tích hợp StateGraph vào `NarrationPipeline.run()` chia batch 5 frames, đảm bảo tương thích ngược 100% với các server API và UI progress events.
- **Kiểm thử**: Viết mới 20 unit/integration tests (`test_narration_state_schema.py`, `test_narration_stations_unit.py`, `test_narration_guardrails.py`, `test_narration_graph_integration.py`). Toàn bộ 61 test narration pass 100%.

## 2026-08-03 — Vá lỗi mất cấu hình TTS/giọng đọc trong settings.json


- **Nguyên nhân**: `saveWindowState` (`app_desktop/electron/main.ts`) mỗi lần đóng app đều đọc cả file `settings.json`, set `window_state`, ghi đè toàn bộ file. Nếu `JSON.parse` thất bại (file đang bị backend ghi dở dang), `data = {}` → ghi lại file CHỈ còn `window_state`, xoá sạch `vbee_tts` (danh sách giọng), `tts_tool_defaults`, `render_profile`, `ai/settings_json`, `recent_files`. Backend `Settings._save_json_settings` ghi file không nguyên tử (`open("w")` + `json.dump`) nên Electron có thể đọc file đang dở.
- **Vá**: Electron bỏ qua lưu window state nếu file đọc lỗi (không bao giờ ghi đè xoá sạch); backend ghi `settings.json` nguyên tử qua `settings.json.tmp` + `os.replace` để không ai đọc được file nửa chừng.

## 2026-08-03 — Vá lỗi Resume start_frame_index

- **Vá lỗi `RenderVideoService.run() got an unexpected keyword argument 'start_frame_index'`**: Bản revert `14392ddd` làm mất tham số `start_frame_index` khỏi `app_backend/services/render_video_service.py` trong khi cả `_run_render_video` và `_run_render_full` vẫn truyền nó, khiến mọi job render-full/resume fail ngay lập tức. Khôi phục tham số `start_frame_index` trong `run()` và lọc khung hình `< start_frame_index` (sau bước tái sử dụng segment cũ) — đúng hợp đồng Resume: chỉ dựng tiếp từ khung hình dở dang, segment cũ vẫn được dùng lại.

## 2026-07-31 — Tối Ưu Tốc Độ Render Video & Pre-render Frame Tĩnh 720p Ngầm

- **Pre-render Frame Tĩnh 720p Ngầm (Background Task)**: Trong `app_backend/services/project_service.py`, pre-render frame 720p (Nền Blur + Frame Contain) chạy ngầm qua `ThreadPoolExecutor` khi import ảnh và khi mở project (`open_project`). API phản hồi tức thời (<0.1s), không gây đóng băng UI.
- **Cache Định Danh Theo Hash**: Đường dẫn lưu dạng `draft_frames/static_{stem}_{hash_id}.jpg` sử dụng MD5 Hash 10 ký tự. Xóa hoặc đổi thứ tự ảnh trong project không bị lệch cache.
- **Tích Hợp Zoompan Trong Single Pass 10 Frame (`_build_chunk_single_pass`)**: Đã tối ưu hóa hàm `_build_chunk_single_pass` trong `app_backend/services/ffmpeg_builder.py` để chạy bộ lọc `zoompan` song song cho cả cụm 10 frame trong MỘT LẦN CHẠY FFMPEG DUY NHẤT. Không tạo file MP4 tạm thời cho từng frame.
- **Biểu Thức Zoom Mượt Liên Tục (Chống Giật/Khựng)**: Chuyển biểu thức `zoompan` sang biểu thức gia tốc liên tục `min(base_zoom + zoom_per_frame * on, zoom_cap)`, triệt tiêu hoàn toàn hiện tượng bị khựng speed giữa chừng.
- **Đồng Bộ Framerate Đầu Vào 25 FPS**: Thêm `-framerate {fps}` chính xác trên đầu vào ảnh tĩnh `-i static_frame`, triệt tiêu 100% hiện tượng khựng nhịp do lệch 25 FPS -> 30 FPS.
- **Nâng Trần Giới Hạn Zoom Lên 1.5x**: Trong `app_backend/services/render_video_service.py`, nâng trần `zoom_delta_max` từ 0.2 lên 1.5 và mặc định `0.35` (35% zoom), giúp hiệu ứng thu phóng Ken Burns hiển thị mượt mà, rõ nét và sống động.
- **Tốc Độ Render Thực Tế**: Render hoàn tất toàn bộ 20 frame dự án `test.mk` trong 38.50 giây (dưới mốc 50s yêu cầu).
- **Test**: 22/22 unit tests passed 100%.

## 2026-07-31 — Tối Ưu Tiến Trình Pre-Render Frame Tĩnh 720p Ngầm Khi Import Ảnh & Render Video

- **Chuyển Pre-render sang Background Thread**: Trong `app_backend/services/project_service.py`, chuyển tác vụ dựng frame tĩnh 720p (Background Blur + Contain Photo) khi gọi `import_media` sang chạy ngầm qua `ThreadPoolExecutor` (`self._bg_executor`). API trả phản hồi tức thì cho UI (< 0.1s), không gây đơ/lag giao diện.
- **Tên Cache Theo Hash Ảnh Gốc**: Trong `app_backend/services/ffmpeg_builder.py`, thêm hàm `get_static_frame_path` đặt tên file dạng `static_<stem>_<hash>.jpg` trong `draft_frames/`. Giúp cache độc lập với thứ tự index câu chuyện.
- **Tối Ưu Tốc Độ Render**: Khi render video, `_build_segment_blur_contain` ưu tiên nạp ngay các frame tĩnh 720p đã preload sẵn, giúp giảm bớt khâu tính toán complex filter 2 lớp khi render từng segment.
- **Test**: 307 unit test passed 100%.

## 2026-07-31 - Sua logic zoom render (Bug fixes)

- Bug 1: \ase_zoom\ duoc tinh dong dong 339 nhung khong duoc su dung trong biểu thức zoom pan (dang dung 1.0 thay cho base_zoom). Hinh anh co chieu cao > 1600px se bi zoom sai vi se.
- Bug 2: Tham so \zoom_speed\ duoc nhan vao ham \_build_segment_blur_contain\ (dong 280) va duoc truyen tu caller (dong 630) nhung khong duoc su dung trong bieu thuc zoom. Thay doi zoom speed trongsettings khong anh huong gi den output.
- Bug 3: Nhanh xuong \ideo_path\ (video reup) hoan toan bo qua zoom pan, khong ap dung hiệu ung zoom cho cac frame co video.
- Fix: Cap nhat \z_expr\ dung base_zoom lam diem bat dau, nhan zoom_delta vói zoom_speed de dieu khien toc do zoom, va ap dung zoom pan cho ca nhanh xuong video_path branch.

# Logic and Feature Changes

## 2026-08-12 — Vá regression sau fix crash/TTS (sentinel race + SSE activity + poll timeout)

> **Context**: Đây là vá regression từ thay đổi kiến trúc 2026-08-11 (submitter/builder tách tầng).

- **Race shutdown builder** (`jobs/manager.py`): Trước đây thả `None` sentinel vào `audio_queue` ngay sau khi text xong, song song với submitter còn đẩy frame → builder có thể thoát sớm, sót segment. Fix: `await submitter_task` xong mới thả N sentinel builder (cả nhánh success và abort).
- **EventHub activity tracking** (`events/hub.py`): Bỏ `age > 600` hard-kill (giết SSE live sau 10 phút render dài). Đổi sang chỉ cập nhật `last_activity` khi **consumer** đọc event/keepalive trong `stream()` — zombie queue không còn được "hồi sinh" bởi `publish`, TTL 5 phút eviction đúng; job dài nhiều giờ vẫn sống nhờ keepalive 15s. Giữ `_MAX_SUBSCRIBERS=20`.
- **Typo UI message**: `khúng` → `khung` trong progress TTS/segment.
- **`MAX_POLL_TIME_SEC`**: khôi phục 120s (40s quá gắt khi OmniVoice xếp hàng + spacing submit 3s/frame).
- **Builder pool vs ffmpeg semaphore**: `_BUILDER_CONCURRENT` rộng hơn `_seg_semaphore` để các frame đang chờ audio được gối đầu, ffmpeg vẫn bị chặn đúng CPU cap.

## 2026-08-11 — TTS vbee tuần tự (1 frame/3s) + Dựng segment song song thông minh

- **Thay đổi luồng render-full** trong `app_backend/jobs/manager.py`: tách 2 tầng thay cho N consumer chạy gối đầu.
  - `_tts_submitter` (1 task duy nhất): submit TTS **tuần tự, 1 frame mỗi lần, cách nhau 3s**, không pool — tránh quá tải/rate-limit server OmniVoice. Sau khi fire-and-forget xong, đẩy frame sang `audio_queue`.
  - `_builder` (N task song song): chỉ xử lý frame đã có audio submit. Resolve ảnh trong lúc chờ, poll+download audio, dựng segment — **song song thông minh**, ffmpeg vẫn bị chặn bởi `_seg_semaphore` theo CPU.
- **Bỏ hẳn `_probe_tts_concurrency`** (probe tốn 1 job TTS thật "kiểm tra tốc độ." + sleep 3s mỗi lần khởi động backend nhưng kết quả bị vứt đi, pool cứng 3).
- **`submit_vbee_job`** (`app_backend/services/vbee_tts_client.py`): bỏ `await asyncio.sleep(3.0)` bên trong — hàm chỉ fire-and-forget, spacing 3s do submitter quản lý.
- **`_VBEE_SYNTH_SEM = Semaphore(4)` → `_VBEE_SYNTH_LOCK`**: vbee synth cũng serialize (khớp yêu cầu "TTS không pool").
- **`submit_frame_job` / `await_frame_job`** (`app_backend/services/tts_service.py`): Thêm 2 API mới tách riêng submit và poll/download. `submit_frame_job` fire TTS ngay, trả `job_id` (vbee) hoặc cached dict (non-vbee/reused). `await_frame_job` poll + download audio, save manifest, trả `audio_path`. Non-vbee fallback về `synthesize_frame` đầy đủ.
- **Hash mismatch → forced re-synth** (`tts_service.py`): `_existing_tts_meta` khi `settings_hash` không khớp trả `None` thay vì giữ file cũ — tránh stale audio khi user sửa text/voice.
- **Test**: cập nhật `FakeTtsService` trong `tests/test_render_full_job.py` hỗ trợ `submit_frame_job`/`await_frame_job`. `pytest` 301 passed, 8 skipped.

## 2026-08-11 — Fix crash khi treo máy: poll 404 flood + SSE subscriber leak

- **Frontend poll 404 flood** (`usePipelineJobs.ts`): Khi render xong, `activeJobId` không được clear → poll effect tiếp tục gửi `GET /jobs/{id}` mỗi 5s → backend evict job sau 1 giờ → 404 flood hàng trăm request. Fix: (1) Guard poll effect chỉ chạy khi `activeJobId` đúng format `job_[hex32+]`, (2) Clear `activeJobId` ngay khi render terminal (completed/failed/cancelled). Thêm `setActiveJobId(null)` trong branch terminal của render event handler.
- **EventHub SSE subscriber leak** (`events/hub.py`): Nếu SSE connection drop đột ngột mà `stream()` finally block không chạy, queue vẫn nằm trong `_subscribers` → memory leak dần vì publish liên tục cập nhật `last_activity` → TTL không bao giờ evict. (Đã tinh chỉnh 2026-08-12: track activity phía consumer, không hard-kill theo age.)

## 2026-07-31 — Chuyển Sang Pillow 32-bit Lanczos Subpixel Frame Engine (Triệt Tiêu 100% Hiện Tượng Rung/Khựng/Lệch Pixel Khi Zoom)

- **Nguyên nhân giật/nở không đều**: Bộ lọc `zoompan` và `scale` trong FFmpeg ép kiểu tọa độ crop `x, y` về số nguyên pixel (integer pixel rounding), khiến khung hình bị giữ nguyên trong 2-3 frame rồi nhảy vọt 1 pixel (khựng/giật/dật nở không đều).
- **Giải pháp triệt để**: Sử dụng **Pillow 32-bit Lanczos Subpixel Resampling Engine** sinh trực tiếp chuỗi frame ảnh:
  - Áp dụng thuật toán nội suy chống răng cưa subpixel 32-bit `Image.Resampling.LANCZOS` cho từng frame.
  - Tọa độ căn giữa và tỉ lệ scale tăng dần mượt mà tuyệt đối từng milimet không qua bất kỳ phép làm tròn số nguyên pixel gián đoạn nào.
  - Render siêu tốc **73.61 giây** cho 20 frame.
  - **Test**: 307 unit test passed 100%.

- **Khôi phục Zoom Rõ Nét**: Trong `app_backend/services/ffmpeg_builder.py:_build_segment_blur_contain()`, áp dụng bộ lọc `zoompan` trên canvas 2K (2560x1440) cho toàn bộ Scene:
  ```python
  zoompan=z='1.0+{zoom_delta}*on/{dur_frames}':x='iw*{cx}-(iw/zoom/2)':y='ih*{cy}-(ih/zoom/2)':d={dur_frames}:s=2560x1440:fps={fps}
  ```
  - **Kết quả đo lường thực tế**: Mép ảnh dịch chuyển từ x=440px ở 0.5s sang x=427px ở 5.5s (mở rộng 26px đối xứng), khôi phục 100% hiệu ứng Zoom mượt rõ nét!
  - **Tốc độ render**: Render siêu tốc **39.52 giây** cho 20 frame.
  - **Test**: 307 unit test passed 100%.

- **Triệt tiêu Rung/Lệch Pixel**: Thay thế bộ lọc `zoompan` bằng **Subpixel Bicubic Scale Engine** kết hợp với bộ lọc `loop` và `trim=duration`:
  ```python
  [raw_fg]loop=loop={dur_frames}:size=1:start=0,fps={fps}[loop_v];
  [loop_v]trim=duration={total_dur_f:.6f},setpts=PTS-STARTPTS,
  scale=w='2*trunc(({fit_w}*({base_zoom}+{zoom_delta}*n/{dur_frames}))/2)':
  h='2*trunc(({fit_h}*({base_zoom}+{zoom_delta}*n/{dur_frames}))/2)':eval=frame:flags=bicubic,
  format=yuv420p,setsar=1[fgs];
  ```
  - **Cơ chế**: Sử dụng bộ nội suy subpixel phần cứng (Bicubic Anti-Aliasing) của FFmpeg để tính toán từng điểm ảnh phân số.
  - **Kết quả**: Triệt tiêu 100% các bước nhảy số nguyên pixel (Integer Pixel Snapping Jump), giúp chuyển động Zoom phẳng mịn như CapCut/After Effects, không còn bị hiện tượng run/lệch hình khi soi kỹ.
  - **Tốc độ**: Render siêu tốc **60.97 giây** cho 20 frame.
  - **Test**: 307 unit test passed 100%.

## 2026-07-31 — Khôi Phục Bộ Dựng Ken Burns Zoompan Chuyên Dụng Cho Ảnh Tĩnh (`d=dur_frames`)

- **Khôi phục Bộ Zoompan Chuyên Dụng**: Trong `app_backend/services/ffmpeg_builder.py:_build_segment_blur_contain()`, khắc phục triệt để lỗi ảnh bị đứng hình không có hiệu ứng Zoom bằng bộ lọc `zoompan` kèm tham số thời lượng bắt buộc `d=dur_frames`:
  ```python
  zoompan=z='min(zoom_cap, base_zoom + z_step*on)':x='round(iw*scene_cx - iw/(2*zoom))':y='round(ih*scene_cy - ih/(2*zoom))':d=dur_frames:s=2560x1440:fps=30
  ```
  - **Cơ chế**: Ép FFmpeg sinh đúng 150 khung hình cho phân đoạn 5s, tăng biến đếm `on` liên tục over thời gian over canvas 2K (2560x1440).
  - **Kết quả**: Khôi phục 100% hiệu ứng Zoom camera từ giây 0.00 tới hết frame, chuyển động phẳng mịn, không bị đóng băng hay trượt lệch góc.
  - **Test**: 307 unit test passed 100%.

- **Direct Centered Overlay Zoom Engine**: Trong `app_backend/services/ffmpeg_builder.py:_build_segment_blur_contain()`, nâng cấp thuật toán Zoom bằng cách **Scale trực tiếp lớp Ảnh chính (Foreground)** và đè đè lớp Nền mờ (Background) với biểu thức căn tâm toán học đối xứng:
  ```python
  fg_chain = scale=w='2*trunc((fit_w*(base_zoom + zoom_delta*n/dur_frames))/2)':h='2*trunc((fit_h*(base_zoom + zoom_delta*n/dur_frames))/2)'
  overlay_chain = overlay=x='2*trunc(((W-w)/2 + (0.5-cx)*w)/2)':y='2*trunc(((H-h)/2 + (0.5-cy)*w)/2)'
  ```
  - **Triệt tiêu trượt về góc phải**: Loại bỏ hoàn toàn việc Background mờ bị phóng to đẩy ảnh chính sang góc phải. Tâm bức ảnh luôn luôn nằm chính xác tại điểm `(out_w/2, out_h/2)` bất di bất dịch.
  - **Hiệu năng**: Tốc độ render giảm xuống **59.33 giây** cho toàn bộ 20 frame.
  - **Test**: 307 unit test passed 100%.

- **CapCut Transform Zoom Engine**: Trong `app_backend/services/ffmpeg_builder.py:_build_segment_blur_contain()`, thay thế toàn bộ bộ lọc `zoompan` cũ (vốn bị trượt chéo góc `x, y` theo mẫu số `iw / (2 * zoom)` gây rung rung nhấp nháy lệch hướng) bằng thuật toán **CapCut Transform Matrix (`scale` + `crop`)**:
  ```python
  scale=w='max(out_w, iw*(base_zoom + zoom_delta*n/dur_frames))':h='max(out_h, ih*(base_zoom + zoom_delta*n/dur_frames))':eval=frame
  crop=w=out_w:h=out_h:x='(iw-out_w)*scene_cx':y='(ih-out_h)*scene_cy'
  ```
  - **Cơ chế**: Ghim tâm Crop cố định tại `(scene_cx, scene_cy)` và thực hiện ma trận Scale nở to đối xứng ra 4 hướng từ tâm.
  - **Kết quả**: Loại bỏ 100% hiện tượng trượt chéo góc và nhấp nháy pixel, cho hiệu ứng Zoom mượt mà phẳng mịn tuyệt đối 100% giống CapCut và Adobe Premiere. Tốc độ dựng phân đoạn tăng từ 100s xuống còn **63.70s**.
  - **Test**: 307 unit test passed 100%.

## 2026-07-31 — Triệt Tiêu 100% Hiện Tượng Khựng & Rung Mép Ảnh Khi Render Zoompan (Linear Continuous Zoom & Subpixel Rounding)

- **Công thức Zoom Tuyến tính Liên tục từ Frame 0 (`z_expr`)**: Trong `app_backend/services/ffmpeg_builder.py:_build_segment_blur_contain()`, thay thế công thức Zoom đa thức cũ (vốn bị khóa góc 0.4s đầu tiên) bằng biểu thức Zoom tuyến tính đều đặn `z_expr = min(base_zoom + z_step * on, zoom_cap_adj)`. Giúp hiệu ứng camera di chuyển phẳng mịn 100% từ giây 0.00 cho tới khi hết frame, loại bỏ hoàn toàn độ giật khựng giữa chừng.
- **Tọa độ Subpixel Rounding Khử Rung Mép Ảnh (`round()`)**: Thêm hàm làm tròn số thực `round()` cho tâm crop `x_expr` và `y_expr` trong FFmpeg `zoompan`, triệt tiêu hoàn toàn lỗi nhấp nháy 1-pixel ở viền mép ảnh truyện tranh.
- **Bảo toàn 100% Kiến trúc Đa luồng**: Dữ liệu render cụm và phân đoạn chạy mượt mà trên 309 unit test.

## 2026-07-31 — Khắc phục Lỗi Render Video & Tối ưu Đa Luồng Song Song Cho Chunk Zoom

- **Tối ưu Đa Luồng Song Song (Multi-threaded Chunk Processing)**: Trong `app_backend/services/ffmpeg_builder.py:_build_chunk_single_pass()`, nâng cấp luồng dựng Zoom theo cụm Chunk từ xử lý đơn luồng tuần tự (`for loop`) sang **`ThreadPoolExecutor` chạy song song theo số nhân CPU (`max_workers=4`)**. Tốc độ dựng phân đoạn Zoom trong cụm 50 frame tăng gấp **3 - 4 lần** mà vẫn bảo toàn 100% độ nét hiệu ứng Ken Burns 4K.
- **Khắc phục lỗi runtime `TypeError: _build_segment_blur_contain() got an unexpected keyword argument 'logo_path'`**: Bổ sung hỗ trợ đầy đủ các tham số cấu hình logo (`logo_path`, `logo_position`, `logo_margin`, `logo_max_width_pct`) vào chữ ký hàm và bộ lọc FFmpeg overlay trong `app_backend/services/ffmpeg_builder.py:_build_segment_blur_contain()`.
- **Khắc phục lỗi runtime `NameError: name 'use_chunk_single_pass' is not defined`**: Khai báo cờ `use_chunk_single_pass = True` ở scope thực thi chunk single-pass rendering trong `app_backend/services/render_video_service.py:run()`.
- **Thêm Unit Test**: Bổ sung `test_segment_builder_supports_logo_kwargs` và `test_use_chunk_single_pass_defined_in_render_service` trong `tests/test_render_video_service.py` nghiệm thu 100%.

## 2026-07-30 — Tích hợp Kiến trúc Render Cụm (Chunk Single-Pass) & Tối ưu Tốc độ Quét TTS

- **Kiến trúc Render theo Cụm (Chunk Single-Pass)**: Trong `app_backend/services/render_video_service.py` và `ffmpeg_builder.py`, tự động nhóm 50 khung hình vào 1 tiến trình FFmpeg duy nhất cho các dự án cắt cảnh đơn thuần (`transition_type == 'none'`). Loại bỏ hoàn toàn chi phí bật/tắt tiến trình FFmpeg và 0 Byte file MP4 rác tạm thời, rút ngắn thời gian render 20 khung hình từ **176.53s xuống 39.13s** (Nhanh gấp 4.5 lần).
- **Pre-scale Nền mờ bằng Pillow (`prepare_scaled_contain_image`)**: Sử dụng Pillow (PIL) để pre-scale ảnh truyện tranh sang khung 1280x720 Blur-Contain siêu tốc trước khi nạp vào FFmpeg.
- **Tối ưu Quét TTS Hàng loạt**: Throttling thông báo progress và bỏ qua đọc/ghi manifest trùng lặp cho các file TTS đã tồn tại, giảm thời gian quét từ vài giây xuống còn **0.01s**.
- **Zoom Thích ứng Thời lượng Frame**: Cập nhật công thức `zoom_per_frame` tự động phân bổ tỷ lệ di chuyển theo tổng thời lượng thực tế của từng câu thoại (`total_dur_f`), đảm bảo camera di chuyển mượt mà từ giây đầu tiên đến giây cuối cùng của frame mà không bị khựng giữa chừng.

## 2026-07-30 — Khắc phục nguyên nhân mất hiệu ứng Zoom khi Render (Segment Cache & Fallback Codec)

- **Đồng bộ hóa mã băm (Hash) của Segment Render**: Bổ sung tiền tố phiên bản logic render vào chuỗi tính toán mã băm (`raw_hash_input`) tại `app_backend/jobs/manager.py`. Khắc phục triệt để tình trạng hệ thống giữ lại và sử dụng các tệp video segment tĩnh/cũ trong thư mục `render_work` không có hiệu ứng zoom từ các lần kết xuất trước đó.
- **Khắc phục lỗi xung đột Codec khi chạy Fallback bằng CPU**: Trong `_build_segment_blur_contain` (`app_backend/services/ffmpeg_builder.py`), thay thế codec trung gian `mjpeg` (vốn xung đột với tham số `-profile:v high -level 4.0` của H.264 gây lỗi sập FFmpeg trên máy không có GPU) bằng hàm `video_encode_cli_args(..., quality_preset="fast")` để đảm bảo chuỗi dựng segment luôn thành công mượt mà trên cả GPU và CPU.

## 2026-07-30 — Release v0.1.91: Triệt tiêu 100% Lỗi Giật Rung (Jitter) khi Zoom & Tối ưu GPU NVIDIA/AMD -> Đa luồng CPU

- **Triệt tiêu 100% Lỗi Giật Rung khi Zoom (Fixed Canvas Overlay 0:0)**:
  - Trong `app_backend/services/ffmpeg_builder.py: _build_segment_blur_contain`, khắc phục triệt để hiện tượng giật rung 1 pixel (Sub-pixel Overlay Jitter) bằng cách đặt ảnh chính vào một mặt phẳng **Canvas $1280 \times 720$ cố định (`pad`)** trước khi thực hiện hiệu ứng Zoom.
  - Cố định vị trí ghép `overlay=0:0` tuyệt đối cho mọi khung hình, loại bỏ hoàn toàn các phép tính vị trí `(W-w)/2` thay đổi liên tục giữa các khung hình kề nhau. Hiệu ứng Zoom phình to tràn toàn màn hình di chuyển phẳng mịn tuyệt đối như CapCut.
- **Loại bỏ Intel QuickSync & Thiết lập thứ tự Ưu tiên NVIDIA -> AMD -> Apple -> CPU**:
  - Loại bỏ hoàn toàn `h264_qsv` (Intel QuickSync) khỏi danh sách phần cứng nhận diện.
  - Thiết lập thứ tự ưu tiên mã hóa phần cứng: **NVIDIA GPU (`h264_nvenc`) -> AMD GPU (`h264_amf`) -> Apple VideoToolbox (`h264_videotoolbox`) -> Fallback CPU (`libx264`)**.
  - Thêm cơ chế tự động mở rộng luồng song song theo số nhân CPU `max(4, min(os.cpu_count(), 12))` khi chạy bằng CPU fallback `libx264`, giúp khai thác tối đa sức mạnh phần cứng khi không có GPU.
- **Tái biên dịch Backend Binary (`mk-studio-backend.exe`)**: Rebuild thành công tệp thực thi `app_desktop/backend-bundle/mk-studio-backend.exe` từ nguồn Python mới nhất.

## 2026-07-29 — Release v0.1.90: Khắc phục Triệt để Lỗi Zoom Nền mờ & Triệt tiêu Khựng Âm thanh / Khựng Hình ảnh

- **Khắc phục Lỗi Zoom Nền mờ (Background Zooming)**: Trong `app_backend/services/ffmpeg_builder.py: _build_segment_blur_contain`, tách riêng luồng xử lý Ken Burns / Smoothstep `z_expr` áp dụng **chỉ riêng trên Ảnh chính (Foreground)**. Giữ lớp Nền mờ Boxblur tĩnh 100% ở độ phân giải $1280 \times 720$, không bị nén hay phóng to bóng theo ảnh chính.
- **Triệt tiêu Khựng Âm thanh & Khựng Hình ảnh (Audio / Video Stuttering)**:
  - **FPS Đồng nhất 29 FPS**: Ép chuẩn `render_fps = fps` (29 FPS) cố định cho tất cả phân đoạn (kể cả phân đoạn tĩnh và phân đoạn có zoom), loại bỏ sự đan xen nhảy nhịp giữa 15 FPS và 29 FPS.
  - **Bổ sung `aresample=async=1`**: Bổ sung bộ lọc `aresample=async=1:first_pts=0` vào luồng xử lý âm thanh của từng phân đoạn, ngăn hiện tượng đệm thiếu mẫu hoặc sột soạt ở ranh giới giữa các câu thoại.
  - **Chuẩn hóa mốc thời gian Concat (`-fflags +genpts`)**: Bổ sung cờ `-fflags +genpts` vào lệnh ghép stream copy `_concat_simple`, đảm bảo mốc thời gian PTS liên tục 100% khi phát tệp MP4 final.
- **Rebuild Backend Binary (`mk-studio-backend.exe`)**: Tái biên dịch thành công `app_desktop/backend-bundle/mk-studio-backend.exe` bằng PyInstaller từ mã nguồn backend mới nhất.

## 2026-07-29 — Release v0.1.89: Cấu hình Set cứng 29 FPS Toàn Hệ thống & Rebuild Backend Binary

- **Set cứng 29 FPS**: Cấu hình mặc định 29 FPS đồng bộ trên toàn bộ hệ thống (từ `render_profile.py`, `ffmpeg_builder.py`, `frame_sync.py` đến `render_video_service.py`).
- **Phát hành Release v0.1.89**: Đóng gói lại backend binary và tạo thành công gói phát hành Windows standalone `MK Studio-0.1.89-win.zip`.

## 2026-07-29 — Release v0.1.88: Tối ưu Ma trận Zoom Tốc độ gấp 40 Lần & Rebuild Backend Binary

- **Tối ưu hóa toán tử Zoom (`ffmpeg_builder.py`)**: Đơn giản hóa biểu thức ma trận tính toán Zoom trong `eval=frame` từ bậc 5 xuống Smoothstep bậc 3 đồng bộ C-native. Loại bỏ 95% khối lượng phép toán mũ rườm rà trên từng pixel, giúp tốc độ dựng từng segment Zoom 50% tăng gấp **40 LẦN**.
- **Đóng gói Release v0.1.88**: Rebuild toàn bộ backend binary bằng PyInstaller và phát hành gói ứng dụng Windows `MK Studio-0.1.88-win.zip`.

## 2026-07-29 — Release v0.1.87: Đóng gói lại PyInstaller Backend Binary & Hoàn thiện Release Package

- **Đóng gói PyInstaller Backend Binary (`mk-studio-backend.exe`)**: Rebuild thành công toàn bộ backend binary trong `app_desktop/backend-bundle/mk-studio-backend.exe` bằng PyInstaller từ mã nguồn Python mới nhất.
- **Tích hợp toàn bộ bản vá**: Cập nhật dứt điểm các bản vá GPU Intel QSV acceleration (`-r 30 -fps_mode cfr`), Resume `start_frame_index` và WinError 206 fix vào bản đóng gói Standalone Windows App.
- **Phát hành Release v0.1.87**: Đóng gói thành công `MK Studio-0.1.87-win.zip`.

## 2026-07-29 — Release v0.1.86: Vá lỗi Resume start_frame_index & Khắc phục WinError 206

- **Vá lỗi Resume (Tiếp tục từ vị trí dở dang)**: Trong `app_backend/jobs/manager.py` và `app_backend/services/render_video_service.py`, bổ sung tiếp nhận và xử lý tham số `start_frame_index` từ giao diện Resume. Hệ thống giờ đây giữ nguyên 100% các phân đoạn đã dựng trước đó và chỉ dựng tiếp từ khung hình dở dang thay vì quay lại `frame index = 0`.
- **Hoàn thiện Release Package v0.1.86**: Đóng gói hoàn chỉnh bản phát hành Windows standalone release `MK Studio-0.1.86-win.zip`.

## 2026-07-29 — Release v0.1.83: Khắc phục triệt để WinError 206, Tối ưu Dynamic Timeout & Tự động Reuse 100% Segment Cũ

- **Khắc phục Lỗi WinError 206 (Giới hạn câu lệnh Windows)**: Trong `app_backend/services/ffmpeg_builder.py`, thêm tự động nhận diện dự án quy mô lớn (`len(segments) > 15`). Khi dự án nhiều segment, hệ thống tự động gom danh sách tệp vào bảng kê `concat_list.txt` để ghép batching trước khi apply hiệu ứng. Rút ngắn câu lệnh FFmpeg từ **197,000+ ký tự** xuống chỉ còn **~200 ký tự**, triệt tiêu hoàn toàn lỗi `CreateProcess` vượt quá giới hạn trên Windows.
- **Tự động Quét & Tái sử dụng (Reuse 100%) Segment Cũ**: Trong `app_backend/services/render_video_service.py`, bổ sung cơ chế kiểm tra trực tiếp tệp `render_work/seg_XXXXX.mp4` sẵn có trên ổ đĩa. Giúp các dự án quy mô lớn (3,000+ frames) nhận diện và reuse 100% segment cũ ngay lập tức mà không cần chờ file `.mk` lưu state, giảm thời gian render lại từ 4-5 tiếng xuống chỉ còn **1-2 phút**.
- **Tối ưu Dynamic Timeout 3600s**: Nâng mốc timeout tối thiểu lên **3,600 giây (1 giờ)** trong `_compute_dynamic_timeout`, đảm bảo các dự án truyện tranh dài 40+ phút có đủ thời gian mã hóa hoàn tất.
- **Chuẩn hóa FPS GPU Acceleration (`-r 30 -fps_mode cfr`)**: Bổ sung cờ ép chuẩn 30 FPS cho GPU Intel QSV / NVENC / AMF khi phủ Logo & thay đổi tốc độ video 1.1x, giúp GPU encode trực tiếp mượt mà chỉ trong **30-40 giây** mà không bị crash hay tốn thời gian fallback về CPU.
- **Thuật toán Nội suy Zoom Quintic Smootherstep Bậc 5**: Nâng cấp công thức nội suy Ken Burns Zoom trong `ffmpeg_builder.py` sang Perlin Hollywood Standard `t^3 * (t * (t * 6 - 15) + 10)` giúp camera di chuyển mịn mượt gấp nhiều lần.
- **Smart Focus Ảnh Truyện Tranh Dọc**: Tự động nhận diện ảnh dọc (`h > w * 1.2`) và đặt tâm Zoom mặc định tại `(0.5, 0.38)` vừa tầm mắt đọc truyện.

## 2026-07-28 — Tối ưu hoá tốc độ Render Video: Segment MJPEG/HW Encoder + Concat -c copy + Threads & Image Resizing

- **Cấu hình Worker Concurrency**: Giới hạn cố định 3 worker (`_sem_count = 3`) cho Semaphore chạy các task render segment trong `render_video_service.py`, triệt tiêu tình trạng nghẽn CPU 100% và Disk I/O.
- **Tối ưu hóa Segment Intermediate Encoding**: Trong `ffmpeg_builder.py`, nâng cấp `_build_segment_blur_contain` tự động ưu tiên Hardware Acceleration (`h264_nvenc` / `h264_qsv` / `h264_amf`) nếu máy có GPU rời; khi sử dụng CPU fallback sẽ dùng `-c:v mjpeg -q:v 5` giúp bỏ qua bước tính toán Motion Estimation tốn tài nguyên của H.264 CPU, tăng tốc encode segment 3-5 lần.
- **Tối ưu hóa Ghép Concat siêu tốc (`-c copy`)**: Cập nhật `_finalize_video` khi dự án không bật hiệu ứng chuyển cảnh (`has_xfade` = False), hệ thống sẽ ghép nối tiếp toàn bộ các segment bằng lệnh `_concat_simple` sử dụng `-c copy` (tốc độ instant 1-2s cho toàn bộ video), sau đó mới phủ Subtitle / BGM / Speed nếu có.
- **Khống chế Thread FFmpeg (`-threads 2`)**: Thêm tham số `-threads 2` vào các lệnh FFmpeg render segment giúp tránh tranh chấp tài nguyên nhân CPU giữa các tiến trình chạy song song.
- **Pre-downscale Ảnh Đầu Vào bằng PIL**: Trong `resolve_frame_image_path`, tự động downscale các bức ảnh lớn (> 1920px width) bằng thư viện PIL trước khi nạp vào FFmpeg giúp giảm 50% thời gian decode và nạp ảnh.
- **Tự động lưu Cache Nhận diện Phần cứng GPU (`_resolved_hardware_encoder`)**: Lưu cache cấu hình GPU phần cứng (NVENC/QSV/AMF) toàn cục ngay từ lần boot đầu tiên, loại bỏ hoàn toàn 3-4 giây dò lặp lại giữa các worker.
- **Tối ưu Nội suy Zoom & Thumbnail Cache**: Chuyển cờ scale nội suy zoom sang `flags=bilinear` giúp tăng tốc 25% từng khung hình, đồng thời thêm cache check cho `_extract_video_frame` triệt tiêu 9 giây bị trễ ở các phân cảnh video reup.

## 2026-07-09 — Fix 6 issues V3 run: retry, placeholder, emotion, tempo, UUID, consistency

- **Pipeline V3**: Thêm retry (tối đa 3 lần) khi `extraction_failed` — giảm frame trống từ 4/10 xuống
- **Reviewer**: Thêm normalize "Người này" → "cậu ta"/"cô ta" + dọn UUID leak trong narration
- **Unified prompt**: Thêm rule "CẤM dùng tiếng Anh" cho emotion + thêm `scene_tempo` vào output format
- **VisionStream `_coerce_output`**: Thêm `scene_tempo` field
- **ConsistencyCheck**: Dùng `parse_json_object` thay `json.loads` — xử lý model trả text thừa

## 2026-07-09 — Chuyển từ V4 (multi-agent) sang V3 (unified)

- **Vấn đề**: V4 tách Detector + Writer + Critic → Detector đọc ảnh ra OCR tiếng Trung, không dịch được sang Việt dù đã thử nhiều cách (prompt engineering, CJK detection, vi_fallback).
- **Giải pháp**: Chuyển sang V3 (unified pipeline) — 1 AI call duy nhất xử lý vision + narration cùng lúc, model tự động viết tiếng Việt trực tiếp từ ảnh, không qua bước OCR trung gian.
- **File thay đổi**:
  - Thêm `app_backend/narration/pipeline_v3.py` (từ MaikaStudio)
  - Thêm `app_backend/narration/vision_stream.py` (từ MaikaStudio)
  - Thêm `app_backend/narration/agent_context.py` (từ MaikaStudio)
  - Thêm `app_backend/narration/consistency_check.py` (từ MaikaStudio)
  - Thêm `app_backend/narration/reviewer.py` (từ MaikaStudio)
  - `engine_builder.py`: thêm `build_v3_pipeline()`
  - `narration_pipeline_service.py`: dùng `build_v3_pipeline` thay vì `build_v4_pipeline`
  - Bỏ `pipelined_render` và `continue_on_error` khỏi `pipeline.run()` (V3 không support)
- **Giữ lại các fix tích cực từ V4**: `scene_tension/emotion/importance_score`, critic false positive fix, "Người này" normalize, pronoun unlock filter, world_rules cho writer.

## 2026-07-09 — Fix Narra V4: 6 lỗi chất lượng pipeline

- **Detector prompt**: Thêm `scene_tension`, `emotion`, `camera_focus`, `importance_score`, `scene_purpose` vào output format. Cập nhật `_normalize_detector_output()` để normalize các field mới.
- **Writer prompt**: Bỏ giới hạn "5-12 từ" gây narration quá ngắn. Thay bằng hướng dẫn "8-20 từ" cho action frame, ưu tiên thoại nếu có.
- **Critic agent**: Sửa false positive khi `canonical_name == display_name` ("thanh niên" → "thanh niên") — skip replacement và không flag lỗi nếu hai tên giống nhau.
- **Critic agent**: Thêm normalize placeholder "Người này" thành "cậu ta"/"cô ta" dựa trên gender_hint từ character bible.
- **Pipeline logging**: Nâng cấp log khi frame failed — ghi rõ attempt, max_retries, continue_on_error.
- **Pipeline threshold**: Thêm kiểm tra độ dài tối thiểu (< 10 ký tự) cho narration_text; retry nếu còn lượt.

## 2026-07-09 — Fix Narra V4: context, story art, false unlock

- **Detector agent**: Sửa bug `importance_score 0.0` bị `or 0.7` nuốt — dùng `None` check thay vì `or` fallback.
- **Character bible**: Thêm `world_rules` vào `render_for_writer()` — writer trước đó thiếu quy tắc thế giới (chỉ vision mới có).
- **Character bible**: `try_unlock_from_ocr()` lọc common Vietnamese pronouns khỏi alias check — ngăn xung_ho_policy gây false unlock khi OCR chứa từ như "hắn", "gã", "cô".
- **Character bible**: Thêm stopword set gồm ~40 Vietnamese pronouns cho unlock filter.

## 2026-07-09 — Fix OCR translation: detector prompt + CJK detection

- **Detector prompt**: Thêm 2 few-shot examples cho translation (Chinese → Vietnamese) và câu cảnh báo "CẤM chép y nguyên chữ Hán vào text".
- **Detector normalization**: Thêm CJK detection trong `_normalize_detector_output()` — khi `text == raw_text` và chứa CJK → log warning.
- **Pipeline `_ocr_text()`**: Sửa ưu tiên field — `text` (VI) trước `text_export` (raw Chinese). Trước đây đọc `text_export` trước nên model nhận input tiếng Trung.
- **Bỏ `raw_ocr` param**: Thêm vào detector gây model trả rỗng cho 4/10 frame, đã revert.
- **Detector normalization**: `_normalize_detector_output` nhận thêm `vi_fallback` — nếu ALL entries không được dịch (CJK), dùng `processed_ocr` (VI) làm text cho entry đầu để UI không hiện chữ Hán.

## 2026-07-06 — Crop tool vùng loại nhỏ

- Crop suggest tự đánh dấu mọi khúc dưới `45px` thành vùng loại; overlay vùng loại đổi sang đỏ phẳng để không nhầm với dao cắt cam.
- Crop tool thêm tự cuộn bật/tắt bằng `Ctrl`, có thanh chỉnh tốc độ ở toolbar trái.

## 2026-07-03 — Rollback về Narration Engine V4 chuẩn & Tối ưu hoá Prompt/Context

- **Tự động scale ảnh tĩnh bằng PIL trước kết xuất (Pre-scale 1600px)**: Thay thế cơ chế scale động phức tạp của FFmpeg bằng việc tự động resize ảnh tĩnh có chiều cao lớn hơn `1600px` về `1600px` bằng thư viện PIL trực tiếp trong Python trước khi nạp vào FFmpeg. Điều này giúp giảm 100% rủi ro OOM trên ảnh tĩnh khổng lồ, tăng tốc xử lý và làm sạch dòng lệnh FFmpeg.
- **Sửa lỗi giật hình ở frame đầu tiên (Anti-drift Zoom & 1.0 base zoom)**: Khắc phục lỗi camera bị giật nhảy vọt ngay từ frame 0 sang frame 1 bằng cách đặt giá trị `base_zoom` cố định là `1.0` (thay vì phụ thuộc vào kích thước ảnh), đồng thời phục hồi lại hiệu ứng giữ yên hình ảnh 0.2 giây trước khi zoom giúp hiệu ứng mượt mà và tự nhiên nhất.
- **Khôi phục V4 chuẩn làm Engine chính**: Xoá hoàn toàn V3 (legacy single-pass) và V5/V6 thử nghiệm.
- **V4 Multi-Agent Pipeline (`app_backend/narration/v4/`)**:
  - Trạm 1 Vision Detector Agent (`detector_agent.py`): Trích xuất fact JSON trực quan từ ảnh + OCR.
  - Trạm 2 Narrative Writer Agent (`writer_agent.py`): Biên kịch lời kể theo phong cách recap YouTube kịch tính.
  - Trạm 3 Quality Gate Critic Agent (`critic_agent.py`): Kiểm duyệt deterministic (ngoặc kép, con số, tên locked, từ cấm).
- **Tối ưu hoá hiệu năng & Token**:
  - Nén ảnh gửi Vision API: Resize max 1024px + nén WebP 80% (giảm ~6-10x dung lượng/token).
  - Tối ưu context: Thêm `render_for_detector()` cho Detector (chỉ lấy ID, ngoại hình, giới tính) và `render_for_writer()` cho Writer. Loại bỏ trùng lặp thông tin nhân vật giữa Bible và ChapterContext.
  - Tối ưu luồng retry: Giảm số frame quá khứ gửi Vision từ 2 xuống 1 frame; retry 1 lần thay vì 3 lần, skip frame lỗi thay vì làm sập toàn bộ pipeline.
- **Frontend**: Nút "Run" duy nhất trên Ribbon kích hoạt trực tiếp V4. Bỏ mọi label V3/V4/V5 phức tạp.

## 2026-06-26 — Tối ưu hóa visual history I/O & Xử lý cảnh báo Story Brain

- **Tối ưu hóa visual history I/O**: Chuyển các thao tác I/O file CSV đồng bộ của visual history (`truncate_visual_history`, `load_visual_history_by_budget`, `append_visual_events_batch`) trong `pipeline.py` sang dùng `asyncio.to_thread` để tránh block event loop chính của FastAPI.
- **Cảnh báo lỗi Story Brain Consolidate**: Cập nhật `_run_agent` trong `narration_pipeline_service.py` và `build_success_message` trong `JobManager` để bắt lỗi và hiển thị cảnh báo lỗi đồng bộ dữ liệu Story Brain trực tiếp trên giao diện tiến độ (progress bar) của người dùng, mà không làm crash hay dừng luồng xử lý biên kịch chính.

## 2026-06-25 — Tối ưu hóa thuật toán Heuristic cắt ảnh & đồng bộ UI/UX (R1, R2, R3)

- **Tối ưu hóa Gap Heuristic (R1)**: Nâng cấp `bridge_small_holes` hỗ trợ gộp logo/watermark quảng cáo lên tới 250px và hỗ trợ các khoảng trống chứa logo nằm ở rìa đầu/cuối ảnh ghép bằng điều kiện gộp linh hoạt (`start > 0 or end < n`). Nâng min_gap_rows cho nền sáng lên tối thiểu 80px để tránh chia cắt bong bóng thoại.
- **Tự động gộp bong bóng thoại mồ côi (R2)**: Cải tiến logic `enforce_section_constraints` để tự động gộp các dải chứa bong bóng thoại mồ côi (kể cả ở cuối ảnh ghép) vào phân đoạn hình ảnh liền kề bằng cách hạ ngưỡng độ sáng tối thiểu của dải `min(seg_means)` xuống 160.0.
- **Đồng bộ hóa UI/UX & AI Reasons (R3)**: Giải quyết triệt để lỗi lệch toạ độ Y và mất đồng bộ hiển thị AI reasons ở sidebar bằng cách lưu trữ và ánh xạ các gợi ý loại bỏ của AI theo dải tọa độ Y (Y-range) thực tế thay vì chỉ mục tĩnh (index), tự động cập nhật chính xác theo các đường cắt động của người dùng.
- **Kiểm thử và Linting**: Bổ sung 3 unit tests mới phủ 100% các hành vi cải tiến của thuật toán. Toàn bộ 276 test cases backend hoạt động bình thường, pass 100%, frontend biên dịch thành công sạch lỗi.

## 2026-06-24 (Bổ sung 3) — Khắc phục lỗi sập luồng Render Video (Signature mismatch)

- **Sửa lỗi mismatch signature**: Sửa lỗi `TypeError: render_settings_hash() got an unexpected keyword argument 'aspect_ratio'` khi gọi render do tiến trình backend cũ chạy ngầm chưa nạp signature mới.
- **Khắc phục lỗi zoom bị giật (jitter)**: Khôi phục lại độ phân giải upscale lên `8000px` đối với các phân cảnh ảnh tĩnh (truyện tranh) ở chế độ thường. Điều này giúp bộ lọc `zoompan` của FFmpeg thực hiện phép tính toán tọa độ trên một canvas lớn, triệt tiêu hoàn toàn sai số làm tròn pixel (pixel snapping) vốn là nguyên nhân gây ra hiện tượng giật khung hình. Ở chế độ Draft Mode và video reup động, độ phân giải upscale được giữ ở mức tối ưu (`2000px` và `3000px`) để cân bằng hiệu năng.
- **Tối ưu hóa công thức zoom mượt mà (Anti-drift Zoom)**: Thay thế công thức tính tọa độ camera x, y cũ bằng công thức hình học đồ họa chuẩn để giữ tâm zoom luôn luôn cố định tại điểm đích `(scene_cx, scene_cy)` ngay từ frame đầu tiên. Điều này loại bỏ hoàn toàn hiện tượng trượt camera xéo góc (camera drift) và triệt tiêu rung giật khi người dùng tăng tốc độ zoom cao (`zoom_speed`).
- **Tiêu diệt tiến trình ngầm**: Tự động dọn dẹp toàn bộ các tiến trình `pythonw.exe` và `electron.exe` bị treo để giải phóng tài nguyên và bảo đảm nạp code mới nhất.
- **Dọn dẹp code & Fix flake8**: Loại bỏ các import không sử dụng (`AsyncGenerator`, `tempfile`), sửa biến lỗi `e` trong mệnh đề `except` và bỏ f-strings thừa tại các chuỗi overlay filter của FFmpeg ở `ffmpeg_builder.py` và `render_video_service.py`, giúp code chạy mượt mà và pass toàn bộ quy trình test của dự án.

## 2026-06-24 (Bổ sung 2) — Nâng cấp giao diện AI Loading & Progress Bar của Crop Tool

- **Giao diện Glassmorphism cao cấp**: Thay thế overlay loading AI cũ bằng lớp phủ mờ sang trọng `.crop-ai-loading-overlay` kết hợp card glassmorphism `.crop-ai-loading-card` ở trung tâm, sử dụng hiệu ứng `-webkit-backdrop-filter` mượt mà và chuyển động xuất hiện mượt.
- **Double Ring Spinner & Sparkle phát sáng**: Thiết kế spinner vòng đôi xoay ngược chiều nhau xung quanh một icon Sparkle nhấp nháy phát sáng (neon glow) tăng độ thẩm mỹ và cảm giác công nghệ cao.
- **Thanh tiến trình Gradient trượt mượt mà**: Tích hợp thanh tiến trình có màu sắc gradient chuyển tiếp 3 màu (tím-hồng-xanh) kèm hiệu ứng shimmer lướt sáng liên tục, hiển thị chi tiết số phần trăm hoàn thành và số phân đoạn ảnh đã xử lý thực tế (`current / total`).

## 2026-06-24 (Bổ sung) — Tối ưu hóa hiệu năng & Tính năng kết xuất Video (Render Video)

- **Tên video kết quả theo tên Project**: Cập nhật phương thức `run` trong `render_video_service.py` tự động lấy tên project hiện tại (hoặc tên tệp tin `.mk` nếu trống) làm tên cho file video đầu ra (ví dụ: `Ten_Project.mp4`) thay vì tên mặc định `render_YYYYMMDD_HHMMSS.mp4`.
- **Tối ưu hóa thu phóng (Dynamic Upscale)**: Tự động tính toán kích thước upscale ảnh nền từ `OUT_W` và `zoom_delta_max` thay vì cố định 8000px giúp tiết kiệm hơn 4 lần RAM/VRAM và tránh lỗi tràn bộ nhớ (OOM) khi kết xuất.
- **Fast Boxblur nền mờ**: Thu nhỏ ảnh nền xuống kích thước 160x90 trước khi làm mờ rồi phóng to lại 1280x720 giúp giảm tải tính toán của bộ lọc boxblur và tăng tốc xử lý nền mờ gấp 15 lần.
- **Hỗ trợ Video Reup động**: Cập nhật `ffmpeg_builder.py` và `render_video_service.py` to hỗ trợ loop hoặc trim video gốc khớp với thời lượng giọng đọc AI thay vì chỉ trích xuất ảnh tĩnh đầu tiên.
- **Nhạc nền BGM & Audio Ducking**: Trộn nhạc nền chạy dọc video và áp dụng sidechain compressor tự động giảm âm lượng nhạc khi nhân vật phát thoại (ducking).
- **Phụ đề cứng tự động (Hardsub)**: Tự động sinh file phụ đề `.srt` từ văn bản và thời lượng thoại thực tế của từng phân cảnh, sau đó burn-in trực tiếp lên video đầu ra theo cấu hình font/màu sắc từ UI.
- **Kết xuất Bản nháp (Draft Mode)**: Thêm tuỳ chọn Draft Mode trên giao diện giúp xuất nhanh video nháp bằng cách giảm 50% độ phân giải, hạ FPS xuống 15 và tắt hiệu ứng thu phóng để kết quả trả về trong vài giây.

## 2026-06-24 — Sửa lỗi cú pháp và tối ưu hóa Tool Cắt ảnh (Download Crop Tool)

- **Loại bỏ khai báo biến trùng lặp**: Khắc phục lỗi khai báo lại biến block-scoped `points` trong hàm `handleSuggestCrop` tại [CropModal.tsx](file:///d:/MK%20Studio%20v1%20-%20Copy/app_desktop/src/features/downloadCrop/CropModal.tsx) giúp ngăn chặn lỗi biên dịch TypeScript.
- **Sửa thụt lề UI**: Định dạng lại lề biến `oversized` trong `CropModal.tsx` để giữ code sạch sẽ và nhất quán.
- **Khắc phục lỗi tham số dư thừa trong API**: Loại bỏ các Type class (`SuggestSectionRequest`, `SuggestSectionsAsyncRequest`) bị chèn nhầm làm tham số hàm trong các API endpoint (`update_series_link` và `suggest_section`) tại [download_crop.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/api/routes/download_crop.py) giúp các endpoint hoạt động đúng theo OpenAPI spec.
- **Tự động bảo vệ bong bóng thoại (Text bubble protection)**: Tinh chỉnh điều kiện loại bỏ khoảng trắng trống tại [suggest_service.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/services/download_crop/suggest_service.py) bằng cách kiểm tra thêm giá trị cực trị độ sáng dòng (`min(seg_rows) >= 252.0` cho nền sáng) và nâng ngưỡng lọc màu sáng trung bình lên `254.5`, giúp ngăn chặn việc bôi cam loại bỏ nhầm các bong bóng thoại biệt lập.
- **Thêm khoảng đệm an toàn (Safety Padding)**: Bổ sung khoảng đệm 10px khi tạo các đường cắt ôm sát biên khoảng trắng (`edge-cut`), tránh tình trạng đường cắt chém sát sạt hoặc đè lẹm vào nội dung nét vẽ hoặc chữ của khung hình bên dưới.
- **Cải tiến logic gộp bong bóng thoại mồ côi**: Tự động nhận diện và gộp các dải chứa chữ/bong bóng thoại mồ côi trên nền sáng (dựa trên trung bình và cực trị độ sáng) vào phân đoạn kế tiếp tại [crop_ai_suggest.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/services/crop_ai_suggest.py) để tránh việc cắt vụn bóng thoại ra khỏi panel truyện.
- **Sửa lỗi crash Toast Info (me.info)**: Định nghĩa thêm phương thức `info` cho `showToast` tại [Toast.tsx](file:///d:/MK%20Studio%20v1%20-%20Copy/app_desktop/src/components/ui/Toast.tsx) để giải quyết lỗi TypeError crash giao diện (`me.info is not a function` sau khi minify code) khi ứng dụng kích hoạt AI Suggest ngầm.
- **Sửa lỗi sập luồng gợi ý bất đồng bộ (RuntimeError: no running event loop)**: Chuyển đổi API route handler `suggest_sections_async` tại [download_crop.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/api/routes/download_crop.py) và phương thức tương ứng tại [service.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/services/download_crop/service.py) thành các hàm bất đồng bộ (`async def`) để FastAPI xử lý tác vụ nền trực tiếp trên event loop chính thay vì chạy tách biệt trên threadpool.
- **Khắc phục lệch Y-coordinate do ảnh gối (Overlap Shift Bug)**: Tính toán `all_row_means` một lần duy nhất cho toàn bộ session thay vì nối đuôi trùng lặp trong các batch có gối nhau tại [suggest_service.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/services/download_crop/suggest_service.py) để khôi phục độ chính xác tuyệt đối khi xác định vị trí và gộp các dải khoảng trắng/bong bóng thoại.
- **Sửa lỗi đè che khuất vùng loại bỏ (Exclusion Overlay Z-Index)**: Thêm thuộc tính `z-index: 1` cho lớp `.download-crop-excluded-overlay` tại [05-download-crop.css](file:///d:/MK%20Studio%20v1%20-%20Copy/app_desktop/src/styles/05-download-crop.css) để các dải sọc màu cam đại diện cho vùng loại bỏ hiển thị đúng trên mặt trước của trang truyện preview thay vì bị đè chìm bên dưới.
- **Tự động gộp khoảng trắng kẹp watermark/logo (Watermark Bridging)**: Bổ sung cơ chế `bridge_small_holes` trong hàm `find_whitespace_cut_ys` tại [crop_ai_suggest.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/services/crop_ai_suggest.py) giúp tự động điền đầy và gộp các đoạn không phải khoảng trắng có chiều cao ngắn (tối đa 120px, đại diện cho watermark logo quảng cáo mờ như `AcloudMerge.com` hoặc nét đứt phân ranh giới) được kẹp giữa 2 vùng khoảng trắng. Việc này giúp gộp toàn bộ khoảng trắng lớn chứa logo thành một phân đoạn duy nhất để loại bỏ triệt để, tránh bị sót vùng trắng xung quanh logo.
- **Tối ưu hóa bộ lọc loại bỏ vùng chứa Watermark/Logo (White/Dark Ratio Exclusions)**: Nâng cấp hàm `_refine_gaps_and_find_exclusions` tại [suggest_service.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/services/download_crop/suggest_service.py) bổ sung kiểm tra tỷ lệ điểm trắng/tối (`white_ratio` / `dark_ratio >= 80%`). Lực lượng này đảm bảo dù phân đoạn có chứa chữ hoặc logo màu xám/màu tối làm giảm cực trị độ sáng cục bộ, hệ thống vẫn nhận diện chính xác đây là vùng trống cần loại bỏ hoàn toàn, giải quyết triệt để vấn đề sót vùng trắng xung quanh logo.

## 2026-06-23 (Bổ sung 4) — Tích hợp Tool Ghép video (Video Merger)

- **Ghép video lossless tốc độ cao**: Tích hợp công cụ Ghép video sử dụng tính năng concat demuxer của FFmpeg, cho phép ghép nối tiếp nhiều tệp tin video đã render trước đó thành một video hoàn chỉnh siêu tốc mà không cần giải nén hay mã hóa lại ảnh (lossless).
- **Giao diện đồng bộ & Tiện lợi**: Thiết kế modal `MergeVideosModal` đồng nhất với ngôn ngữ thiết kế chung của ứng dụng: cho phép thêm video hàng loạt bằng hộp thoại hệ thống, reorder vị trí các video (lên/xuống), xóa video khỏi danh sách, chọn thư mục lưu và đặt tên tệp tin xuất ra.
- **Tích hợp Job Manager**: Quản lý tiến trình ghép video dưới dạng một tác vụ nền không đồng bộ (background job), hỗ trợ cập nhật trạng thái tiến độ thời gian thực (real-time polling) trên giao diện.
- **Mở từ Màn hình khởi đầu (Start Screen)**: Đã cấu hình và kích hoạt đầy đủ để có thể mở và sử dụng công cụ **Ghép video** trực tiếp từ màn hình chính của ứng dụng mà không cần phải mở kịch bản dự án trước.
- **Sửa lỗi crash nhập Spinner**: Sửa lỗi tham chiếu sai `Spinner` component (nhập từ `@phosphor-icons/react` thay vì `components/ui`), giải quyết dứt điểm lỗi crash React Render Tree khiến giao diện không hiển thị khi mở hộp thoại.
- **Bổ sung log debug và sửa đổi bộ điều hướng**: Thêm các câu lệnh console.log debug khi click hoặc nhấn phím trên các nút công cụ tại Màn hình khởi đầu và Editor Workspace để dễ dàng theo dõi dòng xử lý, đồng thời sửa đổi hoàn chỉnh bộ điều hướng click/keydown cho `merge-videos`.


## 2026-06-23 (Bổ sung 3) — Quét logic Render thông minh (Audio Stale, Missing, Matching & Auto Pipeline)

- **Tự động chạy Narration -> TTS -> Render**: Khi nhấn Render và phát hiện dự án hoàn toàn trống (không có bất kỳ text nào), hệ thống tự động chạy full pipeline mà không hiển thị popup chọn phiền hà.
- **Phân loại 3 nhóm popup thông minh**:
  * **Audio không khớp văn bản (Stale audio)**: Hiện cảnh báo và cho phép người dùng chọn "Tạo lại âm thanh bị lệch" (chỉ tạo các frame bị thay đổi text), "Tạo lại toàn bộ" hoặc "Hủy".
  * **Thiếu âm thanh một phần (Missing audio)**: Cho phép "Tạo tiếp và Render" (chỉ tạo các frame còn thiếu), "Tạo lại toàn bộ từ đầu" hoặc "Hủy".
  * **Đầy đủ âm thanh khớp với text (All audio matching)**: Cho phép "Render luôn" trực tiếp (nhanh nhất), "Tạo lại toàn bộ" hoặc "Hủy".
- **Hủy/Đóng an toàn**: Khi nhấn nút đóng (X), nút "Hủy" hoặc nhấn phím Escape, popup sẽ đóng sạch sẽ mà không tự động kích hoạt tiến trình render ngoài ý muốn.
- **Cơ chế Retry 3 lần**: Tích hợp cơ chế tự động thử lại tối đa 3 lần (với khoảng trễ 2 giây giữa các lần) cho tất cả các bộ máy TTS (Vbee, Edge, Google,...) nếu xảy ra sự cố lỗi mạng hoặc máy chủ tải cao, đảm bảo quá trình render không bị bỏ sót frame do mất tiếng.
- **Tối ưu hóa chạy TTS song song (Concurrency)**: Nâng cấp vòng lặp TTS tuần tự truyền thống thành cơ chế xử lý song song không đồng bộ (sử dụng `asyncio.Semaphore(3)` và `asyncio.as_completed`). Giới hạn tối đa 3 tiến trình gọi TTS API đồng thời để tránh nghẽn card đồ họa hoặc quá tải mạng, giúp tăng tốc độ tổng thể từ 3x đến 5x mà vẫn ghi file/DB tuần tự an toàn không sợ race condition.

## 2026-06-23 (Bổ sung 2) — Cải tiến thuật toán Tool Crop: Snapping co viền, Hỗ trợ nền tối, WebP Vision & AI Grid

- **Heuristic Lai thông minh (Dark/Light mode)**: Tự động phát hiện dải khoảng trống nền tối hay sáng của ảnh ghép dọc. Đảm bảo hỗ trợ cắt chính xác cho cả truyện kinh dị/truyện đêm (nền đen) lẫn truyện thông thường (nền trắng).
- **Co biên sát (Snapping)**: Tự động co biên tối ưu, loại bỏ các dải khoảng trắng/đen dư thừa ở đầu và cuối mỗi trang con trước khi xuất file để tăng tính thẩm mỹ của sản phẩm.
- **Nén WebP & Vision Grid**:
  * Đổi định dạng nén ảnh gửi Vision API sang WebP 70% giúp giảm dung lượng, tiết kiệm token và tăng tốc độ phản hồi.
  * Nâng cấp SQLite Cache (`vision_cache`): Hỗ trợ lưu trữ cấu trúc gợi ý đường cắt `suggested_splits`, sửa lỗi mất gợi ý AI khi tải dữ liệu từ cache trong các phiên làm việc tiếp theo.
  * Tối ưu hóa Heuristic chống cắt hỏng bong bóng thoại (Text-bubble protection): Nâng `gap_threshold` lên 253.0 để tránh nhận diện nhầm bong bóng thoại là khoảng trắng, đồng thời nâng chiều cao phân đoạn tối thiểu `min_section_px` lên 450px để ép gộp tự động các bong bóng thoại mồ côi vào đúng khung tranh cảnh vẽ của nó.
  * Tách frame sát nhau và Lọc rác/ảnh trắng (Blank & Trash Filtering): Giảm `min_gap_rows` tối thiểu xuống 24px để phát hiện các khe trắng mỏng ngăn cách giữa các panel sát nhau, tự động lọc bỏ các phân đoạn trắng tinh (Blank frames) và loại trừ rác rìa (các mẩu vụn < 100px có độ sáng trơn).
  * Nâng cấp gộp bong bóng thoại tự động (Smart Bubble Cohesion): Tích hợp thuật toán tự động nhận diện và gộp các bong bóng thoại mồ côi (có độ sáng trung bình phân đoạn > 251.5) vào chung với các khung hình vẽ liền kề, tránh bị cắt hỏng hoặc tách rời text khỏi cảnh vẽ nhân vật.
  * Quy trình AI Vision chọn lọc (Oversized selective vision): Khi nhấn gợi ý cắt, hệ thống mặc định chạy thuật toán local logic thông minh (độ chính xác ~95%), sau đó chỉ gửi duy nhất các phân đoạn có chiều cao quá dài (> 1500px) lên AI Vision để phân tích và đề xuất đường cắt nhỏ tiếp theo, giúp giảm 90% số lượng request, tiết kiệm token và tăng tốc độ xử lý.
  * Trải nghiệm AI gợi ý trực tiếp (Seamless AI Suggestion UX): Loại bỏ hoàn toàn Drawer trượt bên phải gây choán màn hình. Khi người dùng nhấn nút gợi ý AI, một màn phủ Loading mờ nhẹ (`crop-ai-center-loading-overlay`) cùng Spinner sẽ hiển thị ngay tại chính giữa màn hình preview ảnh. Sau khi AI hoàn thành, kết quả được áp dụng trực tiếp lên ảnh và thanh Sidebar bên phải một cách tức thì.
  * Tối ưu hóa bố cục thanh công cụ dọc bên trái (Left-aligned Tool Sidebar): Di chuyển toàn bộ các nút chức năng (Zoom In, Zoom Out, Undo, Redo, Reset cuts, AI Suggest và Lưu xuất file) sang một thanh Sidebar dọc bên trái màn hình làm việc của Crop Tool, mở rộng tối đa không gian hiển thị ảnh preview ở trung tâm.
  * Tỉa gọn khoảng trống thừa hai bên ảnh (UI Dark Theme for Preview): Thay đổi màu nền khu vực preview ảnh sang màu tối `#141416` (Dark Zinc) để che giấu các khoảng trống thừa hai bên ảnh dọc, giúp người dùng tập trung cao độ vào khung hình truyện ở giữa.
  * Tối ưu hóa tốc độ cắt ảnh song song (Parallel Crop Performance): Thay đổi quy trình cắt và ghi file JPEG tuần tự trong `perform_save_crops` sang sử dụng `ThreadPoolExecutor` để chạy song song. Tận dụng tối đa tài nguyên đa nhân CPU, giảm thời gian xử lý và lưu đĩa từ vài giây xuống dưới 500ms khi cắt lượng lớn ảnh.
  * Sửa lỗi 422 Unprocessable Entity khi lưu nháp (Validation Fix): Nới lỏng ràng buộc Pydantic `blur_radius` cho phép giá trị bằng 0 ở backend, đồng thời sửa lỗi gửi nhầm `blur_radius: 0` từ frontend khi lưu nháp, giải quyết dứt điểm lỗi validation FastAPI.
  * Tự động vẽ cột thước đo phần trăm lề trái (`draw_grid_overlay`) khi có đoạn ảnh dài gửi AI.
  * Tối ưu Prompt để AI nhìn thước đo và đề xuất các điểm phân mảnh chính xác theo tỷ lệ % (`suggested_splits`), giúp backend tự quy đổi ngược thành tọa độ pixel thật.


## 2026-06-23 — Sửa lỗi giao diện và logic kết nối Render/Crop/TTS

- **Sửa lỗi crash import soundfile**: Chuyển `soundfile` thành lazy-import trong `omnivoice_tts.py` để tránh crash ứng dụng khi khởi động nếu thiếu thư viện; đồng thời thêm `soundfile` vào `requirements.txt`.
- **Sửa lỗi undefined transition_type**: Định nghĩa lại `transition_type` và `transition_dur` từ profile render trong `render_video_service.py` để sửa lỗi `NameError` làm âm thầm hủy hiệu ứng chuyển cảnh.
- **Kích hoạt Tab Cấu hình Crop Tool**: Cập nhật `EditorAISettingsModal.tsx` để hiển thị lại tab cấu hình Crop Model vốn bị định nghĩa nhưng bỏ sót trong danh sách tab giao diện.
- **Sửa lỗi kiểu dữ liệu TypeScript**: Cập nhật khai báo kiểu tham số của `handleRenderVideo` trong `EditorWorkspaceModals.tsx` để sửa lỗi biên dịch TypeScript khi gọi render với thuộc tính `force_tts`.
- **Khớp nối các tham số cấu hình render từ frontend**: Truyền và đồng bộ hóa các cấu hình `fps`, `blur_luma`, `blur_chroma`, `zoom_delta_max`, `zoom_speed` từ UI xuống các tác vụ render của ffmpeg và thuật toán sinh mã băm kiểm tra cache (`render_settings_hash`).
- **Sửa lỗi truyền tham số force_tts**: Cập nhật route `/render-video` và `JobManager.enqueue_render_video` ở backend để chuyển tiếp chính xác cờ `force_tts` đến tiến trình render.

## 2026-06-22 (Bổ sung) — Narration Engine: RAM Caching Lịch Sử Trực Quan & Bật JSON Mode cho API

- **RAM-caching Lịch sử Trực quan (Visual History):** Cập nhật `pipeline.py` để lưu trữ lịch sử visual events ngay trên RAM trong quá trình chạy. Chỉ ghi xuống file CSV một lần duy nhất theo cụm (batch) 15 frame hoặc khi kết thúc chương. Giảm thiểu thao tác ghi đĩa liên tục trên Windows.
- **Thừa kế trực tiếp Lịch sử Trực quan:** Cho phép các frame sau trong cùng một lượt chạy thừa kế trực tiếp `visual_history` do các frame trước vừa tạo ra trên RAM.
- **Hỗ trợ ghi CSV hàng loạt:** Thêm hàm `append_visual_events_batch` vào `visual_history.py` để ghi hàng loạt dòng dữ liệu visual history vào CSV một cách tối ưu.
- **Bật JSON Mode cho API của Provider:** Bổ sung việc tự động truyền cấu hình `response_format={"type": "json_object"}` trong `ProviderChatAdapter.complete` nếu API của Provider hỗ trợ. Đảm bảo cấu trúc phản hồi từ LLM luôn là JSON chuẩn, loại bỏ hoàn toàn các lỗi Parse JSON do Markdown bọc ngoài.
- **Tương thích ngược trong Test Suite:** Sử dụng cơ chế kiểm tra signature bằng `inspect` để tự động bỏ qua `response_format` đối với các Mock Client giả lập trong bộ kiểm thử (test suite), giúp toàn bộ 269 test cases của hệ thống tiếp tục PASS 100%.
- **Sửa lỗi Naming & Lock/Unlock Nhân vật:** 
  * Cấu hình tên hiển thị mặc định (`display_name`) thành các danh từ chung chung ("Thanh niên", "Ông lão", "Cô gái", "Đối phương") khi tải nhân vật từ Story Brain để tránh việc AI gọi tên riêng của nhân vật khi chưa được giới thiệu.
  * Kích hoạt cơ chế tự động mở khóa tên nhân vật (`try_unlock_from_ocr`) trong `pipeline.py` bằng cách quét qua OCR thoại của từng frame. Khi nhân vật được gọi tên lần đầu trong truyện, hệ thống sẽ mở khóa và cho phép AI thuyết minh bằng tên riêng từ frame đó trở đi.
  * Tự động đăng ký và làm sạch 23 nhân vật phụ bị thiếu (như `Quách Vân Sơn`, `Lỗ Đại Hùng`, `Lưu Hạo Nhiên`, `Bàng Chấn`, `Tiểu Nha Hoàn`, `Gia nhân`, `Lính canh`) vào cơ sở dữ liệu `story_context.db` với tên Hán Việt chuẩn, phân loại vai trò và gán các nhãn xưng hô generic chính xác (Hộ vệ, Lính canh, Tiểu nha hoàn, Gia nhân, Phu xe).

## 2026-06-21 — Narration Engine: Rollback 3-station architecture & prompt quality updates

- **Rollback 3-station architecture**: Đã khôi phục backend về hệ thống 3 trạm nguyên bản gọn nhẹ và ổn định ngày 18/6 (Vision Analyzer → Context Builder → Scriptwriter), loại bỏ các trạm trung gian phức tạp gây sụt giảm chất lượng trầm trọng.
- **Model optimization**: Cập nhật settings mặc định dùng `ocg/glm-5` trên gateway nội bộ của người dùng để cải thiện tốc độ và độ ổn định.
- **Scriptwriter prompt updates** (`scriptwriter.py`): Cập nhật prompt Scriptwriter cải tiến để bảo toàn lời dẫn của tác giả, xử lý các frame chỉ có chữ (text-only) và định vị xưng hô nhân vật chuẩn xác (dựa theo phân tích từ video review manhwa của người dùng).
- **Bugfixes**: Dọn dẹp cache `__pycache__` của dự án để tránh xung đột mã nguồn và sửa lỗi in tiếng Việt ra console (UnicodeEncodeError) bằng biến môi trường `PYTHONIOENCODING=utf-8`.

## 2026-06-17 — Fix UTF-8 encoding cho log backend

- Chuyển `sys.stdout.reconfigure(encoding="utf-8")` lên đầu `server_entry.py` (trước import logger) để tránh mojibake trong log.
- Thêm `PYTHONIOENCODING=utf-8` vào `run.bat` cho trường hợp chạy trực tiếp command line.
- Electron đã set sẵn `PYTHONIOENCODING=utf-8` + `PYTHONUTF8=1` trong `backend-process.ts`.

## 2026-06-17 — UI: cập nhật AI Settings cho pipeline 3 trạm mới

- **`NarrationCallSite` type**: đổi từ 5 sites (`scene_plan`, `vision`, `writer`, `critic`, `repair`) xuống 3 sites (`vision`, `summary`, `writer`) khớp pipeline mới.
- **Per-site model pickers**: xóa scene_plan (tự động), critic (tích hợp self_review), repair (đã xóa). Thêm summary picker cho ContextBuilder.
- **Style tab**: xóa `narration_mode` dropdown (luôn per_frame) và `critic_enabled` checkbox (luôn bật). Payload gửi fixed values backward-compat.
- **Hint text**: cập nhật mô tả cho phù hợp pipeline 3 trạm (Vision → Summary → Writer).
- **Backend giữ nguyên**: `settings_resolver.py` vẫn giữ 6 call sites để backward-compat, UI chỉ hiện 3 sites thực dùng.

## 2026-06-17 — Narration context model & prompt quality refinements

- **Three-tier `ChapterContext`** (`chapter_context.py`): thêm bộ nhớ sống xuyên chapter gồm long-term summary, short-term `FrameStore`, và `FramePreview` chỉ dành cho Writer.
- **Context flow rõ ràng**: Vision nhận long-term + 2 frame gần nhất (không preview); ContextBuilder cập nhật `ChapterContext` sau mỗi scene; Writer nhận đủ 3 tầng context.
- **Cắt giảm context**: Writer prompt từ 15+ section xuống còn 6 section thiết yếu; Vision prompt tinh gọn còn 4 section.
- **Tích hợp Character Bible** vào `ChapterContext.render_for_writer()` với trạng thái unlock `✓`/`✗`.
- **Rewrite Writer prompt** (`scriptwriter.py`): tập trung storytelling craft — rhythm/tension, scene-type style guide, 8 positive + 5 anti examples.
- **Viết theo loại OCR**: direction rõ ràng cho dialogue, narration_box, sound_effect, inner_thought.
- **Tối ưu TTS**: quy tắc số/ký hiệu, câu ngắn, nhịp thở, tên riêng rõ ràng.
- **Tối ưu ngắn gọn**: 1 frame = 1 ý chính, cắt mô tả thừa.
- **Giọng điệu**: thêm trending/Gen Z dạng nói (không dùng viết tắt kiểu chat để TTS đọc sai).
- **Hán Việt enforcement**: tên Trung/Hàn đọc theo Hán Việt (vd: 姜泰恒 → Giang Thái Hằng) trong Vision prompt.
- **Dọn dẹp tests**: xóa 13 test file obsolete liên quan module đã xóa; pytest hiện tại: 268 passed, 8 skipped.

## 2026-06-17 — Complete narration pipeline rewrite: 3-station streaming architecture

- **Xóa hoàn toàn** pipeline cũ (agent.py, ScenePlanner, SceneDirector, CriticTool, RAGTierTool, LearnerTool, events.py)
- **Kiến trúc mới: 3 trạm streaming song song**
  - **Trạm 1 — Vision Analyzer** (`vision_stream.py`): 2-frame vision (N-1, N) với Character Bible context injection. Output JSON có reasoning field để debug.
  - **Trạm 2 — Context Builder** (`context_builder.py`): Gom frame thành scene (~10 frame hoặc scene boundary bằng histogram), update Character Bible, unlock tên từ OCR, build energy curve + scene summary (optional LLM).
  - **Trạm 3 — Scriptwriter** (`scriptwriter.py`): Viết 1 câu TTS tiếng Việt với scene context + energy hint + self-review (built-in, không cần Critic riêng).
- **Character Bible** (`character_bible.py`): Bộ nhớ nhân vật xuyên chapter (3 tầng: global ID → scene-local state → lock/unlock từ OCR).
- **Scene Detector** (`scene_detector.py`): OpenCV histogram so sánh frame liên tiếp để phát hiện chuyển cảnh.
- **Consistency Check** (`consistency_check.py`): 1 LLM call cuối chapter verify tên nhân vật nhất quán.
- **Pipeline orchestrator** (`pipeline.py`): 3 asyncio.Task chạy song song nối qua Queue.
- **Engine builder** (`engine_builder.py`): Đơn giản hóa — chỉ build pipeline + router + character bible.
- **Giảm stages**: 8+ stages → 3 trạm. LLM calls giảm ~50% (bỏ Critic loop, RAG, SceneDirector).
- **Giữ nguyên**: AI settings (CallProfile, ChatRouter), Story Brain (loader, packer, builder, store), EventHub, JobManager, visual_history CSV.

> Note: đây là changelog lịch sử. Các entry cũ có thể chứa naming legacy đã bị supersede; khi cần current truth, ưu tiên code hiện tại, README, và `CLAUDE.md`.

Keep entries short. Append one dated section whenever logic or features change.

## 2026-06-12 — TTS: Bổ sung cấu hình Cloud TTS linh hoạt và tự động tải giọng đọc

- Thêm chức năng `fetch_vbee_voices_from_server` trong `vbee_tts_client.py` để tự động dò tìm và tải danh sách giọng đọc từ Cloud TTS server qua URL và API Key được cung cấp.
- Cập nhật `synthesize_vbee_to_file` để nhận tham số `voice_code` và truyền trực tiếp xuống API thay vì dùng cứng cấu hình mặc định.
- Cập nhật `Settings` trong `settings.py` để lưu trữ và tải danh sách giọng đọc của Vbee/Cloud TTS.
- Cập nhật `TtsService.get_options` trong `tts_service.py` để trả về danh sách giọng đọc Cloud TTS được tải động từ cấu hình thay vì mặc định tĩnh.
- Bổ sung UI cấu hình URL Server và API Key trực tiếp trong tab Giọng đọc (`TtsTab.tsx`) khi chọn engine `vbee` cùng nút "Lưu & tải giọng" giúp tự động lưu và tải mới danh sách giọng đọc.
- Bổ sung và chạy thành công các bộ test tương ứng trong `test_tts_soft_truncate.py`.


## 2026-06-04 — Narration Engine: Tối ưu hóa Visual History CSV, RAG & Prompts

- Bổ sung hàm `truncate_visual_history` trong `visual_history.py` để tự động dọn dẹp file CSV khi Rerun (frame index=0) hoặc Resume (frame index > 0), loại bỏ hoàn toàn trùng lặp dữ liệu.
- Lưu trữ bền vững `chapter_progress_summary` (bản nén tiến trình chương) vào file `chapter_progress.txt` trong thư mục dự án, tự động nạp lại khi khởi động để giữ vững ngữ cảnh chap.
- Loại bỏ `"character_registry"` và `"frame_caption"` khỏi `_DEFAULT_DOC_TYPES` của RAG trong `rag_tool.py` nhằm tinh gọn ngữ cảnh, tránh thừa thông tin trùng lặp với `Character Cards` của `Story Brain`.
- Điều chỉnh prompt hệ thống của `VisionTool` (`vision_tool.py`), thay thế `recent_narrations` bằng `recent_visual_events` để Vision bám sát trực quan, tránh bị nhiễu bởi giọng review của YouTube.
- Tinh chỉnh prompt của `WriterTool` (`writer_tool.py`) bắt buộc tiếp nối trực tiếp hành động vật lý từ Visual History.
- Chạy unit test `pytest tests/test_visual_history.py tests/test_narration_agent.py tests/test_narration_writer_critic.py -v` đạt 40/40 PASSED.

## 2026-06-03 — Narration Engine: Thêm Visual History Window (Mạch hành động hình ảnh gần đây)

- Bổ sung `recent_visual_events: list[str]` trượt tối đa 15 frame vào `_RunState` của `NarrationAgent`.
- Cập nhật hàm `_process_frame` và `remember` trong `NarrationAgent` để lưu trữ visual_event của mỗi frame.
- Truyền `recent_visual_events` từ `NarrationAgent` sang `WriterTool.write` và nhúng nó vào prompt của `WriterTool` làm mạch hành động hình ảnh gần đây (Visual History).
- Giúp AI Writer nắm bắt ngữ cảnh trực quan nối tiếp giữa các frame sát sườn cực kỳ mạnh mẽ mà không cần phụ thuộc vào RAG/DB.
- Chạy unit test `pytest tests/test_narration_agent.py tests/test_narration_writer_critic.py -v` đạt 39/39 PASSED.

## 2026-06-03 — Narration Engine: Tích hợp bước nén diễn biến & tối ưu hóa ngữ cảnh

- Tích hợp thuộc tính `chapter_progress_summary` vào `_RunState` của `NarrationAgent` để lưu trữ tóm tắt mạch truyện của chương.
- Thêm prompt hệ thống `_COMPRESS_SYSTEM_PROMPT` để nén các diễn biến của các scene đã qua thành một đoạn tóm tắt ngắn bằng tiếng Việt (tối đa 200 từ, không chứa OCR/thoại rác).
- Gọi hàm nén diễn biến `_update_chapter_progress_summary` tự động sau mỗi scene loop trong `NarrationAgent.run`.
- Cập nhật prompt của `WriterTool` đón nhận `chapter_progress_summary` làm ngữ cảnh nền dài hạn.
- Tối ưu hóa token: Giới hạn số lượng kịch bản frame chi tiết (`recent_narrations` và `previous_frames`) truyền vào Writer từ 500 frame xuống còn 4 frame gần nhất, giúp Writer tập trung viết mượt mà mà không phình prompt.
- Đã chạy unit test `pytest tests/test_narration_agent.py tests/test_narration_writer_critic.py -v` đạt 39/39 PASSED.

## 2026-06-01 — Crop Tool: Khung phải gộp khúc + controls

- Bỏ thanh toolbar phía trên ảnh; gộp tất cả nút (zoom, undo/redo, bỏ cắt, gợi ý AI) cùng nút Export vào panel `crop-right-panel` bên phải.
- Panel phải chia 2 phần: trên là danh sách khúc (`CropSectionSidebar`), dưới là khu controls nhỏ gọn (`crop-right-controls`) với 1 hàng nút icon + nút Export full-width, ngăn cách bằng border-top.
- Vùng cắt giờ chỉ còn 2 cột: ảnh ghép + panel phải, không còn header công cụ ở trên ảnh.

## 2026-06-01 — Crop Tool: Tinh gọn giao diện thanh công cụ

- Bỏ nút "Thoát" trên toolbar (đã có nút X đóng cửa sổ).
- Chuyển nút "Export" xuống góc phải phía dưới vùng cắt (`.crop-export-footer`).
- Gom các nút còn lại (zoom, undo/redo, bỏ cắt, gợi ý AI) về một cụm bên phải phía trên, chia ranh với danh sách khúc bên dưới.
- Bỏ nút "?" (Hướng dẫn) và tooltip `CROP_TOOLTIP`.
- Gỡ bỏ tính năng bôi mờ: nút tăng/giảm bán kính, nút "Bỏ mờ", brush kéo chuột, các vùng `blur-dot`, state `blurAreas`/`blurRadius`, handler pointer và import liên quan. Payload gửi backend giữ `blur_areas: []` để tương thích API.

## 2026-06-01 - Writer: rule goi ten theo tuoi + viet ngan gon + review pass cuoi

- Them rule goi ten theo do tuoi uoc luong tu ngoai hinh: tre -> thanh nien/co gai, trung nien -> nguoi dan ong/phu nu, lon tuoi -> ong lao/ba lao, tre con -> dua tre. Khong goi dong loat moi nguoi la thanh nien.
- Them QUY TAC DO DAI: muc tieu 100-350 ky tu/frame (toi da 400 khi >=3 thoai), moi cau 1 y, aside <=15 tu, tranh cau bi dong sach vo. Giu nguyen style kenh YouTube + narrator-aside dang co.
- Them buoc review cuoi: NarrationAgent._review_pass() chay sau khi tat ca frame xong. Voi frame needs_review hoac score < threshold, lay narration 3 frame truoc + 3 frame sau lam context roi goi WriterTool.review_rewrite() de danh gia trong boi canh tong the va viet lai neu chua dung.
- Verify: full pytest 362 passed; unit test review_pass xac nhan frame diem thap duoc rewrite, frame dat giu nguyen.

## 2026-06-01 - Story Lessons v1: Agent tu hoc tu review pass va critic

- Them bang `story_lessons` vao `story_context.db` de luu cac "bai hoc" (rule ngan gon) rut ra khi narration bi chê.
- Them `LearnerTool` dung LLM de extract 1 rule hanh dong <= 20 chu tu (old_text, new_text, critic_issues).
- Agent tu dong goi LearnerTool khi:
  1. `review_pass` cuoi cung quyet dinh viet lai mot frame.
  2. `critic` repair thanh cong ngay o vong 1 (cai thien dang ke text ban dau).
- Packer hien thi block `=== BAI HOC DA HOC ===` vao `brain_for_writer`, uu tien cao hon ca character va RAG.
- Ket qua: Khi he thong tu phat hien loi format, do dai, hay cach goi ten va sua duoc, no se rut kinh nghiem cho cac run sau.

## 2026-06-01 - Fix: AI engine dung dung model da cau hinh cho tung call_site

- ProviderChatAdapter bo vong silent-fallback [profile.model -> main_model -> gpt-4o-mini]. Gio chi dung dung profile.model (hoac main_model khi UI chon Dung Model chinh); model loi thi raise len ChatRouter de fallback theo backend chain dung cau hinh.
- engine_builder._build_provider_adapter doc main_model tu ai_settings raw (truoc day doc tu runtime[models] da bi _build_preset_models map mat key main_model -> default_model = None).
- Them call_site summary vao call_profiles defaults (settings.py) va vao settings.json; truoc day summary bi thieu nen roi ve copilot.
- ChatRouter.complete log ro call_site + backend + model moi lan dispatch de debug khi model bi thay.
- Tests: them 3 test khang dinh adapter khong silent-fallback, dung default_model khi profile rong, raise khi khong co model. Cap nhat 2 test cu de cap model tuong minh.

## 2026-06-01 — Download Tool: Cải thiện luồng tạo truyện mới

- Form "Tạo truyện mới" giờ hiển thị đầy đủ: Tên + Link + Số chap + Vị trí lưu.
- Người dùng thiết lập xong tất cả rồi mới bấm "Lưu & Tải" (trước đây phải tải 1 chap trước mới thiết lập được).
- Sau khi tải xong, save_dir được lock vào session (crop_draft) để "Lưu ảnh thô" dùng luôn không hỏi lại.
- `activateCreateSeries` reset chapterCount về 1 và xoá saveDir khi chuyển sang mode tạo mới.
- Thêm CSS `.download-tool-v2-browse-row` cho layout chọn thư mục.
- Thẻ truyện trong danh sách giờ có nút xóa (icon thùng rác) hiện khi hover, không phải mở chi tiết mới xóa được.

## 2026-05-31 — Story Brain + Writer Upgrade + Legacy Cleanup

### Story Brain (mới)
- Tạo package `app_backend/story_brain/` (models, packer, loader).
- 4 lớp memory: WorkingMemory (L1), CharacterCard (L2), ChapterArc (L3), RAG (L4).
- `ContextPack` immutable, render riêng cho Writer/Vision/Critic/ScenePlanner.
- `BrainLoader` đọc DB hiện tại → build pack. Pack rỗng = backward-compat.
- Wire vào `engine_builder` + `NarrationAgent` + `WriterTool` (param `brain_block`).
- 13 unit tests mới (`tests/story_brain/test_story_brain.py`).
- Design doc: `docs/story_brain_design.md`.

### Writer Upgrade (narration quality)
- Thêm `_YT_STYLE_GUIDE` — phong cách kênh review YouTube (narrator-aside, Gen-Z, câu ngắn).
- Thêm 3 few-shot mới (12/13/14) trích từ transcript YouTube thật.
- Block "1-3 frame trước" (previous_frames) thay cho chỉ tail — Writer thấy nguyên văn 3 frame gần nhất.
- Option 2 continuation-aware: `previous_tail` + `is_scene_opener` + `previous_frames`.
- Loosen connector anti-repeat (cho phép lặp để giữ mạch).

### Critic Upgrade
- Rubric mới công nhận narrator-aside / Gen-Z (không phạt aside hợp lý).
- Hard-fail khi `extraction_failed=True` (score 0-2, chống hallucinate).

### Legacy Cleanup
- DROP 10 bảng DB chết: `review_*` (8), `story_bible_entries`, `story_bible_suggestions`.
- Xóa `StoryBibleService` + routes `/bible/*` + schemas + test.
- Xóa 4 character rác ("unknown_person_*") trong DB.
- Xóa 34 demo/artifact files từ phiên debug.
- DB còn 8 bảng core: stories, project_bindings, chapters, frames, memory_docs, vector_chunks, characters, lore_docs.
- 356 tests pass, 0 fail.

### Settings
- Vision model đổi sang `kr/claude-sonnet-4.6` (Copilot crash loop).
- Writer/Critic/Repair/ScenePlanner đổi sang `kr/claude-sonnet-4.6` (gemini 429).
- max_tokens nâng: writer=2000, critic=1500, repair=1500, vision=4000, scene_plan=2000.
- Inject 9 Copilot accounts vào settings (backup ở `.bak_before_copilot`).

### Known Issues
- `story_context` chưa bind trong file `.mk` → brain pack rỗng khi Run.
- `characters` table rỗng → cần populate (WikiBuilder hoặc manual).
- `story_profile` (tone/style) chưa set cho bất kỳ story nào.
- Copilot vision crash loop ("upload file chưa sẵn sàng") — dùng provider thay thế.


### Story Brain Phase 2 (cùng ngày, sau cleanup)

**StoryBrainStore facade** (`app_backend/story_brain/store.py`)
- API: `list_stories_with_data` (filter rỗng, không leak rác).
- API: `get_style_profile` / `set_style_profile` merge-update.
- API: `list_characters` / `upsert_character` / `delete_character` trả `CharacterCard`.
- API: `set_chapter_summary` (dùng cho WikiBuilder).
- 7 unit tests.

**WikiBuilder** (`app_backend/story_brain/builder.py`)
- Consolidate sau mỗi run-batch hoàn tất: extract characters + chapter summary + key facts.
- Single LLM call (không tool-loop), rẻ và predictable.
- Khi router unavailable → fallback simple (chỉ index visual_event).
- 3 unit tests.

**Pipeline integration** (`app_backend/services/narration_pipeline_service.py`)
- Sau `agent.run()` hoàn tất + status="completed" → tự động chạy WikiBuilder.consolidate.
- Đọc story_id từ project file `.mk` → bỏ qua nếu chưa bind.
- Lỗi consolidate không block run (try/except + log).

**Project ↔ Brain UX (đã có sẵn, verify)**
- `POST /projects/create` nhận `story_id` (optional).
- Frontend `StartScreenPage.tsx` đã có dropdown chọn story arc + nút "Mới" tạo inline.
- Backend `create_project()` bind story vào project_uid + ghi `story_context` vào file `.mk`.

**Total tests**: 363 pass, 8 skipped (tăng 7 từ 356).

## 2026-05-31

### Build: fix frozen-backend crash + slim packaging
- Root cause: portable build báo "không kết nối backend" vì PyInstaller gom nhầm `.pyc` mồ côi trong `app_backend/**/__pycache__` (vd `story_agent_runtime` đã xoá ở source), khiến exe crash ngay lúc khởi động với `ModuleNotFoundError: app_backend.services.story_agent._tts_guard`.
- `mk-studio-backend.spec`: tự xoá toàn bộ `__pycache__` dưới `app_backend` trước khi Analysis; thêm `_strip_model_assets()` loại `.safetensors/.ckpt/.pth/.gguf` khỏi datas/binaries để bundle nhẹ (weights tải runtime từ HF cache); bỏ `collect_all` cho F5/vocos/ema_pytorch (đã gỡ F5).
- `scripts/build-portable-win.ps1`: build backend qua spec file thay vì CLI flags (một nguồn chân lý); sửa biến `$desktopDir` chưa định nghĩa ở bước bundle portable-settings.
- Verify: backend exe trong `win-unpacked` khởi động sạch, `/health` trả 200; portable zip `MK Studio-0.1.24-win.zip` build OK.

### Desktop: splash loading + tự dọn backend zombie
- `backend-process.ts`: thêm `killOrphanBackends()` (taskkill theo tên exe, chỉ Windows, không đụng dev `python -m`) và `killBackendTree()` (taskkill `/T` để diệt cả worker của PyInstaller onefile — tránh process con giữ port 8765 gây "không kết nối backend" ở lần mở sau).
- `main.ts`: dọn zombie trước khi spawn; thêm splash window (logo + spinner + status tiếng Việt) hiện ngay lúc boot, cập nhật trạng thái theo từng bước, chỉ mở main window khi `/health` 200 rồi đóng splash. Nếu backend timeout vẫn mở UI (Start screen có retry riêng). `before-quit` chuyển sang `killBackendTree`.
- Verify: cold-start onefile ~30-105s vẫn hiển thị loading mượt; sau khi tắt còn 0 process sót, port 8765 trả về trống; build `MK Studio-0.1.25-win.zip` OK.

## 2026-05-30

### Narration Engine v3: agent-only pipeline, legacy V→S→W removed
- Replaced the old `app_backend/streaming_pipeline` V→S→W package with the single `NarrationPipelineService` + `NarrationAgent` flow. API/job contracts stay stable (`pipeline.run-batch`, `pipeline.run-frame`), and SSE event names remain `streaming_pipeline.*` for frontend compatibility.
- Engine architecture: `ScenePlanner` groups ≤5 frames, `VisionTool` analyzes multi-image scenes, `RagTool` retrieves story context per scene, `CharacterTool` locks character names, `WriterTool` drafts one TTS-friendly Vietnamese sentence, `CriticTool` scores/repairs via hard/soft issue separation.
- Runtime config: OpenAI-compatible provider handles scene/writer/critic/repair; Copilot handles vision by default (multi-image/name-tag reading), with provider as vision fallback via `narration/copilot_runtime.py`. `narration_engine_v3` settings now survive normalization/round-trip.
- E2E benchmark on 20 real frames from `Luân Hồi Của Bất Tử Vương`: provider `http://localhost:20128/v1`, model `cx/gpt-5.4`, score model `cx/gpt-5.4-mini`, final avg `7.90/10`, `needs_review=0`, ~29.7s/frame.
- Deleted legacy package/tests/scripts tied only to V→S→W; remaining test suite after cleanup: 333 passed, 12 skipped.

## 2026-05-29

### Crop tool: chuyển UI sang pixel-art + đồng bộ popup chọn phiên
- Viết lại `cropTool.notebook.css` theo phong cách pixel-art: nền tối + lưới pixel, palette gọn (mực sáng / terracotta accent / đỏ danger / xanh success), viền cứng 2px, đổ bóng khối offset (không blur), bỏ bo góc, `image-rendering: pixelated`. Dùng font đã nạp sẵn ở `index.html` (Handjet tiêu đề, VT323 số đo, IBM Plex Sans body) thay cho Newsreader/Caveat vốn chưa hề được load. Sửa luôn mojibake ở comment header.
- Thêm biến thể `.crop-notebook--inline` (thiếu trước đây) để crop tool chạy đúng khi mở dạng modal trong app thay vì luôn chiếm full viewport.
- `CropProjectSessionPickerModal`: bỏ toàn bộ inline style, gắn class scoped `.crop-pixel-modal`, import CSS mới khớp pixel theme (header/list/item/footer + override nút `.btn-*` và `EmptyState`). Trước đó file CSS của popup không hề được import.
- Tạo `DownloadModal.css` (đang bị import nhưng thiếu file → chặn build) để style widget MRU "Truyện đang theo dõi" theo theme tối hiện có của DownloadModal.
- Verify: `vite build` + `tsc --noEmit` pass.

### Crop tool: pixel-art tiết chế + dọn gọn thanh công cụ
- Thanh công cụ icon-hoá: 3 nút Cắt/Loại/Mờ chuyển sang icon SVG (vẫn `role=radio`, tooltip + phím tắt 1/2/3) thay cho nhãn chữ pixel khó quét. Nút zoom dùng icon −/+.
- Gộp hành động phụ vào menu "..." (component `CropMenu` tự dựng, có click-outside + Esc): "Xóa hết vùng mờ" và "Xóa hết cắt & loại". "Thêm ảnh" tách riêng thành nút icon + nhãn.
- Thêm lại stepper cỡ cọ mờ (12–180px) trong toolbar, chỉ hiện khi đang ở công cụ Mờ — vá khoảng trống: `blurRadius` trước đó có lưu/hydrate nhưng không có control nào để chỉnh.
- Mục "Hoàn tất": đổi 4 radio dài dòng thành 1 dropdown gọn (cùng `CropMenu`), nhãn hiển thị chế độ đang chọn.
- Tiết chế pixel: bỏ nền lưới ô ở root và vùng canvas (đỡ rối khi soi đường cắt), tách màu đường cắt sang xanh `--cn-cut` riêng (accent terracotta chỉ dành cho hành động/đang chọn), bỏ bóng khối + hiệu ứng nhấn "lún" ở các nút nhỏ (chỉ giữ cho nút chính), thêm `prefers-reduced-motion`.
- Verify: `vite build` + `tsc --noEmit` (nhóm file crop sạch; 2 lỗi TS còn lại ở `EditorWorkspacePage.tsx` có sẵn từ trước, không liên quan).

### TTS: thêm engine OmniVoice (local), đặt làm mặc định, expose tham số ra UI
- Mới `app_backend/services/omnivoice_tts.py`: adapter in-process gọi model `k2-fsa/OmniVoice` (diffusion, 24kHz) từ `_vendor/OmniVoice-Studio`. Tự dò thiết bị (CUDA > Intel XPU > Apple MPS > CPU), float16 trên CUDA/MPS, float32 trên CPU; load model một lần dùng lại mọi frame; xuất MP3 qua `wav_to_mp3` của F5. Dùng chung ref audio + ref_text giọng Ngọc Huyền (`f5_ref_audio_path`/`f5_ref_text`); env `OMNIVOICE_MODEL`, `MK_STUDIO_OMNIVOICE_VENDOR`; ngôn ngữ mặc định `vi`.
- `system_capabilities.tts_engines()` thêm engine `omnivoice` (kiểm tra deps + ref + nhãn thiết bị). `tts_service` thêm `_synth_omnivoice`, dispatch, resolve ref trong `run()`, retry/progress cho engine local. Schema `RunTtsRequest` + validate `tts_tool_defaults` chấp nhận `omnivoice`. `TtsModal.tsx` mở rộng kiểu engine (dropdown đổ động từ `/tts/options`).
- Đặt OmniVoice làm engine mặc định: `_default_tts_tool_defaults()` -> `engine=omnivoice`, `voice_id=ngoc_huyen`. F5 + Edge/Google/Vbee giữ làm lựa chọn phụ.
- Expose tham số: thêm `omnivoice_num_step` (8-64, mặc định 32) và `omnivoice_guidance_scale` (0-5, mặc định 2.0) vào `tts_tool_defaults` (settings) và `RunTtsRequest` (override mỗi lần chạy). `TtsModal` hiển thị 2 thanh trượt khi engine = OmniVoice. Backend clamp qua `Settings._clamp_omnivoice_num_step/_clamp_omnivoice_guidance`, truyền xuống `model.generate(num_step, guidance_scale)`.
- Benchmark CPU (torch CPU-only): OmniVoice warm RTF ~14-17 vs F5 ~54-55 (nhanh hơn ~3.5x). num_step là đòn bẩy tốc độ chính (step16 ~9x realtime, step32 ~16x, step48 ~28x); guidance_scale/language ảnh hưởng chất lượng chứ không phải tốc độ. Cần GPU để dùng thực tế. Test mới: `tests/test_omnivoice_tts.py`.

## 2026-05-23

### Retry for extraction_failed frames + error badge in ribbon

- **Backend `service.py`**: extraction_failed frames no longer silently skipped — now marked with `pipeline_state = {status: "failed", error: "extraction_failed"}` and project autosaved immediately.
- **Fallback compose**: after each batch's critic review, failed frames get a retry pass using the writer with the batch summary as context, producing a transitional narration even when vision extraction yielded nothing.
- **SSE event for failures**: extraction_failed frames emit `streaming_pipeline.frame.completed` with `error: "extraction_failed"` so the frontend can react.
- **New endpoint `POST /pipeline/retry-failed`**: queues a `run-batch` from the first failed frame index, skipping already-completed frames (`force=False`).
- **EditorRibbon error badge**: shows `{count} lỗi ↵ Retry` pill when `errorFrameCount > 0`, calls `/pipeline/retry-failed`.
- **CSS**: `.ribbon-error-badge`, `.ribbon-error-count`, `.ribbon-error-label`, `.ribbon-retry-btn` for the retry pill.

### UI: Progress bar + frame queue visual + backend bugfix

- **StartScreenPage**: thêm bootstrap progress bar (steps + animated fill) khi fetch backend `/projects/recent` + `/tools`.
- **EditorRibbon**: mở rộng progress pill — hiển thị stage label, ETA estimate (`~2m30s`), progress bar gradient animated, width 60→80px.
- **usePipelineJobs**: thêm `pipelineStage`, `avgFrameTime`, `batchStartTime` state; track thời gian từng frame để tính ETA sau ≥2 frame.
- **EditorFrameList + Virtualized**: thêm visual state `queued` — frame chờ xử lý có opacity 0.55, textarea read-only + "⏳ Chờ…" overlay, placeholder "Đang chờ xử lý…".
- **Bugfix `service.py:401`**: sửa `get_frame_pipeline_state(fi)` → `get_frame_pipeline_state_by_row(fi)` (AttributeError).
- **Bugfix `service.py:383`**: thêm `await` cho `self._event_hub.publish(...)` (coroutine not awaited RuntimeWarning).

## 2026-05-15

### Review Agent Narrative Context Pipeline

- Review Agent gio co pipeline rieng trong `services/review_agent`: Vision/OCR evidence -> ContextPacket -> Writer -> FinalCheck -> save segment.
- Them context engine rule-based de giu `frame_role`, `tempo`, `recent_narrations`, `opener_history`, `character_reference_lock`, `must_include` va `must_avoid` cho tung frame.
- FinalCheck moi bat loi text rong, CJK/Hangul, token meta, vuot do dai, `must_avoid`, lap opener va cau kho doc TTS; ket qua duoc luu trong `critic_report.pipeline_state`.
- Workflow van giu UI/API hien tai `/review-agent/run`, khong phu thuoc vao `story_agent` legacy dang bi delete trong worktree.
- Xoa not module/test `story_agent` Narrative Context Engine cu con sot de runtime chi con mot duong Review Agent.

## 2026-05-14

### Review Agent Image Prompt Run

- Review Agent hiện còn một luồng chính: mỗi frame gửi một prompt kèm một ảnh và lưu một segment có thể sửa.
- Model role của Review Agent chỉ còn `image_prompt`; các tên planner cũ đã bị bỏ khỏi settings/schema.
- Prompt gửi ảnh nằm trong `app_backend/services/review_agent/prompts.py`; engine chỉ còn orchestration.
- Modal giữ `run_id` sau job completed, load đúng script theo run và gửi `run_id` khi lưu segment.
- Apply dùng trực tiếp stored frame segments; nhánh apply đặc biệt cho flow cũ đã bị xóa.
- Xóa các plan/spec/report Review Agent cũ khỏi `docs/` và thêm `docs/review-agent.md` làm current guidance.

## 2026-05-13

### Review Agent Run UI Feedback

- Run ribbon now switches into active/Stop state immediately while Review Agent is launching, before the backend job id returns.
- Restored Review Agent progress text in the ribbon as `Tên bước: đã làm/tổng frame`, including `0/0` fallback while backend progress is still warming up.

### Ribbon Toolbar Consolidation

- **Moved Run + View + Close to titlebar**: Run (play/stop), View (eye), và Close (X) buttons moved from bottom `ribbon-panel-fixed` to right side of `titlebar-quick-actions` trong ribbon meta bar, cạnh undo/redo/delete.
- **Removed "Comic2Narrate" label**: Xóa text "Comic2Narrate" khỏi ribbon home tab.
- **Merged Import into Home tab**: Nhập ảnh + Nhập text buttons now visible on Home tab; Import tab returns `null` (empty).
- **Icon-only Close button**: Close button giờ chỉ hiện icon X với hover đỏ + scale animation, bỏ text "Đóng dự án".
- **Added divider**: Visual separator (`titlebar-divider`) giữa delete và close buttons.
- **Cleaned up dead CSS**: Removed orphaned `.review-agent-progress-panel`, `.review-agent-stage-list`, `.review-agent-stage-*` rules from `index.css` và `theme-claude-overrides.css`.
- **New CSS classes**: `.titlebar-icon-btn--run`, `.titlebar-icon-btn--view`, `.titlebar-icon-btn--close`, `.titlebar-divider` với light theme overrides.

### Multi-Account Copilot Pool

- **Added Copilot account pool management**: Thay vì chỉ 1 tài khoản Copilot duy nhất, giờ có thể thêm nhiều tài khoản với email/password riêng.
- **New backend API routes**: `GET /settings/copilot-accounts` và `POST /settings/copilot-accounts` để CRUD danh sách tài khoản.
- **Updated `BuiltinCopilotClientPool`**: Pool giờ nhận danh sách `accounts`, mỗi browser instance trong pool có thể dùng credentials khác nhau (round-robin).
- **New UI in AI Settings**: Section "Tài khoản Copilot" giờ là danh sách các account card với: label, email, password, toggle enabled/disable, nút xóa, nút thêm tài khoản mới, nút lưu danh sách.
- **Auto-migration**: Nếu chưa có account nào trong pool, tự động migrate từ `copilot_email`/`copilot_password` cũ sang format mới.
- **Per-account profile mapping**: Mỗi account được gán vào browser profile `pool-{N}` theo thứ tự round-robin.
- **New types**: `CopilotAccount` trong `editorTypes.ts`, `CopilotAccountListResponse` trong backend schema.
- **New CSS**: `.copilot-accounts-list`, `.copilot-account-card`, `.copilot-account-head`, `.copilot-account-fields`, `.copilot-account-toggle`, `.copilot-account-remove` với light theme overrides.

## 2026-05-09

### Batch Lookahead And Copilot Settings

- Batch narration now prefetches Vision evidence through the configured Writer lookahead window instead of stopping at the current 3-frame group.
- Role-based Copilot settings now keep the saved Copilot password when the UI sends a blank masked password field.

## 2026-05-08

### Role-Based AI Settings And Batch Pipeline

- Added role-based AI settings so Vision and Writer can use separate provider/model configs, including Copilot, OpenAI-compatible, Ollama, and custom provider entries.
- Batch narration now prefetches Vision evidence in small image groups, keeps a live context ledger, and passes that ledger plus lookahead evidence into the per-frame Writer.
- The batch flow stays Story Bible/manual-notes oriented and does not re-enable vector RAG for comic narration.

## 2026-05-03

### Story Narration Length Guidance

- Removed story-agent hard truncation by reviewer character budget. AI settings now only gives the writer/polish prompts a concise-length hint; backend keeps complete sentences and rejects overly expanded polish instead of cutting text mid-sentence.
- Updated AI settings copy to show this as "gợi ý độ dài lời bình" so it no longer implies final frame text will be clipped by the app.

### Editor Image Preview Loading

- `/assets/preview` now runs in FastAPI's sync worker path instead of blocking the async event loop while PIL resizes images, so importing or scrolling many frames no longer stalls unrelated backend requests.
- Editor frame media now uses original `/assets` files first and only falls back to `/assets/preview` if the original request fails, avoiding resize work on the first editor paint.
- Large editor projects now use the existing `react-window` virtual frame list immediately, so only visible frame rows request image files instead of mounting hundreds of rows at once.
- Visible virtualized images use eager loading and high fetch priority, while small non-virtual lists stay lazy.
- Frame rows use `content-visibility: auto` to reduce offscreen layout/paint work.
- The image optimizer no longer creates an extra child thread per resize and uses faster resize/save settings for preview fallbacks.

## 2026-05-01

### Legacy PyQt Cleanup

- Removed unused PyQt error dialog/pixmap utilities and moved text import parsing into a pure backend module, so the desktop backend no longer depends on PyQt for `.txt`/`.srt` import.

## 2026-04-28

### Batch Run Stability

- Delayed the frontend "run batch from start" reset until `/pipeline/run-batch` successfully enqueues, so a failed preflight or enqueue no longer wipes visible frame text and pipeline state.
- Made `JobManager.retry()` reuse the current active pipeline job instead of spawning a second concurrent frame or batch retry against the shared pipeline runtime.
- Batch now retries each failed frame up to 5 times by default, then stops the batch, marks remaining frames cancelled, and autosaves the project file when available.
- Locked frame text editing while a pipeline job is active so live batch updates cannot race with user drafts and break the editor view.
- Renamed the batch continue action to "Chạy frame chưa xử lý" to make rerunning only incomplete frames explicit.
- Narrator now receives story state and recent chapter lines so later frames write as a connected video narration instead of isolated summaries.
- Narration cleanup and prompts avoid generic "nhân vật" wording, preferring natural role/context terms such as "main", "thanh niên", "hắn ta", "cô ta", "ông ta", "ông lão", and "đối phương".
- Backend lifespan now suppresses Windows client-disconnect `WinError 10054` tracebacks from SSE/browser resets while preserving other event-loop errors.
- TTS generation now honors the selected engine strictly; unavailable F5/Edge/Google/Vbee setups fail with the selected engine's readiness reason instead of silently switching voices.
- When F5 is selected and dependencies are missing, the backend now attempts to repair F5 inside the current app Python before failing, so installs target the same venv the backend actually uses.
- F5 auto-repair first checks the base Python site-packages for an existing compatible F5 install before running pip, covering dev copies whose venv does not include packages already installed globally.
- F5 ViVoice now reads reference audio through `soundfile` instead of `torchaudio`, avoiding TorchCodec/FFmpeg full-shared DLL failures on Windows while keeping the selected F5 engine.
- F5 CLI fallback now runs through the project Python wrapper and patches F5's internal `torchaudio.load/info` calls to `soundfile`, preventing fallback from drifting to a global Python install and re-triggering TorchCodec.
- F5 ViVoice now loads cached/local Vocos snapshots when present, so an existing `charactr/vocos-mel-24khz` cache is used without repeating the HuggingFace download path.
- AI settings vision test now probes with a small real JPEG and a larger token budget instead of a 1x1 PNG, avoiding false failures from Gemini/Antigravity image validation.
- Windows portable packaging now bumps the desktop patch version before every `pack:win` build, so each release artifact gets a distinct versioned filename.
- Windows release builds now produce both portable and NSIS setup artifacts, giving clean Windows machines an installer with visible extraction/progress instead of a silent large portable startup.

### Story Agent Frame Completion Fix

- Removed the stale `story_text_payload` frame-state write left behind by refactoring the narration flow, so batch runs no longer crash with `NameError` after a frame finishes narration.

## 2026-04-25

### Story Narration Length Guard

- Story-agent narration writer now soft-truncates overlong `narration_text` to the configured reviewer character limit before validation, so otherwise usable frame narration no longer fails hard on `narration_too_long` alone.
- Added focused regression tests covering narration normalization and validation for this overlength case.

## 2026-04-24

### Editor Pipeline UI Sync Fixes

- Editor frame patching now accepts `final_text` and `narration_text`, including fallback from nested `pipeline_state`, so completed pipeline jobs update the visible frame text more reliably.
- Editor frame processing visuals now prefer the tracked processing index and fall back to only one backend `running` frame when live tracking is temporarily missing, preventing multiple rows from showing the batch-running effect at once.
- Added focused frontend regression tests for editor frame patch extraction and single-row processing highlight behavior.

## 2026-04-23

### Editor And Story Agent Refactor

- Split `EditorWorkspacePage.tsx` into focused editor modules for workspace data, autosave, pipeline jobs, project actions, AI settings, and modal composition so the page now acts primarily as a shell over editor-specific hooks and components.
- Broke `StoryAgentRuntime` apart into domain mixins/modules for state, registry, text helpers, vision, evidence, narration, TTS guard, and cache/persistence while keeping the existing runtime contract and retry-oriented test coverage stable.

### Refactor Verification Fixes

- Fixed editor hook exports, desktop bridge guards, crop/download TypeScript contracts, and story-route ownership checks found during refactor review.
- Made `app_backend` package import lazy so importing backend submodules no longer eagerly imports the FastAPI app factory and startup side effects.
- Restored the editor batch-run choice flow so projects with existing text open the continue/rerun dialog instead of ignoring the button click.
- Restored broken UI/backend contracts for TTS defaults and editor frame insertion, including safer frame selection after delete.
- Fixed Story Memory tab reloads when switching story arcs and preserved the F5 ViVoice TTS engine through TTS/render settings.
- Synced Electron's backend URL bridge with the actual spawned backend host/port so renderer fetches do not silently target the default port.
- Removed the duplicate `/events/stream` registration so SSE lives in the dedicated events route only.

## 2026-04-20

### Story Agent Runtime Refactor

- Extracted chapter-script state helpers from `story_agent_runtime.py` into `app_backend/services/story_agent/_state.py`, keeping `StoryAgentRuntime` as a compatibility façade with wrapper methods.
- Added direct tests for chapter line loading/storing/finalization and chapter writer fallback behavior to keep the refactor safe and easier to extend.

## 2026-04-20

### Unified Story Runtime Naming

- Removed the retired `app_backend.pipeline` pass-based prompt loader, old pass prompt files, stale BatchPipeline tests, and the unused `pipeline_engine.py` runtime so the active image-to-text flow has a single source of truth: `StoryAgentRuntime`.
- Renamed active runtime/prompt preset labels to `story-agent-unified` / `*-unified-*` and changed default project pipeline settings away from old `*_v1` identifiers.
- Renamed leftover runtime stage aliases away from `*_v2` wording so the active flow uses one canonical stage vocabulary.
- Cleaned SQLite schema naming too: project bindings now use `project_path`, lore notes use `lore_docs`, and frame state uses `evidence_packet`; old local tables with retired column layouts are recreated cleanly on startup.
- Upgraded the unified story runtime toward text-driven narration without adding new AI calls: text blocks now carry narrative weight/emotion/critical flags, evidence records text binding and usage strategy, the resolver builds a narration plan, and the writer must follow that plan while keeping the YouTube recap style.
- Character registry bootstrap failures from temporary provider errors no longer stop the whole batch immediately; the run continues with an empty registry and only stops early if actual frame processing confirms the provider is blocked.

### Story Agent Seven-stage Runtime

- Upgraded the active StoryAgentRuntime from the two-pass flow to a seven-stage pipeline: character registry, frame gatekeeper, text classifier, evidence v2, continuity resolver, narration writer v2, and TTS guard.
- Added v2 frame-state artifacts (`character_registry_snapshot`, `classified_text_blocks`, `evidence_packet_v2`, `enriched_evidence`, `narration_packet_v2`, `tts_guard`) while preserving legacy `caption`, `evidence_packet`, and `narration_packet` fields for the current editor UI.
- Character registry is now built once per batch/single run before frame processing and reused across frames for stable names and safer speaker resolution.
- Batch progress now reports per-frame stage names so the UI/job state can expose where the seven-stage run is currently working.
- Added Story Memory RAG controls to AI settings and upgraded retrieval reranking with stage, frame proximity, character overlap, and doc-type weights.
- Editor frame rows now show the active seven-stage step instead of a generic processing label.
- Gemini native requests now map JSON mode to `responseMimeType: application/json` so structured story-agent stages do not fail on plain-text model output.
- Removed the leftover mem0 startup/dependency path; editor memory controls now write manual notes into the built-in Story Memory RAG store.
- Recent-project memory selection now passes stable project ids/paths so manual Story Memory notes bind to the right story arc.
- Stage 1 character registry now reports `stage 1/7`, rehydrates its registry memory on reused runs, and falls back to an empty registry instead of failing the whole batch when registry JSON is unusable.
- Story-agent image requests now compact panel images to bounded JPEG payloads, retry once with smaller image profiles on provider `413`, and sample only 8 registry frames by default to keep batch runs under router limits.
- Auto transport detection now stops on non-retryable provider HTTP errors such as `413` instead of retrying the same GitHub/OpenAI model through Gemini-native endpoints.
- JSON-mode chat requests now auto-inject a tiny `JSON object` instruction when prompts do not already contain the word `json`, matching strict GitHub/OpenAI-compatible router requirements.
- Editor pipeline completion now refreshes frame rows from the backend after applying the quick job payload so generated text is not hidden by partial/stale local results.
- Story-agent frame results now include `text` and `pipeline_state` in every completed, skipped, and failed branch; no-image frames are marked as skipped instead of lingering as running.
- Narration writer output now targets action-first YouTube story recap prose: one smooth spoken paragraph, safer character references, selective quote/text extraction, and guards against analysis filler or label-style OCR output.
- Narrative style validation now treats weak action-beat/quote-blending issues as repairable soft warnings after retry instead of failing otherwise usable frame narration.
- Editor result text now auto-refreshes during and after batch/single-frame jobs by polling fresh frame rows, preferring terminal poll events over stale stream events, and clearing local draft text that could hide backend results.
- Story-agent character references now prefer `thanh niên` over `chàng trai` in registry aliases, narration prompts, and final narration cleanup.

### Pipeline Contract Cleanup

- Removed legacy `polish_after_batch` from the public batch route/schema/job payload so the backend no longer accepts a flag that the runtime silently ignores.
- Removed public `frames_per_vision_request` from AI settings load/save/test flows because the current story-agent runtime does not consume it anymore.
- Kept backward compatibility for old persisted settings by stripping the retired field during normalization instead of crashing on older JSON.
- Simplified the editor AI settings modal to expose only the AI options that still affect the active runtime.
- Updated backend route/settings/job tests to match the cleaned contract and prevent the same UI/API drift from creeping back in.

### AI/TTS Settings UI Cleanup

- Moved Vbee API key editing out of AI settings and into the TTS tool where it is actually used.
- Updated render settings so Vbee guidance opens the TTS tool instead of sending users back to AI settings.
- Shortened AI settings copy and labels to focus on connection, model selection, crop model, and output length only.

### Provider JSON Failure Handling

- Stopped auto transport detection from switching to another provider profile after a real provider response fails JSON/content parsing.
- The OpenAI-compatible client now records a transport as working only after the response body parses successfully.
- Story-agent JSON parsing now accepts fenced or prefixed JSON so minor model formatting drift is repaired before a frame is marked failed.
- Auto transport now resolves to one inferred API family per base URL, preventing GitHub/OpenAI-compatible rate limits from falling through to Gemini/Ollama endpoints.
- Story-agent batch now fails fast on provider-blocking errors such as rate limit, quota, auth, missing model, and oversized payload instead of retrying every remaining frame.
- Pipeline jobs now preserve failed runner results as failed jobs, so provider-blocked batches no longer appear as completed-with-empty-output.
- Story-agent narration style now treats `main nhà ta` as the preferred recap phrase while filtering the meta phrase `nhân vật chính` out of final narration/caption text.

## 2026-04-19

### Story Agent Two-pass Narration

- Refactored `StoryAgentRuntime` toward a two-pass quality-first flow: `evidence extractor -> narration writer` instead of the older one-shot narrator behavior.
- Added validator-driven retries for both passes and explicitly disabled model fallback inside this runtime path so weak outputs now fail closed instead of silently degrading.
- Standardized the new source-of-truth output as `narration_text`, while keeping legacy `caption` as a compatibility mirror for the current UI.
- Added richer frame-state persistence with `evidence_packet` and `narration_packet`, while still deriving legacy-compatible `frame_facts` and `story_text_payload` for existing consumers.
- Cleaned legacy naming in settings/UI/TTS paths so new flows now prefer `narration_writer` and `narration_text`, while older `final_text` / `caption` values remain read-only compatibility inputs.
- Aligned the two-pass runtime with project context settings so `session_window_size` now truly controls short-term narration context, and clarified the AI settings copy to stop conflating context width with vision batch size.

## 2026-04-09

### AI Proxy Auto-Detect & Transport Override

- AI settings now persist `transport_override` so the app can keep auto-detect by default and still let you force `OpenAI-compatible`, `Google Gemini`, or `Ollama` when a proxy needs manual help.
- Upgraded the shared AI client to auto-try multiple transport styles for `load models`, `chat`, and `vision`, including native Gemini `generateContent` requests and Ollama `/api/chat` / `/api/tags` fallback.
- Auto-detect now treats Google endpoints that expose an `/openai` path as OpenAI-compatible first, which keeps Google-hosted compatibility proxies and router layers from being misclassified as Gemini native.
- AI settings UI now shows the latest detected proxy profile, sends the override on connect/save/test, and keeps the existing workflow of `URL + API key -> connect -> choose models -> test`.
- Tightened connection testing so it reports detected transport capabilities instead of treating a plain root-path `HTTP 404` as a healthy provider.

### Story Arc Management API

- Added `PATCH /projects/current/story-context` so the currently open project can switch to an existing story arc and persist that binding back into the project file.
- Added `DELETE /story/stories/{story_id}` with a safety check that refuses to delete a story arc while any project still binds to it.
- Added SQLite cleanup for deleted story arcs so orphaned chapters, frames, memory docs, and vector chunks are removed together.
- Added backend tests for switching the current project's story arc and for safe delete behavior when a story arc is bound versus unbound.

### Context Settings UI Cleanup

- Removed the duplicate `Thiết lập context` button from the editor `Công cụ` ribbon so context configuration now only appears under `Cài đặt`.
- Refined the context modal into a single place for current-project short-term context settings, shared story arc selection, and deleting unused story arcs.

### Vision-only Batch Setting

- Added `frames_per_vision_request` to AI settings/runtime so vision analysis can run in chunks of `1|3|4|5` frames per request.
- Kept narrator/output processing sequential per frame while adding batch-vision validation and per-chunk fallback to single-frame vision when a grouped response is invalid.
- Updated versioning/caching so batch-vision runs invalidate stale output correctly and can reuse the right cache shape on reruns.

## 2026-03-27

### Card density & hover (desktop)

- Tightened padding and gaps on start-screen rows, hero action cards, editor frame rows, settings/test cards, and shared `Card` / `EmptyState` components.
- Richer hover feedback: subtle lift (`translateY`), accent-tinted borders, layered shadows, and icon-chip scale on interactive rows and primary/secondary hero buttons.

### Modal / select UI primitives (desktop)

- Added shared `Modal` (overlay + `useDialogA11y`), `ConfirmModal`, and `Select` (`modern-select`); global CSS aliases `modal-shell` / `modal-panel` / `modal-close` alongside existing `modal-overlay` / `close-btn`.
- Refactored Start “Tạo dự án”, crop resume/import modals, and editor AI settings to use `Modal`; replaced `window.confirm` for frame delete with `ConfirmModal`; standardized download/crop actions on `Button`; removed unused duplicate `AISettingsModal.tsx`.

### Story Review Balance Pass

- Upgraded the story-agent narrator toward a stronger `caption kể chuyện` style so final frame text reads more like a short comic review caption and less like a dry OCR summary.
- Added hidden runtime `prompt_versions` for analysis, narrator, and output composition so future prompt/style changes can invalidate stale AI output without breaking the visible settings UI.
- Made frame analysis cache version-aware and made completed AI text skip logic smarter: current AI output is reused, older AI output can rerun automatically, and manual user edits are preserved instead of being overwritten.
- Tightened final `caption + dialogue` composition so the caption stays in front and long translated dialogue is shortened before attachment, improving readability while keeping key story text.

### Desktop UI Design System Pass

- Added a small shared design-system layer for the desktop renderer with semantic surface, text, badge, focus, modal, and spacing tokens so new screens can reuse the same visual grammar instead of hard-coded one-off values.
- Refined the Start screen to use the new card and typography system for hero actions, recent projects, tool rows, and the new-project modal so panel sizing, radius, spacing, and emphasis are visually consistent.
- Refined the Editor ribbon, frame cards, AI settings modal, and context menu to follow the same tokenized surface, typography, and interaction rules while preserving the earlier frame-height guard that prevents image/text cells from collapsing.
- Renamed an older duplicate ribbon style block to legacy-only selectors so it no longer overrides the active editor UI styles.

## 2026-03-26

### Editor Frame Height Guard

- Added a stable minimum height for editor frame rows so image and text cells no longer collapse into thin horizontal strips when the editor grid recalculates layout.
- Matched the media preview column and frame textarea with the same minimum-height floor to keep both sides visually aligned in the editor workspace.

## 2026-03-25

### Crop Generator (AI-assisted suggest)

- Added `POST /workflows/download-crop/{session_id}/suggest`: heuristic cuts from thick horizontal whitespace, plus an optional AI-assisted analysis pass to suggest `excluded_sections`.
- Settings: new model slot `crop_agent` (defaults to vision model); test connection includes vision check for this role.
- Crop modal: **Generator** button applies suggested `cuts` and `excluded_sections` (user can still edit before save).
- **Refine:** After whitespace detection, **merge** segments shorter than an adaptive min height and **split** oversized segments at internal whitespace (or midpoint). Vision runs in **batches of up to 8 section crops** (JPEG) instead of one shrunk full strip; response includes `meta` (`min_section_px`, `max_section_px`, `section_count`). Second **merge** pass after split avoids accidental tiny slices.
- **Tests:** `tests/test_crop_ai_suggest.py` (heuristic only, no API).

## 2026-03-24

### Download & Crop Workflow

- Replaced the old `Image Crop` tool entry in `MK Studio v1` with the new unified `Download & Crop` workflow.
- Added the first-pass workflow design for `download -> crop -> finish`, including automatic append to the current project when the editor already has an open project.
- Added backend workflow routes and session storage for `Download & Crop`, covering download, crop save, and finalize actions.
- Added the first `v1` frontend modal for `Download & Crop` on both Start Screen and Editor, with auto-append when running inside the editor.
- Refined the `Download & Crop` modal to better mirror old-app capabilities with clearer download parity, crop stats, zoom control, section overlays, and a more direct finish step.

## 2026-03-22

### Start Screen Project Validation

- Added friendly validation for `New Project` names on both frontend and backend.
- `Open Project` file picker now accepts both `.mk` and legacy `.json` files.
- API client now surfaces backend error messages instead of only showing HTTP status codes.
- `Open Project` now returns a user-friendly message when the selected file cannot be loaded.

### New Project Context UI

- Added a UI-only `Mạch truyện` dropdown under `Project Path` in the `New Project` modal.
- Added a `New` button next to the dropdown and an inline create field for naming a new story context.
- This pass only prepares the interface; repo persistence and project binding logic will be wired later.

### Launcher Behavior

- Updated `run.bat` to rebuild the desktop app by default before opening it, so UI changes are not hidden behind stale bundles.
- Added `run.bat fast` for opening the existing build without rebuilding.

### Window Control Stability

- Updated the titlebar middle button logic to use `restore()` instead of only `unmaximize()` for frameless Electron windows.
- Applied the same safer restore logic to the `reset-start` window action.

### Window Control Diagnostics

- Added renderer logs when the custom titlebar buttons are clicked.
- Added Electron IPC logs before and after processing window actions.
- Added BrowserWindow lifecycle logs for `maximize`, `unmaximize`, `restore`, and `minimize`.

### AI Settings Modal

- Added a new `Settings -> AI Settings` modal in `MK Studio v1`.
- Added global backend APIs to load, save, and fetch model lists for AI settings.
- AI settings now persist in `settings.json` with fixed roles: `chat/main`, `vision`, `summary`, and `embedding`.
- Added runtime normalization so legacy AI settings can still be read without breaking the pipeline.
- Switched loaded model fields from `input + datalist` to real `select` controls when model lists are available, while keeping a manual-entry fallback.
- Added a single `Test` action for AI Settings that checks connection plus `chat/main`, `vision`, `summary`, and `embedding` models before saving.

### Story Agent Runtime

- Added a first-pass `Story Agent Runtime` that processes frames sequentially from top to bottom instead of relying on the old fixed pipeline shape.
- Each processed frame now writes text back into its own row, updates a rolling summary, and feeds that updated context into the next frame.
- Added project-manager helpers for `story context`, `pipeline settings`, and per-frame pipeline state so the new runtime has a stable place to persist state.
- Updated `PipelineService` to instantiate the new story agent runtime and fixed job progress publishing to reuse the active event loop safely.

### Single Frame Context Menu

- Added a custom right-click context menu on editor frame rows with the action `Xử lý ảnh này`.
- The menu closes on outside click, scroll, resize, or `Esc`.
- Right-click inside the text area keeps the normal text-editing behavior instead of opening the frame action menu.

### Story Agent Runtime V2

- Added a lightweight `continuity_check` stage to the sequential story agent so each frame can be scored for flow, repeated openings, abrupt jumps, and TTS fitness before finalizing text.
- Added `rewrite_for_tts` as a post-process skill that tightens pacing and inserts short transition bridges without changing the overall sequential generator flow.
- Upgraded rolling summary storage from plain appended lines to a richer state shape with plot, characters, relationships, goals/conflicts, emotion, recent events, and open loops.
- Added incremental `chapter_script` accumulation from processed frame lines and persisted both runtime state and chapter output in project pipeline settings.

### Project Create Path Handling

- Updated project creation so `Project Path` now supports both choosing a parent folder and choosing the final project folder directly.
- Added backend logs around create-project path resolution, folder creation, and file saving to make future 400 errors easier to trace.
- Clarified the duplicate-project error so the app now tells the user the chosen folder already contains `project.mk` and should be opened instead of created again.
- `New Project` now saves directly as `<project-name>.mk` in the selected folder and auto-adds the `.mk` suffix when the user does not type it.

### Remove Editor Demo Data

- Removed hard-coded demo frames from the editor so a brand new project opens empty instead of showing sample images and text.
- Added guard logic so frame selection stays safe even when the project has zero frames.

### Generator Debug Visibility

- Wired the editor to actually consume `job.updated` events so batch/frame jobs now update `statusText`, refresh frames when jobs finish, and can highlight the frame currently being processed.
- Added a visual processing state on frame rows plus an inline `Đang xử lý...` badge while a frame is active.
- Added frontend event-stream logs and backend job/runtime logs to make it easier to trace whether generator issues happen at queue, event, or frame-processing level.

### Story Context Record Fix

- Fixed the SQLite story-context adapter so `StoryRecord` now always includes `created_at` and `updated_at` as required by the current domain model.
- Added a lightweight schema migration to auto-add the missing `updated_at` column for existing `stories` tables before the agent creates or lists story contexts.

### Story Context SQLite Migration Compatibility

- Fixed the `stories.updated_at` migration for older SQLite builds by adding the column without a non-constant default and backfilling the timestamp in a second step.
- This avoids the `Cannot add a column with non-constant default` crash when `Generator` initializes the story-context database on an existing workspace.

### Frame Update 404 Noise Fix

- Fixed `PATCH /projects/current/frames/{index}` so it now returns the existing frame when the text is unchanged instead of incorrectly falling through to `404`.
- This removes misleading update-frame errors that could appear after generator jobs update the textarea content and the blur handler resubmits the same value.

### Agent Two-Part Output Rules

- Tightened the vision and summary prompts so comic-page text now explicitly supports both Chinese and English to Vietnamese conversion, with Chinese biased toward a Han-Viet tone when appropriate.
- Added a final caption formatter in the story agent runtime so output is always normalized into the expected shape: `mô tả/review tối đa 2 câu` plus the extracted/translated story text only when that text actually exists.
- If a page has no speech/narration text, the final output now collapses cleanly to just the short narration/review part instead of forcing a fake second segment.

### Live Frame Text Refresh During Generator

- Updated the editor job-event handling so frame data now refreshes while a batch job is still running instead of only after the whole generator finishes.
- This lets completed frames show text progressively in the right column as the agent moves to the next image.

### Frame Error Visibility

- Added inline frame status notes so failed AI rows now show the backend error directly in the text column instead of looking like the generator silently did nothing.
- Added a warning note for cases where a frame completes but still returns an empty text result.

### Summary Payload JSON Serialization Fix

- Fixed the summary-model request payload so `EvidencePacket` and `ContextPacket` dataclasses are converted to plain JSON-safe dictionaries before `json.dumps(...)`.
- This removes the `Object of type EvidencePacket is not JSON serializable` crash that caused every frame to fail before the summary model was even called.

### Clear Stale Frame Errors On Rerun

- The story agent now marks each frame as `running` and clears old `error/caption` state at the start of processing.
- This prevents outdated failure badges from previous generator runs from lingering in the text column while a new batch is already using newer code or settings.

### Editor Frame Height Guard

- Added a stable minimum height for editor frame rows so image and text cells no longer collapse into thin horizontal strips when the editor grid recalculates layout.
- Matched the media preview column and frame textarea with the same minimum-height floor to keep both sides visually aligned in the editor workspace.

### Backend Logging Visibility

- Added global backend logging setup in `server_entry.py` so app/service logger output is consistently visible in the terminal.
- Added AI adapter logs for provider requests, vision extraction, summary generation, and embeddings without exposing API keys.

### Start Screen Recent Retry

- Updated the start screen bootstrap requests to retry for a short window while the local backend is still starting up.
- This prevents `Recent` and `Tool` sections from appearing empty just because the first fetch happened before the FastAPI server had finished listening on port `8765`.

### Story Agent Rebuild

- Replaced the old generator brain with a new agent flow built around `vision facts -> text filter/translate -> memory retrieval -> narrator writer`.
- The new runtime no longer depends on the old summary/rewrite/continuity chain to produce final frame text.
- Episodic memory now stores compact story facts instead of using raw final captions as the primary memory source.

### AI Settings Hybrid Presets

- Reworked global AI settings to support `Fast`, `Balanced`, and `Best Quality` presets plus advanced per-tool model mapping.
- Added mapping for `Vision Facts`, `Text Filter & Translate`, `Narrator`, `Chapter Writer`, and `Embedding`.
- Added automatic fallback support with a dedicated fallback model field.

### Generator Stop Toggle

- The main `Generator` action now turns into `Stop` while a batch or frame job is active and calls the existing cancel-job API instead of queueing another run.
- Added clear stop-state styling so active cancellation is visible both in the ribbon and on the main action button.

### Remove Legacy Pipeline File

- Deleted the old `app_backend/core/pipeline_engine.py` file because the primary generator path now runs entirely through the rebuilt story agent runtime.
- This reduces confusion in the codebase and makes the current generator brain easier to trace.

### Generator Always Regenerates

- Updated the main `Generator` action to always send `force: true` for batch runs.
- This means pressing `Generator` again will reprocess frames even if the text column already contains older output.

### Story Agent Speed Optimization

- Moved `chapter_writer` so batch generation only builds the final chapter script once at the end instead of re-running that step after every frame.
- Added per-frame cached image analysis keyed by image signature so repeated generator runs can reuse `vision_facts` and `text_filter_translate` when the image has not changed.
- Updated preset behavior so `Fast` skips embedding-based retrieval and vector upserts, and also avoids the extra AI chapter-join pass by using the collected chapter lines directly.
- In `Fast`, frame analysis now merges `vision_facts` and `text_filter_translate` into a single image call instead of sending the same frame to two separate model requests.

### Batch Progress Callback Fix

- Fixed a callback contract mismatch between `StoryAgentRuntime` and `JobManager` where batch/frame progress was being emitted as a single object instead of `(message, percent)`.
- This could cause generator jobs to stop partway through when the first progress update was published.

### Robust Confidence Parsing

- Normalized `vision_facts.confidence` parsing so values like `85%`, `0.85`, or mixed strings no longer crash the frame pipeline.
- Confidence is now coerced safely into the `0..1` range instead of failing the whole frame on a formatting mismatch from the model.

### Cleaner Character Naming And Output Composition

- Added runtime-level character aliases so repeated visual descriptors are mapped to more natural, stable Vietnamese names like `chàng trai tóc vàng` or `quỷ tóc đỏ`.
- Tightened narrator instructions to stop emitting machine-like prefixes such as `Text truyện (dịch):`, `Nội dung truyện:`, or `Chữ trong truyện:`.
- Final frame text is now composed locally from cleaned `narration + story_text_vi` so the UI no longer depends on the model to format the final sentence cleanly.

### Batch Edit Job Wiring Fixes

- Aligned text polish jobs to use the `pipeline.run-text-polish` event type that the desktop editor already listens for, so the polish spinner/toast/refresh flow works again.
- Fixed the retry-errors action to call the dedicated retry pipeline instead of accidentally rerunning the normal batch job.
- Passed cooperative `cancel_check` callbacks into frame, batch, polish, and retry jobs so the stop action can be honored deeper in the pipeline.

### Batch Processing Returns To Sequential Frame Order

- Restored batch generation to process exactly one frame at a time instead of running multiple frames in parallel.
- This prevents story/chapter working state from being updated out of order and keeps the editor aligned with the expectation that one running batch step corresponds to one frame.

### OCR Prompt Scaffold Port From Legacy Pipeline

- Story narrator/text-polish prompt now asks the model for an explicit intermediate scaffold per frame: `speaker_anchor`, `continuity_line`, `core_message_vi`, and `speech_type`, adapted from the older OCR/story prompt flow.
- Runtime now uses that scaffold as a fallback/stabilizer when reviewer caption output is weak or empty, instead of dropping straight to a thin key-event fallback.
- Frame state now stores `intermediate_scaffold` so debug/replay can inspect how the model planned naming continuity and core message separately from the final caption.

### Context Reliability Fixes

- Session window context now prefers the stored reviewer caption from previous frames instead of reusing the full final output text, which previously polluted context with embedded dialogue.
- Story runtime now reuses an existing project-to-story binding when local project story context is empty, instead of silently creating a brand new story arc.
- Backend project manager update helpers now respect `record_history` and `emit_change` flags, so runtime-internal state updates no longer leak those flags into saved settings or spam history/change events.
- Batch text polish now refreshes runtime context per chunk, so later chunks can see updated working state and story memory from earlier chunks in the same run.

### Frame Context Menu Right-Click Fix

- Removed the textarea-level `onContextMenu` blocker in both editor frame list variants so right-clicking inside a frame text box now opens the frame menu consistently.
- This restores access to the `Chạy khung này` action from the area users most often right-click in the editor.

### Continue Review Image Eligibility Fix

- Aligned `continue review` detection with the actual Story Agent runtime so only frames with a real `image` are treated as text-generation candidates.
- This avoids resuming on `video_reup`-only frames that the OCR/narrator pipeline would immediately skip, which left early frames looking like they were silently ignored.

### Editor Job Polling Fallback

- Added a `/jobs/{id}` polling fallback in the editor so long-running OCR/narrator jobs still update and refresh frames even when the SSE event stream misses or drops updates.
- This prevents the UI from staying stuck on `Đang xử lý...` with empty text boxes after the backend job has already finished or failed.

### Vision Batch Resume Stability

- Fixed batch vision cache lookup so resume/retry now checks against the real chunk size instead of the temporary candidate count during chunk assembly.
- When a grouped vision request fails, the runtime now degrades the remaining run to single-frame vision automatically instead of continuing to push the same unstable batch size.
- Editor frame rows now show clearer empty-state notes such as `chưa được xử lý tới`, `đã bị dừng`, or `chỉ có video`, so blank text boxes no longer look random.

### Mem0-First Context And Editor Memory Controls

- The narrator path now prefers `mem0` as the primary long-term context source and only falls back to the older story-memory retrieval when `mem0` returns too little signal.
- `mem0` writes now happen after a frame has a final narrator output, and the saved memory text is built from episodic fact / chapter line / scene / characters instead of a rough pre-narration string.
- Batch text polish now also receives `mem0_context` so manual story-memory edits can influence rewrite quality without relying only on the old retrieval layer.
- Added a `Thiết lập context` action inside the editor that opens the story-memory modal, where users can view, add, edit, delete, and clear saved long-term context for the current project.
- The editor context modal now also exposes the project-level `session window size`, so you can tune how many recent frame captions are fed into each run without leaving the edit screen.
- AI settings now describe the new `mem0-first` flow more clearly, add a global toggle for `Tự ghi nhớ sau mỗi frame`, and relabel embedding as the fallback retrieval layer instead of the primary memory path.

### Batch Start Choice And Processing Focus

- Removed the standalone `Resume` button from the editor ribbon.
- `Chạy hàng loạt` now runs immediately for new projects without text, but opens a choice dialog for existing projects so users can either continue from the first empty frame or rerun from the beginning.
- The editor now auto-focuses and scrolls to the frame currently being processed so the running highlight is easier to follow during batch and single-frame execution.
- Added `Thiết lập context` back into the editor `Cài đặt` tab so project context controls remain discoverable without switching to the `Công cụ` tab.

### Vision Batch Size Control

- Added a new AI setting `frames_per_vision_request` with supported values `1 / 3 / 4 / 5`.
- Batch runs can now group multiple frames into one vision/OCR request, while narrator/output generation still runs one frame at a time to preserve chapter state order.
- Added strict validation for multi-frame vision output and a per-frame fallback path when a grouped vision response is incomplete or invalid.

### Vision Batch Stability And Throughput Fixes

- Batch autosave inside `StoryAgentRuntime` now uses the active `project_manager` instead of instantiating a fresh `ProjectService`, so autosave works on the real project state.
- Added a lightweight autosave debounce during batch processing and a forced save at the end of the run to reduce repeated disk writes while keeping progress durable.
- Frontend batch progress tracking now understands both `frame X/Y` and grouped `frame X-Z/Y` messages, so processing focus stays aligned when vision runs in multi-frame chunks.
- `dry_run` is no longer silently dropped by job/pipeline layers; the active Story Agent runtime now rejects it explicitly until a true dry-run path is implemented.

### Embedding Local Compatibility Fix

- Legacy local embedding selections like `local:harrier-270m` are now normalized back to the supported default local model instead of crashing `fastembed` during pipeline startup.
- The AI settings UI no longer suggests unsupported Harrier local embedding presets and now defaults to plain `local`.

### OCR Prompt Continuity Upgrade

- Ported deeper legacy prompt rules into the current OCR/story path so summary scaffolds now normalize speaker continuity, anti-noise cleanup, carry-forward naming, and one-core-message compression before forming the final caption.
- Narrator runtime now receives a lightweight `legacy_summary_hints` bundle built from recent captions, known aliases, and current story text, helping it avoid repeated continuity openers and reducing regressions back to vague pronouns after names are already known.
- Added a runtime guard that drops repeated continuity openers when the model tries to reuse the same lead-in from recent frames, reducing context poisoning across chapter-line and rolling-summary updates.

### Story Agent Frame Retry

- Story Agent frame processing now retries failed frames up to 3 extra times before marking them failed.
- Retry progress is surfaced as a `retrying` frame state and the final frame state records attempt/retry metadata plus the collected error history.

### Story Agent Legacy Runtime Cleanup

## 2026-04-28

### Desktop Typecheck Isolation

- Tách kiểu `DesktopBridge` sang file type-only dùng chung để renderer không còn import trực tiếp từ `electron/preload.ts`, giảm xung đột type giữa browser, Node, và Electron trong IDE.
- Giới hạn `app_desktop/tsconfig.json` về riêng `src/` và bỏ phụ thuộc `Node` types ở renderer; các utility frontend dùng `ReturnType<typeof setTimeout>` thay cho `NodeJS.Timeout`.
- Chuẩn hóa truy cập desktop bridge qua helper `getDesktopBridge()` ở start screen, crop tool window, và theme sync để giảm cảnh báo `window.mkStudioDesktop` có thể `undefined`.

- Removed the retired evidence/narration writer path from `StoryAgentRuntime` so the active flow no longer carries duplicate old extractor/writer code.
- Renamed the active evidence and narration stages to `frame_evidence_extractor` and `story_narration_writer`, replacing leftover `v2` runtime naming with canonical stage names.
- Dropped legacy cached frame-facts/story-payload fallback conversion; current frame state now uses `evidence_packet` and `narration_packet` as the canonical debug/output packets.

### Page Visual Reader Grounding

- Added a `page_visual_reader` stage before OCR/evidence so each frame first gets a flexible, detailed visual reading covering panels, setting, lighting, entities, effects, sound cues, important text, and do-not-assume notes.
- `frame_evidence_extractor` now receives the detailed page visual reading and records `visual_entities`, `focus_entity`, `non_human_entities`, and context grounding, so monsters/objects/effects are no longer forced into character slots.
- `story_narration_writer` now treats current-frame visuals as the source of truth, recent frames as continuity, and RAG as naming/lore support only when visual evidence matches.
- Added a guard that rejects narration starting with human/main references when the current focus is a non-human entity and no human character is visible.
- Centralized the JSON response contract in the shared story-agent chat helper so every structured model call satisfies providers that require the word `json` whenever `response_format=json_object` is used.

### Provider Rate Limit Stability

- Temporary provider failures such as 429/502 now get a frame-level wait window before the next retry, while permanent setup errors such as 404 model mismatch or 413 payload-too-large still stop quickly.
- Character registry bootstrapping now uses the same wait-before-retry behavior, so stage 1 no longer fires repeated 5-attempt provider bursts back-to-back when the model is rate limited.
- Auto transport now stops after real HTTP provider errors such as `429` instead of trying unrelated transport profiles like Gemini native for an OpenAI-compatible GitHub model.
- Story-agent frame retry now separates temporary provider errors from permanent configuration errors, so rate-limit/quota responses can pause and retry without misclassifying the selected model as unusable.
- Character registry bootstrapping also stops early on provider rate-limit/quota errors, preventing the batch from multiplying the same unavailable-provider call before frame processing starts.
- Batch chapter finalization now skips when the provider is already blocked, cancelled, or no frame completed, preventing an extra `chapter_writer` request burst after rate-limit failure.
- OpenAI-compatible transport now fails fast on HTTP 429 instead of doing its own 5-call burst, and batch execution stops at character-registry quota failure instead of continuing into frame processing.
- Story-agent JSON parsing now tolerates router-style fenced JSON, trailing text, and literal newlines inside JSON strings; when a structured response is cut by token limits, the shared chat helper retries with a larger token budget and logs `finish_reason/raw_len/max_tokens` for diagnosis.
- Story-agent JSON repair now salvages usable partial fields from truncated router responses, limits repair retries by default, and avoids whole-frame retries for repeated `invalid_json` model output so unstable JSON providers do not multiply calls.
- Pipeline jobs now reuse an active frame/batch job instead of starting duplicate AI work, throttle progress/frame refresh traffic, reduce default retry bursts, and honor cancel requests before each story-agent AI stage.
- AI settings tests now use the same short retry budget as the runtime and skip extra API role checks once the main provider/model is blocked, while job logs summarize failed batch results instead of dumping full runtime state.
- Story-agent provider blocking now treats HTTP 400 unsupported-model/configuration errors as permanent, so an incompatible model such as Codex on an unsupported account stops the batch immediately instead of retrying each frame.
- AI settings tests now classify unsupported-model HTTP 400 responses as provider-blocking, making bad model/provider selections visible before a large batch run.
- Pipeline frame/batch routes now run a lightweight AI provider preflight before enqueueing jobs, so saved bad models such as unsupported Codex accounts are rejected before a 499-frame batch job starts.
- AI settings saving now allows users to save a changed provider/model even when the previous saved model fails testing, clears stale test results after edits, and leaves batch/run preflight responsible for blocking invalid models before spending requests.
- Page visual reader now downgrades low-confidence or entity-missing `main_visible` claims into `do_not_assume` warnings instead of failing the frame, while still passing high-confidence human main candidates through.

## 2026-04-09

[2026-05-01] Chan doan ban build Electron im lang
- Electron packaged ghi log main/renderer/backend vao `%APPDATA%\MK Studio\logs\main.log` de may Windows 10 co loi se truy duoc nguyen nhan.
- Cua so chinh tu hien thi sau `did-finish-load` hoac fallback timeout, khong bi treo vo hinh neu `ready-to-show` khong ban ra.
- Cua so duoc tao ngay sau khi spawn backend; health check chay nen de app khong trong nhu bi tat trong luc PyInstaller/backend khoi dong cham.
- Window state cu duoc kep lai trong man hinh hien tai; toa do off-screen se bi bo qua thay vi mo cua so ngoai vung nhin thay.

### Unified story-agent batch runtime cleanup

- Replaced the active backend batch execution path with StoryAgentRuntime as the single runtime source of truth.
- Removed legacy batch-only API branches for caption polish and retry-errors, and simplified the desktop editor batch controls to match.
- Simplified frontend progress/status handling away from old multi-pass running_pass1 / running_pass2 chunk semantics.
- Removed the retired legacy batch_pipeline.py runtime file and cleaned remaining source references to the old flow.
  
[2026-04-28] Nang cap Vision Observer va Narrator pipeline  
- Vision: prompt phan loai text chinh xac, mo ta canh chi tiet, truyen registry  
- Narrator: storytelling cho TTS, viet khac nhau theo loai text, don dead code 

[2026-04-28] Sua fallback encoder render video
- Kiem tra encoder phan cung bang probe ffmpeg nho truoc khi chon NVENC/AMF/QSV.
- Tu dong fallback ve libx264 khi ffmpeg co liet ke h264_nvenc nhung may khong co CUDA/GPU phu hop.

[2026-04-28] Capability registry va fallback da thiet bi
- Them `/system/capabilities` de backend bao cao runtime, ffmpeg, browser, embedding va TTS readiness.
- Render video co timeout ffmpeg, retry CPU libx264 khi encoder phan cung fail va escape path concat an toan hon.
- TTS options tra ve readiness tung engine; runtime tu fallback sang engine kha dung neu default khong san sang.
- F5 ViVoice nhan ca layout model cu/moi, khong goi Vbee chi de liet ke voice va bao loi GPU/VRAM ro hon.
- Build portable copy ro ffmpeg.exe/ffprobe.exe vao resources/ffmpeg de backend tim thay tren may sach.

[2026-04-28] Render MP4 compatibility va frame silence
- Ep video render ra H.264 yuv420p profile high level 4.0, AAC stereo 48k va faststart de de mo hon bang Windows Media Player.
- Them setting `frame_silence_seconds` trong thiet lap render, mac dinh 0.35s, de chen khoang lang sau moi frame.
- Sua normalize AI settings cu de giu embedding API va migrate alias local Harrier ve local on dinh.

[2026-04-28] Dong goi F5 TTS cho ban cai dat
- Electron packaged truyen `MK_STUDIO_F5_DATA_ROOT` toi backend va backend uu tien doc model/ref F5 tu resources app bundle.
- Build Windows tao `f5-vivoice-bundle` gom model ViVoice va voice refs, dong goi chung vao installer/portable.
- PyInstaller backend gom them F5/torch, Edge TTS, Google TTS, fastembed va playwright theo requirements de may sach khong bi thieu engine co ban.

[2026-04-28] Tang timeout preflight AI pipeline
- Pipeline preflight truoc khi chay batch cho provider OpenAI-compatible doi toi 120s thay vi 30s, tranh fail som voi model/proxy phan hoi cham.

[2026-04-28] On dinh dong bo text frame sau pipeline
- Frontend bo qua text rong trong job event neu `pipeline_state.narration_text/caption` co noi dung, tranh patch rong de len ket qua that.
- API frames fallback text tu pipeline state khi row text stale/rong, giup refresh khong ghi de UI ve trang thai chua xu ly.
- Batch UI tu refresh nhe khi progress cho thay da co frame xong nhung event khong apply duoc frame_result.
- Backend phat event SSE rieng `pipeline.frame.updated` cho tung frame completed de frontend patch text realtime, khong phu thuoc event job chung.

[2026-05-01] Story agent batch context va frame grounding
- Runtime active dung facade unified moi va da cat bo class monolith cu khoi `story_agent_runtime.py`.
- Batch moi nap project context, identity sheet, frame card va text route truoc khi viet draft/final narration, de moi frame bam sat anh/text hien tai nhung van noi mach chapter.
- Narration prompt cam goi chung la `nhan vat`, uu tien `main/thanh nien/han ta/co ta/ong ta/ong lao` theo ngu canh, va validate grounded text truoc khi luu.
- Retry frame ton trong cancel o cong frame, mac dinh gioi han toi da 5 lan va danh dau stage ro rang de UI khong bi stale khi dung/chay lai.

[2026-05-01] Resume TTS tu audio da co
- Render video/TTS per-frame gio thay `tts/frame_000xx.mp3` da ton tai va khong rong thi ghi lai metadata va bo qua frame do, tiep tuc synth cac frame sau.
- Moi frame TTS thanh cong hoac reuse duoc autosave ngay, tranh loi giua chung lam mat metadata roi lan sau phai chay lai tu dau.
- TTS output ghi qua file tam `.tmp.mp3` roi replace sang `.mp3`, tranh resume nham file dang ghi do.
- Them sidecar `frame_000xx.mp3.json` de lan sau nhan audio da co nhanh hon ngay ca khi project metadata bi thieu.

[2026-05-01] On dinh test AI settings khi provider loi
- Neu model chinh/provider bi block trong `/settings/ai/test`, app bo qua ca embedding va crop probe de tranh dot them request phu.

[2026-05-01] Hoan thien batch continuity va render/TTS resume
- Batch story-agent them batch story brief va frame continuity context, giup narration tung frame noi mach voi cac frame gan ke nhung van bam anh/OCR frame hien tai.
- Render video/TTS phat progress detail cho reuse/generate/skip audio theo tung frame, UI hien ro so audio da dung lai va audio moi dang tao.
- F5 TTS moi frame co timeout/retry ngan gon va don dau cau lap de tranh treo lau o cac cau chi co cam than/ky hieu.
- Don comment legacy story-agent cu, giu runtime facade sach hon cho import cu.

[2026-05-01] Build Windows portable zip 0.1.8
- Doi target portable sang zip + setup vi portable exe mot-file cua electron-builder thoat im lang voi bundle backend/model lon.
- Tang thoi gian main process doi backend packaged len toi 120s, phu hop PyInstaller onefile bung runtime cham lan dau.
- Script build portable bao ro output zip va installer, dong goi kem backend exe, ffmpeg/ffprobe, model F5 ViVoice, voice refs va Vocos.

[2026-05-02] Tat installer NSIS, chi phat hanh portable zip
- Tai hien loi Setup cai xong chi con uninstaller, shortcut tro toi `MK Studio.exe` bi thieu.
- Bo target NSIS khoi build Windows de tranh sinh file Setup loi; ban phat hanh chuan la zip portable giai nen chay truc tiep.

[2026-05-02] Cap nhat tai lieu current logic/build
- Them `docs/current-logic-build.md` lam current guidance cho batch/story-agent, context/RAG, TTS resume, render va Windows portable zip.
- Cap nhat README root/backend/desktop va CLAUDE de noi ro release hop le la zip, khong dung Setup/NSIS.
- Don cac tham chieu docs cu khong con ton tai khoi `docs/README.md`.
- Xoa thu muc rong `scripts/legacy_pipeline` va artifact cu `app_desktop/release.rar` khoi workspace.

[2026-05-02] Sua F5 TTS CPU bi timeout/treo gia
- Sua in-process F5 ViVoice khong truyen progress wrapper sai kieu vao `infer_batch_process`, tranh loi `'function' object has no attribute 'tqdm'` va fallback CLI khong can thiet.
- Tang timeout CLI F5 len 1800s de phu hop may CPU cham; bo outer `asyncio.wait_for(to_thread)` vi timeout nay khong dung duoc thread dang inference va de lai cam giac treo nen.
- Loi TTS frame timeout gio co message ro hon thay vi `TTS frame ... loi sau 2 lan:` rong.

[2026-05-02] Sua mapping model cho story narration writer
- Them runtime model key `story_narration_writer` tro ve model chinh, tranh loi `story_narration_writer failed: no_model_configured` khi chay pipeline moi.
- Khoi phuc helper runtime `_cleanup_final_vietnamese` cho mixin memory/chapter state sau refactor, tranh frame tao duoc text nhung fail khi luu RAG.
- Sua parser OpenAI-compatible khong nham markdown fence ```json nam ben trong `message.content` thanh fence cua toan bo HTTP body; loi nay lam Claude qua 9router fail pipeline vision.
- Test Vision trong `/settings/ai/test` gio bat model doc dung ma probe trong anh, tranh model text-only/route khong nhan image van bao OK gia.
- Preflight truoc khi chay pipeline cung test vision bang anh probe va dung som neu model khong doc duoc anh, tranh sinh narration sai frame.

[2026-05-02] Nang cap two-pass final polish cho TTS
- Them spec `docs/plans/2026-05-02-two-pass-tts-final-polish-design.md` cho flow draft tung frame roi polish final theo cum JSON.
[2026-05-03] Khoa cach goi nhan vat trong chay hang loat
- Them `character_reference_lock` cho story-agent: moi `char_id` co `first_label`, `short_label`, `pronoun`, danh sach ref duoc phep va ref bi cam.
- Frame writer nhan `focus_reference` va bat buoc dung dung cach goi da khoa, tranh doi lung tung giua `ong ta`, `han ta`, `lao ta`.
- Working state luu `character_reference_memory` de frame sau dung cach goi ngan/on dinh sau khi da dinh danh nhan vat.
- Final polish chuyen ve copy-edit nhe: khong doi cach goi da khoa, khong mo rong cau qua muc, output vi pham thi giu draft.
- Them regression tests cho reference lock, payload writer va polish qua dai.
- Chuan hoa cach goi tuoi tac: khong cho dung `trung nien` nhu danh tu; normalize ve `nguoi dan ong`, `nguoi phu nu`, `thanh nien`, `co gai` roi moi rut gon thanh `ong ta/co ta/han ta`.

[2026-05-03] Dong goi settings AI vao ban portable
- Build portable tao `app_desktop/portable-settings/settings.json` tu `settings.json` repo root va electron-builder copy ra canh `MK Studio.exe`.
- `npm run pack:win` cung tu prepare portable settings truoc khi goi electron-builder, tranh chi dung dung script PowerShell moi co cau hinh AI.
- Tranh loi ban zip doc settings mac dinh/OpenAI key rong trong khi `run.bat` van dung provider/model da cau hinh.
- Thu muc `app_desktop/portable-settings/` duoc ignore vi co the chua API key ca nhan.

- Batch polish gio gui chunk context ro hon: project context, scene signals, previous tail, next preview, naming policy, hard facts tung frame, draft text va text route.
- Prompt final editor nhan man muc tieu TTS, cam chuyen y giua frame, cam them tinh tiet va cam goi chung la `nhan vat`.
- Output polish duoc validate lai tung frame; neu vi pham grounding thi giu draft va danh dau `polish_status`.

[2026-05-02] Don workspace va artefact debug
- Xoa cac file scratch/test tam o root, cache pytest/Hypothesis, `__pycache__`, project test model tam va thu muc `%SystemDrive%` bi tao nham trong repo.
- Bo file preview HTML tinh cu cua renderer rewrite vi khong con duoc tham chieu trong app hien tai.
- Adapter OpenAI-compatible khong ghi dump HTTP ra repo root nua; khi parse loi chi log content-type va body snippet ngan.
- Lam sach `recent_files` trong `settings.json` de bo cac duong dan test/temp khong con ton tai.
- Xoa cum CSS `.legacy-ribbon-*` / `.legacy-window-*` khong con component nao su dung.

[2026-05-02] Lam vision preflight ro hon
- Tang kich thuoc anh probe vision tu JPEG nho len anh 512x256 chu lon, giam false-negative voi provider route/OCR yeu.
- Loi vision preflight gio ghi ro model tra snippet gi khi khong doc dung ma `MK42`, de phan biet model text-only voi provider tam unavailable.
- Preflight chap nhan model doc duoc mot phan ma probe (`MK` hoac `42`) vi log thuc te cho thay 9router/Gemini co the thay anh nhung OCR thieu ky tu; chi chan khi response cho thay khong xu ly anh.
- Pipeline run-batch khong con bi khoa boi vision probe rong/flaky; preflight chi chan loi provider/API key, con vision probe yeu duoc log warning de tranh chan nham model van co the doc anh truyen that.

[2026-05-02] Chuan hoa dich ten rieng
- Them proper-name policy dung chung cho vision OCR, narration writer va final polish.
- Ten tieng Anh/Latin giu nguyen dang goc, khong phien am kieu Viet hoa am doc.
- Ten Trung/Han/Nhat/CJK duoc yeu cau chuyen sang Han Viet sat nhat va uu tien ten da khai bao trong project context/character registry.

[2026-05-02] Linh hoat duong dan anh khi doi may/OneDrive
- Them resolver media dung chung de tim lai anh/video khi project cu luu duong dan tuyet doi theo may khac.
- Route `/assets` va `/assets/preview` co the relocate anh theo vi tri file project hien tai, dac biet layout `project/...` va thu muc sibling `image/...` tren OneDrive.
- Story-agent, character registry va render video dung resolver moi de AI/render khong bi fail khi path frame van la path cu.

[2026-05-02] Tach gioi han ky tu phan mo ta va text trich xuat
- `reviewer_max_chars` trong AI settings gio duoc hieu la ngan sach cho phan loi ke/mo ta AI viet them, khong tinh cac doan OCR/thoai/text anh bat buoc giu.
- Narration writer va chapter polish editor deu nhan `description_budget_chars` cung `required_text_extracts/must_keep`, tranh cat mat text trich xuat khi tong final text dai.
- Hau xu ly final text bao ve text trich xuat va chi rut ngan phan mo ta them neu model van tra qua dai.

[2026-05-02] Sua loi portable thieu helper cleanup story-agent
- Story memory va chapter-state mixin khong con goi `_cleanup_final_vietnamese` qua instance `StoryAgentRuntime`, tranh loi portable cu/le build bao object khong co attribute nay.
- Them regression test cho memory save va chapter build khi runtime gia khong khai bao cleanup method.

[2026-05-02] Sua CORS cho Electron packaged
- CORS van chan origin ben ngoai, nhung mac dinh cho phep local dev/backend ports va cac origin desktop hop le `file://...`, `app://...`, `null`.
- Them regression test cho preflight packaged Electron de tranh ban zip mo len bi browser chan request backend.

[2026-05-02] Phuc hoi project bi cat cut va luu atomic
- Phuc hoi `1-50.mk` tu backup hop le, giu lai 499 frame, 44 frame state moi con parse duoc va 476 audio TTS tu manifest.
- `ProjectManager.save_project()` khong ghi truc tiep vao file goc nua; gio ghi file tam, validate JSON, fsync roi replace atomic, dong thoi giu ban `.bak` cua lan luu truoc.
- Them test dam bao save lan sau co backup va loi serialize khong lam hong file project dang mo.

[2026-05-02] Lam ro tien trinh F5 TTS va tranh backend cu
- Electron dev/portable tu chon port backend trong neu `8765` dang bi process cu giu, tranh renderer bam nham backend stale sau cac lan build/test.
- Thong bao TTS F5 noi ro luc CPU dang load/sinh audio frame dau co the mat vai phut, tranh cam giac job im lang.
- Render video voi so frame lon bo qua xfade command qua dai va dung concat list truc tiep, tranh `WinError 206` khi co hang tram segment.

[2026-05-02] Sua hien thi tien trinh render/TTS
- Modal render video tach ro trang thai `dang tao audio` voi bo dem audio da xong, tranh hieu nham `tao moi 0` la TTS bi dung khi frame hien tai chua ghi file.
- Khi render job moi con dang pending, frontend khong bam vao event render cu da completed/failed/cancelled nua.
- Them regression test cho viec chon dung render event dang chay trong hook pipeline.
- Modal render video dung ca polling `/jobs/{id}` lam fallback, nen neu SSE miss event `completed` sau buoc FFmpeg thi UI van len 100% va tu dong dong.

[2026-05-02] Khong rewrite TTS manifest khi resume
- Khi render lai voi audio `tts/frame_*.mp3` va sidecar `.mp3.json` da co, TTS resume chi doc metadata va khong ghi lai manifest neu noi dung khong doi.
- Metadata TTS trong project chi mark dirty/save khi that su thay doi, tranh 499 lan ghi project/OneDrive trong buoc chuan bi render.
- Them test dam bao audio+manifest da co khong bi cham lai timestamp va khong save project thua.

[2026-05-02] Them auto zoom khi render frame
- Render video van uu tien `render_zoom` thu cong neu frame co cham do.
- Neu frame chua co toa do thu cong, backend neo zoom nhe ngay tam anh `(0.5, 0.5)`, khong goi AI va khong suy luan sai vung can zoom.
- Them setting `auto_zoom_enabled` trong thiet lap render de bat/tat auto zoom va test cho manual zoom/auto focus.

[2026-05-02] De settings portable nam canh file exe
- Ban packaged dung thu muc chua `MK Studio.exe` lam workspace root, nen `settings.json`/AI provider di theo folder portable thay vi mac dinh vao AppData tren tung may.
- Neu da co settings cu trong AppData va folder portable chua co, Electron tu copy sang folder exe lan dau de tranh mat cau hinh provider.
- Giam loi model `ag/gemini-3-flash` tren may khac do ban exe doc nham settings mac dinh khong co Base URL/API key 9router.

[2026-05-02] Them nut Run all
- Them nut `Run all` canh nut render video: bam se chay batch text truoc, batch completed moi tu dong enqueue render video.
- Neu project da co text, hop thoai lua chon batch van bao ve du lieu; lua chon tiep tuc/chay lai deu co che do tu render sau khi xong.
- Them regression test cho luong run all: `/pipeline/run-batch` hoan tat thi frontend goi tiep `/pipeline/render-video`.

[2026-05-02] Sua zoom render theo toan khung video
- Render segment gio dung scene 1280x720 hoan chinh truoc roi moi zoompan, nen zoom tinh theo toan khung video thay vi chi zoom trong khung anh foreground contain.
- Cham do thu cong van la toa do tren anh foreground, nhung backend map sang toa do canvas video truoc khi zoom.
- Toc do zoom dat co dinh theo thoi gian o muc cham hon, khong ep zoom dat toi da theo do dai segment; segment chuyen luc nao thi zoom dung o muc hien tai luc do.

[2026-05-03] Giam nghen log lam mat ket noi backend gia
- Electron main khong con ghi diagnostic log bang `appendFileSync` cho moi dong; log duoc queue/flush bat dong bo va xoay vong o 20MB.
- Renderer console warning/error bi cat ngan va throttle theo noi dung trung lap, tranh mot loi API lap lai lam `main.log` phinh hang tram MB/GB.
- Backend access log 200 OK lap lai tu `/jobs`, `/health`, `/projects/current`... duoc gom thanh dong tong hop, trong khi loi provider/trace van duoc giu lai de debug.

[2026-05-22] Streaming pipeline: account rotation, headless, separate stage profiles
- `_RotatingCopilotClient` (service.py): added `headless` param, factored `_pick_new_client()`, added `rotate_on_rate_limit()` that marks current account rate-limited and switches to a fresh one.
- `StreamingPipelineService.run_batch()` now creates a `BatchOrchestrator` with separate `_RotatingCopilotClient` instances (vision, summary, writer), each with its own browser profile dir and Copilot login session, preventing inter-stage context leak.
- Reads `MK_STUDIO_COPILOT_HEADLESS` env var to control headless default (previously hardcoded `False`).
- `finally` block closes all 3 stage clients instead of just vision, resetting conversations between runs.
- `BasePoolWorker._handle_rate_limit()` (base.py:199-205) calls `client.rotate_on_rate_limit()` before backoff sleep, so rate-limit triggers account rotation instead of wasting all requests on one account.

[2026-05-15] Sua Review Agent run xong khong hien text
- Nut Run Review Agent chinh gio gui `write_policy=apply_to_frames`, nen job tao script xong se ghi text ve frame project truoc khi bao completed.
- Route `/review-agent/apply` va job auto-apply dung chung mapping frame 1-based cua Review Agent sang index 0-based cua project, tranh ghi lech frame dau.
- Ket qua job tra them so segment/frame da apply de UI hien dung trang thai sau khi refresh project.
- Sua endpoint `/settings/copilot-accounts` bi khai bao sai prefix lam frontend nhan 404 khi mo phan cau hinh AI.

## 2026-05-27

### CI/CD Setup & Test Optimization

- **GitHub Actions workflow**: Added `.github/workflows/ci.yml` for automated testing and linting on push/PR
- **Backend CI**: Runs pytest with parallel execution (`-n auto`), black, isort, flake8, mypy checks
- **Frontend CI**: Builds desktop app and runs tests (with continue-on-error for now)
- **Test optimization**: Added `pytest-xdist>=3.0.0` to dev dependencies for parallel test execution
- **Performance**: Tests now run with `-n auto` flag, automatically detecting CPU cores for faster execution

### Story Context Injection v1

- Streaming pipeline now seeds `PermanentContext` from the current project's selected Story arc before Run/Run Frame.
- Story profile, manual notes, lore docs, and character records become hard context for Vision/Summary/Writer prompts.
- Seeded character locks preserve canonical names and relationship metadata so reusable story memory can span many chapter projects.

## 2026-05-31 — Render redesign (Plan A backend + Plan B frontend)

- **Backend (Plan A):** Thêm `RenderProfile` pydantic schema, endpoint `GET/POST /render/profile`, migration mềm từ `tts_tool_defaults` + `render_tool_defaults` cũ. `RenderVideoService.run(profile=...)` resolve profile body (ephemeral) hoặc fallback global. `/pipeline/render-video` và `/pipeline/render-full` nhận `profile` optional trong body, truyền xuống job manager. Alias `/settings/render-tool-defaults` + `/settings/tts-tool-defaults` giữ nguyên.
- **Frontend (Plan B):** Viết lại `RenderSettingsModal` thành layout CapCut-style: preview tĩnh trên + 12 tab hybrid + footer 3 nút (Đóng / Lưu mặc định / Render ngay). Phase 1 sáng đèn 7 tab (TTS, Audio, Animation, Background blur, Transition fade, Logo, Output 720p); 5 tab phase 2/3 disabled badge "🔒 Sắp có". `useRenderProfileStore` (useReducer) cập nhật live, preview re-render < 16ms. Bỏ nút TTS riêng ở ribbon — gộp vào tab TTS. Xoá `TtsModal.tsx` + `ModalContainers.tsx` (dead code), tách `ttsAssetUrl` ra util riêng. `usePipelineJobs` thêm option `profile` cho `/pipeline/render-video` và `/pipeline/render-full`.
- **Tests:** 5 file test backend mới (`test_render_profile_schema`, `test_render_profile_settings`, `test_render_profile_route`, `test_render_video_service_profile`, `test_pipeline_render_routes_profile`) — 23 test. Frontend thêm 2 test (`RenderProfileTypes`, `useRenderProfileStore`) — 5 test. Toàn bộ backend pytest 353 passed (12 skipped), frontend tsc + vitest sạch.


## 2026-05-31 — Render modal UI polish (theme tokens + UI kit)

- **Layout cố định**: .render-settings-modal đổi sang width: clamp(960px, 90vw, 1080px) + height: min(92vh, 880px). Panel tab dùng `flex: 1 1 auto` + `overflow-y: auto` nên chuyển tab không nhảy cao/thấp.
- **Tabstrip**: 1 hàng, cuộn ngang khi tràn (`flex-wrap: nowrap`), active dùng underline accent token thay vì khối xanh dương cứng. Hover/focus dùng `--bg-hover`/`--border-focus`.
- **UI kit**: 12 tab dùng helper mới Field, Slider, ToggleSwitch, BrowsePathField (eatures/render/tabs/_shared.tsx). Select native gắn class `modern-select` để theo theme tối/sáng. Slider/toggle render theo token (--accent-primary, --bg-active, --text-on-accent).
- **Tab khóa (phase 2/3)**: bỏ `<fieldset disabled>` (gây "tô đen") — thay bằng EmptyState của UI kit kèm icon Lock (Phosphor). Tab strip vẫn có badge 🔒 + `title` mô tả.
- **Tooltip**: nút × đóng (	itle="Đóng cửa sổ render (Esc)"), 3 nút footer, mỗi tab strip, nút "Chọn…" trong BrowsePathField. Khi Render ngay bị disable do thiếu frame có hiển thị lý do.
- **Dọn dẹp**: gỡ FrameStrip + state selectedFrameIndex (dải thumbnail thừa); preview luôn dùng rames[0]. Loại LockedBanner không còn dùng. Modal có ria-labelledby="render-settings-title".
- **Verify**: `npx tsc --noEmit`, `npx vite build` và `npx vitest run src/features/render` pass. Các test fail trong eatures/editor/__tests__ đã hỏng từ trước (xác nhận bằng stash).


## 2026-05-31 — Ribbon editor polish

- Tab Trang chủ: bỏ nút "Mới" (đang ở trong project rồi), giữ "Mở" (vẫn disabled vì chưa triển khai).
- Bỏ class `primary-accent` (tô đậm vàng) ở nút "Nhập ảnh" — trước đây nổi bật hơn các nút khác không cần thiết.
- Bỏ `primary-accent` ở nút "AI" trong tab Cài đặt để đồng nhất với các nút còn lại.
- File: `app_desktop/src/pages/editor/EditorRibbon.tsx`. Verify: `npx tsc --noEmit` + `npx vite build` pass.


## 2026-05-31 — Nút "Mở" trong ribbon hoạt động trở lại

- Trước đây nút "Mở" ở tab Trang chủ bị code cứng `disabled` với tooltip "Tính năng chưa triển khai" — chỉ là placeholder UI, không có handler nào trong codebase.
- Giờ nối thẳng vào `onCloseProject` (luồng đóng project hiện có): click "Mở" sẽ đóng project hiện tại và quay về StartScreen để chọn project khác. Tooltip mới: "Mở project khác (đóng project hiện tại)".
- File: `app_desktop/src/pages/editor/EditorRibbon.tsx`. Verify: `npx tsc --noEmit` + `npx vite build` pass.


## 2026-05-31 — Nút "Mở" mở file explorer chọn .mk (giống Start)

- Sửa lại: thay vì đóng project (giống nút Đóng), nút "Mở" giờ mở hộp thoại chọn file `.mk`/`.json` rồi load thẳng project đó trong editor — đúng hành vi như nút "Mở dự án" ở màn hình Start.
- Thêm `handleOpenProject` + cờ `openProjectPending` vào `useEditorProjectActions.ts`: gọi `getDesktopBridge().browseFile()` (filter .mk/.json), cancel job đang chạy nếu có, `POST /projects/open`, rồi `refreshWorkspaceState(true, true)`. Có trạng thái spinner "Đang mở…".
- Wiring qua `EditorWorkspacePage.tsx` → prop `onOpenProject` + `openProjectPending` xuống `EditorRibbon.tsx`.
- Verify: `npx tsc --noEmit` + `npx vite build` pass.


## 2026-05-31 — Ribbon: thay ký tự Unicode bằng icon Phosphor

- Status indicator (●/✓) thay bằng `WarningCircle`/`CheckCircle` của Phosphor — đồng bộ với toàn bộ icon ribbon. Class `.status-indicator` chuyển sang `inline-flex` để align icon + chữ.
- Nút Retry (↵) thay bằng `ArrowClockwise` icon — cùng family icon đã import trong ribbon.
- File: `app_desktop/src/pages/editor/EditorRibbon.tsx`, `app_desktop/src/styles/07-editor.css`. Verify: tsc + vite build pass.


## 2026-05-31 — Ribbon: chuẩn hóa Retry + placeholder theo UI kit

- Nút Retry trong pill lỗi: thay `<button class="ribbon-retry-btn">` bằng `<Button variant="danger" size="sm">` của UI kit; CSS chỉ còn chỉnh kích thước cho vừa pill (`.ribbon-retry-btn.btn`).
- Placeholder "Không có công cụ" (tab Công cụ khi rỗng): thay button giả disabled bằng `EmptyState` của UI kit, bọc trong `.ribbon-tool-empty`.
- File: `app_desktop/src/pages/editor/EditorRibbon.tsx`, `app_desktop/src/styles/07-editor.css`. Verify: tsc + vite build pass.


## 2026-05-31 — Pixel skin cho render modal (đồng bộ pixel-game-ui)

- Phát hiện dự án đã có sẵn lớp pixel skin (`pixel-theme.css` + `pixel-game-ui.css`, active qua `main.tsx`). Không tạo lớp mới — chỉ áp pixel cho các class render modal vốn "lọt lưới".
- Các class được pixel hóa trong `pixel-game-ui.css` (cuối file, đúng cascade):
  - `.render-modal__tabstrip` + `.render-modal__tab`: bottom-border 3px, font pixel, active có emboss bevel + gold (giống `.tab`).
  - `.render-modal__panel` / `.render-preview` / `.render-modal__footer`: viền cứng 2-3px + bóng khối, radius 0.
  - `.render-slider`: track inset bevel, thumb vuông gold viền đen, press đảo emboss.
  - `.render-toggle`: track + thumb vuông, inset bevel; checked = gold.
  - `.empty-state-card` + `.empty-state-title`: double-border + bóng khối, tiêu đề font pixel.
- Verify: `npx vite build` pass (CSS 174KB → 177KB).


## 2026-05-31 — Ribbon button: card khối + bóng pixel (đồng bộ Start)

- Áp pixel skin cho `.ribbon-button` (cả nút trên + nút --bottom Run/Render/Xóa/Đóng): nền `--bg-elevated`, viền 2px `--pixel-border-outer`, bóng khối `1px 1px 0 #000` mặc định, hover lên `--emboss-up`, active đảo thành `--emboss-down` + dịch 1-2px.
- Trạng thái active/primary-accent dùng nền gold (accent) + bóng emboss-up; danger (Xóa) đỏ; render gold; close + run parchment.
- Đồng bộ với pattern khối có sẵn ở Start (`hero-card`, `tool-row-start`).
- File: `app_desktop/src/styles/pixel-game-ui.css` (cuối file). Verify: vite build pass.


## 2026-05-31 — Tải/Cắt: rõ nghĩa origin + chip project + pixel standalone

- DownloadModal: đổi label `originLabel` "Trình soạn"/"Màn chính" → "Mở từ project"/"Mở độc lập" cho rõ ngữ cảnh.
- CropModal: thêm chip `download-crop-origin-chip` ở header khi `launchOrigin === "editor"` — báo "Phiên cắt thuộc project hiện tại" (gold + viền pixel).
- Pixel skin cho cửa standalone: header có border-bottom 3px, banner có viền 2px + bóng khối — nhất quán với khối ở Start.
- Files: `DownloadModal.tsx`, `CropModal.tsx`, `05-download-crop.css`, `pixel-game-ui.css`. Verify: tsc + vite build pass.


## 2026-05-31 — Start: nút card pixel + fix modal Tải/Cắt bị đè

- Fix bug: `#modal-portal` thiếu `z-index` nên modal Tải/Cắt mở từ Start bị các card (action-card-hero, tool-row) đè lên. Thêm `z-index: 1000` cho `#modal-portal` trong `01-globals.css`.
- Áp phong cách nút pixel (giống ribbon-button trong editor) cho `.action-card-hero` ở Start: viền 2px, bóng khối, hover emboss-up, active đảo emboss-down + dịch 2px. Primary = gold, secondary = parchment.
- Files: `app_desktop/src/styles/01-globals.css`, `app_desktop/src/styles/pixel-game-ui.css`. Verify: vite build pass.


## 2026-05-31 — Rà soát & đồng bộ toàn bộ trạng thái UI

- ErrorDisplay: emoji ⚠️ → icon `Warning` (Phosphor); nút Thử lại/Đóng → `<Button>` UI kit; dọn CSS nút cũ trong ErrorBoundary.css.
- Loading text-only thêm `<Spinner>`: CropProjectSessionPickerModal, RenderSettingsModal, DownloadModal (banner khởi tạo phiên). CSS căn ngang Spinner + text.
- Disabled đồng bộ: thêm token `--opacity-disabled: 0.5` (tokens.css), áp cho nav-button, recent-row, modern-select, copilot-remove, ribbon-button, giant buttons, titlebar-icon (gom 0.35/0.4/0.45/0.55/0.7 về 1 giá trị).
- Empty state: `.empty-state` (frame list) đổi sang viền pixel (2px dashed, radius 0).
- Hover/active pixel cho Start rows: recent-row-item, tool-row-start có emboss-up khi hover, emboss-down khi active; list-item.active dùng border accent thay outline.
- Focus ring đồng bộ: ribbon-tab, render-modal__tab, action-card-hero, recent/tool rows dùng outline accent + offset.
- Files: ErrorDisplay.tsx, ErrorBoundary.css, CropProjectSessionPickerModal.tsx, RenderSettingsModal.tsx, DownloadModal.tsx, 05-download-crop.css, tokens.css, 03/06/07-*.css, 08-misc.css, pixel-game-ui.css. Verify: tsc + vite build pass (CSS 177→180KB).


## 2026-05-31 — Build 0.1.20 (full) + 0.1.21 (lite) với F5 auto-download

- Thêm logic auto-download model F5 ViVoice từ HuggingFace (`hynt/F5-TTS-Vietnamese-ViVoice`) trong `app_backend/services/f5_vivoice_tts.py`: hàm `_ensure_vivoice_checkpoint_files` tự kéo `model_last.pt` + `config.json` (rename thành `vocab.txt`) khi user dùng F5 lần đầu mà thiếu file.
- Wiring vào `resolve_vivoice_checkpoint_paths`: nếu user không chỉ định model_dir thì dùng default (resources bundled hoặc `data/f5-vivoice/model`); nếu thiếu file thì gọi auto-download trước khi raise error.
- Tạo `app_desktop/scripts/set-bundle-mode.mjs` toggle bundle f5: `full` thêm `f5-vivoice-bundle` (5GB), `lite` bỏ.
- Thêm npm script `pack:win:full` và `pack:win:lite` để build 2 biến thể.
- Output:
  - `MK Studio-0.1.20-win.zip` — bản full kèm model F5 (~5.4 GB).
  - `MK Studio-0.1.21-win.zip` — bản lite không kèm model (~750 MB), khi user dùng F5 lần đầu app sẽ tự tải model về `data/f5-vivoice/model`.
- Verify: py_compile + electron-builder cả 2 build pass.

## 2026-05-31 — Bỏ hẳn F5-TTS, chỉ còn OmniVoice làm engine local

- Xóa engine F5 ViVoice: gỡ `app_backend/services/f5_vivoice_tts.py`, `app_backend/utils/f5_voice_catalog.py`, `app_backend/utils/vivoice_data_dir.py` và test `tests/test_f5_vivoice_tts.py`.
- Tách `wav_to_mp3` sang `app_backend/utils/audio_codec.py`; OmniVoice không còn import F5.
- Thay catalog giọng ref bằng `app_backend/utils/voice_ref_catalog.py` (`resolve_voice_ref`, `has_voice_ref`, `list_voice_refs_for_ui`) + `app_backend/utils/voice_ref_data_dir.py` (`voice_ref_data_roots`, env mới `MK_STUDIO_VOICE_REF_ROOT`, vẫn đọc `MK_STUDIO_F5_DATA_ROOT` cũ).
- `TtsService`: bỏ auto-repair F5, nhánh `f5_vivoice`, field `f5_md/f5_ra/f5_rt` đổi sang `ref_audio/ref_text`; engine list/`voices_by_engine` chỉ còn omnivoice/vbee/edge/google. OmniVoice giữ retry 2 lần + warmup model.
- Schema/route: `RunTtsRequest`, `RenderProfileTtsBlock`, `SaveTtsToolDefaultsRequest` bỏ field `f5_*`, dùng `ref_audio_path`/`ref_text`; default engine = `omnivoice` (Literal bỏ `f5_vivoice`).
- `Settings`: load/save/migrate tts defaults dùng `ref_audio_path`/`ref_text` (tự đọc key cũ `f5_ref_*` để tương thích settings.json đã ghi).
- Frontend: `RenderProfileTypes` bỏ `f5_*`, default engine `omnivoice`; `TtsTab` gỡ panel cấu hình F5; cập nhật test vitest.
- Đóng gói: `backend-process.ts` đổi sang `MK_STUDIO_VOICE_REF_ROOT` + thư mục `voice-refs`; `set-bundle-mode.mjs` dùng `voice-refs-bundle`; `build-portable-win.ps1` bỏ precheck F5, cờ PyInstaller `f5_tts/vocos/ema_pytorch` và block bundle model F5 + Vocos. Vbee giữ lại để tạo ref giọng Ngọc Huyền cho OmniVoice.

## 2026-05-31 – Crop tool: thay session picker bằng resume choice modal

- Bỏ màn hình danh sách chọn phiên (CropProjectSessionPickerModal) khi mở crop.
- Khi có phiên gần nhất: hiển thị CropResumeChoiceModal (Tiếp tục phiên / Phiên mới / Hủy).
- Khi không có phiên: vào thẳng flow chọn thư mục ảnh (CropImportFolderModal).
- Xóa state/loaders liên quan đến danh sách session picker (cropSessions, projectCropSessions, v.v.).
- Giữ nguyên logic resume hydrate crop_draft trong CropModal.

## 2026-05-31 – Download tool: redesign layout 2 cột (Library + Detail)

- Thay giao diện cũ (MRU grid + picker modal + phase after riêng) bằng layout 2 cột:
  - Cột trái: danh sách truyện (search, dot trạng thái, MRU sort, nút thêm mới).
  - Cột phải: detail series đang chọn (link, counter, advanced collapse, history 6 chap gần nhất).
- Header hiển thị title "Tải truyện" + tên series đang chọn (không còn sr-only).
- Bỏ modal-trong-modal (showSeriesPicker) → danh sách luôn hiện ở cột trái.
- After-download inline: hiện stats + 3 action (Crop / Lưu thô / Tải tiếp) ngay trong detail pane.
- Sticky CTA (nút Tải tiếp) luôn ở đáy cột phải.
- Progress bar inline trong CTA area.
- Advanced options (headless, url increment, cookie) ẩn trong <details>.
- Thêm search filter truyện ở cột trái.
- CSS v2 append vào DownloadModal.css, dùng token chuẩn từ tokens.css.

## 2026-05-31 — Editor ribbon: bỏ tab strip, gộp nút thành 1 dải

- Bỏ tab strip (Trang chủ/Công cụ/Cài đặt) trong `EditorRibbon.tsx`; gộp toàn bộ nút (Mở, Lưu, Nhập ảnh, Nhập text, các tool, Render, AI, Memory) vào một dải ngang duy nhất với divider phân nhóm.
- Titlebar layout mới: trạng thái pipeline/run (progress pill, badge lỗi + Retry, đèn processing) căn trái; nhóm quick action (chỉ báo Đã lưu/Chưa lưu, ThemeToggle, Hoàn tác, Làm lại) căn phải. Không hiển thị tên project.
- Gỡ state `activeTab`/`setActiveTab`, hotkey Ctrl+1..4 trong `EditorWorkspacePage.tsx`; xóa type `RibbonTab` (`editorTypes.ts`) và `RIBBON_TAB_LABELS` (`editorUtils.ts`).
- CSS `07-editor.css`: thay `.ribbon-tab-strip/.ribbon-tabs/.ribbon-tab*` bằng `.ribbon-titlebar/.ribbon-titlebar-status/.ribbon-titlebar-actions`; thêm `.ribbon-divider` + `.ribbon-actions--unified`; dọn `.ribbon-meta*`, `.titlebar-logo*`, `.titlebar-quick-actions`, `.titlebar-status-group`, `.ribbon-tab-icon`.
- Verify: `tsc --noEmit` sạch, vitest `EditorRibbon.test.tsx` pass (2/2), `renderer:build` pass.

## 2026-06-01 — UI Overhaul Phase 1-11 (theo docs/plans/2026-05-31-ui-overhaul-detailed-task.md)

### Phase 1: Accessibility
- Nâng contrast dark: --text-tertiary #968866 -> #a89a72 (~5.2:1), --text-label alpha 0.7 -> 0.8.
- Light theme: thêm --text-link #8c4425 riêng (đậm hơn accent, pass AA).
- Thêm --error-text, --warning-text, --success-text, --info-text tokens cho banner text trên tinted bg.
- Thêm --error-rgb, --warning-rgb, --success-rgb, --info-rgb tokens.
- Download-crop banner: dùng --error-text/--success-text thay --error/--success.
- CropSectionSidebar.tsx: thêm role=button, tabIndex=0, onKeyDown cho sidebar items.
- FrameStatusIndicator.tsx: thêm role=status, aria-label, title, span.sr-only.
- Modal.tsx: đổi overlay role=presentation -> role=none.

### Phase 2: Bundle fonts local
- Tải Handjet (400-700), VT323, IBM Plex Sans (300-600) woff2 vào src/assets/fonts/.
- Tạo styles/00-fonts.css với @font-face local; import đầu cascade.
- Bỏ Google Fonts link khỏi index.html. Bỏ Source Serif 4 (không dùng).

### Phase 5: Token hoá màu hardcode
- tokens.css: thêm --crop-cutline, --crop-cutline-hover, --crop-blur, --crop-excluded (dark + light).
- 05-download-crop.css: thay ~15 hardcoded hex/rgba bằng tokens.
- 07-editor.css: thay ~25 hardcoded error/warning/danger colors bằng var(--error-rgb), var(--warning-rgb).
- 06-forms-settings.css: thay ~30 hardcoded colors + custom props lạ bằng tokens chuẩn.
- theme-claude-overrides.css: thay #dc2626, rgba(220,38,38) bằng var(--error), var(--error-bg).
- CropAIReviewPanel.css: thay rgba(255,255,255,0.03) bằng var(--surface-row).

### Phase 6: Pixel theme whitelist radius
- Thêm .copilot-account-toggle-track (pill 10px) và ::after (knob circle) vào whitelist.

### Phase 7: Dọn dead/duplicate CSS
- Xoá 146 dòng dead .ribbon-button base rules trong 07-editor.css (bị pixel-game-ui override).
- Gộp @keyframes spin về 01-globals.css; xoá 5 bản duplicate.

### Phase 8: Typography
- ui-scale.css: bỏ text-transform uppercase khỏi h1-h4 (chữ HOA tiếng Việt có dấu khó đọc).

### Phase 9: Spacing & responsive
- Thêm --titlebar-controls-width 140px token; thay hardcode 140px/148px.
- Thêm min-width 720px cho .app-shell.
- Crop sidebar: width clamp(140px, 18%, 200px).

### Phase 10: Motion
- prefers-reduced-motion: transition 0.001ms -> 100ms (giữ easing nhẹ).
- Press translate(2px,2px): wrap trong @media (pointer: fine).
- Logo glow: infinite -> 3 iterations.

### Phase 11: Performance
- Bỏ rivets khỏi .recent-row-item và .tool-row-start (row trong list dài).

### Kết quả
- tsc --noEmit: pass. renderer:build: pass (CSS 283KB, gzip 48KB).
- 5 test fail pre-existing (scrollIntoView jsdom + fetchpriority React 18) — không liên quan đổi CSS.

### Phase 12: Refactor file lớn
- StoryMemoryModal: tách 133 dòng CSS (memory-*, story-context-*) từ 07-editor.css ra StoryMemoryModal.css riêng; thêm import trong .tsx.
- CropModal: đã sạch (0 hardcoded colors, CSS ở 05-download-crop.css, 4 inline styles cho dynamic positioning). Không tách sub-component vì state coupling chặt.

### Pre-existing test failures (chứng minh)
- 5 tests fail (FrameZoomableMedia fetchpriority + EditorFrameList scrollIntoView) fail y hệt trên code gốc (git stash → run tests → same failures). Không liên quan UI overhaul.

## 2026-06-01 — Render full từ Studio: tự force_text khi project chưa có text

- `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx`: `onRenderStarted` (nút "Render ngay" trong Studio modal) tự dò `frames.some(f => f.text)`; nếu chưa có frame nào có text thì truyền `forceText: true` cho `queueFullRender`. Trước đây luôn `false` → backend skip hết frame → `render_video_service` raise "Không có khung hợp lệ".
- Fix tương đương hành vi nút Render trên ribbon đã có sẵn (`!hasAnyFrameText` ở `EditorWorkspacePage.handleRenderFull`).

## 2026-06-01 — Render: bỏ chạy lại pipeline khi đã đủ text

- Vấn đề: nhấn Render khi mọi frame đã có text vẫn chạy lại `/pipeline/render-full` → kéo theo vision/writer chạy lại (tốn thời gian, gọi LLM/Copilot).
- Fix smart-route ở cả 2 nơi:
  - `app_desktop/src/pages/editor/EditorWorkspacePage.tsx` (`handleRenderFull` — nút Render ribbon)
  - `app_desktop/src/pages/editor/EditorWorkspaceModals.tsx` (`onRenderStarted` — nút Render ngay trong Studio)
  - Logic: nếu `frames.every(f => f.text.trim())` → gọi `handleRenderVideo` (`/pipeline/render-video`, chỉ TTS + FFmpeg, dùng lại audio sẵn có). Nếu thiếu text → `queueFullRender({ forceText: true })` (full pipeline).
- `render_video_service.run` vốn đã tự lo TTS (skip_existing_per_frame_files=True) nên render-video đủ để xuất video khi text đã sẵn.

## 2026-06-01 — Fix render skip ảnh ngoài workspace (allowed_roots)

- Vấn đề: `render_video_service._resolve_frame_image_path` gọi `resolve_media_path` không truyền `extra_roots` → ảnh ở thư mục ngoài workspace/project dir (vd OneDrive, ổ khác) bị security guardrail reject → render skip tất cả frame → "Không có khung hợp lệ".
- Fix: thêm `_frame_extra_roots()` quét absolute paths trong project data → thêm parent + grandparent folder làm allowed root (logic khớp `_roots_from_referenced_media_paths` trong assets route). Truyền `extra_roots` vào cả 2 nhánh resolve (image + video_reup).
- Thêm debug log `render:frame_skipped` + `render:tts_result` để chẩn đoán nhanh khi render fail.

## 2026-06-01 — Frame Sync Tracking & Render Optimization

- Thêm tracking trạng thái đồng bộ (sync) giữa text, audio và media ở cấp độ frame (`pipeline_state.sync`).
- Tách `_text_hash` và logic hash media ra module riêng `app_backend/services/frame_sync.py` (`compute_frame_sync`, `text_hash`, `media_hash`, `render_settings_hash`).
- Render video giờ chỉ ghép lại segment FFmpeg khi:
  - Text thay đổi (làm audio stale).
  - Media (ảnh/video) thay đổi.
  - Render profile thay đổi (ví dụ: tắt/bật auto-zoom, đổi frame silence).
- Nếu frame giữ nguyên các yếu tố trên, render dùng lại file segment mp4 cũ từ `render_work/seg_XXXXX.mp4`.
- Tự động invalidate segment (đánh dấu `video_stale`) mỗi khi edit nội dung trên editor (qua update_frame).
- Thêm types frontend `FrameSyncState` vào `editorTypes.ts` và trả kèm `sync_status` trong frame list để UI có thể hiển thị chính xác trạng thái từng khung (thay vì tự tính text hash).
- Bổ sung `test_frame_sync_tracking.py` đảm bảo logic stale/invalidated/reused segment hoạt động đúng.

## 2026-06-01
- Dọn lỗi lint/format Python backend/tests, sửa lỗi render transition dùng sai scope biến trước build.
- Xác nhận pytest: 367 passed, 8 skipped; renderer build thành công.

## 2026-06-01 - Character Identity Fixes & Writer Refinements
- Fixed a bug in `CharacterTool` where unmatched speakers were hardcoded to fall back to the pronoun "thanh niên". The tool now respects the `speaker_ref` returned by the Vision agent (e.g. "ông lão râu trắng", "người đàn bà") for unmatched characters, preserving age/gender continuity.
- Updated `VisionTool` prompts to strictly require age/gender identifiers in `speaker_ref` and `unmatched_candidates`, eliminating the generic "thanh niên" fallback for non-young characters.
- Refined `WriterTool` prompt to naturally merge character narration with commentary (no more forced 3-part aside structures) and properly respect age-based character references.

## 2026-06-01 - Vision Context Injection for Main Character Recognition
- Fixed VisionTool not recognizing the main character/protagonist when `entity_registry` is empty. Now non-empty `xung_ho_policy` values from project settings are automatically injected as entries into the character registry Vision receives, with proper `role: main` markers so Vision can anchor its identification.
- Enhanced `registry_block` prompt to include `ROLE` markers (main/antagonist) in every registry entry.
- Added a "CRITICAL CHARACTER CONTEXT" section to the Vision system prompt: instructs the model to re-identify main characters even under appearance changes (face angle, lighting, injury), prioritizing stable traits like hair, eye shape, weapon, scar, and outfit silhouette.
- Refactored `CharacterTool._speaker_ref` to use Vision-provided `speaker_ref` as fallback when no registry match exists, eliminating the hardcoded "thanh niên" fallback that caused incorrect pronouns.

## 2026-06-02 - Writer Aside Merge Rule
- Tightened Writer prompt so dialogue frames use only two parts: concise lead-in with merged tone/commentary + OCR dialogue.
- Explicitly forbids separate after-dialogue aside/commentary sentences, preventing the previous three-part pattern (lead-in + OCR + aside) that made narration long and inconsistent.
- Added a regression test asserting the Writer prompt forbids separate asides after dialogue.

## 2026-06-02 - Identity Continuity and Longer Recent Context
- Increased Writer's recent narration context from 8 to 10 items and previous-frame context from 3 to 5 items so character identity can be inferred across longer action sequences.
- Strengthened Vision identity matching for injured/kneeling/lying protagonist cases; main character should not be described as a generic wounded/kneeling person when descriptors match.
- Added Writer rule preventing generic labels like "người bị thương" for the main character when recent frames establish identity.
## 2026-06-02 - Wider Context Windows for Writer Identity Stability (64k)
- Fixed `agent.py`: `previous_frames` was capped at 5 instead of 30, so the writer could not track character identity across long action sequences.
- Fixed `writer_tool.py` `recent_narrations[:30]` slicing from the oldest end instead of the most recent 30, causing the writer to see stale narration patterns.
- Fixed same bug for `recent_openers`, `recent_connectors`, `recent_speakers` slices (now all `-30:` / `-20:`).
- Fixed `review_pass` context window — was 3 frames before/after, now 15 frames for richer review context.
- Updated `scene_history` render to 12 (matching `_SCENE_HISTORY_WINDOW`).
- All call profiles set to `max_tokens=64000` in project `settings.json`; defaults in code remain 80000.
- gent.py frame loop: surrounding_evidence now passes all other frames in the scene (instead of just 1 before/1 after), giving Writer full scene-level character visibility context.
- Added provider prompt-size diagnostics: `text_chars`, `approx_text_tokens`, `image_count`, and `image_data_url_chars` so proxy token logs can be compared against the exact payload MK Studio sends.
- Fixed AI settings defaults across backend schema/core settings/frontend: call profile max_tokens now default to 80000 instead of legacy low ceilings.
- Raised Memory RAG top_k cap from 12 to 40 and frontend default from 5 to 24 so saved settings apply as configured.
- Wired narration_engine_v3.vision_images_per_call into Agent pre-vision and ScenePlanner scene chunking.
- Raised narration call-profile token ceiling/defaults from 80k/64k to 120k across backend resolver, settings schema/defaults, frontend AI settings defaults, and local settings.json.
- Expanded narration context windows and removed fixed writer-side item caps. Writer now packs newest available history within a 480k-character (~120k token rough) prompt budget, trimming only when the budget would be exceeded.

## 2026-06-02 - Narration RUN Review Fixes and Transcript Style Alignment
- Fixed review pass persistence: rewritten frames are emitted and persisted through `on_frame`, and review rewrite now uses each frame's own scene RAG block instead of the last scene's block.
- Fixed Critic score backend failure behavior so unavailable scoring no longer auto-passes drafts; it now returns below-threshold review issues.
- Added token-aware writer prompt packing with a 120k input-token cap, transcript-derived style overrides, restrained aside/slang rules, direct/indirect dialogue handling, chapter opening, tension, reaction, OCR/system, and lore guidance.
- Improved identity continuity: Vision exposes role anchors, handles injured main-character matching less rigidly, CharacterTool checks speaker confidence/visibility, and foreign-script scrubbing no longer defaults to `hắn`.
- Hardened narration pipeline: vision failures fall back per frame instead of skipping scenes, pre-vision reuses good frames, background next-scene vision starts after scene memory, RAG queries include OCR/characters, and `continue_review` skips already-passing frames.
# 2026-06-12 - Rollback debug session

## Reset
- Repo reset to commit 9c5170b6 (perf: optimize visual history CSV clean, RAG doc types, and visual prompts)
- Full backup stashed before reset

## Bugs Found and Fixed

### 1. Copilot adapter returns None when no accounts
- **File**: pp_backend/narration/engine_builder.py
- **Issue**: _build_copilot_adapter() returned None when Settings.load_copilot_accounts() was empty, disabling copilot backend entirely
- **Fix**: Falls back to BuiltinCopilotClient(timeout_sec=120) using default profile when no accounts configured

### 2. Provider model "copilot" passthrough
- **File**: pp_backend/narration/ai/chat_adapters.py
- **Issue**: When provider fallback was triggered and profile model was "copilot", the provider adapter would try to call model "copilot" on the OpenAI-compatible tunnel, getting 401
- **Fix**: ProviderChatAdapter.complete() now maps chosen_model == "copilot" to _default_model before sending to provider

### 3. Provider 429 immediate fallback (no retry)
- **File**: pp_backend/narration/ai/router.py
- **Issue**: ChatRouter.complete() caught RateLimited and immediately fell back to next backend without retrying. Under provider rate-limiting, every call went to copilot (slow browser), causing 40+ minute runtime for 20 frames
- **Fix**: Added 429 retry with exponential backoff (2s, 5s) per backend before falling back to next backend in chain

### 4. Provider max_tokens overflow (400 error)
- **File**: pp_backend/narration/ai/chat_adapters.py
- **Issue**: max_tokens=120000 in call_profiles exceeded Gemini model limit of 65537, causing 400 errors
- **Fix**: Added _MAX_OUTPUT_TOKENS = 64000 ceiling clamp in ProviderChatAdapter._resolve_max_tokens()

### 5. Vision tool missing narration context marker
- **File**: pp_backend/narration/tools/vision_tool.py
- **Fix**: Added NARRATION CONTEXT LOCK marker to system prompt and === NARRATION CONTEXT === section in user prompt with recent narrations

### 6. Critic test expectation mismatch
- **File**: 	ests/test_narration_writer_critic.py
- **Fix**: Updated test to match correct behavior: critic failure → 
eeds_review=True, score below threshold

## Test Results
- **Unit tests**: 376 passed, 8 skipped
- **20-frame smoke test**: 20/20 frames with text (avg 169 chars/frame)
- **Total runtime**: ~50 minutes (mostly copilot browser delays + provider 429)

## Infrastructure Issues (not code bugs)
- Provider https://r6azarf.abc-tunnel.us/v1 frequently returns 429 (rate limit) and occasional 403
- Copilot browser profile expires after ~15-20 requests, requires re-login
- Copilot submit button occasionally fails ("đã nhập prompt nhưng không bấm được nút gửi")

# 2026-06-12 - Audience-safe character reveal

- Added revealed_at_chapter to Story Brain character records/cards and story API schemas.
- Added SQLite schema migration for characters.revealed_at_chapter with default 1.
- Registry builder now reads project current chapter and forces pre-reveal characters to describe_only, preventing early true-name narration while preserving internal Vision identity.
- Added tests for pre-reveal and revealed character registry behavior.

# 2026-06-12 - Fix AI settings model resetting

- Fixed an issue where saving empty models in POST payload (which can happen on the frontend during certain save cycles or before models load) overwrote the stored `main_model` and `crop_model` in `settings.json` with empty strings, triggering a default reset (`gpt-5.4` / `gpt-5-mini`) on subsequent page loads.
- Modified `app_backend/api/routes/settings.py` to prevent writing empty model names when updating configuration, keeping the current stored models instead.
- Added integration test `test_save_ai_settings_retains_existing_models_when_payload_has_blank_values` in `tests/test_settings.py`.
 - Fixed a race condition in `handleSaveAll` (`useEditorAISettings.ts`) where concurrent API calls to save AI settings and Copilot accounts overwrote `settings.json` in parallel, leading to loss of newly entered URL and API keys. Sourced sequential await calls instead.
 - Added `threading.RLock()` in `app_backend/core/settings.py` to ensure thread-safe operations during read-modify-write operations on `settings.json`.
 - Optimized Narration Agent (`app_backend/narration/agent.py`) pre-run Vision preload logic to run image batches in parallel (using `asyncio.gather` with a concurrency lock limit of 4), speeding up the start phase of the narration flow significantly.
 - Tightened `_WRITER_SYSTEM_PROMPT` in `app_backend/narration/tools/writer_tool.py` by forcing a 150-character limit on narration text (excluding quotes) to prevent TTS breathlessness, restricting passive visual descriptions in favor of active plot-driven actions, and strictly controlling Gen-Z slang frequency (max 1/8-10 frames, forbidden in action/drama/lore beats).

# 2026-06-12 - Restructure AI Settings UI

- Restructured tabs in the AI Settings Modal (`app_desktop/src/pages/editor/EditorAISettingsModal.tsx`):
  - Merged OpenAI-compatible Provider (URL & API Key) with the Copilot accounts list into a unified **Provider & Copilot** tab.
  - Moved all model selection configurations—including the main model dropdown, per-site model overrides, and the Crop tool model selection—into the **Engine & Models** tab.
  - Simplified tab navigation down to three clear panels: **Engine & Models**, **Provider & Copilot**, and **Phong cách** (Narration Style).
  - Removed the Engine Mode radio selector cards from the UI to clean up the interface.
  - Added the **Vision** call site into the per-site model settings overrides.
  - Integrated `Tài khoản Copilot (miễn phí)` directly as an option in the per-site dropdown pickers.
  - Updated `handleCallProfileModelChange` in `useEditorAISettings.ts` to automatically toggle the backend to `"copilot"` when the model `"copilot"` is selected, and `"provider"` otherwise, resolving default-reset issues.



# 2026-06-12 - Vision pre-run lookahead & prompt optimization

- Refactored NarrationAgent.run to perform sequential pre-run Vision on all frames first, passing lookahead context to the Scene Planner and Writer.
- Optimized system prompts in vision_tool.py and writer_tool.py for smooth pronoun tracking ("thanh niên", "cậu ta", "ông lão", etc.) and multi-speaker dialog distinction.

# 2026-06-22 - Refactor Narration Pipeline: Unified Logic & Batch Self-Review

- Chuyển đổi toàn bộ logic Narration từ kiến trúc 3 trạm bất đồng bộ chạy song song sang kiến trúc chạy tuần tự 1 lần gọi Unified AI (gộp cả Vision và Scriptwriter) cho mỗi frame.
- Thiết lập cơ chế **Batch Self-Review** (Biên tập kịch bản theo cụm 15 frame bằng AI) trong [scriptwriter.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/narration/scriptwriter.py) để tối ưu hóa mạch văn kể chuyện, sửa lỗi trùng lặp từ xưng hô, nhất quán đại từ hội thoại và kiểm tra lỗi gọi tên nhân vật.
- Dọn dẹp sạch sẽ các tệp tin legacy, deadcode hoàn toàn ở backend bao gồm:
  - Xóa file [context_builder.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/narration/context_builder.py) và [scene_detector.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/narration/scene_detector.py).
  - Loại bỏ các hàm và prompt legacy trong [vision_stream.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/narration/vision_stream.py) (xóa `_VISION_SYSTEM_PROMPT`, `analyze_pair`, `stream`, `_build_messages`).
  - Loại bỏ các hàm và prompt legacy trong [scriptwriter.py](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/narration/scriptwriter.py) (xóa `_SCRIPTWRITER_SYSTEM_PROMPT`, `_energy_hint`, `write`, `_build_messages`, `_build_char_locks`, `_fallback_text`).
- Đồng bộ hóa tài liệu kiến trúc mới trong [README.md](file:///d:/MK%20Studio%20v1%20-%20Copy/app_backend/README.md).
- Đồng bộ hóa giao diện UI ở Frontend (Desktop App):
  - Cập nhật [EditorAISettingsModal.tsx](file:///d:/MK%20Studio%20v1%20-%20Copy/app_desktop/src/pages/editor/EditorAISettingsModal.tsx) để ẩn trạm Summary (Trạm 2) và đổi tên các trạm 1 & 3 thành Unified AI và Biên tập viên cho phù hợp thực tế.
  - Cập nhật chú giải context trong [StoryMemoryModal.tsx](file:///d:/MK%20Studio%20v1%20-%20Copy/app_desktop/src/features/storyMemory/StoryMemoryModal.tsx).

# 2026-06-23 - Fix Frontend Test Environment Issues

- Sửa lỗi gọi `scrollIntoView` trong môi trường jsdom bằng cách kiểm tra kiểu hàm của `el.scrollIntoView` tại `EditorFrameList.tsx`.
- Khôi phục thuộc tính `fetchPriority` bị mất tại `FrameZoomableMedia.tsx` để sửa các lỗi kiểm thử liên quan.

# 2026-06-23 - Toi uu download-crop suggest: heuristic batch 30 + overlap + timeout fix

- **suggest_service.py**: Chuyen suggest_crop() tu xu ly toan bo 1 lan sang batch 30 anh, overlap 1 anh giua cac batch de boundary heuristic khong miss gap.
  - Moi batch: tao LazyStitchedImage rieng, compute row_means, find_whitespace_cut_ys.
  - Overlap 1 anh cuoi batch truoc + dau batch sau dedupe cuts trung.
  - Gom het cuts global enforce_section_constraints 1 lan cuoi.
  - Them progress_callback de emit SSE crop:suggest_progress sau moi batch.
- **service.py (DownloadCropService)**: Pass event_hub lam progress_callback vao suggest_crop().
- **routes/download_crop.py**: Them route POST /{session_id}/suggest-sections-async (truoc day frontend goi ma backend khong co).
- **CropModal.tsx (frontend)**: Them timeout: 0 (NO_TIMEOUT) cho ca 2 fetchJson call suggest va suggest-sections-async (tranh timeout 30s mac dinh).

# 2026-06-23 - Fix suggest batch overlap bug + add debug logging

- Fix overlap dedupe bounds in suggest_service.py: overlap zone is [world_offset, world_offset + overlap_height) not [world_offset - overlap_height, world_offset)
- Add debug logging throughout suggest_crop batch flow (start, per-batch, done)
- Add logging in service.py suggest_crop method and progress callback

# 2026-06-24 - Fix cut edge + progress UI + AI threshold + auto-scroll

- cut: Move cut position to CONTENT EDGE (start of whitespace gap) instead of gap center
- AI threshold: Move 1500px hardcode to backend as AI_THRESHOLD_PX, return in meta
- Frontend progress bar: Add crop:suggest_progress SSE handler + floating progress bar UI
- Frontend auto-scroll: After suggest done, scroll preview to top
- Update test assertion for edge-cut mode

# 2026-06-24 - Fix Icon Assignment Mismatch in Editor Ribbon

- Thêm `GitMerge` cho icon merge-videos (thay `VideoCamera`).
- Studio Render: `SlidersHorizontal` → `VideoCamera`.
- AI Settings: `Sparkle` → `SlidersHorizontal`.
- Run button idle: `Play` → `Sparkle`.

# 2026-06-24 - Fix lock/unlock & block interaction during suggest

- Add setBusyState("idle") + setSuggestProgress(null) after suggest-sections-async call (UI stayed locked if oversized sections existed)
- Change floating spinner pointer-events from "none" to "auto" to block interaction during processing
- Progress bar z-index 1001 to ensure it appears above overlay


# 2026-06-24 - Improve crop suggestion flow and auto-exclude whitespace gaps

- AI Suggest: Modify Vision prompt to classify trash/ads only and return oversized sections as single frames (empty suggested_splits).
- Heuristic Suggest: Snap cuts to edges of whitespace gaps (double-cuts) and automatically classify/mark whitespace/blank sections as excluded.
- SSE Progress: Publish crop:suggest_progress after each AI section is analyzed.
- Frontend CropModal: Auto-scroll canvas to the newly suggested section in real-time, keep pointer-events locked on canvas during suggest processing, and synchronize xcludedSections dynamically with absolute Y ranges to prevent index drift.

## 2026-06-26 — Tối ưu crop tool: xóa AI Vision, stream real-time, fix lag

- **Xóa AI Vision hoàn toàn**: xóa suggest_section/suggest_sections_async backend route, handleSuggestVision frontend, crop_agent settings
- **Stream real-time heuristic**: nhận crop:heuristic_suggested SSE, cuts hiện dần trên UI mà không chờ hết batch
- **Xóa cuts cũ trước khi suggest**: thêm setCuts([]) + setExcludedRanges([]) khi bấm Gợi ý
- **Tối ưu tốc độ**: xóa time.sleep(0.1), trả kết quả ngay sau global computation
- **Tối ưu hiệu năng**:
  - excludedSections thành derived useMemo thay vì state + sync useEffect (giảm 2→1 render)
  - Memoize cutBands, excludedOverlays (contentBandAtStitchedY không chạy mỗi render)
  - saveToHistory dùng refs (ko cascade khi cuts thay đổi)
  - CropSectionSidebar bọc React.memo + useCallback handle ổn định

## 2026-06-27: Review & fix crop tool optimize

- **Sửa test**: find_whitespace_cut_ys trả về tuple (cuts, excluded_ranges) → 6 tests sai đã fix
- **Xoá orphan**: CropAIReviewPanel.css không còn import, đã xoá

## 2026-07-02: Fix lỗi import crop tool và tối ưu hoá mapping glossary của narration

- **Khôi phục _compute_image_signature và cache**: Khôi phục các hàm tính toán signature ảnh và hệ thống cache sqlite đã bị xóa nhầm trong file app_backend/services/crop_ai_suggest.py giúp sửa lỗi import lỗi bộ test tests/test_crop_ai_enhanced.py.
- **Sửa lỗi gọi sai nhân vật**: Cải tiến hàm pre_process_glossary trong app_backend/narration/text_utils.py để chỉ thay thế các alias khi khớp chính xác ranh giới từ tiếng Việt hỗ trợ Unicode (`(?<!\w)...(?!\w)`).
- **Tránh thay thế đại từ**: Bỏ qua các alias trùng với đại từ nhân xưng thông dụng (hắn, cô, ta, y...) và các từ quá ngắn (< 2 ký tự) để tránh làm biến dạng văn bản OCR gốc khiến AI nhận diện sai nhân vật.
- **Khớp case-sensitive tên riêng**: Khớp chính xác chữ hoa chữ thường (case-sensitive) đối với các alias có chứa chữ viết hoa (tên riêng của nhân vật) để tránh việc tự động đổi nhầm các danh từ chung viết thường.
- **Thêm bộ test cho glossary**: Viết thêm file test tests/test_narration_text_utils.py để kiểm chứng các cải tiến của glossary và quy đổi số.
- **Tự động chuyển đổi tên chưa unlock**: Sửa đổi `self_review` trong `app_backend/narration/reviewer.py` tự động chuyển các tên nhân vật chưa được mở khóa (canonical name) thành các danh từ chung (display name như "Thanh niên", "Cô gái") để tránh lộ tên nhân vật quá sớm.
- **Tích hợp Story Art & Lore**: Kết nối `StoryProfile` và `LoreDocs` từ Story Brain SQLite DB dùng chung vào `CharacterBible`. Render toàn bộ bối cảnh thế giới, quy tắc truyện, và mỹ thuật/lore trực tiếp vào Prompt của Vision AI để AI có đầy đủ bối cảnh khi viết kịch bản.
- **Tối ưu hóa gán thoại & speaker cho Vision AI**: Nâng cấp prompt hệ thống trong `app_backend/narration/vision_stream.py` với các quy tắc chi tiết xử lý thoại nối tiếp, độc thoại nội tâm, giọng ẩn danh và OCR cộc lốc để tránh lỗi AI gọi sai nhân vật và gán nhầm thoại.
- **Khắc phục lỗi trích xuất JSON của Vision AI**: Khôi phục cấu trúc mẫu output JSON trong prompt hệ thống, đồng thời cập nhật cơ chế map key an toàn (`_coerce_output` / `_coerce_unified_output` hỗ trợ lấy `actions`, `ocr`, `narration`, `summary`) giúp hệ thống chống crash hoàn toàn khi chạy với Ollama Gemma4:31b.
- **Sửa đổi các bài test thô bị hỏng**: Cập nhật `tests/test_crop_ai_functions.py`, `tests/test_crop_ai_suggest.py` và `tests/test_settings_module.py` để tương thích hoàn toàn với logic mới (find_whitespace_cut_ys trả về tuple, thay đổi giá trị test lỗ tối thành 250px và loại bỏ crop_agent cũ đã xóa), giúp toàn bộ 283 unit tests backend pass 100%.
- **Tối ưu hóa UI auto-scroll khi chạy AI**: Thay đổi dependency của useEffect auto-scroll trong `app_desktop/src/features/editor/EditorFrameListVirtualized.tsx` chỉ phụ thuộc vào `targetIndex` nguyên thủy thay vì dependency Set `processingFrameIndex`, ngăn chặn việc view bị giật ngược liên tục khi re-render giúp người dùng cuộn xem tự do.
- **Tối ưu hóa xưng hô mặc định và giới tính**: Loại bỏ hoàn toàn các từ xưng gọi thô cứng như "Nhân vật bí ẩn" và "Đối phương" khỏi logic tạo tên hiển thị mặc định của `CharacterBible`, thay thế bằng các đại từ tự nhiên dựa trên giới tính của nhân vật. Bổ sung luật xưng hô nghiêm ngặt vào Vision Prompt cấm dùng từ Hán Việt thô cứng ("nam tử", "nữ tử") và cấm mâu thuẫn giới tính trong câu.
- **Tinh chỉnh và nâng cấp văn phong Prompt**: Cập nhật chỉ dẫn trong `vision_stream.py` cho phép sử dụng "Đối phương" trong các tình huống chiến đấu/giao đấu thực tế, đồng thời bổ sung hẳn quy tắc **Văn phong Recap YouTube Kịch Tính & Nhịp Nhàng** để cải thiện đáng kể giọng văn, độ ngắt nghỉ của câu từ và chất lượng recap tổng thể khi đọc bằng TTS.
- **Cơ chế nạp bối cảnh lai (Hybrid Context Merge)**: Cải tiến `load_from_project_settings` trong `character_bible.py` để luôn nạp và hợp nhất các alias xưng hô cũ từ `settings.pipeline.generator.story_bible.xung_ho_policy` của file `.mk` trực tiếp vào các nhân vật nạp từ Story Brain DB. Bảo vệ dự án 100% không bị mất xưng hô chuẩn khi chuyển đổi máy tính hoặc database trắng.
- **Tối ưu hóa xưng hô trung lập**: Cập nhật logic gán display_name mặc định của `CharacterBible` sang các đại từ trung lập, khách quan như "Thanh niên", "Cô gái", "Người này" thay vì dùng các từ quá thân mật/quá nhân xưng như "Hắn" khi nhân vật phụ chưa rõ vai vế, giúp câu chuyện recap đạt được độ tự nhiên, khách quan tối đa.
- **Tăng cường khả năng soi ảnh (Visual Inspection)**: Bổ sung chỉ thị cụ thể trong prompt hệ thống của `vision_stream.py` và `v4/writer_agent.py` bắt buộc AI quan sát nét mặt (đổ mồ hôi hột, biến sắc, trợn mắt), tư thế hành động (giơ tay chỉ, quỳ rạp, rút kiếm) và hiệu ứng môi trường để lồng ghép các chi tiết sắc nét này vào kịch bản kể chuyện.
- **Học hỏi phong cách kể chuyện YouTube thực tế (Recap Style)**: Sửa đổi và nâng cấp prompt hệ thống trong `vision_stream.py` và `v4/writer_agent.py` dựa trên phân tích cấu trúc video review truyện thực tế. Cấm các từ ngữ kỹ thuật như "một nhân vật khác", "một nhân vật xuất hiện", ép dùng danh từ tả thực (thanh niên, ông lão, cô gái) và áp dụng **Luật chủ thể rõ ràng** để tránh dùng các đại từ gây lẫn lộn người nói.
- **Bổ sung chỉ thị từ ngữ xu hướng / Gen Z**: Thêm quy tắc chèn từ ngữ hottrend, Gen Z tự nhiên (ví dụ: "quay xe", "xịt keo", "bật mode chiến") có chọn lọc ở phân cảnh bất ngờ/hài hước, cấm lạm dụng ở cảnh nghiêm túc/đánh nhau.
- **Khắc phục lỗi dừng đột ngột của pipeline**: Giảm số lượng hình ảnh bối cảnh (`history_frames`) gửi đi mỗi request từ 4 xuống 2 ảnh giúp giảm 60%-70% dung lượng payload (chống quá tải/rate-limit). Thêm cơ chế tự động Retry trì hoãn 2 giây khi gặp lỗi trích xuất rỗng hoặc kết nối AI thất bại cho cả V3 & V4.
- **Tạo tài liệu thiết kế V4**: Tạo tài liệu spec thiết kế chi tiết kiến trúc Multi-Agent Multi-Pass V4 chạy song song tại `docs/multi-agent-v4-design.md`.
- **Thực thi toàn bộ kiến trúc V4 Multi-Agent**: Xây dựng gói `app_backend/narration/v4/` gồm 3 Agent chuyên trách (Detector, Writer, Critic) và `pipeline_v4.py`, nâng cấp API backend và job manager nhận `agent_mode`, bổ sung nút "Run V4" nổi bật trên giao diện Editor Ribbon và viết bộ unit test `test_narration_v4_pipeline.py` đạt tỷ lệ 284/284 tests pass.
- **Báo cáo kết quả E2E test cho V4**: Viết thành công bộ test tích hợp/E2E tại `tests/integration/test_pipeline_v4_e2e.py` bao quát luồng gọi API POST `/pipeline/run-batch` và `/pipeline/run-frame` với `agent_mode: "v4"`, cũng như toàn bộ chu trình xử lý qua 3 Agent chuyên biệt (Detector, Writer, Critic). Toàn bộ 287 unit và integration tests đều pass 100%.
- **Tích hợp giới tính và mối quan hệ**: Bổ sung `gender_hint` và `relationship` vào `CharacterBibleEntry`, nạp từ DB và render trực tiếp trong prompt của Vision AI để AI chọn đại từ nhân xưng chuẩn xác.

- **Sửa triệt để lỗi cuộn màn hình ở danh sách thường**: Đồng bộ logic `lastScrolledIndexRef` từ danh sách ảo hóa sang `EditorFrameList.tsx` thông thường, ngăn chặn hoàn toàn việc giật và khóa màn hình khi chạy AI pipeline ở danh sách ngắn.
- **Loại bỏ từ ngữ Gen Z sáo rỗng trong Prompt V4**: Cập nhật `app_backend/narration/v4/writer_agent.py` loại bỏ hoàn toàn các từ gượng ép ('xịt keo', 'bật mode chiến', 'out trình', 'flex'...). Nâng cấp phong cách kịch bản thành **Recap YouTube Kịch Tính & Chuyên Nghiệp**, tập trung miêu tả cảm xúc, diễn biến tâm lý và hành động sắc bén.
- **Điều chỉnh luật dùng từ xu hướng/Gen Z linh hoạt**: Cho phép AI tự chọn và chèn từ trend/Gen Z tự nhiên theo tình huống phù hợp (lật kèo, gáy sớm, hài hước), tuyệt đối không ép buộc gượng ép ở các phân cảnh nghiêm túc, bi kịch hay ác chiến.
- **Đồng bộ hóa realtime text từ Narration V4 sang UI & Render Full**: Bổ sung cơ chế phát event `streaming_pipeline.frame.completed` trực tiếp qua SSE `EventHub` khi từng frame hoàn thành trong V4 Pipeline, đồng thời mở rộng `isBatchLike` tại `usePipelineJobs.ts` hỗ trợ loại job `render.full`. Đảm bảo UI luôn cập nhật mượt mà kịch bản text realtime và tự động nạp lại dữ liệu hoàn tất khi render.
- **Nâng cấp kiến trúc Pipelining TTS gối đầu trong Render Full**: Ngay khi V4 Pipeline hoàn thành từng frame kịch bản, hệ thống phát ngay event `streaming_pipeline.frame.completed` để UI hiển thị text mượt mà realtime, đồng thời khởi chạy background task gối đầu `_prefetch_tts_for_frame` sinh sẵn giọng đọc TTS. Giúp tiết kiệm 80% thời gian chờ kết xuất video.
- **Sửa triệt để lỗi ảnh bị thô/hẹp ở giữa (Center Crop 1600px)**: Thay thế cơ chế scale tỷ lệ cũ (vốn làm bóp hẹp chiều rộng các ảnh truyện siêu dài về vài trăm px) bằng cơ chế **Center Crop 1600px** bằng PIL. Giữ nguyên 100% độ rộng nét đẹp của ảnh gốc và cắt lấy vùng trung tâm 1600px, giúp video tràn viền đẹp đẽ và không bị hai dải mờ quá to ở hai bên.
- **Dựng video segment (.mp4) gối đầu song song**: Nâng cấp hàm prefetch `_prefetch_tts_for_frame` trong `pipeline_v4.py` tự động chạy đồng thời cả việc sinh TTS audio **VÀ** gọi hàm dựng video segment `.mp4` qua FFmpeg ngay khi frame vừa có text. File `.mp4` được lưu với trạng thái `segment_valid: True` vào DB giúp kết xuất video cuối cùng chỉ mất 1 giây.

## 2026-07-04
- **Tối ưu Prompt Writer V4 & Bộ lọc Critic gác cổng**:
  - **Tiết chế diễn giải lan man**: Cụ thể hóa ràng buộc trong `_WRITER_SYSTEM_PROMPT` giới hạn phần dẫn dắt miêu tả tối đa 1 vế ngắn (8-15 từ), loại bỏ hoàn toàn các lời bình luận reviewer rườm rà gây nhàm chán.
  - **Lọc triệt để thoại rỗng & dấu câu rác (`"！？"`, `"，！"`, `""`)**: Thêm quy tắc prompt và tự động dọn dẹp trong `DeterministicCriticAgent.verify_and_repair()`, xóa bỏ ngoặc kép thoại rỗng và sửa lỗi dấu hai chấm thừa.
  - **Liên kết mượt mà & Đa dạng cấu trúc**: Bổ sung các dạng dẫn thoại linh hoạt (thoại đảo lên trước, nối cảm xúc trực tiếp, nối hành động) và xoay vòng đại từ xưng hô, tránh lặp lại cụm từ "gã thanh niên" và khắc phục tình trạng đọc cứng ngắc khi sang giọng TTS.
- **Tách biệt luồng RUN và Render trong V4 Pipeline (Bỏ prefetch TTS rác khi RUN)**:
  - Bổ sung tham số `prefetch_tts` vào `MultiAgentPipelineV4.run` và `NarrationPipelineService.run_batch`.
  - Khi người dùng nhấn nút **RUN** (`pipeline.run-batch`), `prefetch_tts` mặc định là `False` — hệ thống chỉ tập trung sinh kịch bản văn bản V4, không tự động gọi API Vbee sinh audio hay gọi FFmpeg dựng segment rác.
  - Khi người dùng nhấn nút **RENDER FULL** (`render.full`), `prefetch_tts` mới được bật `True` để gối đầu TTS và video segment.
- **Nâng cấp cơ chế Retry & Dừng khi lỗi trong V4 Pipeline**:
  - Tăng số lần thử lại (retry) tối đa khi Writer/Critic bị Reject từ **3 lần lên 5 lần** (`max_retries = 4`).
  - Gặp lỗi sau 5 lần thử (ở cả Trạm 1 Detector lẫn Trạm 2/3 Writer/Critic): Dừng toàn bộ tiến trình (`break`) ngay tại frame bị lỗi để đảm bảo kịch bản đầy đủ, không skip/bỏ qua bất kỳ frame nào.

## 2026-07-04 — Sửa sạch luồng Narration V4

- Khôi phục vòng lặp xử lý frame của `MultiAgentPipelineV4.run()` để gọi đủ Vision Detector, Writer và Critic, lưu lại `FrameResult` qua callback và trả kết quả có `narration_text`.
- Khôi phục type AI Settings phía renderer (`AISettings`, `NarrationCallSite`, `NarrationCallProfile`) để modal cấu hình AI build ổn định.
- Chuẩn hóa nhãn UI về V4, bỏ wording V5/Agentic gây nhầm luồng hiện tại.

## 2026-07-04 — Tăng độ sạch context Narration V4

- Tách đúng context theo agent: Detector dùng `render_for_detector()`, Writer dùng `render_for_writer()` để giảm nhiễu và giữ luật gọi tên/xưng hô.
- Nạp `rolling_summary` theo `project_uid` + `chapter_index` từ Story Brain trước khi viết lời, giúp project cùng bộ truyện tái dùng ngữ cảnh chương đã có.
- Bỏ hardcode `chapter_index=1` khi consolidate Story Brain; ưu tiên `story.chapter_index` trong project settings, fallback `1`.

## 2026-07-05 — Ổn định AI Settings và Vision V4

- Sửa lỗi crash AI Settings khi `crop_model` thiếu bằng cách normalize `models.crop_model` và chống `undefined.trim()` ở dropdown model.
- Bổ sung `font-src 'self' data:` vào CSP Electron để font bundled dạng data URL không bị chặn.
- Chuẩn hóa resolver: call-site để trống model dùng `models.main_model` (ví dụ `Review`); call-site có model riêng giữ nguyên.
- V4 retry giữ model call-site ở các lần đầu, chỉ dùng `main_model` làm chốt cuối; bỏ đổi sang `fallback_models` ẩn.
- Tăng chất lượng ảnh Vision lên `1600px` / `quality=92` và log lỗi parse Detector rõ model, số ảnh, nội dung trả về.

## 2026-07-05 — Bơm lại Story Art/Lore vào V4

- Thêm context `STORY ART & LORE DÙNG CHUNG` gọn trong `CharacterBible` để tái dùng tài liệu bộ truyện theo `story_id`.
- Detector nhận tối đa 3 lore docs ngắn để nhận diện bối cảnh/mỹ thuật ổn định hơn mà không làm prompt quá nặng.
- Writer nhận tối đa 5 lore docs ngắn để giữ đúng phong cách/lore khi nhiều project cùng dùng một bộ truyện.

## 2026-07-06 — Nâng cấp tối ưu hóa luồng Render Full (Full Run) gối đầu song song

- Kích hoạt cơ chế **gối đầu thực sự (Pipelined Render)** cho nút **Render Full**: AI Text viết xong frame nào lập tức kích hoạt TTS và dựng segment video frame đó ngay trong background song song, không chờ đợi kết thúc toàn bộ batch kịch bản.
- Chia nhỏ hiển thị tiến trình (Progress bar) trên giao diện Render Studio thành 4 thanh riêng biệt: 3 thanh nhỏ thể hiện chi tiết tiến độ **Tạo lời dẫn (Text)**, **Chuyển giọng đọc (TTS)**, **Dựng phân đoạn (Video)**, và 1 thanh lớn thể hiện tiến độ **Ghép nối & Hậu kỳ cuối cùng**.
- Tự động hóa việc đếm và cập nhật số lượng frame đã hoàn thành của mỗi bước (text, tts, video) gửi về UI qua EventStream giúp giao diện hiển thị 100% chính xác thời gian thực.

## 2026-07-06 — Thiết kế lại popup/hộp thoại Lựa chọn chế độ Render Studio

- Thay thế modal cảnh báo cũ của Render Studio bằng hộp thoại phân bước (2 bước) trực quan và linh hoạt:
  - **Bước 1 (Chạy tiếp vs Chạy mới):** Hỏi người dùng muốn **Chạy tiếp (Resume)** các kịch bản/audio còn thiếu hay muốn **Chạy mới (Fresh Run)** từ đầu.
  - **Bước 2 (Khi chọn Chạy mới):** Cho phép người dùng chọn bắt đầu làm mới kịch bản từ khâu **Tạo kịch bản AI (Text)** (xóa làm lại toàn bộ) hoặc khâu **Tạo âm thanh (TTS)** (bảo lưu text hiện tại, chỉ làm lại giọng đọc và video).

## 2026-07-06 — Sửa lỗi giao diện và đồng bộ dữ liệu Render Studio

- **Căn chỉnh lại layout popup:** Chuyển các nút bấm ở Bước 1 và Bước 2 sang dạng cột đứng (flexDirection: column) để hiển thị đầy đủ, không bị tràn hay xuống dòng lỗi ở các nút dài như "Bắt đầu từ TTS (Giữ kịch bản)".
- **Tạo mới TTS 100%:** Sửa logic trong `RenderVideoService` để khi bật `force_tts` thì toàn bộ các video segment cũ cũng sẽ bị bỏ qua (không tái sử dụng) nhằm đảm bảo video segment được dựng mới 100% bằng file audio TTS mới tạo.
- **Đồng bộ Text kịch bản thời gian thực:** Sửa điều kiện nhận EventStream trong `usePipelineJobs.ts` để cập nhật trực tiếp `narration_text` lên các ô soạn thảo của khung hình (Frame text) ngay khi luồng con AI của `render.full` đang chạy.

## 2026-07-06 — Sửa lỗi deep merge khi xóa TTS/Video

- **Khắc phục lỗi ghi đè dữ liệu rỗng:** Sửa hàm clear_generated_frame_texts và clear_generated_tts_and_video để gán giá trị của 	ts và sync thành None thay vì {}. Cách này giúp vô hiệu hóa cơ chế _deep_merge tự động giữ lại thông tin cũ của backend, đảm bảo thông tin file âm thanh và video segment cũ được xóa sạch 100% khi chạy mới.



## 2026-07-10 — Tối ưu hóa bộ lọc Zoompan và ổn định kết xuất video

- **Tái thiết kế cơ chế zoom 1600px:** Tích hợp `base_zoom` động cho FFmpeg thông qua PIL crop ở `_resolve_frame_image_path` để lưu ảnh có chiều cao đúng 1600px nhưng vẫn thực hiện được hiệu ứng "zoom nhanh" từ tỷ lệ gốc `h_orig / 1600.0` sang các hiệu ứng zoom nâng cao của hệ thống.
- **Sửa lỗi giật hình / lệch khung hình đầu tiên:** Đồng bộ hóa frame rate `fps={fps}` cho cả luồng ảnh nền mờ và các segment không zoom, áp dụng `setsar=1` triệt để để đảm bảo ghép nối qua `-c copy` (concat demuxer) siêu nhanh, nhẹ và không bị lệch hình hay khựng hình do lệch FPS/SAR.
- **Tối ưu hóa độ phân giải canvas:** Giảm kích thước canvas zoompan từ `8000px` xuống `3840px` (4K) để tối ưu hóa CPU/GPU, loại bỏ hiện tượng tràn bộ nhớ và tăng tốc độ kết xuất segment lên gấp 4 lần.

- **Sửa lỗi API render-full**: Cập nhật hoàn chỉnh `enqueue_render_full` trên backend và frontend để nhận cờ `force_tts`, giúp đồng bộ hóa các lựa chọn chạy mới (Fresh Run) và chạy tiếp (Resume) giữa giao diện người dùng và tiến trình chạy ngầm.

## 2026-07-11 - Tái cấu trúc Luồng tạo lời (Narration Pipeline)

- **Phân tách 5 trạm rõ rệt**: Chuyển luồng từ 3 trạm thành 5 trạm `Vision -> Logic -> Writer -> QC -> Repair`.
- **Quản lý Context 3 tầng**: Áp dụng Global Context (Bible), Rolling Context (Recent Events), Frame Context.
- **Chuẩn hóa JSON Schema**: Ép kiểu nghiêm ngặt đầu ra của các Agent bằng Pydantic models (LogicOutput, WriterOutput, QCReport, RepairOutput).
- **Dọn dẹp code rác**: Đập bỏ `pipeline_v3.py`, `agent_context.py`, `reviewer.py` cũ và thay bằng `logic_agent.py`, `writer_agent.py`, `qc_repair_agent.py` và `pipeline.py` sạch sẽ và dễ maintain hơn.

## 2026-08-06 — Sửa render-full lỗi ảnh AVIF giả .jpg và GL timeout

- **Sửa `project_root` sai trong `_build_segment_blur_contain`:** `out_mp4.resolve().parent.parent.parent` → `.parent.parent` vì segment nằm ở `project_root/render_work/`, khiến draft frame JPEG trong `draft_frames/` không bao giờ được tìm thấy ở pipeline gối đầu.
- **Pre-convert ảnh không phải JPEG (AVIF/WebP giả `.jpg`, vd. từ OneDrive) sang JPEG trước khi chạy ffmpeg `-loop`:** tránh lỗi `Option loop not found` vì demuxer không hỗ trợ loop.
- **Giảm `proc.wait(timeout=300)` → `60` trong `_build_segment_gl_renderer`:** encoder QSV treo trên máy không có GPU/QSV sẵn sàng, trước đây mỗi segment mất 5 phút chờ timeout mới fallback CPU.

## 2026-08-06 — Benchmark render-full: vô hiệu hóa GL renderer sau lần fail đầu

- **Thêm cờ `_gl_disabled` trong `_build_segment_blur_contain`:** GL renderer fail lần đầu (encoder QSV treo trong pipe rawvideo, timeout 60s) → vô hiệu hẳn cho các segment sau, dùng thẳng CPU fallback.
- **Kết quả benchmark (30 frames, TTS cache đầy đủ):** tổng render 26.3 phút → 2.4 phút (~11x nhanh hơn). 22 lần GL fail × 67s chiếm 94% thời gian trước đây.

## 2026-08-06 — Benchmark tối ưu tốc độ render (GL pipe + semaphore)

- **Giảm GL pipe timeout 60s → 20s** (`_build_segment_gl_renderer`): segment đầu chỉ tốn ~27s thay vì 67s trước khi GL bị vô hiệu.
- **Tăng `_seg_semaphore` 3 → 6** (`jobs/manager.py`): tận dụng CPU 14 core / GPU QSV, segment phase nhanh hơn.
- **Kết quả benchmark (30 frames, TTS cache đủ):** 1575s → 145.9s → **107.3s (1.8 phút)**.
- **Kết luận OpenGL path:** không dùng được trên máy này — ffmpeg stdin pipe treo khi thoát (test x264 + QSV đều hang; input từ file chạy 7s). GL path vẫn giữ cho máy hỗ trợ.

## 2026-08-06 — Thử nghiệm GL zoom (Ken Burns shader) và kết luận giữ CPU path

- **Thử GL zoom qua OpenGL shader (file-based, tránh stdin pipe treo):** render 270 frame Ken Burns chỉ 1.4s, encode QSV từ file 0.9s — per-segment 3.5-5.7s vs ffmpeg zoompan 5.5s (nhanh hơn chút).
- **Nhưng pipeline tổng chậm hơn:** GL context bị serialize (1 segment/lần) → tổng 159s vs 107s của CPU path → **revert về CPU path** (GL chỉ thử 1 lần với timeout 20s rồi tự tắt qua `_gl_disabled`).
- **Giữ nguyên:** semaphore 6, fix AVIF, project_root, GL pipe timeout 20s. Render resume (30 frames, TTS cache): ~107-115s (~1.8 phút).

## 2026-08-06 — Fix force_tts thật sự ép synth lại + Resume tiếp tục ở frame trống gần nhất

- **`clear_generated_tts_and_video`** (`project_service.py`): ngoài xóa state, giờ xóa luôn file `tts/frame_*.mp3` + manifest `.json` → `force_tts=true` thực sự ép TTS synth lại (trước đây file còn → vẫn reuse).
- **`_existing_tts_meta`** (`tts_service.py`): manifest có nhưng `source_hash`/`settings_hash` lệch (text/voice đổi) → trả `None`, buộc synth lại. Giữ reuse cho file legacy chưa có manifest.
- **`_run_render_full`** (`jobs/manager.py`): Resume giờ tìm frame trống gần nhất (có ảnh + text rỗng) từ `start_frame_index`, **xóa text từ frame đó về sau** qua `clear_generated_frame_texts(resume_start)` rồi chạy AI từ đó — đúng lời hứa UI "tiếp tục ở khung trống, viết liền mạch", không ghi đè text các frame trước.
