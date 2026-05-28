# Hybrid Pipeline System - Technical Documentation

## Tổng quan

Hybrid Pipeline là hệ thống text generation mới cho MK Studio, kết hợp batch processing với deterministic post-processing để đạt hiệu suất cao hơn 5-8x so với sequential processing.

## Kiến trúc

### 6 Stages

```
Frames → [1] Vision Batch → [2] Context Aggregation → [3] Writer Batch → 
         [4] Post-Processing → [5] Validation → [6] Selective Repair → Output
```

#### Stage 1: Vision Batch Processing
- **Module**: `vision_batch.py`
- **Chức năng**: Xử lý 8 frames/batch song song với caching
- **Input**: List frames với media_path, frame_index
- **Output**: List EvidencePacket (visual analysis)
- **Tối ưu**: 
  - Image hash caching để tránh re-analyze
  - Parallel processing với semaphore limit
  - Error handling với fallback empty evidence

#### Stage 2: Context Aggregation
- **Module**: `context_aggregator.py`
- **Chức năng**: Phân tích batch và build shared context
- **Output**: 
  - BatchContext: shared characters, setting, mood, scene boundaries
  - List FrameContext: individual frame requirements
- **Logic**:
  - Character extraction với merge similar names
  - Scene boundary detection (character overlap < 30%)
  - Frame role classification (dialogue/action/reaction/reveal)
  - Tempo determination (short/medium/emphasis)

#### Stage 3: Writer Batch
- **Module**: `writer_batch.py`
- **Chức năng**: Generate text cho 8 frames trong 1 AI call
- **Mega-prompt structure**:
  - Batch context (characters, setting, mood)
  - Previous context (last 3 texts)
  - Frame requirements (role, tempo, OCR, constraints)
  - Structured JSON output
- **Fallback**: Sequential generation nếu batch fails

#### Stage 4: Post-Processing
- **Module**: `post_processor.py`
- **Chức năng**: Deterministic cleanup
- **Operations**:
  1. Noise removal (brackets, markdown)
  2. OCR compression (trim long quotes)
  3. Speech verb inference
  4. Character name normalization (fuzzy matching)
  5. Anti-repetition (opener/clause/phrase)
  6. Punctuation cleanup

#### Stage 5: Validation
- **Module**: `validator.py`
- **Chức năng**: Rule-based quality check
- **Rules**:
  - Hard: length (20-300 chars), technical tokens, must_avoid
  - Soft: repetition, connector overuse (>2)
- **Output**: pass/fail + issues list

#### Stage 6: Selective Repair
- **Module**: `repairer.py`
- **Chức năng**: Fix only failed frames
- **Logic**:
  - Targeted prompt với specific issues
  - Max 1 retry per frame
  - Re-validation after repair

### Data Structures

```python
@dataclass
class BatchContext:
    batch_start: int
    batch_end: int
    scene_boundary: int | None
    shared_characters: list[str]
    shared_setting: str
    shared_mood: str
    previous_texts: list[str]
    character_memory: dict[str, str]
    story_context: dict[str, Any]

@dataclass
class FrameContext:
    frame_index: int
    frame_role: str  # dialogue/action/reaction/reveal
    tempo: str  # short/medium/emphasis
    main_event: str
    must_include: list[str]  # OCR quotes
    must_avoid: list[str]  # Repeated patterns
    target_length: tuple[int, int]
    evidence_packet: dict[str, Any]

@dataclass
class FrameOutput:
    frame_index: int
    narration: str
    ocr_quotes: list[str]
    metadata: dict[str, Any]
    validation_passed: bool
    validation_issues: list[str]
    repair_count: int
    processing_time_ms: float
```

## Integration

### API Endpoint

```python
POST /api/review-agent/hybrid-pipeline

Request:
{
  "frames": [
    {"frame_index": 0, "media_path": "...", "image_hash": "..."},
    ...
  ],
  "story_context": {
    "title": "...",
    "voice_style": "...",
    "characters": [...],
    "character_mapping": {...}
  },
  "batch_size": 8,
  "enable_batch_writer": true,
  "enable_post_processing": true,
  "enable_validation": true,
  "max_repair_attempts": 1
}

Response:
{
  "data": {
    "id": "job_id",
    "type": "hybrid-pipeline.run",
    "status": "queued",
    ...
  }
}
```

### Job Manager Integration

```python
# In JobManager
async def _run_hybrid_pipeline(self, job: Job) -> None:
    frames = job.payload.get("frames", [])
    story_context = job.payload.get("story_context", {})
    
    result = await self._hybrid_pipeline_engine.process_frames(
        frames=frames,
        story_context=story_context,
        on_progress=on_progress,
        cancel_check=lambda: self._is_job_cancelled(job.id),
    )
```

### Service Container

```python
# In ServiceContainer.__init__
hybrid_config = HybridPipelineConfig(
    batch_size=8,
    model=writer_model,
    temperature=0.7,
)
self.hybrid_pipeline_engine = HybridPipelineEngine(
    vision_adapter=writer_client,
    ai_client=writer_client,
    config=hybrid_config,
)
```

## Performance Targets

- **Speed**: 1-3 min/100 frames (vs 5-15 min sequential)
- **Quality**: 90% pass rate
- **Repair rate**: <10%
- **Throughput**: 30-100 frames/min

## Configuration

```python
HybridPipelineConfig(
    batch_size=8,  # Frames per batch (1-16)
    enable_batch_writer=True,  # Use batch generation
    enable_post_processing=True,  # Apply cleanup
    enable_validation=True,  # Validate outputs
    max_repair_attempts=1,  # Repair retries (0-3)
    parallel_vision_batches=3,  # Concurrent vision calls
    model="model_name",  # AI model
    temperature=0.7,  # Generation temperature
)
```

## Error Handling

### Fallback Mechanisms
1. **Batch generation fails** → Sequential generation
2. **Vision adapter fails** → Empty evidence packet
3. **Validation fails** → Selective repair
4. **Repair fails** → Keep original with issues flagged

### Cancellation
- Supports mid-pipeline cancellation via `cancel_check` callback
- Graceful cleanup of partial results

## Testing

### Unit Tests
- `tests/test_hybrid_pipeline_stages.py`: Individual stage tests
- Coverage: VisionBatch, ContextAggregator, WriterBatch, PostProcessor, Validator, Repairer

### Integration Tests
- `tests/test_hybrid_pipeline_integration.py`: End-to-end pipeline test
- Mock 100 frames, verify metrics

### Demo Script
- `docs/hybrid_pipeline_demo.py`: Runnable demo with mock data

## Troubleshooting

### Common Issues

1. **Low pass rate (<80%)**
   - Check validation rules (may be too strict)
   - Review post-processing logic
   - Inspect failed frame issues

2. **High repair rate (>15%)**
   - Improve batch writer prompt
   - Adjust temperature
   - Check frame context quality

3. **Slow performance**
   - Increase `parallel_vision_batches`
   - Check AI client latency
   - Verify caching is working

4. **Batch generation always fails**
   - Check AI model supports JSON output
   - Verify mega-prompt structure
   - Review AI client logs

## Future Enhancements

- [ ] Memory threading mechanism
- [ ] Connector diversity enforcement
- [ ] Adaptive batch sizing
- [ ] Quality metrics dashboard
- [ ] A/B testing framework

## Changelog

### 2026-05-15 - Initial Implementation
- Implemented all 6 stages
- Integrated with JobManager
- Added API endpoint
- Fixed critical issues:
  - Async/sync detection
  - EvidencePacket validation
  - Character name normalization flow
