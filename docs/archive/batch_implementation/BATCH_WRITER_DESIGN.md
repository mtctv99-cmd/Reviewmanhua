# Batch Writer Architecture Design

## Mục tiêu
- Vision: Batch 5 ảnh/call, chạy song song nhiều chunks
- Writer: Batch 25 frames/call với validation
- RAG: Đổ vision results vào RAG để writer query
- UI: Chỉ hiển thị OCR text, không show scene description

## Phase 1: Vision Batch (Song song)

### 1.1. Tạo `_run_batch_vision_analyzer`
```python
# app_backend/services/story_agent/_vision.py

def _run_batch_vision_analyzer(
    self,
    *,
    frames: list[dict],  # List of frame data
    story_name: str,
    story_context: dict,
    working_state: dict,
    registry: dict,
    session_window: list[str],
    recent_narrations: list[str],
    recent_evidence: list[dict],
    retrieved_docs: list[dict],
) -> list[dict]:
    """
    Nhận 5 frames, gửi 5 ảnh cùng lúc cho model.
    
    Returns:
        List of vision results, mỗi item có:
        {
            "frame_index": int,
            "page_visual_reading": {...},
            "classified_text_blocks": [...],
            "evidence_packet": {...}
        }
    """
    image_paths = [f["image_path"] for f in frames]
    frame_indices = [f["frame_index"] for f in frames]
    
    # Build payload cho batch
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
        "story_name": story_name,
        "story_context": story_context,
        "working_state": working_state,
        "known_characters": registry.get("characters", [])[:8],
        "session_window": session_window[-10:],
        "recent_narrations": recent_narrations[-5:],
        "schema_output": {
            "results": [
                {
                    "frame_index": 0,
                    "scene_context": {...},
                    "text_blocks": [...],
                    "visual_only_action": "...",
                }
            ]
        }
    }
    
    # Gọi model với nhiều ảnh
    data = self._chat_json(
        tool_name="batch_vision_analyzer",
        system="Phân tích nhiều frames comic cùng lúc...",
        user_payload=payload,
        image_paths=image_paths,  # ← 5 ảnh
        temperature=0.2,
        max_tokens=5000,  # Tăng lên vì nhiều frames
    )
    
    # Parse results
    results = []
    raw_results = data.get("results", [])
    
    for frame_data in frames:
        frame_idx = frame_data["frame_index"]
        # Tìm result tương ứng
        raw = next((r for r in raw_results if r.get("frame_index") == frame_idx), None)
        
        if not raw:
            # Missing frame → retry riêng
            results.append({"frame_index": frame_idx, "error": "missing_from_batch"})
            continue
        
        # Parse như hiện tại
        page_visual_reading = {...}
        classified_text_blocks = [...]
        evidence_packet = {...}
        
        results.append({
            "frame_index": frame_idx,
            "page_visual_reading": page_visual_reading,
            "classified_text_blocks": classified_text_blocks,
            "evidence_packet": evidence_packet,
        })
    
    return results
```

### 1.2. Sửa `run_batch` để chạy vision song song
```python
# app_backend/services/story_agent_runtime.py

async def run_batch(self, ...):
    # Phase 1: Vision batch (song song)
    vision_results = await self._run_vision_phase_parallel(
        rows=rows,
        story_runtime=story_runtime,
        registry=registry,
        project_context=project_context,
    )
    
    # Phase 2: Save vision to RAG
    for result in vision_results:
        if result.get("error"):
            continue
        self._save_vision_to_rag(
            story_id=story_runtime["story_id"],
            frame_index=result["frame_index"],
            vision_data=result,
        )
    
    # Phase 3: Writer batch
    writer_results = await self._run_writer_phase_batch(
        rows=rows,
        vision_results=vision_results,
        story_runtime=story_runtime,
        registry=registry,
        project_context=project_context,
    )
    
    return {"status": "completed", "results": writer_results}

async def _run_vision_phase_parallel(self, ...):
    """Chia frames thành chunks 5, chạy song song 2-4 chunks."""
    chunks = [rows[i:i+5] for i in range(0, len(rows), 5)]
    
    # Chạy song song tối đa 3 chunks cùng lúc
    max_parallel = 3
    all_results = []
    
    for i in range(0, len(chunks), max_parallel):
        batch_chunks = chunks[i:i+max_parallel]
        
        # asyncio.gather cho batch này
        tasks = [
            asyncio.to_thread(
                self._process_vision_chunk,
                chunk=chunk,
                ...
            )
            for chunk in batch_chunks
        ]
        
        batch_results = await asyncio.gather(*tasks)
        for chunk_results in batch_results:
            all_results.extend(chunk_results)
    
    return all_results
```

## Phase 2: Save Vision to RAG

### 2.1. Thêm doc_type mới
```python
# app_backend/services/story_agent/_memory.py

def _save_vision_to_rag(
    self,
    *,
    story_id: str,
    frame_index: int,
    vision_data: dict,
):
    """Lưu vision result vào RAG để writer query sau."""
    frame_id = f"{story_id}:frame:{frame_index}"
    
    # Xóa old vision doc cho frame này
    self.story_context.delete_memory_docs_by_frame(
        story_id=story_id,
        frame_id=frame_id,
        doc_type="frame_vision"
    )
    
    # Content để search
    visual_summary = vision_data.get("page_visual_reading", {}).get("visual_summary", "")
    mood = vision_data.get("page_visual_reading", {}).get("mood", "")
    characters = vision_data.get("page_visual_reading", {}).get("characters_visible", [])
    
    content_text = f"{visual_summary} {mood} {' '.join(characters)}"
    
    # Metadata chứa full vision data
    metadata = {
        "source": self.PIPELINE_VERSION,
        "frame_index": frame_index,
        "vision_data": vision_data,  # Full JSON
    }
    
    # Save doc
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
        except Exception as exc:
            self.logger.warning("vision_embedding_failed frame=%s error=%s", frame_index, exc)
```

### 2.2. Sửa `_retrieve_memory` để hỗ trợ frame_vision
```python
# app_backend/services/story_agent/_memory.py

def _retrieve_memory(
    self,
    *,
    story_id: str,
    query_text: str,
    stage: str = "",
    frame_index: int | None = None,
    active_char_ids: list[str] | None = None,
    include_frame_vision: bool = False,  # ← NEW
) -> list[dict[str, Any]]:
    ...
    mode = str(memory_rag.get("mode") or "story").strip().lower()
    allowed_doc_types: tuple[str, ...] | None = None
    
    if mode == "strict":
        allowed_doc_types = ("manual_note", "character_registry", "story_fact")
    elif include_frame_vision:
        allowed_doc_types = ("manual_note", "character_registry", "story_fact", "frame_vision")
    
    docs = self.story_context.retrieve_story_context(
        story_id=story_id,
        query_text=clean_query,
        query_embedding=vectors[0],
        stage=stage,
        frame_index=frame_index,
        active_char_ids=active_char_ids or [],
        top_k=top_k,
        prefer_recent_frames=bool(memory_rag.get("prefer_recent_frames", True)),
        allowed_doc_types=allowed_doc_types,
    )
    ...
```

## Phase 3: Batch Writer với Validation

### 3.1. Tạo `_run_batch_narration_writer`
```python
# app_backend/services/story_agent/_narration.py

def _run_batch_narration_writer(
    self,
    *,
    frames_data: list[dict],  # 25 frames với vision results
    story_name: str,
    story_context: dict,
    project_context: dict,
    identity_sheet: dict,
    working_state: dict,
    chapter_rag: list[dict],  # RAG cho cả chapter
) -> dict[str, Any]:
    """
    Viết narration cho 25 frames cùng lúc.
    
    Returns:
        {
            "results": [
                {
                    "frame_index": 0,
                    "narration_text": "...",
                    "chapter_line": "...",
                    ...
                }
            ],
            "missing_frames": [5, 12],  # Frames bị thiếu trong output
        }
    """
    
    payload = {
        "stage": "batch_story_narrator",
        "story_name": story_name,
        "story_context": story_context,
        "project_context": project_context,
        "identity_sheet": identity_sheet,
        "working_state": working_state,
        "chapter_rag": chapter_rag[:15],  # Top 15 RAG docs
        "frames": [
            {
                "frame_index": f["frame_index"],
                "frame_info": f"Frame {f['frame_index'] + 1}/{len(frames_data)}",
                "frame_card": f["frame_card"],
                "text_route": f["text_route"],
                "evidence_packet": f["evidence_packet"],
            }
            for f in frames_data
        ],
        "continuity_instruction": "...",
        "schema_output": {
            "results": [
                {
                    "frame_index": 0,
                    "narration_text": "...",
                    "chapter_line": "...",
                    "episodic_fact": "...",
                    "selected_text_extracts": [...],
                }
            ]
        }
    }
    
    system = (
        "Bạn là agent kể truyện manhwa/comic. "
        "Nhiệm vụ: Viết narration cho TOÀN BỘ frames trong payload. "
        "QUAN TRỌNG: Phải trả về đủ results cho TẤT CẢ frames. "
        "Nếu thiếu bất kỳ frame nào, hệ thống sẽ báo lỗi."
    )
    
    data = self._chat_json(
        tool_name="batch_story_narrator",
        system=system,
        user_payload=payload,
        temperature=0.35,
        max_tokens=3500,  # 25 frames × ~120 tokens = 3000
        allow_fallback=True,
    )
    
    # Validate output
    raw_results = data.get("results", [])
    expected_indices = {f["frame_index"] for f in frames_data}
    returned_indices = {r.get("frame_index") for r in raw_results if isinstance(r, dict)}
    missing_indices = sorted(expected_indices - returned_indices)
    
    # Normalize results
    normalized_results = []
    for frame_data in frames_data:
        frame_idx = frame_data["frame_index"]
        raw = next((r for r in raw_results if r.get("frame_index") == frame_idx), None)
        
        if not raw:
            normalized_results.append({
                "frame_index": frame_idx,
                "error": "missing_from_batch",
            })
            continue
        
        packet = self._normalize_story_narration_packet(raw, frame_data["evidence_packet"])
        normalized_results.append({
            "frame_index": frame_idx,
            **packet,
        })
    
    return {
        "results": normalized_results,
        "missing_frames": missing_indices,
    }
```

### 3.2. Auto-retry missing frames
```python
# app_backend/services/story_agent_runtime.py

async def _run_writer_phase_batch(self, ...):
    """Writer phase với auto-retry cho missing frames."""
    
    # Chia thành chunks 25 frames
    chunks = [vision_results[i:i+25] for i in range(0, len(vision_results), 25)]
    
    all_results = []
    
    for chunk in chunks:
        # Query RAG cho chunk này
        chunk_query = " ".join([
            v.get("page_visual_reading", {}).get("visual_summary", "")
            for v in chunk
        ])
        
        chapter_rag = self._retrieve_memory(
            story_id=story_runtime["story_id"],
            query_text=chunk_query,
            stage="batch_narrator",
            include_frame_vision=True,
            top_k=15,
        )
        
        # Prepare frames data
        frames_data = []
        for vision_result in chunk:
            frame_idx = vision_result["frame_index"]
            frame_card = self._build_frame_card(...)
            text_route = self._route_frame_text(...)
            
            frames_data.append({
                "frame_index": frame_idx,
                "frame_card": frame_card,
                "text_route": text_route,
                "evidence_packet": vision_result["evidence_packet"],
            })
        
        # Batch write
        batch_result = await asyncio.to_thread(
            self._run_batch_narration_writer,
            frames_data=frames_data,
            chapter_rag=chapter_rag,
            ...
        )
        
        # Retry missing frames
        if batch_result["missing_frames"]:
            self.logger.warning(
                "batch_writer_missing_frames count=%s indices=%s",
                len(batch_result["missing_frames"]),
                batch_result["missing_frames"],
            )
            
            for missing_idx in batch_result["missing_frames"]:
                # Retry riêng từng frame bị thiếu
                retry_result = await asyncio.to_thread(
                    self._run_story_narration_writer,  # Single frame writer
                    enriched_evidence=frames_data[missing_idx]["evidence_packet"],
                    frame_index=missing_idx,
                    ...
                )
                
                # Update result
                for i, r in enumerate(batch_result["results"]):
                    if r["frame_index"] == missing_idx:
                        batch_result["results"][i] = {
                            "frame_index": missing_idx,
                            **retry_result,
                        }
        
        all_results.extend(batch_result["results"])
    
    return all_results
```

## Phase 4: UI Changes

### 4.1. Chỉ hiển thị OCR text
```python
# app_backend/api/routes/projects.py

# Khi trả frame data về frontend:
def get_frame_display_text(frame):
    """Chỉ trả OCR text, không trả scene description."""
    pipeline_state = frame.get("pipeline_state", {})
    
    # Lấy classified_text_blocks từ vision
    text_blocks = pipeline_state.get("classified_text_blocks", [])
    
    # Chỉ lấy text có is_story_relevant=True
    ocr_texts = []
    for block in text_blocks:
        if not isinstance(block, dict):
            continue
        if not block.get("is_story_relevant"):
            continue
        
        text = block.get("translated_text") or block.get("raw_text")
        if text:
            ocr_texts.append(text)
    
    # Nếu không có text thì trả rỗng
    return " | ".join(ocr_texts) if ocr_texts else ""
```

## Summary

**Tốc độ cải thiện:**
- Vision: 20 frames = 4 chunks × 5 ảnh, chạy 2-3 chunks song song → ~2-3 phút (thay vì 10 phút)
- Writer: 20 frames = 1 call (thay vì 20 calls) → ~30 giây (thay vì 5 phút)
- **Tổng: ~3 phút cho 20 frames** (thay vì 15 phút)

**Chất lượng:**
- Vision: Vẫn giữ quality vì mỗi chunk chỉ 5 ảnh
- Writer: Có full chapter context qua RAG → coherence tốt hơn
- Validation: Auto-retry missing frames → không bị mất output

**Trade-offs:**
- Phức tạp hơn: Cần handle batch, validation, retry
- Memory: Cần lưu vision vào RAG (thêm ~500KB/frame)
- Token cost: Tăng ~20% vì batch call có overhead

Bạn muốn tôi bắt đầu implement không?
