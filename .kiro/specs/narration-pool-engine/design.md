# Design Document: Narration Pool Engine

## Overview

`narration-pool-engine` mở rộng pipeline kể chuyện hiện tại của MK Studio (đã đạt chất lượng "narrative" nhờ spec `narrative-context-engine` T1–T11) để giải quyết ba vấn đề thực tế:

1. **Bị rate-limit khi xử lý truyện dài.** Pipeline hiện tại nhận 1 cặp `base_url` + `api_key` cho `openai_compatible` và 1 danh sách Copilot account dùng chung cho mọi tool. Khi user chạy batch dài, một stage (vision hoặc writer) đốt hết quota và toàn bộ pipeline kẹt theo. User cần khả năng khai báo nhiều account / nhiều API key và phân phối các stage sang các pool khác nhau.
2. **Code chết / luồng cũ làm rối repo.** Sau khi chốt `StoryAgentRuntime` là pipeline chính thức, các thư mục `hybrid_pipeline/`, `writer_sequential.py`, `vision_worker_pool.py`, `_director.py`, route `/review-agent/hybrid-pipeline`, stub `AiSettingsPanel.tsx`, các nhánh `_is_fast_preset`, file tạm `tmp_*` ở root, và một loạt MD outdated vẫn còn. Developer mới đọc code dễ nhầm. Cleanup là tiền đề để Pool Engine không phải gánh thêm dependency từ các luồng đã chết.
3. **Lời kể giữa 15 frame trong cùng một window vẫn rời rạc.** Mặc dù ContextEngine đã build `beat_map`, `tone_curve`, `arc_summary`, writer hiện tại chỉ thấy context của từng frame và `recent_narrations` cứng, không có một plan chung cho window. Đồng thời `must_include` vẫn lấy theo thứ tự frame thay vì theo `salience_score`, và post-process chưa enforce đa dạng connector.

Spec này giải quyết bằng ba trục thiết kế độc lập, có thể release theo từng phase:

| Trục | Mục tiêu | Khu vực ảnh hưởng |
|------|----------|-------------------|
| **Cleanup (P1, P2)** | Xóa code chết, route chết, file tạm, MD lỗi thời. Sau cleanup chỉ còn `StoryAgentRuntime` là pipeline. | `app_backend/services/`, `app_backend/api/routes/`, `tests/`, repo root. |
| **Pool Engine (P2, P3)** | Schema mới `ai/pools[]` + `ai/stage_routing`, Pool Engine chọn Pool theo Stage với cooldown, AI Settings UI có tab Pools / Stage Routing / Test Connection, backward-compat migration ngầm cho cấu hình cũ. | `app_backend/core/settings.py`, `app_backend/services/pool_engine/` (mới), `app_backend/services/pipeline_service.py`, `app_backend/copilot_engine/client.py`, `app_backend/adapters/ai/openai_compatible_adapter.py`, `app_desktop/src/pages/editor/EditorAISettingsModal.tsx`. |
| **Narrative coherence (P4)** | Chunk Planner mỏng chạy 1 lần / window 15 frame, tinh chỉnh `must_include` theo `salience_score`, enforce connector diversity trong `_narration_postprocess`. | `app_backend/services/story_agent/_batch_context.py`, `_context_engine.py`, `_narration_postprocess.py`, `_frame.py`. |

**Triết lý thiết kế:**
- **Pool Engine là một thành phần backend mỏng** — không tự gọi AI, không biết về pipeline. Nó chỉ quản lý danh sách Pool, chọn Account theo chiến lược, áp Cooldown, và trả về một adapter (`OpenAICompatibleClient` hoặc `BuiltinCopilotClient`) đã được bind vào Account đó.
- **Stage Routing là một bảng tra cứu thuần** — `stage → [pool_key, …]`. Pool Engine duyệt list theo thứ tự ưu tiên, chọn Pool đầu tiên khả dụng. Không có magic.
- **Backward compat migration là pure function** — đầu vào là dict cũ, đầu ra là dict mới, không ghi ra đĩa. Chạy lại trên cùng input cho cùng output (idempotent).
- **Chunk Planner là optional augment** — nếu fail / disabled, pipeline rơi về luồng rule-based hiện tại (không chặn batch).
- **Cleanup được gate bằng test** — sau mỗi lần xóa, test suite phải chạy xanh trước khi bước tiếp.

Spec này KHÔNG đụng vào `narrative-context-engine` (đã DONE), KHÔNG đổi mô hình Memory 4-tier, KHÔNG đổi kích thước window 15 frame.

---

## Architecture

### Sơ đồ tổng thể (sau khi feature DONE)

```mermaid
flowchart TD
    A["AI Settings UI<br/>(EditorAISettingsModal)"] -->|"POST /settings/ai"| B["Settings API<br/>+ Settings Validator"]
    B -->|"persist ai/pools[],<br/>ai/stage_routing,<br/>ai/chunk_planner"| C["settings.json"]

    D["StoryAgentRuntime<br/>FrameProcessor"] -->|"tool call (vision/<br/>summary/context/writer/<br/>final_check/repair/<br/>chunk_planner)"| E["Stage Routing AI Client"]
    E -->|"_mk_stage_pool metadata"| F["Pool Engine"]
    F -->|"select Pool by routing"| G{"Pool provider?"}
    G -->|"openai_compatible"| H["OpenAI Pool Client<br/>(N base_url+api_key)"]
    G -->|"copilot"| I["Copilot Pool Client<br/>(BuiltinCopilotClientPool)"]
    H -.->|"429 / 5xx"| F
    I -.->|"429 / 5xx"| F
    F -->|"mark cooldown,<br/>retry next pool"| F

    C -->|"on backend boot<br/>or settings reload"| F
    C -->|"Backward Compat<br/>Migration (in-memory)"| F

    subgraph Narrative_Coherence["Narrative Coherence (Phase 4)"]
        J["build_window_story_context<br/>(per 15-frame window)"]
        J --> K["Chunk Planner<br/>(AI call, stage=chunk_planner)"]
        K -->|"beat_targets,<br/>character_arcs,<br/>tempo_plan"| L["Writer prompt"]
        L --> M["_narration_postprocess<br/>+ Connector Diversity"]
    end
    K -.->|"routes through"| E
    D -.->|"runs"| Narrative_Coherence
```

### Các thành phần chính và trách nhiệm

| Thành phần | File | Trách nhiệm | Mới / Sửa / Xóa |
|------------|------|-------------|-----------------|
| `PoolEngine` | `app_backend/services/pool_engine/engine.py` | Quản lý danh sách Pool, chọn Pool theo Stage Routing, áp Cooldown, expose adapter cho Pipeline Service | **Mới** |
| `PoolRegistry` | `app_backend/services/pool_engine/registry.py` | Build Pool từ `ai/pools[]`, validate Pool key duy nhất, build adapter cache | **Mới** |
| `CooldownTracker` | `app_backend/services/pool_engine/cooldown.py` | Theo dõi `cooldown_until` của từng Pool / Account, expose `is_available`, `mark_rate_limited`, `mark_5xx` | **Mới** |
| `StageRouter` | `app_backend/services/pool_engine/router.py` | Đọc `ai/stage_routing`, trả về Pool đầu tiên khả dụng cho một Stage, fallback default routing | **Mới** |
| `BackwardCompatMigration` | `app_backend/services/pool_engine/migration.py` | Pure function biến `ai/settings_json` + `ai/copilot_accounts` cũ thành `ai/pools[]` + `ai/stage_routing` ngầm | **Mới** |
| `PoolEngineSettings` | `app_backend/core/settings.py` | Validate + normalize schema mới khi `POST /settings/ai`, giữ tương thích `_normalize_ai_settings` | **Sửa** |
| `StageRoutingAIClient` | `app_backend/services/pipeline_service.py` | Đã có; sửa để dispatch qua `PoolEngine` thay vì giữ `default_client` + `copilot_client` riêng | **Sửa** |
| `BuiltinCopilotClientPool` | `app_backend/copilot_engine/client.py` | Đã có; tái sử dụng cho mỗi Pool có provider=`copilot` | **Tái sử dụng** |
| `OpenAICompatibleClient` | `app_backend/adapters/ai/openai_compatible_adapter.py` | Đã có; mỗi Account `openai_compatible` được wrap thành 1 instance | **Tái sử dụng** |
| `ChunkPlanner` | `app_backend/services/story_agent/_chunk_planner.py` | AI agent mỏng chạy 1 lần / window 15 frame, output `beat_targets`, `character_arcs`, `tempo_plan` | **Mới** |
| `ConnectorDiversityEnforcer` | `app_backend/services/story_agent/_narration_postprocess.py` | Mở rộng module hiện có để check + trigger AI Repair khi 2 narration kế tiếp dùng cùng connector | **Sửa** |
| `MustIncludeSelector` | `app_backend/services/story_agent/_context_engine.py` | Sửa phương thức build `must_include` để dùng `salience_score` + `salience_threshold` | **Sửa** |
| `EditorAISettingsModal` | `app_desktop/src/pages/editor/EditorAISettingsModal.tsx` | Thêm tab Pools, tab Stage Routing, nút Test Connection | **Sửa** |
| `PoolSettingsAPI` | `app_backend/api/routes/settings.py` (hoặc tương đương) | Endpoint `POST /settings/ai/test-connection` cho UI Test Connection | **Mới (endpoint)** |

### Thư mục bị xóa / file bị xóa (Phase 1 + Phase 2 cleanup)

| Path | Lý do |
|------|-------|
| `app_backend/services/hybrid_pipeline/` (toàn bộ 12 file) | Pipeline cũ thay thế bởi `StoryAgentRuntime`, không còn route nào enqueue |
| `app_backend/services/writer_sequential.py` | Đã được merge vào `_narration.py` |
| `app_backend/services/vision_worker_pool.py` | Vision concurrency không còn dùng; pool concurrency chuyển sang `BuiltinCopilotClientPool` |
| `app_backend/services/story_agent/_director.py` | Mixin chưa wire vào `StoryAgentRuntime` (kiểm tra trong T-cleanup) |
| Endpoint `/review-agent/hybrid-pipeline` (handler `run_hybrid_pipeline`) trong `app_backend/api/routes/review_agent.py` | Không còn pipeline backing |
| `JobManager.enqueue_hybrid_pipeline` + tham số `hybrid_pipeline_engine` | Không còn pipeline backing |
| `app_backend/api/schemas/review_agent.py::HybridPipelineRequest` | Schema không còn dùng |
| `app_desktop/src/features/editor/AiSettingsPanel.tsx` | File chỉ chứa `export {}` |
| Hằng số `preset = "agent"` hard-code + nhánh `_is_fast_preset()` | Pipeline chỉ còn 1 chế độ (Safe Mode) |
| `tmp_backend_8768.log` … `tmp_backend_8782.log`, `tmp_*.py` ở root | File debug tạm |
| Các MD outdated ở root (xem Requirement 2.3) | Document cũ không khớp pipeline hiện tại |
| `backup-root-ui-editor-before-restore.patch`, `backup-ui-editor-before-restore.patch` | Patch backup không còn dùng |
| Test files: `tests/test_hybrid_pipeline*.py`, `tests/test_vision_worker_pool.py`, `docs/hybrid_pipeline_demo.py` | Test cho code đã xóa |
| Đoạn test `test_hybrid_pipeline_progress_moves_from_prepare_to_processing` trong `tests/test_job_manager.py` | Test pipeline đã xóa |

Cleanup được chia làm các bước nhỏ, mỗi bước phải chạy được `python -m pytest tests -q` xanh trước khi commit (xem Testing Strategy).

### Luồng chọn Pool và áp Cooldown

```mermaid
sequenceDiagram
    participant Stage as StoryAgentRuntime stage
    participant Client as StageRoutingAIClient
    participant Engine as PoolEngine
    participant Router as StageRouter
    participant Cooldown as CooldownTracker
    participant Adapter as Pool Adapter (OpenAI / Copilot)

    Stage->>Client: post_json(payload, _mk_stage_pool={stage,pool_key,…})
    Client->>Engine: select_pool_for_stage(stage, payload)
    Engine->>Router: ordered pool_keys for stage
    Router-->>Engine: [pool_a, pool_b, pool_c]
    loop for each pool_key in order
        Engine->>Cooldown: is_pool_available(pool_key)
        alt Pool đang cooldown
            Engine->>Engine: skip pool, try next
        else Pool khả dụng
            Engine->>Cooldown: pick_account(pool, weight, cooldown)
            Cooldown-->>Engine: account_index | None
            alt Không có Account khả dụng
                Engine->>Engine: skip pool, try next
            else Có Account
                Engine->>Adapter: bind(pool, account)
                Adapter->>Adapter: post to provider
                alt 200 OK
                    Adapter-->>Engine: response
                    Engine->>Cooldown: record_success(pool, account, latency)
                    Engine-->>Client: response
                else 429
                    Adapter-->>Engine: AIProviderError(rate_limited)
                    Engine->>Cooldown: mark_rate_limited(pool, account, cooldown_seconds)
                    Engine->>Engine: try next pool / account
                else 5xx
                    Adapter-->>Engine: AIProviderError(server_error)
                    Engine->>Cooldown: mark_5xx(pool, account, short_cooldown)
                    Engine->>Engine: try next pool / account
                end
            end
        end
    end
    Engine-->>Client: NoPoolAvailable(error, attempted_pools, cooldowns_remaining)
    Client-->>Stage: AIProviderError(error_code="no_pool_available")
```

**Quan điểm**: `PoolEngine` chỉ kiểm soát chọn Pool/Account và áp Cooldown. Không retry trong cùng tool call (retry policy đã có sẵn ở tầng `_retry_policy.py`). Một lần `select_pool_for_stage` = một lần dispatch.

### Tích hợp Chunk Planner vào pipeline

```mermaid
flowchart LR
    subgraph Window["Window (15 frames)"]
        A["build_window_story_context()<br/>beat_map, tone_curve, arc_summary"]
    end
    A -->|"on first frame of window"| B{"chunk_planner.enabled?"}
    B -->|"yes"| C["ChunkPlanner.plan_window()<br/>(AI call, stage=chunk_planner)"]
    C -->|"success"| D["Cache window_plan by window_id"]
    C -.->|"fail (after pool exhausted)"| E["fallback: rule-based context"]
    B -->|"no"| E
    D --> F["FrameProcessor.process_single_frame"]
    E --> F
    F --> G["WriterMixin.run_with_context<br/>+ window_plan injected"]
    G --> H["_narration_postprocess<br/>+ Connector Diversity"]
```

**Cache key**: `window_id` (string) — Chunk Planner chạy tối đa 1 lần / window. Nếu retry frame trong cùng window, đọc lại từ cache.

### Tích hợp Pool Engine vào StoryAgentRuntime (không thay đổi mixin chain)

`StoryAgentRuntime` không cần biết về Pool Engine. Nó vẫn gọi `client.post_json(...)` với `_mk_stage_pool` metadata như hiện tại. Chỉ `client` (vốn là `StageRoutingAIClient`) được wire lại để delegate sang `PoolEngine`:

```python
# pipeline_service.py (sau feature)
class StageRoutingAIClient:
    def __init__(self, pool_engine: PoolEngine, runtime: dict[str, Any]):
        self.pool_engine = pool_engine
        self.runtime = runtime
        self.base_url = "router://pool-engine"

    def post_json(self, endpoint, payload):
        stage_pool = (payload or {}).get("_mk_stage_pool") or {}
        adapter = self.pool_engine.acquire_adapter(stage_pool)
        try:
            return adapter.post_json(endpoint, payload)
        except AIProviderError as exc:
            self.pool_engine.report_failure(adapter, exc)
            raise
```

**Mixin chain của `StoryAgentRuntime` không đổi.** `_ai_client._stage_pool_metadata` không đổi (đã sinh đúng metadata). Chỉ wiring ở `pipeline_service.py` đổi.

---

## Components and Interfaces

### 1. PoolEngine (mới)

**File:** `app_backend/services/pool_engine/engine.py`

```python
@dataclass(frozen=True)
class AcquiredAdapter:
    """Một adapter đã được bind vào một Account cụ thể của một Pool cụ thể."""
    pool_key: str
    account_index: int
    provider: Literal["openai_compatible", "copilot"]
    adapter: Any  # OpenAICompatibleClient hoặc BuiltinCopilotClient

class PoolEngine:
    """Mặt tiền chính, được PipelineService khởi tạo 1 lần / config hash."""

    def __init__(
        self,
        *,
        pools_config: list[dict[str, Any]],
        stage_routing: dict[str, list[str]],
        cooldown_defaults: dict[str, int] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None: ...

    def acquire_adapter(self, stage_pool_metadata: dict[str, Any]) -> AcquiredAdapter:
        """
        Đọc `stage_pool_metadata['stage']` (và optional `pool_key` / `provider`),
        chọn Pool đầu tiên khả dụng theo Stage Routing, chọn Account, và trả về adapter.

        Raises:
            NoPoolAvailableError: Nếu tất cả Pool trong routing đều cooldown / disabled.
            PoolMisconfiguredError: Nếu Stage không có entry trong routing và không có
                Pool default phù hợp.
        """

    def report_failure(
        self, acquired: AcquiredAdapter, error: AIProviderError
    ) -> None:
        """
        Áp Cooldown cho Account dựa trên error code:
          - rate_limited / 429 → cooldown = pool.cooldown_seconds (mặc định 600s copilot, 60s OpenAI-compat)
          - server_error / 5xx → cooldown = pool.short_cooldown_seconds (mặc định 30s)
          - login_required, copilot_browser_error → cooldown = 30s + log warning
          - các error khác (400, 422, …) → không cooldown
        """

    def report_success(self, acquired: AcquiredAdapter, latency_ms: int) -> None:
        """Telemetry: ghi log pool_key/account_index/latency, không lưu api_key thô."""

    def list_pools_status(self) -> list[dict[str, Any]]:
        """Cho UI hiển thị: pool_key, label, provider, num_accounts, cooldown_remaining."""

    def reload_from_settings(self, ai_settings: dict[str, Any]) -> None:
        """Khi user lưu settings mới, rebuild registry mà không restart backend."""
```

**Threading**: PoolEngine dùng `threading.RLock` cho mọi state mutation (cooldown, account index counter). Mọi method đều thread-safe.

### 2. PoolRegistry (mới)

**File:** `app_backend/services/pool_engine/registry.py`

```python
@dataclass(frozen=True)
class PoolAccount:
    index: int                       # 0-based
    enabled: bool
    label: str
    # openai_compatible
    base_url: str = ""
    api_key: str = ""
    # copilot
    profile: str = ""

@dataclass(frozen=True)
class Pool:
    pool_key: str
    label: str
    provider: Literal["openai_compatible", "copilot"]
    model: str
    enabled: bool
    weight: int                      # 1..10
    cooldown_seconds: int            # rate-limit cooldown
    short_cooldown_seconds: int      # 5xx cooldown
    accounts: list[PoolAccount]

class PoolRegistry:
    @staticmethod
    def from_settings(pools_config: list[dict[str, Any]]) -> dict[str, Pool]:
        """Validate + build immutable Pool objects keyed by pool_key."""

    @staticmethod
    def validate(pools_config: list[dict[str, Any]]) -> list[str]:
        """Trả về list lỗi (empty = hợp lệ). Used by Settings Validator."""

    def get(self, pool_key: str) -> Pool: ...
    def __iter__(self) -> Iterator[Pool]: ...
```

**Validation rules** (Requirement 3 + 4):
- Pool key non-empty, unique trong list.
- `provider in {"openai_compatible", "copilot"}`.
- `weight in [1, 10]` (default 1).
- `cooldown_seconds >= 0`, default 600 (copilot) hoặc 60 (openai_compatible).
- Mỗi Account `openai_compatible` phải có `base_url` non-empty + `api_key` non-empty.
- Mỗi Account `copilot` phải có `profile` non-empty (browser profile id).
- `accounts` phải có ít nhất 1 entry.

### 3. CooldownTracker (mới)

**File:** `app_backend/services/pool_engine/cooldown.py`

```python
class CooldownTracker:
    """In-memory bookkeeping cho Account-level cooldown."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None: ...

    def mark_rate_limited(self, pool_key: str, account_index: int, seconds: float) -> None: ...
    def mark_server_error(self, pool_key: str, account_index: int, seconds: float) -> None: ...
    def clear(self, pool_key: str, account_index: int) -> None: ...

    def is_account_available(self, pool_key: str, account_index: int) -> bool: ...
    def is_pool_available(self, pool: Pool) -> bool:
        """True nếu pool.enabled và có ít nhất 1 account enabled không cooldown."""
    def remaining_seconds(self, pool_key: str, account_index: int) -> float: ...

    def pick_account(self, pool: Pool) -> int | None:
        """Chọn account theo round-robin có trọng số `weight`. None nếu không có account khả dụng."""
```

**Round-robin có trọng số**:
- Mỗi `pool_key` có một counter `_round_robin_counter`.
- Mỗi lần pick, lọc danh sách account enabled + không cooldown.
- Nhân list theo `weight` (account weight=2 xuất hiện 2 lần) rồi `counter % len(weighted_list)`.
- Tăng counter mỗi lần pick. (Đảm bảo distribution xấp xỉ proportional với weight.)

### 4. StageRouter (mới)

**File:** `app_backend/services/pool_engine/router.py`

```python
DEFAULT_PROVIDER_BY_STAGE: dict[str, str] = {
    "vision":          "any",  # ưu tiên model có vision
    "summary":         "any",
    "context":         "any",
    "writer":          "any",
    "final_check":     "any",
    "repair":          "any",
    "chunk_planner":   "any",  # mới ở Phase 4
}

VALID_STAGES = frozenset(DEFAULT_PROVIDER_BY_STAGE.keys())

class StageRouter:
    def __init__(self, stage_routing: dict[str, list[str]], registry: PoolRegistry) -> None: ...

    def get_ordered_pools(self, stage: str) -> list[Pool]:
        """
        Trả về list Pool theo thứ tự ưu tiên giảm dần.
        Nếu stage không có entry, fallback: list Pool đầu tiên cùng provider phù hợp.
        Pool đã disabled vẫn xuất hiện trong list — Cooldown filtering xảy ra ở PoolEngine.
        """

    @staticmethod
    def validate(stage_routing: dict[str, list[str]], registry: PoolRegistry) -> list[str]:
        """
        Validate stage names và pool_keys tồn tại.
        Stage không thuộc VALID_STAGES → lỗi.
        Pool key không tồn tại trong registry → lỗi.
        """
```

### 5. BackwardCompatMigration (mới)

**File:** `app_backend/services/pool_engine/migration.py`

```python
@dataclass(frozen=True)
class MigratedConfig:
    pools: list[dict[str, Any]]              # ai/pools[]
    stage_routing: dict[str, list[str]]      # ai/stage_routing
    chunk_planner: dict[str, Any]            # ai/chunk_planner

def migrate_legacy_ai_settings(ai_settings: dict[str, Any]) -> MigratedConfig:
    """
    Pure function. Không đọc / ghi file. Idempotent.

    Logic:
      1. Nếu ai_settings đã có 'pools' và 'stage_routing' (schema mới) → trả về như cũ.
      2. Nếu có 'settings_json' với base_url + api_key → tạo Pool 'legacy_default'
         (provider=openai_compatible, model=main_model).
      3. Nếu có 'copilot_accounts' với enabled=true → tạo Pool 'legacy_copilot'
         (provider=copilot, model=main_model, weight=1, cooldown=600).
      4. stage_routing mặc định:
         - Đọc 'narration_pipeline.stage_pools' cũ (nếu có), map mỗi stage:
           provider=copilot → routing = ['legacy_copilot']
           provider=openai_compatible → routing = ['legacy_default']
           không xác định → routing = ['legacy_default'] (nếu có) ngược lại ['legacy_copilot']
      5. chunk_planner mặc định: {'enabled': True}
      6. Nếu không có cả legacy_default lẫn legacy_copilot → trả về MigratedConfig
         với pools=[] (caller phải báo lỗi rõ ràng yêu cầu cấu hình).
    """
```

**Idempotence**: `migrate(migrate(x).asdict()) == migrate(x).asdict()` cho mọi input hợp lệ. Đảm bảo bằng property test (Requirement 14.2).

### 6. ChunkPlanner (mới)

**File:** `app_backend/services/story_agent/_chunk_planner.py`

```python
@dataclass(frozen=True)
class WindowPlan:
    schema_version: str = "1.0"
    window_id: str
    beat_targets: list[dict[str, Any]]       # [{frame, beat_intent, target_emotion}]
    character_arcs: list[dict[str, Any]]     # [{char_id, arc_phase, transition_frames}]
    tempo_plan: list[dict[str, Any]]         # [{frame, target_tempo, target_chars_min, target_chars_max}]
    confidence: float                        # 0..1
    flags: list[str]                         # CHUNK_PLAN_OK, CHUNK_PLAN_FALLBACK, …

class ChunkPlanner:
    def __init__(self, runtime: dict[str, Any], chat_json: Callable, logger): ...

    def plan_window(
        self,
        *,
        window_id: str,
        window_context: dict[str, Any],     # output của build_window_story_context
        ocr_by_frame: dict[int, list[str]],
        frame_metadata: dict[int, dict[str, Any]],
    ) -> WindowPlan:
        """
        AI call qua _chat_json với tool_name='chunk_planner' (mới).
        Stage routing: stage='chunk_planner' (nếu user cấu hình) hoặc fallback stage='summary'.
        """

    def fallback_plan(self, window_context: dict[str, Any]) -> WindowPlan:
        """
        Rule-based fallback khi AI fail. Sinh tempo_plan từ heuristic short/medium/emphasis,
        beat_targets copy từ beat_map, character_arcs từ main_characters.
        """

class ChunkPlanCache:
    """Cache window_plan keyed by window_id. Lifetime: trong process run."""
    def get(self, window_id: str) -> WindowPlan | None: ...
    def set(self, window_id: str, plan: WindowPlan) -> None: ...
    def clear(self, window_id: str | None = None) -> None: ...
```

**Khi nào gọi**: Trong `FrameProcessor.process_single_frame`, sau khi `build_window_story_context` được build hoặc lấy từ cache, kiểm tra `ChunkPlanCache.get(window_id)`. Nếu miss và `chunk_planner.enabled=True`, gọi `ChunkPlanner.plan_window`. Kết quả pass vào prompt của Writer.

**Pool routing**: `_stage_for_tool('chunk_planner')` trả về `'chunk_planner'`. Nếu user không cấu hình routing cho `chunk_planner`, fallback default: routing của `summary`.

### 7. ConnectorDiversityEnforcer (sửa)

**File:** `app_backend/services/story_agent/_narration_postprocess.py`

```python
@dataclass
class ConnectorDiversityResult:
    text: str
    triggered_repair: bool
    duplicate_with_frame: int | None
    connector_used: str

def enforce_connector_diversity(
    *,
    current_text: str,
    current_frame_index: int,
    window_recent: list[dict[str, Any]],   # [{frame_index, text, connector}]
    repair_callable: Callable[[str, str], str] | None = None,
    max_repair_attempts: int = 1,
) -> ConnectorDiversityResult:
    """
    1. Extract connector / opener của current_text (4 từ đầu).
    2. Nếu trùng với connector của bất kỳ frame nào trong window_recent
       (8 frame trước trong cùng window) → trigger repair.
    3. Repair tối đa max_repair_attempts lần. Nếu vẫn trùng, trả về best text + flag.
    4. Update window_recent (caller-side): không thay đổi recent_narrations / opener_history
       đã pass cho writer (giữ contract hiện tại).
    """
```

### 8. MustIncludeSelector (sửa)

**File:** `app_backend/services/story_agent/_context_engine.py`

```python
def _build_must_include(
    self,
    evidence_packet: dict[str, Any],
    salience_threshold: int = 6,
) -> list[str]:
    """
    SỬA: Thay vì lấy theo thứ tự ocr_blocks/visual_only_actions, chọn các item có
    salience_score >= salience_threshold. Sort theo salience_score giảm dần.
    Cap tại 5 items để không quá tải Writer prompt.

    salience_threshold đọc từ runtime['ai']['salience_threshold'] (default 6, range 1-10).
    """
```

### 9. AI Settings UI: Pools tab + Stage Routing tab (sửa)

**File:** `app_desktop/src/pages/editor/EditorAISettingsModal.tsx`

Modal hiện tại có layout với một panel duy nhất. Sau feature, modal có 4 tab:
- **General**: các trường hiện có (memory_rag.top_k, reviewer_max_chars, fallback_model).
- **Pools**: list Pool với CRUD form (mới).
- **Stage Routing**: drag-and-drop ordered list mỗi stage (mới).
- **Test Connection**: chạy test cho 1 Pool / 1 Account, hiển thị OK + latency hoặc error code (mới).

**State shape**:
```ts
type PoolAccountFormState = {
  enabled: boolean;
  label: string;
  baseUrl?: string;     // openai_compatible only
  apiKey?: string;      // openai_compatible only, masked in list
  profile?: string;     // copilot only
};
type PoolFormState = {
  poolKey: string;
  label: string;
  provider: "openai_compatible" | "copilot";
  model: string;
  enabled: boolean;
  weight: number;
  cooldownSeconds: number;
  shortCooldownSeconds: number;
  accounts: PoolAccountFormState[];
};
type StageRoutingFormState = Record<
  "vision" | "summary" | "context" | "writer" | "final_check" | "repair" | "chunk_planner",
  string[]   // pool keys, ordered
>;
```

**Test Connection flow**: UI gọi `POST /settings/ai/test-connection` với `{pool_key, account_index?}`. Backend dùng PoolEngine `acquire_adapter` (bypass Cooldown side-effect — xem Requirement 9.6) gửi 1 prompt nhỏ ("ok") và trả `{status: "ok"|"error", latency_ms?: int, error_code?: string, message?: string}`.

### 10. Settings Validator + API (sửa)

**File:** `app_backend/core/settings.py` + route `POST /settings/ai`

`Settings._normalize_ai_settings` thêm 3 nhánh mới:
- `_normalize_pools(value)` — validate `ai/pools[]` qua `PoolRegistry.validate`. Nếu invalid → raise `ValueError("...")` để API trả 400.
- `_normalize_stage_routing(value, pools)` — validate qua `StageRouter.validate`.
- `_normalize_chunk_planner(value)` — accept `{enabled: bool, salience_threshold: int 1-10}`.

`Settings.resolve_ai_runtime` apply `migrate_legacy_ai_settings` trước khi return runtime config — đảm bảo pipeline cũ vẫn chạy nếu user chưa migrate.

### 11. Telemetry (mới, log only)

**File:** `app_backend/services/pool_engine/telemetry.py`

```python
def log_pool_call(
    *,
    pool_key: str,
    account_index: int,
    stage: str,
    latency_ms: int,
    error_code: str | None,
    logger: logging.Logger,
) -> None:
    """
    Format: pool_engine.call pool_key=writer_a account=2 stage=writer latency=1234ms error=
    KHÔNG log api_key, base_url thô.
    """
```

---

## Data Models

### Pool Engine Settings Schema

```jsonc
// settings.json (after migration)
{
  "ai": {
    "pools": [
      {
        "pool_key": "writer_a",
        "label": "Writer Group A (DeepSeek)",
        "provider": "openai_compatible",
        "model": "deepseek-chat",
        "enabled": true,
        "weight": 1,
        "cooldown_seconds": 60,
        "short_cooldown_seconds": 30,
        "accounts": [
          {
            "enabled": true,
            "label": "deepseek-key-1",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-..."
          },
          {
            "enabled": true,
            "label": "deepseek-key-2",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-..."
          }
        ]
      },
      {
        "pool_key": "vision_copilot",
        "label": "Vision via Copilot (3 accounts)",
        "provider": "copilot",
        "model": "gpt-4o",
        "enabled": true,
        "weight": 1,
        "cooldown_seconds": 600,
        "short_cooldown_seconds": 30,
        "accounts": [
          { "enabled": true, "label": "primary", "profile": "copilot-acc-1" },
          { "enabled": true, "label": "secondary", "profile": "copilot-acc-2" },
          { "enabled": true, "label": "spare", "profile": "copilot-acc-3" }
        ]
      }
    ],
    "stage_routing": {
      "vision":         ["vision_copilot"],
      "summary":        ["writer_a"],
      "context":        ["writer_a"],
      "writer":         ["writer_a"],
      "final_check":    ["writer_a"],
      "repair":         ["writer_a"],
      "chunk_planner":  ["writer_a"]
    },
    "chunk_planner": {
      "enabled": true,
      "salience_threshold": 6
    }
  }
}
```

### Pool dataclass (in-memory, immutable)

```python
@dataclass(frozen=True)
class PoolAccount:
    index: int
    enabled: bool
    label: str
    base_url: str = ""        # openai_compatible only
    api_key: str = ""         # openai_compatible only
    profile: str = ""         # copilot only

@dataclass(frozen=True)
class Pool:
    pool_key: str
    label: str
    provider: Literal["openai_compatible", "copilot"]
    model: str
    enabled: bool
    weight: int
    cooldown_seconds: int
    short_cooldown_seconds: int
    accounts: tuple[PoolAccount, ...]   # immutable
```

### CooldownState (in-memory)

```python
@dataclass
class CooldownState:
    pool_key: str
    account_index: int
    cooldown_until: float          # monotonic time
    reason: Literal["rate_limited", "server_error", "browser_error"]
    error_code: str
    last_error_at: float

# Stored in CooldownTracker as: dict[(pool_key, account_index), CooldownState]
```

### NoPoolAvailableError

```python
@dataclass
class AttemptedPool:
    pool_key: str
    enabled: bool
    accounts_total: int
    accounts_in_cooldown: int
    min_cooldown_remaining_seconds: float

class NoPoolAvailableError(AIProviderError):
    def __init__(self, *, stage: str, attempted: list[AttemptedPool]) -> None:
        message = f"No pool available for stage '{stage}'. Attempted: {[a.pool_key for a in attempted]}"
        super().__init__(message, error_code="no_pool_available", retryable=True)
        self.stage = stage
        self.attempted = attempted
```

### MigratedConfig

```python
@dataclass(frozen=True)
class MigratedConfig:
    pools: tuple[dict[str, Any], ...]
    stage_routing: dict[str, tuple[str, ...]]
    chunk_planner: dict[str, Any]

    def asdict(self) -> dict[str, Any]:
        return {
            "pools": [dict(p) for p in self.pools],
            "stage_routing": {k: list(v) for k, v in self.stage_routing.items()},
            "chunk_planner": dict(self.chunk_planner),
        }
```

### WindowPlan (Chunk Planner output)

```python
@dataclass(frozen=True)
class BeatTarget:
    frame: int
    beat_intent: str            # "introduce_threat", "reveal_identity", …
    target_emotion: str         # "tension", "calm", …

@dataclass(frozen=True)
class CharacterArc:
    char_id: str
    arc_phase: str              # "rising", "peak", "resolution"
    transition_frames: tuple[int, ...]

@dataclass(frozen=True)
class TempoPlanItem:
    frame: int
    target_tempo: Literal["short", "medium", "emphasis"]
    target_chars_min: int
    target_chars_max: int

@dataclass(frozen=True)
class WindowPlan:
    schema_version: str          # "1.0"
    window_id: str
    beat_targets: tuple[BeatTarget, ...]
    character_arcs: tuple[CharacterArc, ...]
    tempo_plan: tuple[TempoPlanItem, ...]
    confidence: float
    flags: tuple[str, ...]        # "CHUNK_PLAN_OK" | "CHUNK_PLAN_FALLBACK" | …
```

### ConnectorDiversityResult

```python
@dataclass
class ConnectorDiversityResult:
    text: str
    triggered_repair: bool
    duplicate_with_frame: int | None
    connector_used: str
    repair_attempts: int
    flags: list[str]            # "CONNECTOR_OK" | "CONNECTOR_REPAIRED" | "CONNECTOR_GIVEUP"
```

### Test Connection schema

```python
# Request
class TestConnectionRequest(BaseModel):
    pool_key: str
    account_index: int | None = None      # None = test pool tổng
    timeout_seconds: int = 30

# Response
class TestConnectionResponse(BaseModel):
    status: Literal["ok", "error"]
    pool_key: str
    account_index: int | None
    provider: str
    latency_ms: int | None
    error_code: str | None
    message: str | None
    tested_at: str                          # ISO8601
```



---

## Correctness Properties

*Một property là đặc tính hoặc hành vi phải đúng trong mọi lần thực thi hợp lệ của hệ thống — về cơ bản là một phát biểu hình thức về những gì hệ thống phải làm. Properties là cầu nối giữa đặc tả dạng ngôn ngữ tự nhiên và đảm bảo tính đúng đắn có thể kiểm chứng tự động bằng máy.*

**Phản ánh về redundancy trước khi viết properties:**

Sau khi prework, các properties được hợp nhất:
- Req 3.1 (round-trip pools[]) + Req 3.4 (round-trip stage_routing) + Req 14.1 → gộp thành Property 1.
- Req 3.2 (openai_compatible cần base_url + api_key) + Req 3.3 (copilot cần profile) → gộp thành Property 2.
- Req 3.5 (stage trỏ pool không tồn tại) + Req 3.7 (pool key trùng) + Req 14.4 (validator reject với reason rõ ràng) → gộp thành Property 3.
- Req 4.1, 4.5, 4.7, 13.3 → gộp thành Property 4 (chosen Pool đáp ứng tất cả invariants + Pool ∈ stage_routing[stage]).
- Req 4.3 (429) + Req 4.4 (5xx) + Req 13.2 → gộp thành Property 6.
- Req 6.1, 6.2, 6.3, 14.2, 14.4 (migration) → gộp thành Property 10.
- Req 10.6 (disabled không gọi) + Req 10.7 (cache 1 lần / window) → gộp thành Property 13.
- Req 11.4 (detect duplicate) + Req 11.5 (giveup) → gộp thành Property 16.
- Req cleanup (1.x, 2.x) phần lớn là SMOKE / EXAMPLE — không có property nào được sinh ra từ các yêu cầu đó.

Tất cả requirement Phase 1 (cleanup) và phần lớn Phase 3 (UI) được phân loại SMOKE / EXAMPLE — không xuất hiện ở phần này. Xem Testing Strategy để biết cách chúng được verify.

---

### Property 1: Pool + Stage Routing schema round-trip serialization

*Với bất kỳ* cấu hình hợp lệ `ai/pools[]` + `ai/stage_routing` + `ai/chunk_planner` được sinh ngẫu nhiên trong giới hạn schema (1–5 Pool, 1–5 Account / Pool, weight 1–10, cooldown 0–3600 giây, các stage thuộc `VALID_STAGES`), serialize sang JSON rồi parse lại qua `Settings._normalize_ai_settings` SHALL tạo ra một cấu hình bằng với cấu hình gốc — tất cả field bảo toàn đúng kiểu, thứ tự pool_keys trong stage_routing được giữ nguyên, danh sách accounts giữ thứ tự.

**Validates: Requirements 3.1, 3.4, 14.1**

---

### Property 2: Account validation theo provider

*Với bất kỳ* Pool nào có `provider="openai_compatible"`, `Settings._normalize_pools` SHALL reject cấu hình khi tồn tại Account có `base_url` rỗng HOẶC `api_key` rỗng. *Với bất kỳ* Pool nào có `provider="copilot"`, validator SHALL reject khi tồn tại Account có `profile` rỗng. Ngược lại, với mọi Account đủ field theo provider, validator SHALL accept.

**Validates: Requirements 3.2, 3.3**

---

### Property 3: Pool key uniqueness và stage routing reference validity

*Với bất kỳ* danh sách `ai/pools[]` nào có hai entry cùng `pool_key`, `PoolRegistry.validate` SHALL trả về danh sách lỗi non-empty bao gồm pool_key bị trùng. *Với bất kỳ* `ai/stage_routing` nào tham chiếu một `pool_key` không tồn tại trong `ai/pools[]`, `StageRouter.validate` SHALL trả về lỗi nêu rõ stage và pool_key không hợp lệ. Trong cả hai trường hợp, `POST /settings/ai` với payload tương ứng SHALL trả HTTP 400.

**Validates: Requirements 3.5, 3.7, 14.4**

---

### Property 4: Selected Pool thỏa mãn tất cả invariants

*Với bất kỳ* `PoolRegistry`, `StageRouter`, và `CooldownTracker` state được sinh ngẫu nhiên, và bất kỳ stage hợp lệ nào, kết quả của `PoolEngine.acquire_adapter(stage)` (nếu không raise) SHALL có đặc tính: (a) Pool được chọn nằm trong `stage_routing[stage]`, (b) Pool đó có `enabled=true`, (c) Pool đó không trong cooldown, (d) Account được chọn có `enabled=true` và không trong cooldown. Pool được chọn cũng SHALL là Pool đầu tiên trong `stage_routing[stage]` thỏa mãn các điều kiện này (failover invariant). Cross-stage: nếu hai stage cùng tham chiếu một Pool đang cooldown, không stage nào chọn Pool đó.

**Validates: Requirements 4.1, 4.5, 4.7, 13.3, 13.4**

---

### Property 5: NoPoolAvailable raise khi exhausted

*Với bất kỳ* state nào trong đó toàn bộ Pool trong `stage_routing[stage]` đều disabled HOẶC mọi Account trong các Pool đó đều cooldown / disabled, `PoolEngine.acquire_adapter(stage)` SHALL raise `NoPoolAvailableError` với `attempted` chứa danh sách `pool_key` đã thử và `min_cooldown_remaining_seconds` của từng Pool.

**Validates: Requirements 4.6, 13.4**

---

### Property 6: Cooldown duration đúng theo error code

*Với bất kỳ* Pool nào có `cooldown_seconds = C_rate` và `short_cooldown_seconds = C_5xx`, sau khi `PoolEngine.report_failure(acquired, error)` được gọi: nếu `error.error_code in {"rate_limited", "copilot_rate_limited"}` hoặc tương đương 429, `CooldownTracker.remaining_seconds(pool, account)` SHALL nằm trong `(0, C_rate]`. Nếu `error.error_code` là 5xx (`server_error`, `copilot_browser_error`), `remaining_seconds` SHALL nằm trong `(0, C_5xx]`. Nếu error là 4xx khác (400, 401, 422, …), `remaining_seconds` SHALL bằng 0 (no cooldown).

**Validates: Requirements 4.3, 4.4, 13.2**

---

### Property 7: Cooldown expiration đưa Account trở lại danh sách khả dụng

*Với bất kỳ* `CooldownTracker` state nào trong đó Account có `cooldown_until = T`, sau khi `clock()` advance qua `T`, `is_account_available(pool_key, account_index)` SHALL trả `True` mà không cần gọi `clear()` thủ công. Tức là availability dựa trên thời gian, không cần explicit reset.

**Validates: Requirements 4.8**

---

### Property 8: Adapter dispatch đúng theo provider

*Với bất kỳ* `_mk_stage_pool` metadata nào có `provider="openai_compatible"`, `StageRoutingAIClient.post_json` (qua PoolEngine) SHALL dispatch tới một `OpenAICompatibleClient` instance. *Với bất kỳ* metadata có `provider="copilot"`, dispatch SHALL tới một `BuiltinCopilotClient` instance. Adapter được trả ra SHALL được bind vào đúng Account đã chọn (base_url / api_key cho openai_compatible, profile cho copilot).

**Validates: Requirements 5.2, 5.3**

---

### Property 9: Telemetry không lộ api_key thô

*Với bất kỳ* Pool nào có Account chứa `api_key` non-empty, sau khi `PoolEngine.acquire_adapter` và `report_success` / `report_failure` được gọi, log output sinh ra (capture qua `caplog` hoặc StringIO handler) SHALL không chứa giá trị `api_key` dưới dạng substring. Telemetry chỉ chứa `pool_key`, `account_index`, `stage`, `latency_ms`, `error_code`.

**Validates: Requirements 5.6**

---

### Property 10: Backward compat migration idempotent và complete

*Với bất kỳ* cấu hình legacy hợp lệ nào có `ai/settings_json` (chứa `base_url`, `api_key`, `main_model`) và/hoặc `ai/copilot_accounts` (list account enabled), `migrate_legacy_ai_settings` SHALL: (a) trả về `MigratedConfig` với mọi credential cũ thuộc đúng một Pool sau migration, (b) đảm bảo mọi stage trong `VALID_STAGES` có ít nhất 1 pool_key trong `stage_routing` (hoặc fallback default routing tới Pool đầu tiên có provider phù hợp), (c) idempotent: `migrate(migrate(x).asdict()) == migrate(x).asdict()`. Migration SHALL không ghi ra disk.

**Validates: Requirements 6.1, 6.2, 6.3, 14.2**

---

### Property 11: Test Connection không mutate Pool Engine state

*Với bất kỳ* Pool Engine state nào và bất kỳ chuỗi `TestConnectionRequest` nào (cả thành công lẫn thất bại), sau khi `Test_Connection_Service.test_pool` chạy xong, `CooldownTracker` state (cooldown_until, error counts) cho mọi Pool / Account SHALL bằng với state trước khi test (snapshot before == snapshot after).

**Validates: Requirements 9.6**

---

### Property 12: WindowPlan schema completeness

*Với bất kỳ* `window_context` hợp lệ (có `window_id`, `frame_range`, `beat_map`, `tone_curve`) được truyền vào `ChunkPlanner.plan_window`, kết quả `WindowPlan` SHALL chứa đầy đủ: `schema_version`, `window_id`, `beat_targets` (list non-null), `character_arcs` (list, có thể empty), `tempo_plan` (list non-null với mỗi entry có `frame`, `target_tempo ∈ {short, medium, emphasis}`, `target_chars_min`, `target_chars_max`), `confidence ∈ [0.0, 1.0]`, `flags` (list).

**Validates: Requirements 10.1**

---

### Property 13: ChunkPlanCache enforces single AI call per window

*Với bất kỳ* `window_id` nào, gọi `ChunkPlanner.plan_window(window_id=...)` N lần với cùng `window_context`: nếu `chunk_planner.enabled=true`, SHALL chỉ trigger đúng 1 AI call qua `chat_json` (các lần gọi sau đọc từ cache). Nếu `chunk_planner.enabled=false`, SHALL không trigger AI call nào và caller nhận về một sentinel hoặc fallback rule-based plan.

**Validates: Requirements 10.5, 10.6, 10.7**

---

### Property 14: Writer prompt chứa WindowPlan khi có sẵn

*Với bất kỳ* `WindowPlan` non-null nào được lưu trong `ChunkPlanCache` cho `window_id`, khi `FrameProcessor` gọi `_run_writer_with_context` cho một frame thuộc window đó, payload của writer prompt SHALL chứa các trường `beat_target` (cho frame đó), `character_arcs`, `tempo_plan` (cho frame đó). Khi không có WindowPlan (cache miss + fallback), payload SHALL không có các trường đó (giữ tương thích với writer cũ).

**Validates: Requirements 10.3**

---

### Property 15: must_include selection theo salience_score

*Với bất kỳ* `EvidencePacket` nào chứa `ocr_blocks`, `visual_only_actions` với `salience_score` được gán (1–10), và bất kỳ `salience_threshold` nào trong `[1, 10]`, kết quả của `_build_must_include(evidence, salience_threshold)` SHALL: (a) chứa duy nhất các item có `salience_score >= salience_threshold`, (b) sort theo `salience_score` giảm dần, (c) cap tại 5 items.

**Validates: Requirements 11.1**

---

### Property 16: Connector diversity detection và graceful giveup

*Với bất kỳ* danh sách narration trong cùng window với connector / opener được gán, `enforce_connector_diversity` SHALL: (a) trigger repair khi `current_text` mở đầu bằng cùng connector với một narration trong `window_recent` (8 frame trước trong cùng window) — `triggered_repair=true` và `duplicate_with_frame` không null, (b) sau `max_repair_attempts` lần repair vẫn còn duplicate, trả về best text với `flags` chứa `"CONNECTOR_GIVEUP"` thay vì raise (graceful giveup).

**Validates: Requirements 11.4, 11.5**

---

### Property 17: ConnectorDiversityEnforcer không mutate inputs

*Với bất kỳ* invocation nào của `enforce_connector_diversity(current_text, current_frame_index, window_recent, ...)`, các tham số `window_recent`, `recent_narrations`, `opener_history` (nếu được truyền) SHALL không bị mutate (deep equality before == after).

**Validates: Requirements 11.6**

---

### Property 18: Round-robin weighted account distribution

*Với bất kỳ* Pool nào có N Account enabled với weight `w_1, …, w_N` (tổng `W`), gọi `CooldownTracker.pick_account(pool)` `K` lần (với `K = 100 * W`) trong điều kiện không có Account nào cooldown, distribution của Account index trả về SHALL có tỉ lệ `count(i) / K` xấp xỉ `w_i / W` với tolerance `±0.10` (10% lệch).

**Validates: Requirements 4.2**

---

## Error Handling

### Nguyên tắc chung

1. **Pool selection failure không kill batch.** `NoPoolAvailableError` được phát ra, JobManager bắt và retry sau wait interval (giống cơ chế provider blocking đã có).
2. **Migration error không kill backend boot.** Nếu cấu hình cũ không thể migrate (thiếu cả `settings_json` lẫn `copilot_accounts`), backend boot bình thường nhưng lần đầu chạy pipeline trả lỗi rõ ràng yêu cầu user cấu hình.
3. **Chunk Planner failure không kill frame.** Fallback rule-based luôn có sẵn. Frame vẫn được xử lý.
4. **Connector diversity giveup không kill frame.** Sau max_repair_attempts vẫn duplicate, accept best text với warning trong telemetry.
5. **Cleanup rollback nếu test fail.** Xóa file → chạy pytest. Nếu fail vì import dangling, restore file và yêu cầu sửa import trước.

### Bảng xử lý lỗi theo khu vực

| Khu vực | Lỗi | Hành động | Status |
|---------|-----|-----------|--------|
| Settings Validator | pool_key trùng | Trả 400 với message nêu pool_key | `400 Bad Request` |
| Settings Validator | stage trỏ pool không tồn tại | Trả 400 với message nêu stage + pool_key | `400 Bad Request` |
| Settings Validator | Account openai_compatible thiếu base_url/api_key | Trả 400 nêu pool + account index | `400 Bad Request` |
| Settings Validator | Account copilot thiếu profile | Trả 400 nêu pool + account index | `400 Bad Request` |
| Pool Engine | acquire_adapter exhaust pool routing | Raise `NoPoolAvailableError` với `attempted` list | `AIProviderError(retryable=True)` |
| Pool Engine | acquire_adapter, stage không có routing và không có default phù hợp | Raise `PoolMisconfiguredError` với message rõ ràng | `AIProviderError(retryable=False)` |
| Pool Engine | adapter raise 429 | `mark_rate_limited(account, cooldown_seconds)`, retry next pool/account ở caller (qua `StageRoutingAIClient` hoặc retry policy) | Continue to next |
| Pool Engine | adapter raise 5xx | `mark_server_error(account, short_cooldown_seconds)`, retry next | Continue to next |
| Pool Engine | adapter raise 401 (auth) | Mark account `enabled=false` runtime, log error, không cooldown vì không tự khắc phục bằng wait | Continue to next |
| Pool Engine | adapter raise login_required (copilot) | Cooldown 30s + log warning user phải đăng nhập lại | Continue to next |
| Backward Compat | settings.json hoàn toàn rỗng | Migration trả `MigratedConfig(pools=[], …)`. PoolEngine ban đầu rỗng. PipelineService raise lỗi rõ khi pipeline gọi đầu tiên | `Pipeline rejection` |
| Test Connection | Provider timeout > 30s | Cancel request, trả `{status: "error", error_code: "timeout"}` | `200 OK` (UI handles) |
| Test Connection | Provider trả error | Trả `{status: "error", error_code, message}` | `200 OK` |
| Chunk Planner | AI call fail sau khi pool exhaust | Log warning, dùng `fallback_plan(window_context)`, set `flags=["CHUNK_PLAN_FALLBACK"]` | Continue frame |
| Chunk Planner | AI trả schema sai (thiếu beat_targets) | Salvage một phần + dùng fallback cho phần thiếu | Continue frame |
| ConnectorDiversity | Repair fail max_attempts | Accept best text + flag `CONNECTOR_GIVEUP` | Continue frame |
| Cleanup | File xóa nhưng còn import | Test fail → rollback xóa file đó, log warning yêu cầu sửa import trước | `Cleanup blocked` |
| UI | POST /settings/ai trả 400 | Hiển thị lỗi cụ thể trong toast, không clear form state | UI continues |
| UI | Test Connection trả error | Hiển thị error code + message inline tại Pool / Account row | UI continues |

### Lỗi NoPoolAvailable

Khi `PoolEngine.acquire_adapter` raise `NoPoolAvailableError`, `StageRoutingAIClient.post_json` chuyển thành `AIProviderError(error_code="no_pool_available", retryable=True)` và được retry policy hiện tại bắt qua `_is_temporary_provider_error`. Job sẽ wait theo `provider_retry_wait_sec` (default 30s) rồi retry, kỳ vọng cooldown đã hết.

### Lỗi PoolMisconfiguredError

Đây là lỗi cấu hình permanent (không tự khôi phục). Pipeline sẽ:
1. Emit SSE `pipeline.provider_blocked` với `reason="pool_misconfigured"`.
2. Job dừng với `status="failed"`, message hướng dẫn user mở AI Settings UI để sửa Stage Routing.
3. Backend không tự retry.

### Lỗi 401 và disable runtime

Khi một Account openai_compatible trả 401 (auth fail), Pool Engine `mark_disabled_runtime(pool_key, account_index)` — đặt một flag in-memory không persist, để Account đó bị skip cho đến khi backend restart hoặc user lưu lại settings (trigger `reload_from_settings`). Tránh hammer key đã hỏng.

---

## Testing Strategy

### Phân loại

| Loại test | Frameworks | Files | Phạm vi |
|-----------|-----------|-------|---------|
| Property test | `hypothesis` | `tests/test_pool_engine_properties.py`, `tests/test_pool_settings_properties.py`, `tests/test_chunk_planner_properties.py`, `tests/test_connector_diversity_properties.py` | Properties 1–18 |
| Unit test | `pytest` | `tests/test_pool_engine.py`, `tests/test_pool_migration.py`, `tests/test_chunk_planner.py`, `tests/test_settings_pools.py` | Edge cases, examples |
| Integration test | `pytest` + `httpx.TestClient` | `tests/test_settings_api_pools.py`, `tests/test_test_connection.py` | API endpoints, end-to-end migration |
| Smoke test | `pytest` | `tests/test_cleanup_smoke.py` | Cleanup file deletion verification |

### Property-Based Testing

PBT IS appropriate for các thành phần Pool Engine, settings schema, migration, chunk planner output, connector diversity vì:
- Pool selection / cooldown logic là **pure logic** (không I/O thật khi test).
- Schema validation và migration có **input space lớn** với các invariants rõ ràng.
- Connector diversity và must_include selection là **pure functions** trên dữ liệu structured.
- 100+ iterations sẽ phát hiện edge cases (account index off-by-one, weight distribution skew, cooldown boundary conditions).

PBT IS NOT appropriate cho:
- UI rendering (Pools tab, Stage Routing tab) — dùng manual QA hoặc vitest snapshot nếu set up sau.
- File deletion (Phase 1 cleanup) — dùng smoke tests.
- Backend boot timing (Requirement 12.2) — dùng manual QA.
- Real provider connection (Test Connection real network) — mock trong unit test.

### Property test framework: Hypothesis

- **Library**: `hypothesis` (thêm vào `requirements-dev.txt` nếu chưa có; check trước khi thêm).
- **Iterations**: tối thiểu **100** mỗi property (`@given(...)` với mặc định Hypothesis).
- **Tag format**: mỗi property test bắt đầu với docstring:
  ```python
  """Feature: narration-pool-engine, Property N: <property text>"""
  ```
- **Generators (strategies)** custom cho domain:
  - `pool_strategy()` — sinh Pool hợp lệ (random pool_key, provider, accounts).
  - `pools_list_strategy()` — sinh list Pool với pool_key unique.
  - `stage_routing_strategy(pools)` — sinh stage_routing tham chiếu pool_keys hợp lệ.
  - `cooldown_state_strategy(pools)` — sinh CooldownTracker state.
  - `evidence_packet_strategy()` — sinh EvidencePacket với salience_scores.
  - `window_plan_strategy()` — sinh WindowPlan hợp lệ.

### Mapping Property → File → Strategy

| Property | Test file | Hypothesis strategy chính |
|----------|-----------|---------------------------|
| P1 (round-trip schema) | `test_pool_settings_properties.py` | `pools_list_strategy` + `stage_routing_strategy` |
| P2 (Account validation) | `test_pool_settings_properties.py` | `pool_strategy` với account fields drop ngẫu nhiên |
| P3 (uniqueness + reference validity) | `test_pool_settings_properties.py` | `pools_list_strategy` với duplicate keys; `stage_routing_strategy` với invalid keys |
| P4 (Selected Pool invariants) | `test_pool_engine_properties.py` | `pools_list_strategy` + `cooldown_state_strategy` |
| P5 (NoPoolAvailable) | `test_pool_engine_properties.py` | All-cooldown state |
| P6 (Cooldown duration) | `test_pool_engine_properties.py` | error_code strategy |
| P7 (Cooldown expiration) | `test_pool_engine_properties.py` | mock clock advance |
| P8 (Adapter dispatch) | `test_pool_engine_properties.py` | provider strategy |
| P9 (Telemetry no api_key leak) | `test_pool_engine_properties.py` | api_key strategy + caplog |
| P10 (Migration idempotent) | `test_pool_migration_properties.py` | legacy settings strategy |
| P11 (Test Connection no mutation) | `test_test_connection_properties.py` | pool state snapshot |
| P12 (WindowPlan schema) | `test_chunk_planner_properties.py` | `window_context_strategy` |
| P13 (ChunkPlanCache 1 call) | `test_chunk_planner_properties.py` | mock `chat_json` counter |
| P14 (Writer prompt has WindowPlan) | `test_chunk_planner_properties.py` | inject mock WindowPlan |
| P15 (must_include salience) | `test_must_include_properties.py` | `evidence_packet_strategy` |
| P16 (Connector duplicate detect + giveup) | `test_connector_diversity_properties.py` | window narrations strategy |
| P17 (Connector immutability) | `test_connector_diversity_properties.py` | snapshot equality |
| P18 (Round-robin weight distribution) | `test_pool_engine_properties.py` | weight strategy + counter assertion |

### Unit Tests (Examples + Edge Cases)

| Requirement nhóm | Test file | Test case chính |
|------------------|-----------|-----------------|
| 1.5 (route deletion) | `test_review_agent_routes.py` | GET /openapi.json không chứa /review-agent/hybrid-pipeline |
| 1.7 (preset cleanup) | `test_cleanup_smoke.py` | grep `_is_fast_preset` returns 0 matches |
| 1.8 (test suite passes) | CI | Full pytest run |
| 1.9 (rollback dangling import) | `test_cleanup_smoke.py` | Specific simulated case |
| 2.6 (changes.md updated) | `test_cleanup_smoke.py` | Read docs/changes.md after cleanup |
| 3.6 (default routing fallback) | `test_pool_settings.py` | Stage missing → fallback Pool đầu provider phù hợp |
| 6.4 (migration không ghi đĩa) | `test_pool_migration.py` | Snapshot file mtime |
| 6.5 (lưu lần đầu ghi pools[]) | `test_settings_api_pools.py` | POST /settings/ai → file written |
| 6.6 (lỗi rõ khi không có credentials) | `test_pool_migration.py` | Empty settings → specific error |
| 7.x (UI Pools tab) | Manual QA / vitest snapshot | Render snapshot |
| 8.x (UI Stage Routing) | Manual QA / vitest snapshot | Render snapshot |
| 9.2 (Test Connection success/error) | `test_test_connection.py` | Mock provider OK + mock error |
| 9.5 (Test Connection timeout) | `test_test_connection.py` | Mock slow provider, assert timeout |
| 10.4 (Chunk Planner fallback) | `test_chunk_planner.py` | Mock fail → fallback executed |
| 12.3 (Memory 4-tier unchanged) | `test_memory_schema.py` | Verify schema constants |
| 12.4 (window 15 unchanged) | `test_batch_context.py` | DEFAULT_WINDOW_SIZE == 15 |
| 12.6 (resume job migration) | `test_resume_job.py` | Specific resume scenario |
| 14.3 (real settings.json migration) | `test_pool_migration.py` | Read repo settings.json + migrate without exception |

### Smoke Tests (One-shot)

`tests/test_cleanup_smoke.py`:
- `test_hybrid_pipeline_directory_removed()` — `assert not os.path.exists("app_backend/services/hybrid_pipeline")`.
- `test_writer_sequential_removed()`.
- `test_vision_worker_pool_removed()`.
- `test_director_removed_or_unwired()`.
- `test_review_agent_route_removed()`.
- `test_ai_settings_panel_stub_removed()`.
- `test_no_is_fast_preset_references()` — grep returns 0.
- `test_tmp_files_removed()` — root không có `tmp_*`.
- `test_outdated_md_removed()` — list file MD theo Requirement 2.3.

### Integration Tests

`tests/test_settings_api_pools.py`:
- POST `/settings/ai` với schema mới đầy đủ → 200 + file written.
- POST với pool_key trùng → 400 + reason.
- POST với stage trỏ pool không tồn tại → 400 + reason.
- GET `/settings/ai` sau migration ngầm → response chứa `pools[]` đã migrate.
- POST `/settings/ai/test-connection` với mock provider → 200 + status.

### Configuration Test

- Hypothesis seed cố định cho CI reproducibility (`@settings(deadline=None, max_examples=200)`).
- Mock layer cho mọi provider call (no real network in tests — Requirement 14.5).

### Verification commands

```bash
# Property tests (focused run)
python -m pytest tests/test_pool_engine_properties.py -v
python -m pytest tests/test_pool_settings_properties.py -v
python -m pytest tests/test_chunk_planner_properties.py -v
python -m pytest tests/test_connector_diversity_properties.py -v

# Unit + integration
python -m pytest tests -k "pool or migration or chunk_planner or connector" -v

# Smoke (post-cleanup)
python -m pytest tests/test_cleanup_smoke.py -v

# Full backend verification (per AGENTS.md)
python -m isort app_backend tests
python -m black app_backend tests
python -m flake8 app_backend tests
python -m mypy app_backend
python -m pytest tests -q
```

### Property test discipline

- Mỗi property test có **đúng 1** decorated function (1 property = 1 test function), tránh gộp nhiều property cho dễ debug counterexample.
- Mỗi test có docstring `Feature: narration-pool-engine, Property N: <text>` để liên kết design ↔ test.
- Counterexample được Hypothesis tự shrink và print khi fail; không cần helper code thêm.
- `assume(...)` được dùng để filter input không hợp lệ (vd. cho stage_routing chỉ test với pool_keys tồn tại trong pools[]) thay vì sinh broken state rồi catch.

---

## Phase Summary và Migration Path

Spec này được implement theo 5 phase, mỗi phase độc lập có thể release:

| Phase | Mục tiêu | Phụ thuộc | Verify by |
|-------|----------|-----------|-----------|
| **P1: Cleanup** | Xóa code chết, file tạm, MD outdated | Không | Smoke tests + full pytest xanh |
| **P2: Pool Engine core** | Schema mới, PoolEngine, CooldownTracker, StageRouter, BackwardCompat, wire vào PipelineService | P1 hoàn tất | Properties P1–P10 + unit tests |
| **P3: AI Settings UI** | Tab Pools, Stage Routing, Test Connection | P2 (backend ready) | UI + integration tests |
| **P4: Narrative coherence** | Chunk Planner, must_include theo salience, ConnectorDiversity | P2 (Pool Engine để route chunk_planner stage) | Properties P12–P18 |
| **P5: Property test sweep** | Hoàn thiện property test cho mọi property P1–P18 | P2, P4 | All property tests xanh ≥ 100 iterations |

Mỗi phase được lock-in bằng test xanh + một dòng note trong `docs/changes.md` (theo AGENTS.md).
