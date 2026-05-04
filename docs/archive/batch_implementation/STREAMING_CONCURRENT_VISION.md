# Streaming Concurrent Vision Architecture

## Chiến lược gửi request tối ưu

### Vấn đề với approach cũ:
```python
# Batch sequential - CHẬM
batch_1 = await process_chunks([chunk_1, chunk_2, chunk_3])  # Chờ 3 chunks
batch_2 = await process_chunks([chunk_4, chunk_5, chunk_6])  # Chờ 3 chunks
# → Tổng: 2 × (3 chunks × 15s) = 90s
```

### Approach mới - Streaming concurrent:
```python
# Gửi liên tục, không chờ
for chunk in chunks:
    await asyncio.sleep(0.5)  # Delay nhỏ tránh rate limit
    asyncio.create_task(process_chunk(chunk))  # Gửi ngay, không chờ

# Chờ tất cả xong
await asyncio.gather(*tasks)
# → Tổng: max(chunk_times) ≈ 15-20s
```

## Code implementation

### 1. Vision chunk processor với retry

```python
# app_backend/services/story_agent/_vision.py

async def _process_vision_chunk_with_retry(
    self,
    *,
    chunk: list[dict],  # 5 frames
    story_runtime: dict,
    registry: dict,
    working_state: dict,
    max_retries: int = 3,
) -> list[dict]:
    """
    Xử lý 1 chunk (5 frames) với auto-retry.
    
    Returns:
        List of vision results cho 5 frames
    """
    image_paths = [f["image_path"] for f in chunk]
    frame_indices = [f["frame_index"] for f in chunk]
    
    for attempt in range(1, max_retries + 1):
        try:
            # Build payload
            payload = {
                "stage": "batch_vision_analyzer",
                "frames": [
                    {
                        "frame_index": idx,
                        "frame_info": f"Frame {idx + 1}",
                        "image_attachment_index": i + 1,
                    }
                    for i, idx in enumerate(frame_indices)
                ],
                "story_name": story_runtime["story_name"],
                "story_context": story_runtime["story_context"],
                "working_state": working_state,
                "known_characters": [
                    c.get("canonical_name") 
                    for c in registry.get("characters", [])[:8]
                ],
                "schema_output": {
                    "results": [
                        {
                            "frame_index": 0,
                            "scene_context": {
                                "setting": "...",
                                "visual_action": "...",
                                "mood": "...",
                                "characters_visible": [],
                            },
                            "text_blocks": [
                                {
                                    "block_id": "b1",
                                    "raw_text": "...",
                                    "translated_text": "...",
                                    "story_role": "dialogue|narration|thought|system|sfx",
                                    "speaker": "char_id",
                                    "importance": "high|medium|low",
                                }
                            ],
                            "visual_only_action": "...",
                        }
                    ]
                }
            }
            
            # Call AI với nhiều ảnh
            data = await asyncio.to_thread(
                self._chat_json,
                tool_name="batch_vision_analyzer",
                system=(
                    "Bạn là Vision Observer phân tích NHIỀU frames comic cùng lúc.\n"
                    "Nhiệm vụ: Trả về results array với ĐỦ số lượng frames được gửi.\n"
                    "QUAN TRỌNG: Mỗi frame PHẢI có entry trong results, không được bỏ sót."
                ),
                user_payload=payload,
                image_paths=image_paths,
                temperature=0.2,
                max_tokens=5000,
            )
            
            # Parse results
            raw_results = data.get("results", [])
            if len(raw_results) < len(chunk):
                self.logger.warning(
                    "vision_chunk_incomplete expected=%s got=%s attempt=%s",
                    len(chunk),
                    len(raw_results),
                    attempt,
                )
                if attempt < max_retries:
                    await asyncio.sleep(1.0)  # Backoff
                    continue
            
            # Normalize results
            normalized = []
            for frame_data in chunk:
                frame_idx = frame_data["frame_index"]
                raw = next(
                    (r for r in raw_results if r.get("frame_index") == frame_idx),
                    None
                )
                
                if not raw:
                    normalized.append({
                        "frame_index": frame_idx,
                        "error": "missing_from_batch",
                    })
                    continue
                
                # Parse như _run_unified_vision_analyzer
                page_visual_reading, classified_blocks, evidence_packet = (
                    self._parse_vision_result(raw, frame_idx, registry)
                )
                
                normalized.append({
                    "frame_index": frame_idx,
                    "page_visual_reading": page_visual_reading,
                    "classified_text_blocks": classified_blocks,
                    "evidence_packet": evidence_packet,
                })
            
            return normalized
            
        except Exception as exc:
            self.logger.warning(
                "vision_chunk_error chunk_size=%s attempt=%s error=%s",
                len(chunk),
                attempt,
                exc,
            )
            if attempt < max_retries:
                await asyncio.sleep(2.0 * attempt)  # Exponential backoff
                continue
            raise
    
    # Max retries exceeded
    return [
        {"frame_index": f["frame_index"], "error": "max_retries_exceeded"}
        for f in chunk
    ]
```

### 2. Streaming concurrent orchestrator

```python
# app_backend/services/story_agent_runtime.py

async def _run_vision_phase_streaming(
    self,
    *,
    rows: list,
    story_runtime: dict,
    registry: dict,
    working_state: dict,
    progress_callback=None,
) -> list[dict]:
    """
    Gửi tất cả vision chunks liên tục với delay nhỏ, không chờ.
    
    Returns:
        List of all vision results
    """
    # Chia thành chunks 5 frames
    chunks = []
    for i in range(0, len(rows), 5):
        chunk_frames = []
        for j in range(i, min(i + 5, len(rows))):
            chunk_frames.append({
                "frame_index": j,
                "image_path": rows[j][0],
            })
        chunks.append(chunk_frames)
    
    self.logger.info(
        "vision_phase_start total_frames=%s chunks=%s",
        len(rows),
        len(chunks),
    )
    
    # Gửi tất cả chunks với delay
    tasks = []
    for i, chunk in enumerate(chunks):
        # Delay giữa các lần gửi
        if i > 0:
            await asyncio.sleep(0.5)  # 500ms
        
        # Progress
        if progress_callback:
            progress_callback(
                f"Đang gửi vision chunk {i + 1}/{len(chunks)}...",
                int((i / len(chunks)) * 50),  # 0-50% cho vision phase
                {"phase": "vision_sending", "chunk": i + 1, "total_chunks": len(chunks)},
            )
        
        # Tạo task, không chờ
        task = asyncio.create_task(
            self._process_vision_chunk_with_retry(
                chunk=chunk,
                story_runtime=story_runtime,
                registry=registry,
                working_state=working_state,
                max_retries=3,
            )
        )
        tasks.append((i, task))
    
    self.logger.info("vision_phase_all_sent waiting_for_completion")
    
    # Chờ tất cả xong
    all_results = []
    completed = 0
    
    for i, task in tasks:
        try:
            chunk_results = await task
            all_results.extend(chunk_results)
            completed += 1
            
            if progress_callback:
                progress_callback(
                    f"Vision chunk {completed}/{len(chunks)} hoàn thành",
                    int(((completed / len(chunks)) * 50)),
                    {
                        "phase": "vision_processing",
                        "completed_chunks": completed,
                        "total_chunks": len(chunks),
                    },
                )
        except Exception as exc:
            self.logger.error(
                "vision_chunk_failed chunk=%s error=%s",
                i,
                exc,
            )
            # Thêm error results cho chunk này
            chunk = chunks[i]
            all_results.extend([
                {"frame_index": f["frame_index"], "error": str(exc)}
                for f in chunk
            ])
    
    # Sort by frame_index
    all_results.sort(key=lambda x: x.get("frame_index", 0))
    
    self.logger.info(
        "vision_phase_complete total=%s success=%s errors=%s",
        len(all_results),
        sum(1 for r in all_results if not r.get("error")),
        sum(1 for r in all_results if r.get("error")),
    )
    
    return all_results
```

### 3. Save to RAG

```python
# app_backend/services/story_agent_runtime.py

async def _save_all_vision_to_rag(
    self,
    *,
    story_id: str,
    vision_results: list[dict],
    progress_callback=None,
) -> None:
    """Lưu tất cả vision results vào RAG."""
    
    if progress_callback:
        progress_callback(
            "Đang lưu vision results vào RAG...",
            50,
            {"phase": "save_rag", "total": len(vision_results)},
        )
    
    saved = 0
    for result in vision_results:
        if result.get("error"):
            continue
        
        frame_idx = result["frame_index"]
        frame_id = f"{story_id}:frame:{frame_idx}"
        
        # Delete old
        self.story_context.delete_memory_docs_by_frame(
            story_id=story_id,
            frame_id=frame_id,
            doc_type="frame_vision",
        )
        
        # Content để search
        visual_reading = result.get("page_visual_reading", {})
        content_text = " ".join(filter(None, [
            visual_reading.get("visual_summary", ""),
            visual_reading.get("mood", ""),
            " ".join(visual_reading.get("characters_visible", [])),
        ]))
        
        # Metadata
        metadata = {
            "source": self.PIPELINE_VERSION,
            "frame_index": frame_idx,
            "vision_data": result,
        }
        
        # Save
        doc_id = self.story_context.add_story_memory_doc(
            story_id=story_id,
            doc_type="frame_vision",
            content_text=content_text,
            metadata=metadata,
            frame_id=frame_id,
        )
        
        # Embed
        if self.embedding_model and not self._is_fast_preset():
            try:
                vectors = self.embedding_model.embed_texts([content_text])
                if vectors:
                    self.story_context.upsert_vector_for_doc(
                        story_id=story_id,
                        doc_id=doc_id,
                        chunk_text=content_text,
                        embedding=vectors[0],
                        chunk_meta=metadata,
                    )
            except Exception:
                pass
        
        saved += 1
    
    self.logger.info("rag_save_complete saved=%s total=%s", saved, len(vision_results))
```

### 4. Main run_batch với streaming

```python
# app_backend/services/story_agent_runtime.py

async def run_batch(
    self,
    *,
    force: bool = False,
    progress_callback=None,
    start_frame_index: int = 0,
    cancel_check=None,
) -> dict[str, Any]:
    """
    Run batch với streaming concurrent vision.
    """
    rows = self.project_manager.get_project_data()
    total = len(rows)
    story_runtime = self._ensure_story_binding()
    registry = self._ensure_character_registry(...)
    project_context = self._load_project_run_context(story_runtime)
    working_state = self._load_working_state()
    
    # Phase 1: Vision streaming concurrent
    self.logger.info("batch_phase_1_vision_start")
    vision_results = await self._run_vision_phase_streaming(
        rows=rows,
        story_runtime=story_runtime,
        registry=registry,
        working_state=working_state,
        progress_callback=progress_callback,
    )
    
    # Phase 2: Save to RAG
    self.logger.info("batch_phase_2_rag_start")
    await self._save_all_vision_to_rag(
        story_id=story_runtime["story_id"],
        vision_results=vision_results,
        progress_callback=progress_callback,
    )
    
    # Phase 3: Writer batch
    self.logger.info("batch_phase_3_writer_start")
    writer_results = await self._run_writer_phase_batch(
        vision_results=vision_results,
        story_runtime=story_runtime,
        registry=registry,
        project_context=project_context,
        working_state=working_state,
        progress_callback=progress_callback,
    )
    
    return {
        "status": "completed",
        "results": writer_results,
    }
```

## Tốc độ ước tính

### 20 frames:
```
Phase 1 - Vision streaming:
  - Gửi 4 chunks: 4 × 0.5s = 2s
  - Xử lý song song: ~15-20s (chunk chậm nhất)
  Total: ~20s

Phase 2 - Save RAG:
  - 20 frames × 50ms = 1s
  Total: ~1s

Phase 3 - Writer batch:
  - 1 call cho 20 frames: ~30s
  Total: ~30s

TỔNG: ~51 giây (thay vì 15 phút)
```

### 100 frames:
```
Phase 1 - Vision streaming:
  - Gửi 20 chunks: 20 × 0.5s = 10s
  - Xử lý song song: ~15-20s
  Total: ~30s

Phase 2 - Save RAG:
  - 100 frames × 50ms = 5s
  Total: ~5s

Phase 3 - Writer batch:
  - 4 calls (25 frames each): 4 × 30s = 120s
  Total: ~120s

TỔNG: ~155 giây = 2.5 phút (thay vì 75 phút)
```

## Lợi ích

1. **Tối ưu throughput**: Gửi liên tục, không chờ
2. **Tránh rate limit**: Delay 500ms giữa các lần gửi
3. **Auto-retry**: Chunk nào lỗi tự động retry
4. **Progress tracking**: User thấy tiến độ realtime
5. **Có full context**: Vision xong → RAG → Writer có toàn bộ chapter

Đây là approach tối ưu nhất!
