# Implementation Plan: Narration Pool Engine

## Overview

Triển khai `narration-pool-engine` theo 5 phase đã thống nhất với user (P1 Cleanup → P2 Pool Engine core → P3 AI Settings UI → P4 Narrative coherence → P5 Property test sweep). Mỗi task là một bước code rời, build incremental, tích hợp dần vào pipeline `StoryAgentRuntime` mà không phá luồng hiện tại.

Backend dùng Python (FastAPI + dataclasses + hypothesis cho property tests). Frontend dùng TypeScript + React (mở rộng `EditorAISettingsModal.tsx`). Mọi tool call AI test phải mock — không gọi network thật.

Property tests (P1–P18) được map thẳng vào sub-task ngay sát phần code mà nó verify, để regression bị bắt sớm.

## Tasks

- [ ] 1. Phase 1 — Cleanup pipeline chết và file tạm

  - [ ]* 1.1 Tạo skeleton smoke test cho cleanup
    - Tạo `tests/test_cleanup_smoke.py` với các stub test sẽ pass sau khi cleanup hoàn tất (dùng `pytest.skip` ban đầu để chưa fail CI).
    - Mỗi smoke test kiểm tra một path / pattern theo Requirements 1 và 2.
    - _Requirements: 1.8, 1.9, 2.1, 2.2, 2.3, 2.4_

  - [ ] 1.2 Xóa thư mục `app_backend/services/hybrid_pipeline/` và test liên quan
    - Xóa toàn bộ 12 file trong `app_backend/services/hybrid_pipeline/`.
    - Xóa `tests/test_hybrid_pipeline*.py` và `docs/hybrid_pipeline_demo.py`.
    - Xóa đoạn test `test_hybrid_pipeline_progress_moves_from_prepare_to_processing` trong `tests/test_job_manager.py`.
    - Search regression: không còn `from app_backend.services.hybrid_pipeline` bất cứ đâu.
    - _Requirements: 1.1, 1.8, 1.9_

  - [ ] 1.3 Xóa `writer_sequential.py` và `vision_worker_pool.py`
    - Xóa `app_backend/services/writer_sequential.py`.
    - Xóa `app_backend/services/vision_worker_pool.py`.
    - Xóa `tests/test_vision_worker_pool.py`.
    - Search regression: không còn `WriterSequential` hoặc `VisionWorkerPool` được import.
    - _Requirements: 1.2, 1.3, 1.8, 1.9_

  - [ ] 1.4 Verify và xóa `_director.py` nếu không còn được wire
    - Grep mọi `from app_backend.services.story_agent._director import` và mọi mention `DirectorMixin` trong inheritance chain.
    - Nếu không có, xóa `app_backend/services/story_agent/_director.py`.
    - Nếu có, ghi rõ chỗ còn import vào docs/changes.md kèm action item, KHÔNG xóa.
    - _Requirements: 1.4, 1.9_

  - [ ] 1.5 Xóa endpoint `/review-agent/hybrid-pipeline` và `JobManager.enqueue_hybrid_pipeline`
    - Xóa handler vùng dòng 489–496 trong `app_backend/api/routes/review_agent.py`.
    - Xóa schema `HybridPipelineRequest` trong `app_backend/api/schemas/review_agent.py`.
    - Xóa method `enqueue_hybrid_pipeline` và tham số `hybrid_pipeline_engine` trong `app_backend/jobs/manager.py`.
    - Search regression: không còn route nào trỏ về handler này; `GET /openapi.json` không liệt kê `/review-agent/hybrid-pipeline`.
    - _Requirements: 1.5, 1.8, 1.9_

  - [ ] 1.6 Xóa stub UI `AiSettingsPanel.tsx`
    - Xóa `app_desktop/src/features/editor/AiSettingsPanel.tsx` (chỉ chứa `export {}`).
    - Search regression: không còn import nào trỏ vào file này.
    - _Requirements: 1.6, 1.9_

  - [ ] 1.7 Xóa hằng số `preset = "agent"` và mọi nhánh `_is_fast_preset()`
    - Xóa hardcode `preset = "agent"` trong `app_backend/core/settings.py:_normalize_ai_settings`.
    - Grep và xóa mọi gọi `_is_fast_preset()` trong cây `app_backend/services/story_agent/`, kèm nhánh `if/else` tương ứng (giữ luồng "Safe Mode" / luồng `narrative` hiện tại).
    - Search regression: `grep -r _is_fast_preset app_backend/` trả 0 match.
    - _Requirements: 1.7, 1.9_

  - [ ] 1.8 Xóa file tạm `tmp_*` ở repo root
    - Xóa toàn bộ file khớp `tmp_backend_*.log` (8768 → 8782).
    - Xóa toàn bộ file khớp `tmp_*.py` ở repo root (script debug frame 54).
    - _Requirements: 2.1, 2.2_

  - [ ] 1.9 Xóa file MD outdated và patch backup ở repo root
    - Xóa các file MD theo Requirement 2.3: `HYBRID_PIPELINE_ISSUES.md`, `BATCH_FIX_PLAN.md`, `PIPELINE_SPEC.md`, `PERFORMANCE_OPTIMIZATION_PLAN.md`, `PERFORMANCE_FIX_SUMMARY.md`, `RAG_FIX_DETAILED.md`, `IMPLEMENTATION_COMPLETE.md`, `PRIORITY_1_COMPLETE.md`, `RESUME_CHECKPOINT_ANALYSIS.md`, `CHANGES_SUMMARY.md`, `AUTO_ZOOM_HIGHLIGHT_DETECTION.md`, `SESSION_SUMMARY_2026-05-04.md`, `PROMPT_STRUCTURE.md`, `AI_PROMPTS_SUMMARY.md`, `CODEBASE_STRUCTURE.md`, `START-HERE.md`, `RAG_ARCHITECTURE.md`.
    - Xóa `backup-root-ui-editor-before-restore.patch` và `backup-ui-editor-before-restore.patch`.
    - Giữ nguyên `README.md`, `AGENTS.md`, `CLAUDE.md`, `docs/`, `.kiro/specs/`, `run.bat`, `install_f5.bat`, `install_f5_source.bat`.
    - _Requirements: 2.3, 2.4, 2.5_

  - [ ]* 1.10 Bật smoke test cleanup
    - Bỏ `pytest.skip` trong `tests/test_cleanup_smoke.py`, các test phải pass:
      - `test_hybrid_pipeline_directory_removed`
      - `test_writer_sequential_removed`
      - `test_vision_worker_pool_removed`
      - `test_director_removed_or_unwired`
      - `test_review_agent_route_removed`
      - `test_ai_settings_panel_stub_removed`
      - `test_no_is_fast_preset_references`
      - `test_tmp_files_removed`
      - `test_outdated_md_removed`
    - _Requirements: 1.8, 1.9, 2.1, 2.2, 2.3, 2.4_

  - [ ] 1.11 Append note cleanup vào `docs/changes.md`
    - Một dòng dated note tóm tắt các nhóm file đã xóa (theo format yêu cầu trong `AGENTS.md`).
    - _Requirements: 2.6_

- [ ] 2. Checkpoint — Cleanup hoàn tất, pipeline chỉ còn `StoryAgentRuntime`
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 3. Phase 2 — Pool Engine schema và pure components

  - [ ] 3.1 Tạo dataclass `Pool`, `PoolAccount`, và `PoolRegistry`
    - File mới: `app_backend/services/pool_engine/__init__.py`, `app_backend/services/pool_engine/registry.py`.
    - Implement `Pool`, `PoolAccount` (frozen dataclass theo design Data Models).
    - Implement `PoolRegistry.from_settings(pools_config)` build immutable map keyed by `pool_key`.
    - Implement `PoolRegistry.validate(pools_config) -> list[str]` áp dụng tất cả validation rules (pool_key non-empty + unique, provider hợp lệ, weight 1–10, cooldown ≥ 0, account fields theo provider, ≥1 account).
    - _Requirements: 3.1, 3.2, 3.3, 3.7_

  - [ ]* 3.2 Property test P2 — Account validation theo provider
    - **Property 2: Account validation theo provider**
    - **Validates: Requirements 3.2, 3.3**
    - File: `tests/test_pool_settings_properties.py`.
    - Strategy `pool_strategy()` sinh Pool với account fields drop ngẫu nhiên (base_url / api_key / profile).
    - Assert validator reject khi `openai_compatible` thiếu `base_url` / `api_key`, và khi `copilot` thiếu `profile`.

  - [ ]* 3.3 Property test P3 — Pool key uniqueness và stage routing reference validity
    - **Property 3: Pool key uniqueness và stage routing reference validity**
    - **Validates: Requirements 3.5, 3.7, 14.4**
    - File: `tests/test_pool_settings_properties.py`.
    - Strategy `pools_list_strategy()` injecting duplicate keys; `stage_routing_strategy()` referencing invalid keys.
    - Assert `PoolRegistry.validate` và `StageRouter.validate` trả về lỗi non-empty đúng pool_key/stage.

  - [ ] 3.4 Tạo `CooldownTracker` với round-robin weighted picking
    - File mới: `app_backend/services/pool_engine/cooldown.py`.
    - Implement `CooldownState` dataclass và `CooldownTracker` với clock injection (`Callable[[], float]`).
    - API: `mark_rate_limited`, `mark_server_error`, `clear`, `is_account_available`, `is_pool_available`, `remaining_seconds`, `pick_account` (round-robin có trọng số `weight`).
    - Thread-safe bằng `threading.RLock`.
    - _Requirements: 4.2, 4.3, 4.4, 4.7, 4.8_

  - [ ]* 3.5 Property test P7 — Cooldown expiration đưa account về availability
    - **Property 7: Cooldown expiration đưa Account trở lại danh sách khả dụng**
    - **Validates: Requirements 4.8**
    - File: `tests/test_pool_engine_properties.py`.
    - Mock clock; sinh `cooldown_until` ngẫu nhiên, advance clock vượt qua, assert `is_account_available` trả True mà không cần `clear()`.

  - [ ]* 3.6 Property test P18 — Round-robin weighted distribution
    - **Property 18: Round-robin weighted account distribution**
    - **Validates: Requirements 4.2**
    - File: `tests/test_pool_engine_properties.py`.
    - Sinh Pool với N account weight `w_1..w_N`, gọi `pick_account` `100 * sum(w)` lần, assert tỉ lệ ±0.10 so với `w_i / sum(w)`.

  - [ ] 3.7 Tạo `StageRouter`
    - File mới: `app_backend/services/pool_engine/router.py`.
    - Implement `VALID_STAGES`, `DEFAULT_PROVIDER_BY_STAGE`, `StageRouter.get_ordered_pools(stage)` và `StageRouter.validate(stage_routing, registry)`.
    - Fallback default routing: trả Pool đầu tiên cùng provider phù hợp khi stage không có entry.
    - _Requirements: 3.4, 3.5, 3.6_

  - [ ] 3.8 Tạo `NoPoolAvailableError`, `PoolMisconfiguredError`, `AttemptedPool` dataclass
    - File mới: `app_backend/services/pool_engine/errors.py`.
    - Implement theo design Data Models, kế thừa `AIProviderError` (trong `app_backend/adapters/ai/...`).
    - Không log api_key thô.
    - _Requirements: 4.6, 5.6_

- [ ] 4. Phase 2 — PoolEngine và adapter dispatch

  - [ ] 4.1 Implement `PoolEngine` (acquire / report)
    - File mới: `app_backend/services/pool_engine/engine.py`.
    - Constructor nhận `pools_config`, `stage_routing`, `cooldown_defaults`, `clock`; build `PoolRegistry`, `CooldownTracker`, `StageRouter`.
    - `acquire_adapter(stage_pool_metadata)`: duyệt theo `StageRouter.get_ordered_pools`, lọc cooldown qua `CooldownTracker`, pick account, build adapter (delegate sang factory tạm — thực adapter binding ở task 7.x).
    - `report_failure(acquired, error)`: phân loại `error_code` (rate_limited / server_error / login_required / 4xx khác) và mark cooldown đúng theo Property 6.
    - `report_success(acquired, latency_ms)`: gọi telemetry (task 4.7).
    - `reload_from_settings(ai_settings)`: rebuild registry mà không restart backend.
    - `list_pools_status()`: trả status cho UI.
    - Thread-safe.
    - _Requirements: 4.1, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8_

  - [ ]* 4.2 Property test P4 — Selected Pool thỏa mãn tất cả invariants
    - **Property 4: Selected Pool thỏa mãn tất cả invariants**
    - **Validates: Requirements 4.1, 4.5, 4.7, 13.3, 13.4**
    - File: `tests/test_pool_engine_properties.py`.
    - Strategy random pools + cooldown state + stage; assert pool chọn (a) trong `stage_routing[stage]`, (b) `enabled=true`, (c) không cooldown, (d) account chọn enabled và không cooldown, (e) là pool đầu tiên thỏa điều kiện (failover invariant), (f) cross-stage không chọn pool đang cooldown.

  - [ ]* 4.3 Property test P5 — NoPoolAvailable raise khi exhausted
    - **Property 5: NoPoolAvailable raise khi exhausted**
    - **Validates: Requirements 4.6, 13.4**
    - File: `tests/test_pool_engine_properties.py`.
    - Sinh state với mọi account cooldown / disabled, assert raise `NoPoolAvailableError` với `attempted` chứa pool_key và `min_cooldown_remaining_seconds`.

  - [ ]* 4.4 Property test P6 — Cooldown duration đúng theo error code
    - **Property 6: Cooldown duration đúng theo error code**
    - **Validates: Requirements 4.3, 4.4, 13.2**
    - File: `tests/test_pool_engine_properties.py`.
    - Strategy `error_code_strategy`; assert `remaining_seconds` ∈ (0, C_rate] cho 429, ∈ (0, C_5xx] cho 5xx, = 0 cho 4xx khác.

  - [ ] 4.5 Implement `OpenAIPoolClient` adapter wrapper
    - File mới: `app_backend/services/pool_engine/adapters_openai.py`.
    - Mỗi `PoolAccount` được wrap thành 1 `OpenAICompatibleClient` instance (tái sử dụng `app_backend/adapters/ai/openai_compatible_adapter.py`).
    - Cache instance theo `(pool_key, account_index)` để tránh khởi tạo lặp.
    - _Requirements: 5.4_

  - [ ] 4.6 Implement `CopilotPoolClient` adapter wrapper
    - File mới: `app_backend/services/pool_engine/adapters_copilot.py`.
    - Tái sử dụng `BuiltinCopilotClientPool` ở `app_backend/copilot_engine/client.py:264` cùng cơ chế browser profile riêng theo `_stage_pool_client`.
    - _Requirements: 5.3_

  - [ ]* 4.7 Property test P8 — Adapter dispatch đúng theo provider
    - **Property 8: Adapter dispatch đúng theo provider**
    - **Validates: Requirements 5.2, 5.3**
    - File: `tests/test_pool_engine_properties.py`.
    - Strategy `_mk_stage_pool` provider; assert dispatch sang đúng class adapter và adapter được bind đúng account.

  - [ ] 4.8 Telemetry log helper (mask api_key)
    - File mới: `app_backend/services/pool_engine/telemetry.py`.
    - `log_pool_call(pool_key, account_index, stage, latency_ms, error_code, logger)` không log `api_key` / `base_url` thô.
    - Wire vào `PoolEngine.report_success` và `report_failure`.
    - _Requirements: 5.6_

  - [ ]* 4.9 Property test P9 — Telemetry không lộ api_key thô
    - **Property 9: Telemetry không lộ api_key thô**
    - **Validates: Requirements 5.6**
    - File: `tests/test_pool_engine_properties.py`.
    - Strategy api_key non-empty; capture log qua caplog, assert api_key không xuất hiện trong output.

- [ ] 5. Phase 2 — Backward Compat Migration

  - [ ] 5.1 Implement `migrate_legacy_ai_settings`
    - File mới: `app_backend/services/pool_engine/migration.py`.
    - Pure function nhận `ai_settings` (dict cũ), trả `MigratedConfig(pools, stage_routing, chunk_planner)`.
    - Logic: nếu đã có schema mới → giữ nguyên; nếu có `settings_json` → tạo Pool `legacy_default`; nếu có `copilot_accounts` → tạo Pool `legacy_copilot`; default `stage_routing` map theo `narration_pipeline.stage_pools` cũ; default `chunk_planner.enabled=true`.
    - Idempotent, không I/O đĩa.
    - _Requirements: 6.1, 6.2, 6.3, 6.4_

  - [ ]* 5.2 Property test P10 — Migration idempotent và complete
    - **Property 10: Backward compat migration idempotent và complete**
    - **Validates: Requirements 6.1, 6.2, 6.3, 14.2**
    - File: `tests/test_pool_migration_properties.py`.
    - Strategy legacy settings (ngẫu nhiên có/không `settings_json`, `copilot_accounts`); assert (a) mọi credential cũ vào đúng 1 pool, (b) mọi stage có ≥1 pool sau migration, (c) `migrate(migrate(x).asdict()) == migrate(x).asdict()`.

  - [ ]* 5.3 Unit test ví dụ — settings.json thực tế ở repo (Requirement 14.3)
    - File: `tests/test_pool_migration.py`.
    - Đọc `settings.json` hiện tại của repo (sau khi xóa `ai/pools[]` nếu có), gọi `migrate_legacy_ai_settings`, assert không exception và config result hợp lệ qua `PoolRegistry.validate` + `StageRouter.validate`.
    - _Requirements: 14.3_

- [ ] 6. Phase 2 — Settings normalize và validation

  - [ ] 6.1 Cập nhật `Settings._normalize_ai_settings` cho schema mới
    - File sửa: `app_backend/core/settings.py`.
    - Thêm `_normalize_pools(value)` gọi `PoolRegistry.validate`.
    - Thêm `_normalize_stage_routing(value, pools)` gọi `StageRouter.validate`.
    - Thêm `_normalize_chunk_planner(value)` accept `{enabled: bool, salience_threshold: int 1..10}`.
    - Bất kỳ lỗi → `ValueError` (route layer convert thành 400).
    - _Requirements: 3.1, 3.4, 3.5, 3.7, 9.3_

  - [ ]* 6.2 Property test P1 — Round-trip pools[] + stage_routing + chunk_planner
    - **Property 1: Pool + Stage Routing schema round-trip serialization**
    - **Validates: Requirements 3.1, 3.4, 14.1**
    - File: `tests/test_pool_settings_properties.py`.
    - Strategy `pools_list_strategy()` + `stage_routing_strategy(pools)`; assert `parse(serialize(config))` bằng config gốc, thứ tự pool_keys trong stage_routing và account list được giữ.

  - [ ] 6.3 `Settings.resolve_ai_runtime` áp `migrate_legacy_ai_settings`
    - File sửa: `app_backend/core/settings.py`.
    - Apply migration trước khi return runtime config; runtime trả về luôn có `pools[]`, `stage_routing`, `chunk_planner` (kể cả khi user chưa migrate).
    - _Requirements: 5.5, 6.1, 6.2, 6.3, 6.5, 6.6_

- [ ] 7. Phase 2 — Wire `PoolEngine` vào `PipelineService`

  - [ ] 7.1 `PipelineService.get_pipeline()` khởi tạo `PoolEngine` từ runtime
    - File sửa: `app_backend/services/pipeline_service.py`.
    - Build `PoolEngine` từ `Settings.resolve_ai_runtime()` thay vì khởi tạo `BuiltinCopilotClient` đơn / `OpenAICompatibleAdapter` đơn.
    - Cache PoolEngine theo config hash; rebuild khi settings reload.
    - _Requirements: 5.1, 12.1_

  - [ ] 7.2 Refactor `StageRoutingAIClient` delegate qua `PoolEngine`
    - File sửa: `app_backend/services/pipeline_service.py`.
    - `post_json(endpoint, payload)` đọc `payload._mk_stage_pool`, gọi `pool_engine.acquire_adapter`, dispatch `adapter.post_json`, `report_success` / `report_failure` theo kết quả.
    - Convert `NoPoolAvailableError` thành `AIProviderError(error_code="no_pool_available", retryable=True)`.
    - _Requirements: 5.1, 5.2_

  - [ ] 7.3 Verify `_ai_client._stage_pool_metadata` không thay đổi
    - File: `app_backend/services/story_agent/_ai_client.py`.
    - Đảm bảo metadata `_mk_stage_pool` đã sinh đủ `stage`, `pool_key` (optional), `provider` (optional) cho mọi tool call hiện tại; không thay đổi mixin chain của `StoryAgentRuntime`.
    - _Requirements: 5.2_

  - [ ]* 7.4 Integration test — Resume job với backward-compat migration
    - File: `tests/test_resume_job_pool_engine.py`.
    - Tạo `settings.json` cũ (chỉ có `ai/settings_json` + `ai/copilot_accounts`), enqueue job, dừng giữa chừng, resume → assert pipeline tiếp tục bình thường, dùng Pool `legacy_default` / `legacy_copilot`.
    - _Requirements: 6.1, 6.2, 12.6_

- [ ] 8. Checkpoint — Pool Engine end-to-end khả dụng cho pipeline cũ
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 9. Phase 3 — Settings API và Test Connection

  - [ ] 9.1 Cập nhật `POST /settings/ai` validate schema mới
    - File sửa: route settings (ví dụ `app_backend/api/routes/settings.py`).
    - Apply `Settings._normalize_ai_settings` đã extend; nếu raise → 400 với message cụ thể (pool_key trùng / stage trỏ pool không tồn tại / account thiếu field).
    - Khi save thành công, gọi `service_container.pool_engine.reload_from_settings(...)`.
    - _Requirements: 5.5, 6.5, 9.3, 9.4_

  - [ ] 9.2 Endpoint `POST /settings/ai/test-connection`
    - File mới hoặc sửa: route settings.
    - Schema `TestConnectionRequest` / `TestConnectionResponse` theo design.
    - Logic: `pool_engine.acquire_adapter` ở chế độ "test mode" (bypass cooldown side-effect — Requirement 9.6), gửi prompt nhỏ, timeout 30s, trả `{status, latency_ms?, error_code?, message?}`.
    - _Requirements: 9.1, 9.2, 9.5, 9.6_

  - [ ]* 9.3 Property test P11 — Test Connection không mutate Pool Engine state
    - **Property 11: Test Connection không mutate Pool Engine state**
    - **Validates: Requirements 9.6**
    - File: `tests/test_test_connection_properties.py`.
    - Snapshot `CooldownTracker` state trước, run chuỗi `test_pool` (cả OK lẫn fail mock), snapshot sau, assert deep-equal.

  - [ ]* 9.4 Integration test — Settings API
    - File: `tests/test_settings_api_pools.py`.
    - POST schema mới đầy đủ → 200 + file written.
    - POST với pool_key trùng → 400 + reason.
    - POST với stage trỏ pool không tồn tại → 400 + reason.
    - GET sau migration ngầm → response chứa `pools[]` đã migrate.
    - POST `/settings/ai/test-connection` với mock provider → 200 + status.
    - _Requirements: 9.1, 9.2, 9.3, 9.4, 9.5_

- [ ] 10. Phase 3 — AI Settings UI (tab Pools, Stage Routing, Test Connection)

  - [ ] 10.1 Mở rộng `EditorAISettingsModal` thành layout tab
    - File sửa: `app_desktop/src/pages/editor/EditorAISettingsModal.tsx`.
    - Thêm tab navigation: "General", "Pools", "Stage Routing", "Test Connection".
    - Tab General giữ nguyên các trường hiện có (`memory_rag.top_k`, `reviewer_max_chars`, `fallback_model`).
    - State management qua `PoolFormState`, `PoolAccountFormState`, `StageRoutingFormState` theo design.
    - _Requirements: 7.1, 7.8_

  - [ ] 10.2 Tab Pools — list + CRUD form
    - List Pool hiển thị `label`, `provider`, số account, trạng thái enabled.
    - Form thêm/sửa: `pool_key`, label, provider (chọn `openai_compatible` / `copilot`), model, weight, cooldown, enabled.
    - Form account openai_compatible: nhiều cặp `base_url` + `api_key`, `api_key` masked + nút "hiện".
    - Form account copilot: chọn / thêm browser profile, KHÔNG có trường `api_key`.
    - Submit gọi `Settings_API`, hiển thị success / error validation.
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.7_

  - [ ] 10.3 Tab Pools — confirm khi xóa pool còn được tham chiếu
    - Khi xóa, kiểm tra Pool có trong `stage_routing` nào không; nếu có, hiển thị dialog yêu cầu user gỡ Pool khỏi mọi Stage trước.
    - _Requirements: 7.6_

  - [ ] 10.4 Tab Stage Routing — drag-and-drop ordered list
    - Liệt kê đủ 6 Stage hợp lệ + (nếu có) `chunk_planner`.
    - Mỗi Stage hiển thị danh sách Pool Key đã chọn theo thứ tự ưu tiên giảm dần.
    - Nút "Thêm Pool" chỉ chọn từ Pool Key có trong tab Pools.
    - Drag-drop reorder → gọi `Settings_API` lưu thứ tự mới.
    - Cảnh báo (không chặn lưu) nếu Pool ưu tiên cao nhất có provider không phù hợp với Stage.
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6_

  - [ ] 10.5 Tab Test Connection — UI nút và hiển thị kết quả
    - Nút "Kiểm tra kết nối" ở mỗi Pool và mỗi Account.
    - Gọi `POST /settings/ai/test-connection`, render OK + latency hoặc error code + message inline.
    - _Requirements: 9.1, 9.2_

  - [ ]* 10.6 Vitest snapshot tests cho Pools / Stage Routing tab (optional)
    - File: `app_desktop/src/pages/editor/__tests__/EditorAISettingsModal.test.tsx`.
    - Render snapshot cho 3 trạng thái: empty, có Pool, có Stage Routing.
    - _Requirements: 7.1, 8.1_

- [ ] 11. Phase 4 — `must_include` theo `salience_score`

  - [ ] 11.1 Sửa `_build_must_include` dùng `salience_threshold`
    - File sửa: `app_backend/services/story_agent/_context_engine.py`.
    - Chọn item có `salience_score >= salience_threshold`, sort giảm dần, cap 5 items.
    - `salience_threshold` đọc từ `runtime['ai']['chunk_planner']['salience_threshold']` (default 6).
    - Backward-compat: nếu không có `salience_score`, giữ behavior cũ (theo thứ tự).
    - _Requirements: 11.1, 11.2_

  - [ ]* 11.2 Property test P15 — `must_include` theo salience
    - **Property 15: must_include selection theo salience_score**
    - **Validates: Requirements 11.1**
    - File: `tests/test_must_include_properties.py`.
    - Strategy `evidence_packet_strategy()` + threshold ∈ [1, 10]; assert kết quả (a) chỉ chứa item ≥ threshold, (b) sort giảm dần, (c) cap 5.

- [ ] 12. Phase 4 — Chunk Planner

  - [ ] 12.1 Tạo dataclass `WindowPlan` (BeatTarget, CharacterArc, TempoPlanItem)
    - File mới: `app_backend/services/story_agent/_chunk_planner_schema.py`.
    - Frozen dataclass theo design Data Models. Schema version "1.0".
    - _Requirements: 10.1_

  - [ ] 12.2 Implement `ChunkPlanner.plan_window` + `fallback_plan`
    - File mới: `app_backend/services/story_agent/_chunk_planner.py`.
    - `plan_window(window_id, window_context, ocr_by_frame, frame_metadata)` → AI call qua `_chat_json` với `tool_name='chunk_planner'`, `_mk_stage_pool.stage='chunk_planner'`.
    - `fallback_plan(window_context)` rule-based: tempo từ heuristic short/medium/emphasis, beat_targets copy `beat_map`, character_arcs từ `main_characters`.
    - Khi AI fail (sau pool exhaust hoặc schema sai), trả `fallback_plan` với `flags=["CHUNK_PLAN_FALLBACK"]`.
    - _Requirements: 10.1, 10.2, 10.4_

  - [ ] 12.3 Implement `ChunkPlanCache`
    - File: `app_backend/services/story_agent/_chunk_planner.py` (cùng module).
    - In-memory cache keyed `window_id`, lifetime trong process run; API `get/set/clear`.
    - _Requirements: 10.7_

  - [ ] 12.4 Wire `ChunkPlanner` vào `FrameProcessor.process_single_frame`
    - File sửa: `app_backend/services/story_agent/_frame.py` (hoặc tương đương).
    - Sau khi `build_window_story_context` → check `ChunkPlanCache.get(window_id)`. Nếu miss và `chunk_planner.enabled=True`, gọi `plan_window` và lưu cache. Nếu disabled → skip.
    - _Requirements: 10.1, 10.5, 10.6, 10.7_

  - [ ] 12.5 Inject `WindowPlan` vào Writer prompt
    - File sửa: `app_backend/services/story_agent/_narration.py` (hoặc Writer mixin tương đương).
    - Khi có `WindowPlan`, payload writer thêm `beat_target` (cho frame đó), `character_arcs`, `tempo_plan` (cho frame đó), giữ nguyên các trường hiện có (`recent_narrations`, `opener_history`, `character_reference_lock`, `next_beats`, `style_contract`).
    - Khi không có `WindowPlan` (cache miss + fallback), payload không có các trường này (giữ contract writer cũ).
    - _Requirements: 10.3_

  - [ ] 12.6 Thêm stage `chunk_planner` vào `VALID_STAGES` + default routing
    - File sửa: `app_backend/services/pool_engine/router.py`.
    - `VALID_STAGES` thêm `"chunk_planner"`.
    - Default routing fallback: nếu user không cấu hình `stage_routing.chunk_planner`, dùng routing của `summary`.
    - _Requirements: 10.2_

  - [ ]* 12.7 Property test P12 — WindowPlan schema completeness
    - **Property 12: WindowPlan schema completeness**
    - **Validates: Requirements 10.1**
    - File: `tests/test_chunk_planner_properties.py`.
    - Strategy `window_context_strategy()`; assert `WindowPlan` có đủ fields, `confidence ∈ [0,1]`, `target_tempo ∈ {short, medium, emphasis}`.

  - [ ]* 12.8 Property test P13 — ChunkPlanCache enforces single AI call per window
    - **Property 13: ChunkPlanCache enforces single AI call per window**
    - **Validates: Requirements 10.5, 10.6, 10.7**
    - File: `tests/test_chunk_planner_properties.py`.
    - Mock `chat_json` counter; gọi `plan_window` N lần với cùng `window_id`; assert đúng 1 AI call (nếu enabled), 0 (nếu disabled).

  - [ ]* 12.9 Property test P14 — Writer prompt chứa `WindowPlan` khi có sẵn
    - **Property 14: Writer prompt chứa WindowPlan khi có sẵn**
    - **Validates: Requirements 10.3**
    - File: `tests/test_chunk_planner_properties.py`.
    - Inject `WindowPlan` vào cache, trigger writer; assert payload chứa `beat_target`, `character_arcs`, `tempo_plan` cho đúng frame; trường hợp cache miss → không có các trường này.

- [ ] 13. Phase 4 — Connector Diversity Enforcer

  - [ ] 13.1 Implement `enforce_connector_diversity` + `ConnectorDiversityResult`
    - File sửa: `app_backend/services/story_agent/_narration_postprocess.py`.
    - Extract connector / opener (4 từ đầu) của `current_text`, kiểm tra trùng với 8 frame trước trong cùng window.
    - Nếu trùng, gọi `repair_callable` (tối đa `max_repair_attempts` lần). Sau giveup, trả best text + `flags=["CONNECTOR_GIVEUP"]`.
    - KHÔNG mutate `window_recent`, `recent_narrations`, `opener_history`.
    - _Requirements: 11.3, 11.4, 11.5, 11.6_

  - [ ] 13.2 Tích hợp `enforce_connector_diversity` vào `_narration_postprocess`
    - File sửa: `app_backend/services/story_agent/_narration_postprocess.py`.
    - Gọi sau khi writer trả text, trước khi update narration history.
    - `repair_callable` route qua Stage `repair` của Pool Engine.
    - Log `CONNECTOR_GIVEUP` vào telemetry pipeline.
    - _Requirements: 11.3, 11.4, 11.5_

  - [ ]* 13.3 Property test P16 — Connector duplicate detect và graceful giveup
    - **Property 16: Connector diversity detection và graceful giveup**
    - **Validates: Requirements 11.4, 11.5**
    - File: `tests/test_connector_diversity_properties.py`.
    - Strategy window narrations; assert (a) trigger repair khi duplicate, (b) sau `max_repair_attempts` vẫn duplicate trả `CONNECTOR_GIVEUP` không raise.

  - [ ]* 13.4 Property test P17 — ConnectorDiversityEnforcer không mutate inputs
    - **Property 17: ConnectorDiversityEnforcer không mutate inputs**
    - **Validates: Requirements 11.6**
    - File: `tests/test_connector_diversity_properties.py`.
    - Snapshot `window_recent`, `recent_narrations`, `opener_history` trước/sau gọi; assert deep-equal.

- [ ] 14. Checkpoint — Narrative coherence verified
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 15. Phase 5 — Final wiring và verification

  - [ ] 15.1 Khởi tạo Pool Engine trong `app_backend/main.py:create_app()`
    - File sửa: `app_backend/main.py`.
    - Build `PoolEngine` ngay khi backend boot, lưu vào `service_container`.
    - Không thêm bước thủ công nào ở `run.bat`.
    - _Requirements: 12.1_

  - [ ] 15.2 `service_container` expose `pool_engine` singleton + reload trên save settings
    - File sửa: `app_backend/services/service_container.py`.
    - Method `reload_pool_engine(ai_settings)` gọi `pool_engine.reload_from_settings`.
    - Settings save handler trigger reload.
    - _Requirements: 5.1, 9.4_

  - [ ] 15.3 Bootstrap route expose pool status (read-only)
    - File sửa: `app_backend/api/routes/bootstrap.py`.
    - Trả thêm `pool_engine_status` (list pool_key, label, provider, num_accounts, cooldown_remaining) cho UI khởi tạo.
    - Không lộ api_key thô.
    - _Requirements: 5.6_

  - [ ]* 15.4 Integration test — Backend boot + `/health` timing
    - File: `tests/test_backend_boot_pool_engine.py`.
    - Khởi động `create_app()`, đo thời gian `/health` trả 200, assert sai số ≤ 2 giây so với baseline trước feature.
    - Khởi động với `settings.json` cũ → assert pipeline boot bình thường nhờ Backward Compat Migration.
    - _Requirements: 12.1, 12.2, 12.6_

  - [ ] 15.5 Append note feature DONE vào `docs/changes.md`
    - Một dòng dated note tóm tắt: cleanup hoàn tất, Pool Engine wired, AI Settings UI tabs added, Chunk Planner + Connector Diversity active.
    - _Requirements: 2.6_

- [ ] 16. Final checkpoint — Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.
  - Chạy đầy đủ chuỗi verify theo `AGENTS.md`: `isort`, `black`, `flake8`, `mypy`, `pytest`.
  - Property tests phải xanh ≥ 100 iterations mỗi property.

## Notes

- Tasks marked với `*` là optional (test sub-tasks) và có thể skip cho MVP. Top-level tasks không bao giờ được mark `*`.
- Mỗi property test là 1 sub-task riêng để counterexample dễ shrink và debug.
- Mỗi sub-task tham chiếu requirement clause cụ thể (granular sub-requirement) để traceability.
- Property tests dùng `hypothesis` (đã có trong `requirements-dev.txt` hoặc thêm nếu thiếu); mọi provider call phải mock — không network thật.
- Cleanup được gate bằng test: sau mỗi nhóm xóa, chạy `python -m pytest tests -q` xanh trước khi chuyển task tiếp theo. Nếu test fail vì dangling import, rollback xóa file đó và sửa import trước (Requirement 1.9).
- Backward Compat Migration là pure function trong bộ nhớ — không ghi `settings.json` cho đến khi user save lần đầu qua AI Settings UI (Requirement 6.4, 6.5).
- File `app_backend/main.py:create_app()` là chỗ duy nhất khởi tạo `PoolEngine` để `run.bat dev` / `run.bat fast` không cần đổi (Requirement 12.1).
- Spec này KHÔNG đụng `.kiro/specs/narrative-context-engine/`, KHÔNG đổi Memory 4-tier, KHÔNG đổi window 15 frame (Requirement 12.3, 12.4, 12.5).

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.3", "1.4", "1.5", "1.6", "1.7", "1.8", "1.9"] },
    { "id": 2, "tasks": ["1.10", "1.11"] },
    { "id": 3, "tasks": ["3.1", "3.4", "3.7", "3.8", "5.1", "12.1"] },
    { "id": 4, "tasks": ["3.2", "3.3", "3.5", "3.6", "5.2", "5.3", "4.5", "4.6", "12.6"] },
    { "id": 5, "tasks": ["4.1", "6.1", "11.1"] },
    { "id": 6, "tasks": ["4.2", "4.3", "4.4", "4.7", "4.8", "6.2", "6.3", "11.2"] },
    { "id": 7, "tasks": ["4.9", "7.1", "12.2", "12.3", "13.1"] },
    { "id": 8, "tasks": ["7.2", "7.3", "12.4", "12.5", "13.2"] },
    { "id": 9, "tasks": ["7.4", "9.1", "9.2", "12.7", "12.8", "12.9", "13.3", "13.4"] },
    { "id": 10, "tasks": ["9.3", "9.4", "10.1"] },
    { "id": 11, "tasks": ["10.2", "10.3", "10.4", "10.5"] },
    { "id": 12, "tasks": ["10.6", "15.1", "15.2", "15.3"] },
    { "id": 13, "tasks": ["15.4", "15.5"] }
  ]
}
```
