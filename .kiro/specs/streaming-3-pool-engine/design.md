# Design Document: streaming-3-pool-engine

## Overview

The streaming-3-pool-engine replaces the sequential 2-AI-call/frame narration pipeline with a 3-pool pipelined architecture. Three dedicated Copilot browser sessions (Pool_V, Pool_S, Pool_W) process batches of 15 frames through Vision → Summary → Writer stages, with inter-batch pipelining to maximize throughput.

### Key Design Decisions

1. **New service alongside existing**: `StreamingPipelineService` is registered in `ServiceContainer` without modifying `PipelineService` or `StoryAgentRuntime`.
2. **Settings-driven routing**: `pipeline_mode` in settings determines which service handles narration jobs. Default is `legacy`.
3. **Reuse existing infrastructure**: Uses `BuiltinCopilotClient` for browser automation, `EventHub` for SSE, `Job` model for lifecycle, and `JobManager` for orchestration.
4. **Batch state machine**: Each batch progresses through well-defined states with explicit dependency tracking.
5. **Context file isolation**: Each pool owns exactly one context file for writes, preventing race conditions without locks.

## Architecture

### System Component Diagram

```mermaid
graph TB
    subgraph Frontend
        UI[Electron UI]
    end

    subgraph API Layer
        Routes["/pipeline/run-batch<br>/pipeline/run-frame<br>/pipeline/cancel-job"]
        SSE["/events/stream"]
    end

    subgraph Job Layer
        JM[JobManager]
        Job[Job Model]
    end

    subgraph Service Layer
        SC[ServiceContainer]
        PS[PipelineService<br>legacy]
        SPS[StreamingPipelineService<br>streaming_3_pool]
        Settings[Settings<br>pipeline_mode]
    end

    subgraph Streaming Pipeline Engine
        Orch[BatchOrchestrator]
        SM[BatchStateMachine]
        PV[Pool_V Worker]
        PSW[Pool_S Worker]
        PW[Pool_W Worker]
    end

    subgraph Context Layer
        Perm[permanent.json]
        BL[batch_local.json]
        Narr[narration.json]
        Prog[pipeline_progress.json]
    end

    subgraph Copilot Infrastructure
        CV[BuiltinCopilotClient<br>Vision Profile]
        CS[BuiltinCopilotClient<br>Summary Profile]
        CW[BuiltinCopilotClient<br>Writer Profile]
    end

    UI --> Routes
    UI --> SSE
    Routes --> JM
    JM --> Settings
    Settings -->|legacy| PS
    Settings -->|streaming_3_pool| SPS
    SPS --> Orch
    Orch --> SM
    Orch --> PV
    Orch --> PSW
    Orch --> PW
    PV --> CV
    PSW --> CS
    PW --> CW
    PV -->|writes| BL
    PV -->|reads| Perm
    PSW -->|writes| Perm
    PSW -->|reads| BL
    PW -->|writes| Narr
    PW -->|reads| Perm
    Orch -->|writes| Prog
    SPS -->|publishes| EventHub[EventHub]
    EventHub --> SSE
    SC --> PS
    SC --> SPS
    SC --> JM
```

### Pipelining Flow (3 Batches)

```mermaid
gantt
    title Batch Pipelining Timeline
    dateFormat X
    axisFormat %s

    section Batch 1
    V: b1v, 0, 15
    S: b1s, 15, 16
    W: b1w, 16, 31

    section Batch 2
    V: b2v, 15, 30
    S: b2s, after b2v, 1
    W: b2w, after b2s, 15

    section Batch 3
    V: b3v, after b2v, 15
    S: b3s, after b3v, 1
    W: b3w, after b3s, 15
```

**Pipelining rules:**
- V(N+1) starts immediately when V(N) finishes (no wait for S/W of N)
- S(N) starts when V(N) finishes (depends on V output)
- W(N) starts when S(N) finishes (depends on S output)
- At most 1 instance of each pool type active at any time
- Registry lag of 1 batch is accepted: V(N+1) uses registry from before S(N) completes

## Components and Interfaces

### Module Structure

```
app_backend/
├── streaming_pipeline/
│   ├── __init__.py
│   ├── service.py              # StreamingPipelineService (main entry)
│   ├── orchestrator.py         # BatchOrchestrator (concurrency control)
│   ├── state_machine.py        # BatchStateMachine (state tracking)
│   ├── context/
│   │   ├── __init__.py
│   │   ├── permanent.py        # PermanentContext read/write
│   │   ├── batch_local.py      # BatchLocalContext read/write
│   │   ├── narration.py        # NarrationContext read/write
│   │   └── progress.py         # PipelineProgress read/write
│   ├── pools/
│   │   ├── __init__.py
│   │   ├── base.py             # BasePoolWorker (shared retry/validation)
│   │   ├── vision.py           # VisionPoolWorker
│   │   ├── summary.py          # SummaryPoolWorker
│   │   └── writer.py           # WriterPoolWorker
│   ├── validation/
│   │   ├── __init__.py
│   │   ├── evidence.py         # Evidence validation
│   │   ├── summary_response.py # Summary response validation
│   │   └── narration.py        # Narration validation (forbidden tokens, length)
│   └── settings.py             # StreamingPipelineSettings (normalization)
```

### Class Interfaces

#### StreamingPipelineService

```python
class StreamingPipelineService:
    """Main service registered in ServiceContainer. Exposes run_batch/run_frame
    with the same signature as PipelineService for transparent routing."""

    def __init__(
        self,
        project_service: ProjectService,
        event_hub: EventHub,
    ) -> None: ...

    async def run_batch(
        self,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Callable | None = None,
        cancel_check: Callable[[], bool] | None = None,
        start_frame_index: int = 0,
    ) -> dict: ...

    async def run_frame(
        self,
        frame_index: int,
        force: bool = False,
        dry_run: bool = False,
        on_progress: Callable | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict: ...

    def validate_ai_runtime_ready(self) -> None: ...
```

#### BatchOrchestrator

```python
class BatchOrchestrator:
    """Manages the pipelining of batches across 3 pools.
    Runs as an async task, coordinating V→S→W dependencies."""

    def __init__(
        self,
        vision_worker: VisionPoolWorker,
        summary_worker: SummaryPoolWorker,
        writer_worker: WriterPoolWorker,
        context_manager: ContextManager,
        event_hub: EventHub,
        settings: StreamingPipelineSettings,
    ) -> None: ...

    async def run_all_batches(
        self,
        frames: list[FrameInfo],
        on_progress: Callable | None,
        cancel_check: Callable[[], bool] | None,
        resume_from_batch: int = 0,
    ) -> PipelineResult: ...

    async def _run_vision_batch(self, batch: BatchInfo) -> list[Evidence]: ...
    async def _run_summary_batch(self, batch: BatchInfo, evidence: list[Evidence]) -> EnrichedBatch: ...
    async def _run_writer_batch(self, batch: BatchInfo, enriched: EnrichedBatch) -> list[str]: ...
```

#### BatchStateMachine

```python
class BatchState(str, Enum):
    PENDING_V = "pending_v"
    V_RUNNING = "v_running"
    V_DONE_PENDING_S = "v_done_pending_s"
    S_RUNNING = "s_running"
    S_DONE_PENDING_W = "s_done_pending_w"
    W_RUNNING = "w_running"
    COMPLETED = "completed"
    FAILED = "failed"

class BatchStateMachine:
    """Tracks state of each batch. Enforces valid transitions."""

    VALID_TRANSITIONS: dict[BatchState, set[BatchState]] = {
        BatchState.PENDING_V: {BatchState.V_RUNNING},
        BatchState.V_RUNNING: {BatchState.V_DONE_PENDING_S, BatchState.FAILED},
        BatchState.V_DONE_PENDING_S: {BatchState.S_RUNNING},
        BatchState.S_RUNNING: {BatchState.S_DONE_PENDING_W, BatchState.FAILED},
        BatchState.S_DONE_PENDING_W: {BatchState.W_RUNNING},
        BatchState.W_RUNNING: {BatchState.COMPLETED, BatchState.FAILED},
    }

    def transition(self, batch_index: int, new_state: BatchState) -> None: ...
    def get_state(self, batch_index: int) -> BatchState: ...
    def can_transition(self, batch_index: int, new_state: BatchState) -> bool: ...
```

#### Pool Workers

```python
class BasePoolWorker:
    """Shared retry logic, validation, and rate-limit handling."""

    def __init__(self, client: BuiltinCopilotClient, settings: StreamingPipelineSettings) -> None: ...

    async def _call_with_retry(
        self,
        messages: list[dict],
        validate_fn: Callable[[str], Any],
        *,
        max_retries: int = 1,
    ) -> tuple[Any, bool]:
        """Returns (validated_result, was_retried). Raises on double failure."""
        ...

    async def _handle_rate_limit(self, pool_name: str) -> None: ...


class VisionPoolWorker(BasePoolWorker):
    """Processes frames sequentially within a batch. 1 image per call."""

    async def process_batch(
        self,
        frames: list[FrameInfo],
        permanent_ctx: PermanentContext,
        batch_local_ctx: BatchLocalContext,
        cancel_check: Callable[[], bool] | None,
    ) -> list[Evidence]: ...

    async def _process_frame(
        self,
        frame: FrameInfo,
        permanent_ctx: PermanentContext,
        batch_local_ctx: BatchLocalContext,
    ) -> Evidence: ...


class SummaryPoolWorker(BasePoolWorker):
    """Processes entire batch in 1 call. Updates permanent context."""

    async def process_batch(
        self,
        evidence_list: list[Evidence],
        unmatched_chars: list[dict],
        permanent_ctx: PermanentContext,
    ) -> EnrichedBatch: ...


class WriterPoolWorker(BasePoolWorker):
    """Processes frames sequentially. 1 call per frame. Emits SSE per frame."""

    async def process_batch(
        self,
        enriched: EnrichedBatch,
        permanent_ctx: PermanentContext,
        narration_ctx: NarrationContext,
        event_hub: EventHub,
        batch_index: int,
        cancel_check: Callable[[], bool] | None,
    ) -> list[str]: ...

    async def _process_frame(
        self,
        frame_enriched: EnrichedEvidence,
        permanent_ctx: PermanentContext,
        narration_ctx: NarrationContext,
    ) -> str: ...
```

#### Context Manager

```python
class ContextManager:
    """Coordinates read/write access to all context files.
    Enforces write isolation (only designated pool can write each file)."""

    def __init__(self, project_dir: Path) -> None: ...

    # Permanent context (Pool_S writes)
    def read_permanent(self) -> PermanentContext: ...
    def write_permanent(self, ctx: PermanentContext, *, writer: str = "pool_s") -> None: ...

    # Batch local context (Pool_V writes)
    def read_batch_local(self) -> BatchLocalContext: ...
    def write_batch_local(self, ctx: BatchLocalContext, *, writer: str = "pool_v") -> None: ...
    def reset_batch_local(self) -> None: ...

    # Narration context (Pool_W writes)
    def read_narration(self) -> NarrationContext: ...
    def write_narration(self, ctx: NarrationContext, *, writer: str = "pool_w") -> None: ...

    # Progress tracking (orchestrator writes)
    def read_progress(self) -> PipelineProgress: ...
    def write_progress(self, progress: PipelineProgress) -> None: ...

    def _atomic_write(self, path: Path, data: dict) -> None:
        """Write to temp file then os.replace() for atomicity."""
        ...

    def _enforce_writer(self, expected: str, actual: str, file_name: str) -> None:
        """Raises if actual writer doesn't match expected."""
        ...
```

### Integration Points

#### ServiceContainer Registration

```python
# In service_container.py (modified)
class ServiceContainer:
    def __init__(self) -> None:
        # ... existing services ...
        self.streaming_pipeline_service = StreamingPipelineService(
            project_service=self.project_service,
            event_hub=self.event_hub,
        )
        self.job_manager = JobManager(
            event_hub=self.event_hub,
            project_service=self.project_service,
            pipeline_service=self.pipeline_service,
            streaming_pipeline_service=self.streaming_pipeline_service,  # NEW
            render_video_service=self.render_video_service,
        )
```

#### JobManager Routing

```python
# In job_manager.py (modified)
async def _run_pipeline_batch(self, job: Job) -> None:
    pipeline_mode = Settings._read_value("pipeline_mode", "legacy")
    if pipeline_mode == "streaming_3_pool":
        service = self._streaming_pipeline_service
    else:
        service = self._pipeline_service
    # ... rest of job execution using selected service ...
```

#### EventHub SSE Events

New events published through existing `EventHub.publish()`:
- `streaming_pipeline.frame.completed` — after each W frame
- `streaming_pipeline.batch.stage_changed` — on V→S, S→W transitions
- `streaming_pipeline.completed` — pipeline done
- `streaming_pipeline.pool.paused` — rate-limit pause
- `streaming_pipeline.cancelled` — user cancel
- `streaming_pipeline.resumed` — resume from checkpoint

## Data Models

### PermanentContext

```python
@dataclass
class CharacterEntry:
    id: str                          # unique identifier (e.g., "char_001")
    display_name: str                # human-readable name
    visual_descriptors: list[str]    # appearance traits
    usage_rule: Literal["can_name", "neutral_ref", "describe_only"]
    character_reference_lock: str    # locked reference text for Writer

@dataclass
class PermanentContext:
    character_registry: dict[str, CharacterEntry]  # keyed by character id
    chapter_arc_summary: str
    open_threads: list[str]
    current_scene: str

    @classmethod
    def empty(cls) -> "PermanentContext":
        return cls(
            character_registry={},
            chapter_arc_summary="",
            open_threads=[],
            current_scene="",
        )

    def to_dict(self) -> dict: ...

    @classmethod
    def from_dict(cls, data: dict) -> "PermanentContext": ...
```

### BatchLocalContext

```python
@dataclass
class Evidence:
    frame_index: int
    visual_event: str
    ocr_blocks: list[str]
    characters_visible: list[str]   # character ids from registry
    scene: str

@dataclass
class BatchLocalContext:
    evidence_buffer: list[Evidence]          # up to batch_size
    unmatched_chars_buffer: list[dict]       # {visual_descriptors, frame_index}
    last_visual_event: str
    running_scene: str

    @classmethod
    def empty(cls) -> "BatchLocalContext":
        return cls(
            evidence_buffer=[],
            unmatched_chars_buffer=[],
            last_visual_event="",
            running_scene="",
        )

    def append_evidence(self, evidence: Evidence) -> None:
        self.evidence_buffer.append(evidence)
        self.last_visual_event = evidence.visual_event
        self.running_scene = evidence.scene

    def to_dict(self) -> dict: ...

    @classmethod
    def from_dict(cls, data: dict) -> "BatchLocalContext": ...
```

### NarrationContext

```python
@dataclass
class NarrationContext:
    recent_narrations: list[str]          # max 8, most recent first
    recently_used_connectors: list[str]   # max 10
    recently_used_openers: list[str]      # max 10

    MAX_NARRATIONS = 8
    MAX_CONNECTORS = 10
    MAX_OPENERS = 10

    @classmethod
    def empty(cls) -> "NarrationContext":
        return cls(
            recent_narrations=[],
            recently_used_connectors=[],
            recently_used_openers=[],
        )

    def add_narration(self, text: str, connector: str, opener: str) -> None:
        self.recent_narrations.insert(0, text)
        self.recent_narrations = self.recent_narrations[:self.MAX_NARRATIONS]
        if connector:
            self.recently_used_connectors.insert(0, connector)
            self.recently_used_connectors = self.recently_used_connectors[:self.MAX_CONNECTORS]
        if opener:
            self.recently_used_openers.insert(0, opener)
            self.recently_used_openers = self.recently_used_openers[:self.MAX_OPENERS]

    def to_dict(self) -> dict: ...

    @classmethod
    def from_dict(cls, data: dict) -> "NarrationContext": ...
```

### PipelineProgress

```python
@dataclass
class PipelineProgress:
    last_completed_batch_index: int
    total_batches: int
    total_frames: int
    status: Literal["running", "paused", "completed", "failed", "cancelled"]
    last_updated: str  # ISO timestamp

    def to_dict(self) -> dict: ...

    @classmethod
    def from_dict(cls, data: dict) -> "PipelineProgress": ...
```

### EnrichedBatch

```python
@dataclass
class EnrichedEvidence:
    """Evidence after Pool_S enrichment."""
    evidence: Evidence
    ocr_classification: list[dict]  # {text, type: dialogue|narration_text|sound_effect|irrelevant}
    tempo: Literal["high", "medium", "low", "pause"]

@dataclass
class EnrichedBatch:
    """Full batch output from Pool_S."""
    enriched_evidence: list[EnrichedEvidence]  # 1 per frame in batch
    updated_permanent_ctx: PermanentContext
    tempo_plan: list[str]  # length == batch_size
```

### StreamingPipelineSettings

```python
@dataclass
class PoolConfig:
    browser_profile: str
    model: str  # default "copilot"

@dataclass
class StreamingPipelineSettings:
    batch_size: int = 15                    # [1, 50]
    pools: dict[str, PoolConfig] = field(default_factory=lambda: {
        "vision": PoolConfig(browser_profile="pool_v", model="copilot"),
        "summary": PoolConfig(browser_profile="pool_s", model="copilot"),
        "writer": PoolConfig(browser_profile="pool_w", model="copilot"),
    })
    writer_mode: str = "per_frame"
    max_retry_per_call: int = 1             # [0, 3]

    @classmethod
    def from_settings(cls) -> "StreamingPipelineSettings":
        """Read from settings.json narration_engine key, apply defaults."""
        ...

    def validate(self) -> None:
        """Raises ValueError if batch_size or max_retry_per_call out of range."""
        if not (1 <= self.batch_size <= 50):
            raise ValueError(f"batch_size must be 1-50, got {self.batch_size}")
        if not (0 <= self.max_retry_per_call <= 3):
            raise ValueError(f"max_retry_per_call must be 0-3, got {self.max_retry_per_call}")
```

### Batch State Machine Transitions

```mermaid
stateDiagram-v2
    [*] --> pending_v
    pending_v --> v_running: V starts
    v_running --> v_done_pending_s: V completes
    v_running --> failed: V fails (all retries exhausted)
    v_done_pending_s --> s_running: S starts (when S slot free)
    s_running --> s_done_pending_w: S completes
    s_running --> failed: S fails (all retries exhausted)
    s_done_pending_w --> w_running: W starts (when W slot free)
    w_running --> completed: W completes all frames
    w_running --> failed: W fails critically
    completed --> [*]
    failed --> [*]
```

## Concurrency and Pipelining Orchestration

### Orchestrator Algorithm

```python
async def run_all_batches(self, frames, on_progress, cancel_check, resume_from_batch=0):
    batches = self._split_into_batches(frames)
    total_batches = len(batches)

    # Semaphores: at most 1 of each pool type active
    v_sem = asyncio.Semaphore(1)
    s_sem = asyncio.Semaphore(1)
    w_sem = asyncio.Semaphore(1)

    # Queue for S: receives (batch_index, evidence) when V completes
    s_queue: asyncio.Queue[tuple[int, list[Evidence]]] = asyncio.Queue()
    # Queue for W: receives (batch_index, enriched) when S completes
    w_queue: asyncio.Queue[tuple[int, EnrichedBatch]] = asyncio.Queue()

    async def v_pipeline():
        for i in range(resume_from_batch, total_batches):
            if cancel_check and cancel_check():
                break
            async with v_sem:
                self.state_machine.transition(i, BatchState.V_RUNNING)
                self._emit_stage_changed(i, "vision", "started")
                evidence = await self._run_vision_batch(batches[i])
                self.state_machine.transition(i, BatchState.V_DONE_PENDING_S)
                self._emit_stage_changed(i, "vision", "completed")
                await s_queue.put((i, evidence))

    async def s_pipeline():
        processed = 0
        while processed < (total_batches - resume_from_batch):
            batch_idx, evidence = await s_queue.get()
            if cancel_check and cancel_check():
                break
            async with s_sem:
                self.state_machine.transition(batch_idx, BatchState.S_RUNNING)
                self._emit_stage_changed(batch_idx, "summary", "started")
                enriched = await self._run_summary_batch(batches[batch_idx], evidence)
                self.state_machine.transition(batch_idx, BatchState.S_DONE_PENDING_W)
                self._emit_stage_changed(batch_idx, "summary", "completed")
                await w_queue.put((batch_idx, enriched))
            processed += 1

    async def w_pipeline():
        processed = 0
        while processed < (total_batches - resume_from_batch):
            batch_idx, enriched = await w_queue.get()
            if cancel_check and cancel_check():
                break
            async with w_sem:
                self.state_machine.transition(batch_idx, BatchState.W_RUNNING)
                self._emit_stage_changed(batch_idx, "writer", "started")
                narrations = await self._run_writer_batch(batches[batch_idx], enriched)
                self.state_machine.transition(batch_idx, BatchState.COMPLETED)
                self._emit_stage_changed(batch_idx, "writer", "completed")
                self._update_progress(batch_idx, total_batches)
            processed += 1

    # Run all 3 pipelines concurrently
    await asyncio.gather(v_pipeline(), s_pipeline(), w_pipeline())
```

### Concurrency Guarantees

1. **Pool exclusivity**: Semaphores ensure at most 1 V, 1 S, 1 W active.
2. **Dependency ordering**: Queues enforce V→S→W within each batch.
3. **Pipelining**: V(N+1) can start while S(N) and W(N) are still running.
4. **Cancel safety**: `cancel_check()` is polled between frames/batches, never mid-call.
5. **Rate-limit isolation**: Each pool's backoff is independent; pausing one doesn't block others.

## Error Handling

### Retry Policy

| Pool | Scope | Max Retries | On Retry | On Final Failure |
|------|-------|-------------|----------|------------------|
| V | Per frame | 1 | Lower temperature instruction | Placeholder evidence (`extraction_failed`) |
| S | Per batch | 1 | Lower temperature instruction | Use previous permanent context, pass unenriched evidence to W |
| W | Per frame | 1 | Lower temperature instruction + request different opener | Mark frame as failed, continue to next frame |

### Rate-Limit Handling

```python
async def _handle_rate_limit(self, pool_name: str) -> None:
    """Pause only this pool. Other pools continue unaffected."""
    backoff_seconds = 60  # configurable
    await self.event_hub.publish("streaming_pipeline.pool.paused", {
        "pool_name": pool_name,
        "reason": "rate_limit",
        "estimated_resume_seconds": backoff_seconds,
    })
    await asyncio.sleep(backoff_seconds)
```

### Crash Recovery Flow

```mermaid
flowchart TD
    Start[Pipeline Start/Resume] --> CheckProgress{pipeline_progress.json exists?}
    CheckProgress -->|No| Fresh[Start from batch 0]
    CheckProgress -->|Yes| ReadProgress[Read last_completed_batch_index]
    ReadProgress --> CheckBatchLocal{batch_local.json valid?}
    CheckBatchLocal -->|No| DiscardBL[Discard batch_local.json]
    CheckBatchLocal -->|Yes| DiscardBL
    DiscardBL --> ResumeV[Re-run V for incomplete batch]
    ResumeV --> ContinueNormal[Continue S → W normally]
    Fresh --> RunV[Run V batch 0]
    RunV --> ContinueNormal
```

### Cancel Flow

1. User calls `/pipeline/cancel-job/{job_id}`
2. `JobManager` sets `job.cancel_requested = True`
3. Orchestrator's `cancel_check()` returns `True`
4. Current in-progress Copilot call completes (not interrupted mid-call)
5. Orchestrator stops scheduling new frames/batches
6. `permanent.json` and `narration.json` preserved with all completed work
7. `pipeline_progress.json` updated with current state
8. Job status set to `cancelled`
9. SSE event `streaming_pipeline.cancelled` published

### Validation Rules

#### Evidence Validation (Pool_V response)

```python
def validate_evidence(response: dict) -> Evidence | None:
    """Returns Evidence if valid, None if invalid."""
    required = {"visual_event": str, "ocr_blocks": list, "characters_visible": list, "scene": str}
    for field, expected_type in required.items():
        if field not in response or not isinstance(response[field], expected_type):
            return None
    return Evidence(...)
```

#### Summary Response Validation (Pool_S response)

```python
def validate_summary_response(response: dict, batch_size: int) -> bool:
    """Validates S response has all required fields."""
    checks = [
        isinstance(response.get("character_registry"), dict),
        isinstance(response.get("ocr_classification"), list),
        isinstance(response.get("tempo_plan"), list) and len(response["tempo_plan"]) == batch_size,
        isinstance(response.get("arc_summary"), str),
    ]
    return all(checks)
```

#### Narration Validation (Pool_W response)

```python
FORBIDDEN_TOKENS = ["nhân vật chính", "OCR", "Frame", "khung hình", "trong ảnh"]
MAX_NARRATION_LENGTH = 200

def validate_narration(text: str) -> bool:
    """Validates W response is a valid narration."""
    if not text or not text.strip():
        return False
    if len(text) > MAX_NARRATION_LENGTH:
        return False
    text_lower = text.lower()
    for token in FORBIDDEN_TOKENS:
        if token.lower() in text_lower:
            return False
    return True
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

### Property 1: Context file schema invariant

*For any* valid PermanentContext, BatchLocalContext, or NarrationContext object, serializing it to a dict and then deserializing back SHALL produce an equivalent object, and the serialized dict SHALL contain exactly the specified top-level keys with correct types (PermanentContext: 4 keys, BatchLocalContext: 4 keys, NarrationContext: 3 keys).

**Validates: Requirements 1.1, 1.5, 2.1, 3.1**

### Property 2: Context file write isolation

*For any* pool type (V, S, W) and any write operation, the ContextManager SHALL only permit writes from the designated pool: Pool_S for permanent.json, Pool_V for batch_local.json, Pool_W for narration.json. All other write attempts SHALL raise an error.

**Validates: Requirements 1.3, 2.4, 3.3**

### Property 3: Evidence buffer append invariant

*For any* sequence of N valid Evidence objects appended to a BatchLocalContext, the evidence_buffer length SHALL equal N, the last_visual_event SHALL equal the visual_event of the Nth evidence, and the running_scene SHALL equal the scene of the Nth evidence.

**Validates: Requirements 2.3, 2.5**

### Property 4: Narration history bounded buffer

*For any* sequence of narrations added to a NarrationContext, the recent_narrations list SHALL never exceed 8 entries, the recently_used_connectors list SHALL never exceed 10 entries, the recently_used_openers list SHALL never exceed 10 entries, and the most recently added narration SHALL always be at index 0.

**Validates: Requirements 3.2**

### Property 5: Response validation correctness

*For any* string input to `validate_narration`, the function SHALL return True if and only if the string is non-empty, does not contain any of the forbidden tokens ("nhân vật chính", "OCR", "Frame", "khung hình", "trong ảnh") case-insensitively, and does not exceed 200 characters. For any dict input to `validate_evidence`, the function SHALL return a valid Evidence if and only if all required fields (visual_event, ocr_blocks, characters_visible, scene) are present with correct types.

**Validates: Requirements 6.5, 8.1, 8.3**

### Property 6: Batch state machine validity

*For any* sequence of state transitions applied to a BatchStateMachine, every transition SHALL be from a state to one of its valid successors as defined in VALID_TRANSITIONS. Any attempt to perform an invalid transition SHALL raise an error and leave the state unchanged.

**Validates: Requirements 7.6**

### Property 7: Pool exclusivity invariant

*For any* execution trace of the BatchOrchestrator, at most 1 instance of Pool_V, at most 1 instance of Pool_S, and at most 1 instance of Pool_W SHALL be active (processing) at any given point in time.

**Validates: Requirements 7.5**

### Property 8: Settings normalization and validation

*For any* input dict representing narration_engine settings, the normalization function SHALL produce a valid StreamingPipelineSettings with batch_size in [1, 50], max_retry_per_call in [0, 3], pipeline_mode as either "streaming_3_pool" or "legacy" (defaulting to "legacy"), and pools containing exactly "vision", "summary", "writer" entries each with browser_profile and model fields.

**Validates: Requirements 10.1, 10.2, 10.3, 10.6**

### Property 9: Resume point calculation

*For any* number of total frames, batch size, and number of completed narrations, the resume calculation SHALL return the correct first incomplete batch index equal to `completed_narrations // batch_size`, and this batch index SHALL be less than or equal to `ceil(total_frames / batch_size)`.

**Validates: Requirements 9.2**

### Property 10: Retry count invariant

*For any* single pool call execution (V frame, S batch, or W frame), the total number of attempts SHALL never exceed 2 (1 original call + at most 1 retry), regardless of the type of failure encountered.

**Validates: Requirements 8.4, 8.6**

### Property 11: Opener/connector diversity enforcement

*For any* sequence of narrations processed by Pool_W, if a new narration's opener matches any of the last 5 entries in recently_used_openers, the system SHALL request a rewrite. The final accepted narration's opener SHALL NOT duplicate any of the 5 most recent openers.

**Validates: Requirements 6.6**

### Property 12: Tempo plan length invariant

*For any* valid Pool_S response for a batch of size N, the tempo_plan array SHALL have exactly N entries, and each entry SHALL be one of "high", "medium", "low", or "pause".

**Validates: Requirements 5.4**

## Testing Strategy

### Property-Based Testing (Hypothesis)

The project already uses Hypothesis (`.hypothesis/` directory exists). All property tests will use `hypothesis` with minimum 100 examples per property.

**Library**: `hypothesis` (Python)
**Configuration**: `@settings(max_examples=100)`
**Tag format**: `# Feature: streaming-3-pool-engine, Property {N}: {title}`

#### Properties to implement as PBT:

| Property | Module Under Test | Generator Strategy |
|----------|-------------------|-------------------|
| 1: Context file schema invariant | `context/*.py` | Generate random PermanentContext, BatchLocalContext, NarrationContext via `@composite` |
| 2: Context file write isolation | `context/` ContextManager | Generate random (pool_type, file_target) pairs |
| 3: Evidence buffer append | `context/batch_local.py` | Generate lists of random Evidence objects |
| 4: Narration bounded buffer | `context/narration.py` | Generate sequences of random narration strings |
| 5: Response validation | `validation/*.py` | Generate random dicts/strings, both valid and invalid |
| 6: State machine validity | `state_machine.py` | Generate random sequences of BatchState transitions |
| 7: Pool exclusivity | `orchestrator.py` | Generate random batch counts and timing |
| 8: Settings normalization | `settings.py` | Generate random settings dicts with edge values |
| 9: Resume point calculation | `service.py` | Generate random (total_frames, batch_size, completed) tuples |
| 10: Retry count invariant | `pools/base.py` | Generate random failure sequences |
| 11: Opener diversity | `pools/writer.py` | Generate sequences of narrations with openers |
| 12: Tempo plan length | `validation/summary_response.py` | Generate random batch sizes and tempo arrays |

### Unit Tests (Example-Based)

- Initialization of empty context files (Req 1.4, 3.4)
- Batch reset behavior (Req 2.2)
- Pool_V placeholder on failure (Req 4.5)
- Pool_S fallback on failure (Req 5.6)
- Cancel flow preserves state (Req 9.1)
- Crash recovery discards batch_local (Req 9.4)
- SSE event payloads (Req 11.1-11.6)
- Default settings when narration_engine missing (Req 10.7)

### Integration Tests

- Full V→S→W pipeline with mocked Copilot responses
- Pipelining: V(N+1) starts before S(N) completes
- Rate-limit isolation: one pool paused, others continue
- JobManager routing based on pipeline_mode
- Resume from checkpoint with real file I/O
- API endpoint compatibility with both modes

### Test File Structure

```
tests/
├── streaming_pipeline/
│   ├── test_context_properties.py      # Properties 1, 2, 3, 4
│   ├── test_validation_properties.py   # Properties 5, 12
│   ├── test_state_machine_properties.py # Property 6
│   ├── test_orchestrator_properties.py  # Property 7
│   ├── test_settings_properties.py      # Property 8
│   ├── test_resume_properties.py        # Property 9
│   ├── test_retry_properties.py         # Property 10
│   ├── test_writer_properties.py        # Property 11
│   ├── test_context_unit.py             # Unit tests for context layer
│   ├── test_pools_unit.py               # Unit tests for pool workers
│   ├── test_orchestrator_unit.py        # Unit tests for orchestrator
│   └── test_integration.py             # Integration tests
```
