# Requirements Document

## Introduction

`narration-pool-engine` mở rộng pipeline kể chuyện hiện tại của MK Studio v1 (đã đạt chất lượng "narrative" nhờ spec `narrative-context-engine` T1–T11) sang ba mục tiêu mới:

1. Cho phép user cấu hình nhiều tài khoản / nhiều API key cho từng nhà cung cấp AI (OpenAI-compatible và GitHub Copilot), và phân phối các giai đoạn (Vision, Summary, Context, Writer, Final Check, Repair) sang các pool khác nhau theo chiến lược ưu tiên + cooldown khi bị rate-limit.
2. Dọn dẹp toàn bộ code chết / luồng cũ (`hybrid_pipeline/`, `writer_sequential.py`, `vision_worker_pool.py`, `_director.py` chưa wire, route `/review-agent/hybrid-pipeline`, stub `AiSettingsPanel.tsx`, các nhánh `_is_fast_preset`, file tạm `tmp_*` ở root, các MD outdated, patch backup) để pipeline còn duy nhất `StoryAgentRuntime`.
3. Tăng độ "mượt mà, gắn kết frame và OCR" của lời kể bằng một AI Chunk Planner mỏng chạy 1 lần / window 15 frame, kết hợp với việc tinh chỉnh lựa chọn `must_include` theo `salience_score` và bắt buộc đa dạng connector trong post-process.

Tất cả thay đổi phải tương thích ngược với `settings.json` hiện tại (cấu hình `ai/settings_json` đơn vẫn chạy được sau migration ngầm) và không yêu cầu user đổi launcher `run.bat`. Spec này KHÔNG đụng vào `narrative-context-engine` (đã DONE), KHÔNG đổi mô hình Memory 4-tier, KHÔNG đổi kích thước window 15 frame.

Các requirement được nhóm theo 5 phase đã thống nhất với user: (P1) Cleanup, (P2) Multi-pool engine, (P3) AI Settings UI, (P4) Narrative coherence, (P5) Property-based tests.

## Glossary

- **Pool**: Một tập hợp credential / phiên truy cập AI dùng chung một provider, một model và một danh sách Account, được nhận diện bởi một Pool Key duy nhất. Pool Engine luân phiên chọn Account trong cùng một Pool theo chiến lược cấu hình.
- **Account**: Một credential cụ thể bên trong Pool. Với provider `openai_compatible`, mỗi Account gồm `base_url` + `api_key`. Với provider `copilot`, mỗi Account gồm browser profile / session đã đăng nhập GitHub Copilot.
- **Pool Key**: Định danh chuỗi duy nhất của một Pool trong cấu hình (ví dụ `vision_primary`, `writer_a`). Pool Key là khóa được Stage Routing tham chiếu.
- **Provider**: Loại AI backend của Pool. Trong scope spec này có hai giá trị: `openai_compatible` (OpenAI/DeepSeek/Together/Groq qua endpoint OpenAI-compat) và `copilot` (GitHub Copilot qua trình duyệt được điều khiển).
- **Stage**: Một giai đoạn trong pipeline `StoryAgentRuntime`. Spec này khóa danh sách stage hợp lệ là: `vision`, `summary`, `context`, `writer`, `final_check`, `repair`.
- **Stage Pool**: Pool đang được gán cho một Stage cụ thể tại thời điểm chạy. Một Stage có thể có nhiều Stage Pool ứng viên (theo Stage Routing) nhưng chỉ chọn một Pool cho mỗi tool call.
- **Stage Routing**: Cấu hình ánh xạ mỗi Stage sang một danh sách Pool Key có thứ tự ưu tiên giảm dần. Pool Engine duyệt danh sách này khi cần chọn Pool.
- **Cooldown**: Khoảng thời gian (giây) mà một Pool / Account bị tạm cấm chọn sau khi gặp lỗi rate-limit (HTTP 429) hoặc lỗi server (HTTP 5xx). Cooldown của Copilot account hiện đã mặc định 600s; Pool Engine cho phép override theo cấu hình.
- **Pool Engine**: Thành phần backend mới chịu trách nhiệm khởi tạo Pool, chọn Pool theo Stage, áp Cooldown, và failover sang Pool kế tiếp khi Pool ưu tiên không khả dụng.
- **Backward Compat Migration**: Quá trình đọc cấu hình `ai/settings_json` cũ (1 base_url + 1 api_key + main_model + crop_model + fallback_model) và tự động dựng lên schema mới `ai/pools[]` + `ai/stage_routing` ngầm để pipeline cũ vẫn chạy mà không bắt user sửa file.
- **Chunk Planner**: AI agent mỏng chạy một lần cho mỗi window 15 frame, đầu vào là `beat_map`, `tone_curve`, `arc_summary` từ ContextEngine + OCR + frame metadata, đầu ra là cấu trúc `beat_targets`, `character_arcs`, `tempo_plan` được pass vào prompt của Writer để tăng tính gắn kết.
- **Salience Score**: Điểm số đã có sẵn từ ContextEngine đo mức độ quan trọng của một frame trong window; spec này tinh chỉnh cách dùng score đó cho lựa chọn `must_include`.
- **Connector Diversity**: Ràng buộc post-process bắt buộc các từ nối / opener của các narration kế tiếp trong cùng một window không được lặp quá ngưỡng cấu hình.
- **Test Connection**: Hành động UI gọi backend kiểm tra một Pool (1 prompt nhỏ) và trả về OK / lỗi để user xác minh credential.
- **Pool Engine Settings**: Khối cấu hình mới `ai/pools[]`, `ai/stage_routing`, `ai/chunk_planner` trong `settings.json`.

## Requirements

### Requirement 1: Phase 1 — Xóa code pipeline chết

**User Story:** Là maintainer của MK Studio, tôi muốn xóa toàn bộ pipeline / route / stub không còn được tham chiếu, để codebase chỉ còn duy nhất `StoryAgentRuntime` và developer mới không bị nhầm khi đọc code.

#### Acceptance Criteria

1. THE Cleanup_Process SHALL xóa toàn bộ thư mục `app_backend/services/hybrid_pipeline/` (12 file: `engine.py`, `vision_batch.py`, `writer_batch.py`, `context_aggregator.py`, `post_processor.py`, `repairer.py`, `validator.py`, `frame_selector.py`, `telemetry.py`, `models.py`, `utils.py`, `__init__.py`).
2. THE Cleanup_Process SHALL xóa file `app_backend/services/writer_sequential.py`.
3. THE Cleanup_Process SHALL xóa file `app_backend/services/vision_worker_pool.py`.
4. WHEN Cleanup_Process kiểm tra `app_backend/services/story_agent/_director.py`, IF không có module nào trong mixin chain của `StoryAgentRuntime` import `_director`, THEN THE Cleanup_Process SHALL xóa file `_director.py`.
5. THE Cleanup_Process SHALL xóa endpoint `/review-agent/hybrid-pipeline` cùng handler tương ứng trong `app_backend/api/routes/review_agent.py` (vùng dòng 489–496) và xóa mọi tham chiếu tới `JobManager.enqueue_hybrid_pipeline`.
6. THE Cleanup_Process SHALL xóa file stub `app_desktop/src/features/editor/AiSettingsPanel.tsx` (chỉ chứa `export {}`).
7. THE Cleanup_Process SHALL xóa hằng số `preset = "agent"` hard-code trong `app_backend/core/settings.py:_normalize_ai_settings` và mọi nhánh `_is_fast_preset()` trong cây `app_backend/services/story_agent/`.
8. WHEN Cleanup_Process hoàn tất, THE Backend_Test_Suite SHALL chạy `python -m pytest tests -q` thành công không lỗi import / không lỗi route đăng ký.
9. IF bất kỳ module nào còn import tên đã xóa sau khi cleanup, THEN THE Cleanup_Process SHALL báo lỗi và rollback xóa file đó cho đến khi import được sửa.

### Requirement 2: Phase 1 — Xóa file tạm và tài liệu lỗi thời ở repo root

**User Story:** Là maintainer, tôi muốn dọn các file `tmp_*`, log, MD outdated và patch backup ở root để repo gọn và tránh nhầm lẫn với tài liệu hiện hành.

#### Acceptance Criteria

1. THE Cleanup_Process SHALL xóa toàn bộ file khớp pattern `tmp_backend_*.log` ở repo root (`tmp_backend_8768.log` đến `tmp_backend_8782.log`).
2. THE Cleanup_Process SHALL xóa toàn bộ file khớp pattern `tmp_*.py` ở repo root (các script debug frame 54).
3. THE Cleanup_Process SHALL xóa các file MD outdated ở repo root: `HYBRID_PIPELINE_ISSUES.md`, `BATCH_FIX_PLAN.md`, `PIPELINE_SPEC.md`, `PERFORMANCE_OPTIMIZATION_PLAN.md`, `PERFORMANCE_FIX_SUMMARY.md`, `RAG_FIX_DETAILED.md`, `IMPLEMENTATION_COMPLETE.md`, `PRIORITY_1_COMPLETE.md`, `RESUME_CHECKPOINT_ANALYSIS.md`, `CHANGES_SUMMARY.md`, `AUTO_ZOOM_HIGHLIGHT_DETECTION.md`, `SESSION_SUMMARY_2026-05-04.md`, `PROMPT_STRUCTURE.md`, `AI_PROMPTS_SUMMARY.md`, `CODEBASE_STRUCTURE.md`, `START-HERE.md`, `RAG_ARCHITECTURE.md`.
4. THE Cleanup_Process SHALL xóa file `backup-root-ui-editor-before-restore.patch` và `backup-ui-editor-before-restore.patch` ở repo root.
5. THE Cleanup_Process SHALL giữ nguyên các tài liệu hiện hành: `README.md`, `AGENTS.md`, `CLAUDE.md`, `docs/`, `.kiro/specs/`, `run.bat`, `install_f5.bat`, `install_f5_source.bat`.
6. WHEN Cleanup_Process xóa file MD ở root, THE Cleanup_Process SHALL ghi một dòng tóm tắt vào `docs/changes.md` theo định dạng yêu cầu trong `AGENTS.md`.

### Requirement 3: Phase 2 — Schema cấu hình Pool và Stage Routing

**User Story:** Là content creator, tôi muốn khai báo nhiều API key / nhiều tài khoản và gán chúng cho từng giai đoạn trong pipeline, để hệ thống tự phân phối tải và không bị rate-limit khi xử lý truyện dài.

#### Acceptance Criteria

1. THE Pool_Engine_Settings SHALL hỗ trợ một mảng `ai/pools[]` trong `settings.json`, mỗi phần tử chứa các trường định danh và cấu hình hành vi của một Pool, bao gồm tối thiểu: pool key, provider, model, danh sách Account, weight, enabled flag, cooldown override, và label hiển thị.
2. WHERE provider của một Pool là `openai_compatible`, THE Pool_Engine_Settings SHALL yêu cầu mỗi Account trong Pool đó cung cấp một cặp `base_url` + `api_key`.
3. WHERE provider của một Pool là `copilot`, THE Pool_Engine_Settings SHALL yêu cầu mỗi Account trong Pool đó cung cấp một định danh browser profile và cờ `enabled`, và SHALL không yêu cầu `api_key`.
4. THE Pool_Engine_Settings SHALL hỗ trợ một bản đồ `ai/stage_routing` ánh xạ mỗi tên Stage hợp lệ (`vision`, `summary`, `context`, `writer`, `final_check`, `repair`) sang một danh sách Pool Key có thứ tự ưu tiên giảm dần.
5. IF một Stage được gán Pool Key không tồn tại trong `ai/pools[]`, THEN THE Settings_Validator SHALL từ chối lưu cấu hình và trả về lỗi nêu rõ Stage và Pool Key không hợp lệ.
6. IF một Stage không có entry nào trong `ai/stage_routing`, THEN THE Pool_Engine SHALL áp dụng routing mặc định trỏ Stage đó vào Pool đầu tiên có cùng provider phù hợp, và SHALL ghi một cảnh báo vào log backend.
7. THE Settings_Validator SHALL từ chối hai Pool có cùng `pool_key`, và SHALL trả về lỗi nêu rõ pool key bị trùng.

### Requirement 4: Phase 2 — Pool Engine chọn Pool và áp Cooldown

**User Story:** Là content creator, tôi muốn khi một key bị rate-limit thì hệ thống tự chuyển sang key khác và quay lại key cũ sau một khoảng thời gian, để job không phải dừng giữa chừng.

#### Acceptance Criteria

1. WHEN một Stage gọi tool AI, THE Pool_Engine SHALL chọn Pool đầu tiên trong `stage_routing[stage]` thỏa mãn cả ba điều kiện: `enabled = true`, không trong Cooldown, có ít nhất một Account `enabled` không trong Cooldown.
2. WHEN Pool đã được chọn, THE Pool_Engine SHALL chọn một Account trong Pool theo chiến lược round-robin có trọng số `weight`, ưu tiên Account ít bận nhất và không trong Cooldown.
3. IF Account trả về HTTP 429 hoặc lỗi rate-limit tương đương, THEN THE Pool_Engine SHALL đánh dấu Account đó vào Cooldown với thời lượng bằng `cooldown_seconds` của Pool nếu được cấu hình, ngược lại bằng giá trị mặc định 600 giây cho Copilot và 60 giây cho OpenAI-compatible.
4. IF Account trả về HTTP 5xx, THEN THE Pool_Engine SHALL đánh dấu Account đó vào Cooldown ngắn (mặc định 30 giây) và thử lại trên Account / Pool kế tiếp.
5. WHEN tất cả Account của Pool đang chọn đều trong Cooldown, THE Pool_Engine SHALL thử Pool kế tiếp trong `stage_routing[stage]` theo thứ tự ưu tiên.
6. IF tất cả Pool trong `stage_routing[stage]` đều không khả dụng, THEN THE Pool_Engine SHALL trả về lỗi `NoPoolAvailable` kèm danh sách Pool Key đã thử và thời gian Cooldown còn lại của từng Pool.
7. WHILE một Pool đang ở trạng thái Cooldown, THE Pool_Engine SHALL không chọn Pool đó cho bất kỳ Stage nào, kể cả Stage khác đang trỏ vào cùng Pool Key.
8. WHEN một Account hết Cooldown, THE Pool_Engine SHALL đưa Account đó trở lại danh sách khả dụng ngay trong lần chọn kế tiếp mà không cần restart backend.

### Requirement 5: Phase 2 — Wire Pool Engine vào pipeline hiện tại

**User Story:** Là maintainer, tôi muốn pipeline `StoryAgentRuntime` hiện tại dùng Pool Engine cho cả Copilot lẫn OpenAI-compatible, để các pool đa tài khoản đã có sẵn được sử dụng thay vì client đơn.

#### Acceptance Criteria

1. WHEN `PipelineService.get_pipeline()` khởi tạo client AI, THE PipelineService SHALL khởi tạo Pool Engine từ `ai/pools[]` và `ai/stage_routing` thay vì khởi tạo `BuiltinCopilotClient` đơn hoặc `OpenAICompatibleAdapter` đơn.
2. WHEN một Stage trong `StoryAgentRuntime` thực hiện tool call, THE Stage_Routing_AI_Client SHALL đọc `_mk_stage_pool` đã được `_ai_client._stage_pool_metadata` inject, lấy Pool theo Pool Key đó, và dispatch sang adapter tương ứng (`OpenAI_Pool_Client` hoặc `Copilot_Pool_Client`) dựa trên provider của Pool.
3. THE Copilot_Pool_Client SHALL tái sử dụng `BuiltinCopilotClientPool` đã có ở `app_backend/copilot_engine/client.py` (line 264) cùng cơ chế browser profile riêng cho mỗi `stage_pool` đã có sẵn ở `_stage_pool_client`.
4. THE OpenAI_Pool_Client SHALL hỗ trợ nhiều cặp `base_url` + `api_key` trong cùng một Pool và áp dụng chiến lược chọn Account theo Requirement 4.
5. IF cấu hình `ai/pools[]` chưa tồn tại trong `settings.json`, THEN THE PipelineService SHALL áp dụng Backward Compat Migration trong bộ nhớ và pipeline SHALL chạy bình thường mà không báo lỗi.
6. WHEN tool call hoàn tất, THE Pool_Engine SHALL ghi vào telemetry pipeline tối thiểu: pool key đã dùng, account index, latency, mã lỗi nếu có; các trường này SHALL không lộ giá trị `api_key` thô.

### Requirement 6: Phase 2 — Backward Compat Migration

**User Story:** Là user đang dùng MK Studio, tôi muốn nâng cấp lên `narration-pool-engine` mà không phải tự sửa `settings.json`, để pipeline cũ vẫn chạy ngay sau khi cập nhật.

#### Acceptance Criteria

1. WHEN backend khởi động, IF `settings.json` có `ai/settings_json` (cấu hình đơn cũ) nhưng không có `ai/pools[]`, THEN THE Backward_Compat_Migration SHALL dựng trong bộ nhớ một Pool duy nhất tên `legacy_default` từ `base_url`, `api_key`, `main_model` của `ai/settings_json`.
2. WHEN backend khởi động, IF `settings.json` có `ai/copilot_accounts` nhưng không có `ai/pools[]`, THEN THE Backward_Compat_Migration SHALL dựng thêm trong bộ nhớ một Pool tên `legacy_copilot` chứa toàn bộ Account `enabled` từ `copilot_accounts`.
3. WHEN Backward_Compat_Migration tạo Pool ngầm, THE Backward_Compat_Migration SHALL dựng `stage_routing` mặc định trỏ tất cả Stage `openai_compatible`-phù hợp vào `legacy_default` và Stage Copilot-phù hợp (theo cấu hình `narration_pipeline.stage_pools` cũ) vào `legacy_copilot`.
4. THE Backward_Compat_Migration SHALL không ghi đè `settings.json` trên đĩa; mọi Pool dựng ngầm chỉ tồn tại trong bộ nhớ run-time.
5. WHEN user lưu lần đầu một Pool mới qua Settings UI, THE Settings_API SHALL ghi `ai/pools[]` và `ai/stage_routing` vào `settings.json` và từ thời điểm đó SHALL không áp Backward Compat Migration nữa.
6. IF `settings.json` không có cả `ai/settings_json` lẫn `ai/copilot_accounts`, THEN THE Backward_Compat_Migration SHALL trả về Pool rỗng và pipeline SHALL từ chối chạy với lỗi rõ ràng yêu cầu user cấu hình ít nhất một Pool qua AI Settings UI.

### Requirement 7: Phase 3 — UI quản lý Pools trong AI Settings

**User Story:** Là content creator không quen sửa file JSON, tôi muốn thêm / sửa / xóa Pool và Account qua giao diện AI Settings, để cấu hình nhiều key dễ dàng.

#### Acceptance Criteria

1. THE AI_Settings_UI SHALL hiển thị một tab "Pools" trong `EditorAISettingsModal` liệt kê toàn bộ Pool đang cấu hình, mỗi dòng hiển thị label, provider, số lượng Account, trạng thái enabled.
2. WHEN user nhấn "Thêm pool", THE AI_Settings_UI SHALL mở form yêu cầu nhập Pool Key, label, provider (chọn `openai_compatible` hoặc `copilot`), model, weight, cooldown, enabled flag.
3. WHERE provider được chọn là `openai_compatible`, THE AI_Settings_UI SHALL cho phép thêm nhiều Account với mỗi Account gồm `base_url` và `api_key`.
4. WHERE provider được chọn là `copilot`, THE AI_Settings_UI SHALL cho phép chọn / thêm browser profile cho Account và SHALL không hiển thị trường `api_key`.
5. WHEN user lưu Pool, THE AI_Settings_UI SHALL gọi `Settings_API` và hiển thị thông báo thành công hoặc lỗi validation từ backend.
6. WHEN user xóa Pool, IF Pool đó còn được tham chiếu trong `stage_routing`, THEN THE AI_Settings_UI SHALL hiển thị xác nhận và yêu cầu user gỡ Pool khỏi mọi Stage trước khi xóa.
7. THE AI_Settings_UI SHALL che mờ giá trị `api_key` trong danh sách Account và SHALL cho phép user nhấn nút "hiện" để xem giá trị thật.
8. THE AI_Settings_UI SHALL giữ nguyên các tab / khối cấu hình hiện có của `EditorAISettingsModal` cho Memory RAG `top_k`, reviewer max chars, fallback model.

### Requirement 8: Phase 3 — UI cấu hình Stage Routing

**User Story:** Là content creator, tôi muốn gán mỗi giai đoạn pipeline sang một danh sách pool ưu tiên qua UI, để tự kiểm soát giai đoạn nào dùng key nào.

#### Acceptance Criteria

1. THE AI_Settings_UI SHALL hiển thị một tab "Stage Routing" liệt kê đủ 6 Stage hợp lệ (`vision`, `summary`, `context`, `writer`, `final_check`, `repair`).
2. WHEN user mở Stage Routing, THE AI_Settings_UI SHALL hiển thị cho mỗi Stage một danh sách Pool Key đã chọn theo thứ tự ưu tiên giảm dần và một nút thêm Pool.
3. WHEN user thêm Pool vào một Stage, THE AI_Settings_UI SHALL chỉ cho phép chọn từ Pool Key có trong cấu hình hiện tại (lấy từ tab Pools).
4. WHEN user kéo thả Pool trong danh sách của một Stage, THE AI_Settings_UI SHALL cập nhật thứ tự ưu tiên tương ứng và gọi `Settings_API` để lưu.
5. IF user lưu Stage Routing trong đó một Stage có 0 Pool, THEN THE Settings_API SHALL chấp nhận lưu và Pool_Engine SHALL áp routing mặc định cho Stage đó (theo Requirement 3 acceptance 6) khi pipeline chạy.
6. THE AI_Settings_UI SHALL cảnh báo trực tiếp tại Stage nếu provider của Pool ưu tiên cao nhất không phù hợp với Stage (ví dụ Stage `vision` thường cần model có thị giác); cảnh báo SHALL không chặn lưu.

### Requirement 9: Phase 3 — Test Connection và Settings API

**User Story:** Là content creator, tôi muốn nhấn một nút để kiểm tra một Pool trước khi bật, để biết key có còn hợp lệ không.

#### Acceptance Criteria

1. THE AI_Settings_UI SHALL hiển thị nút "Kiểm tra kết nối" ở mỗi Pool và mỗi Account trong tab Pools.
2. WHEN user nhấn "Kiểm tra kết nối" cho một Pool, THE Test_Connection_Service SHALL gọi backend, backend SHALL gửi một prompt nhỏ qua đúng provider / Account đó, và SHALL trả về OK kèm latency hoặc mã lỗi từ provider.
3. THE Settings_API SHALL validate schema mới (theo Requirement 3 và Requirement 4) khi `POST /settings/ai`, và SHALL trả về 400 kèm thông điệp lỗi cụ thể nếu schema sai.
4. WHEN `POST /settings/ai` được gọi với payload chứa `ai/pools[]` mới, THE Settings_API SHALL áp Backward Compat Migration cho các trường cũ chưa được payload phủ, để không làm vỡ cấu hình hiện tại.
5. IF `Test_Connection_Service` không nhận được phản hồi trong 30 giây, THEN THE Test_Connection_Service SHALL hủy request và trả về lỗi timeout cho UI.
6. THE Test_Connection_Service SHALL không cập nhật Cooldown thật của Pool dựa trên kết quả test, để việc test không ảnh hưởng pipeline đang chạy.

### Requirement 10: Phase 4 — Chunk Planner cho mỗi window 15 frame

**User Story:** Là content creator, tôi muốn lời kể của 15 frame trong cùng một window có nhịp điệu và cung bậc cảm xúc gắn kết, để khán giả cảm thấy mạch truyện liền mạch hơn.

#### Acceptance Criteria

1. WHEN `_batch_context.build_window_story_context` build xong context cho một window, THE Chunk_Planner SHALL nhận `beat_map`, `tone_curve`, `arc_summary`, danh sách OCR text của các frame trong window và metadata frame, và SHALL trả về cấu trúc gồm `beat_targets` cho từng frame, `character_arcs` trong window, và `tempo_plan`.
2. THE Chunk_Planner SHALL được route qua Pool Engine với Stage là `summary` hoặc một Stage chuyên dụng mới (`chunk_planner`) nếu Stage Routing có entry tương ứng.
3. WHEN Chunk_Planner trả về kết quả, THE Writer_Stage SHALL nhận `beat_targets`, `character_arcs`, `tempo_plan` cùng với các trường hiện có (`recent_narrations`, `opener_history`, `character_reference_lock`, `next_beats`, `style_contract`) và inject vào prompt.
4. IF Chunk_Planner gọi tool AI thất bại sau khi đã exhaust Stage Routing, THEN THE StoryAgentRuntime SHALL bỏ qua Chunk Planner và chạy writer với context rule-based hiện tại, KHÔNG dừng pipeline.
5. THE Settings SHALL có cờ `ai/chunk_planner.enabled` (mặc định `true`) cho phép user tắt Chunk Planner để fallback toàn bộ về luồng rule-based hiện tại.
6. WHILE `ai/chunk_planner.enabled = false`, THE StoryAgentRuntime SHALL không gọi Chunk Planner và writer SHALL nhận context y hệt pipeline hiện tại trước spec này.
7. THE Chunk_Planner SHALL chạy tối đa 1 lần cho mỗi window 15 frame và kết quả SHALL được cache theo cùng key của window context để retry không tốn thêm AI call.

### Requirement 11: Phase 4 — Tinh chỉnh `must_include` và Connector Diversity

**User Story:** Là content creator, tôi muốn các frame quan trọng luôn được giữ trong narration cuối và các câu kế tiếp không mở đầu giống nhau, để output đỡ lặp.

#### Acceptance Criteria

1. WHEN ContextEngine xác định `must_include` cho một window, THE ContextEngine SHALL chọn frame có `salience_score` cao nhất theo ngưỡng cấu hình thay vì lấy thứ tự đầu danh sách như hiện tại.
2. THE Settings SHALL có một ngưỡng `salience_threshold` (mặc định một giá trị do design quyết định) dùng cho lựa chọn `must_include`.
3. WHEN `_narration_postprocess` chạy trên kết quả writer, THE Connector_Diversity_Enforcer SHALL kiểm tra opener / connector của các narration kế tiếp trong cùng một window.
4. IF có 2 narration kế tiếp trong cùng window dùng cùng connector / opener, THEN THE Connector_Diversity_Enforcer SHALL yêu cầu AI Repair viết lại 1 trong 2 narration đó với connector khác.
5. WHILE AI Repair lặp quá số lần cấu hình (`max_repair_attempts`), THE Connector_Diversity_Enforcer SHALL chấp nhận narration cuối cùng kèm cảnh báo trong telemetry để không khoá pipeline.
6. THE Connector_Diversity_Enforcer SHALL không thay đổi `recent_narrations`, `opener_history` đã pass cho writer (giữ nguyên hợp đồng hiện tại với writer prompt).

### Requirement 12: Compatibility với run.bat và pipeline hiện tại

**User Story:** Là user trên Windows, tôi muốn vẫn dùng `run.bat dev` / `run.bat fast` mà không cần thao tác mới, để workflow hằng ngày không bị thay đổi.

#### Acceptance Criteria

1. THE Backend_Boot_Process SHALL khởi tạo Pool Engine ngay trong `app_backend/main.py:create_app()` mà không thêm bước thủ công nào ở `run.bat`.
2. WHEN `run.bat dev` chạy, THE Backend SHALL ready trên `127.0.0.1:8765` (hoặc giá trị `MK_STUDIO_BACKEND_HOST` / `MK_STUDIO_BACKEND_PORT` đã có) và `/health` SHALL trả 200 trong cùng khoảng thời gian như trước spec này, sai số tối đa 2 giây.
3. THE narration-pool-engine SHALL không thay đổi mô hình Memory 4-tier (`hard`, `uncertain`, `style`, `ephemeral`) trong `app_backend/services/story_agent/_memory.py`.
4. THE narration-pool-engine SHALL không thay đổi kích thước window batching 15 frame trong `_batch_context.build_window_story_context`.
5. THE narration-pool-engine SHALL không sửa file nào trong `.kiro/specs/narrative-context-engine/`.
6. WHEN một job đang chạy với pipeline cũ (trước update), IF user update lên narration-pool-engine và resume job qua mechanism resume hiện có, THEN THE StoryAgentRuntime SHALL resume thành công bằng cách dùng Backward Compat Migration cho cấu hình AI.

### Requirement 13: Phase 5 — Property test cho Pool selection và Cooldown

**User Story:** Là maintainer, tôi muốn các bất biến của Pool Engine (không chọn pool đang cooldown, không quên cooldown khi 429) được kiểm chứng bằng property test, để regression bị bắt sớm.

#### Acceptance Criteria

1. THE Property_Test_Suite SHALL có một property test sinh ngẫu nhiên cấu hình `ai/pools[]` (1–5 Pool, 1–5 Account / Pool, weight ngẫu nhiên), sinh ngẫu nhiên trạng thái Cooldown của từng Account, và verify: với mọi tổ hợp đầu vào, Pool Engine không bao giờ trả về Account đang trong Cooldown.
2. THE Property_Test_Suite SHALL có một property test sinh chuỗi sự kiện (chọn Pool → giả lập 429) và verify: sau mỗi sự kiện 429 cho Account `a`, Pool Engine không chọn `a` trong khoảng `cooldown_seconds[Pool của a]` kế tiếp.
3. THE Property_Test_Suite SHALL có một property test cho stage routing: với mọi cấu hình `ai/stage_routing` hợp lệ và mọi Stage, Pool được chọn cuối cùng phải nằm trong `stage_routing[stage]` (không chọn pool ngoài danh sách trừ trường hợp routing mặc định ở Requirement 3 acceptance 6, được test riêng).
4. THE Property_Test_Suite SHALL có một property test cho failover: nếu mọi Pool ưu tiên cao hơn đều cooldown / disabled, Pool được chọn phải là Pool đầu tiên còn khả dụng trong danh sách ưu tiên.
5. WHEN một property test thất bại, THE Property_Test_Suite SHALL in counterexample đầy đủ (cấu hình Pool, lịch sử sự kiện) để debug.

### Requirement 14: Phase 5 — Property test cho Settings schema và Backward Compat

**User Story:** Là maintainer, tôi muốn schema mới `ai/pools[]` có round-trip serialization an toàn và backward compat không bao giờ làm hỏng cấu hình cũ, để user không mất config khi update.

#### Acceptance Criteria

1. THE Property_Test_Suite SHALL có một property test round-trip cho schema `ai/pools[]` + `ai/stage_routing`: với mọi cấu hình hợp lệ sinh ngẫu nhiên, `parse(serialize(config))` SHALL trả về cấu hình tương đương ban đầu.
2. THE Property_Test_Suite SHALL có một property test cho Backward Compat Migration: với mọi `settings.json` cũ chỉ có `ai/settings_json` và / hoặc `ai/copilot_accounts`, Migration SHALL tạo ra một cấu hình Pool / Stage Routing trong bộ nhớ thỏa: (a) mọi credential cũ đều thuộc đúng một Pool, (b) mọi Stage đều có ít nhất một Pool sau migration, (c) chạy lại migration trên cùng input cho ra cùng output (idempotent).
3. THE Property_Test_Suite SHALL có một test ví dụ (không random) verify rằng `settings.json` thực tế ở repo (sau khi xóa `ai/pools[]`) load qua Backward Compat Migration không gây exception.
4. IF Settings_Validator từ chối một payload, THEN THE Property_Test_Suite SHALL chứng minh được payload đó vi phạm ít nhất một ràng buộc rõ ràng (pool key trùng, Stage trỏ vào pool key không tồn tại, Account `openai_compatible` thiếu `api_key`, Account `copilot` thiếu profile).
5. THE Property_Test_Suite SHALL không thực hiện network call thật khi chạy; mọi tương tác với provider phải được mock.

