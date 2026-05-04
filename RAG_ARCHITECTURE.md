# Kiến trúc RAG trong MK Studio

## Tổng quan

RAG (Retrieval Augmented Generation) được thiết lập ngay từ đầu khi tạo project và lưu trữ trong SQLite database riêng biệt.

## Cấu trúc lưu trữ

### Database Location
- **Path**: `data/story_context/story_context.db`
- **Singleton**: `StoryContextService.get_instance()`

### Tables chính
1. **stories**: Lưu thông tin story (story_id, story_name, style_profile)
2. **project_story_bindings**: Liên kết project với story
3. **story_memory_docs**: Lưu các documents để RAG retrieval
4. **story_vectors**: Lưu embeddings cho semantic search

## Luồng thiết lập khi tạo project

### 1. Tạo Project (project_service.py:164)
```python
def create_project(name, path, story_id=None):
    # Tạo project file
    manager.new_project()
    manager.save_project(project_file)
    
    # Nếu có story_id, bind project với story
    if story_id:
        svc = StoryContextService.get_instance()
        matching_story = svc.get_story(story_id)
        
        # Lưu story context vào project settings
        manager.set_story_context({
            "story_id": story_id,
            "story_name": story_name,
            "locked": True,
            "migration_version": 2,
        })
        
        # Bind project với story trong database
        svc.bind_project_to_story(
            project_uid=project_uid,
            project_name=name,
            story_id=story_id,
            project_path=project_file
        )
```

### 2. Story Context trong Project Settings
Mỗi project có `story` field trong settings:
```json
{
  "story": {
    "story_id": "uuid-của-story",
    "story_name": "Tên truyện",
    "locked": true,
    "migration_version": 2,
    "memory_rag": {
      "enabled": true,
      "mode": "story",
      "top_k": 5,
      "prefer_recent_frames": true
    }
  }
}
```

## Các loại documents trong RAG

### 1. frame_vision (Tự động lưu sau Vision phase)
```python
# _memory.py:133
def _save_vision_to_rag(story_id, frame_index, vision_data):
    content_text = f"Cảnh: {visual_summary}. Bối cảnh: {setting}. Không khí: {mood}. Nhân vật: {characters}. Điểm nhấn: {focus_point}"
    
    doc_id = story_context.add_story_memory_doc(
        story_id=story_id,
        doc_type="frame_vision",
        content_text=content_text,
        metadata={
            "source": pipeline_version,
            "frame_index": frame_index,
            "setting": setting,
            "mood": mood,
        },
        frame_id=f"frame_{frame_index}"
    )
    
    # Embed và lưu vector
    vectors = embedding_model.embed_texts([content_text])
    story_context.upsert_vector_for_doc(
        story_id=story_id,
        doc_id=doc_id,
        chunk_text=content_text,
        embedding=vectors[0],
        chunk_meta=metadata
    )
```

### 2. story_fact (Tự động lưu sau Writer phase)
```python
# _memory.py:94
def _save_episodic_fact(story_id, frame_id, fact_text):
    story_context.add_story_memory_doc(
        story_id=story_id,
        doc_type="story_fact",
        content_text=fact_text,
        metadata={"source": pipeline_version},
        frame_id=frame_id
    )
```

### 3. manual_note (User tự thêm)
- User có thể thêm notes thủ công qua API `/memory/docs`

### 4. character_registry (Tự động từ character detection)
- Lưu thông tin nhân vật đã detect được

## Retrieval Logic

### Khi nào retrieve?
```python
# _memory.py:22
def _retrieve_memory(
    story_id,
    query_text,
    stage="",
    frame_index=None,
    active_char_ids=None,
    include_frame_vision=False
):
    # Check if RAG enabled
    memory_rag = runtime.get("memory_rag", {
        "enabled": True,
        "mode": "story",
        "top_k": 5,
        "prefer_recent_frames": True
    })
    
    if not memory_rag.get("enabled"):
        return []
    
    # Embed query
    vectors = embedding_model.embed_texts([query_text])
    
    # Retrieve from database
    docs = story_context.retrieve_story_context(
        story_id=story_id,
        query_text=query_text,
        query_embedding=vectors[0],
        stage=stage,
        frame_index=frame_index,
        active_char_ids=active_char_ids,
        top_k=top_k,
        prefer_recent_frames=True,
        allowed_doc_types=allowed_doc_types
    )
    
    return docs
```

### Modes
- **"story"**: Retrieve tất cả doc types (manual_note, character_registry, story_fact, frame_vision)
- **"strict"**: Chỉ retrieve (manual_note, character_registry, story_fact)
- **"off"**: Disable RAG

## Tại sao RAG bị disable trong code hiện tại?

### story_agent_runtime.py:1351
```python
# Query RAG for entire chapter - DISABLED per user request
# story_id = story_runtime.get('story_id', '')
# chapter_rag = self._retrieve_memory(
#     story_id=story_id,
#     query_text="",
#     top_k=50,
#     include_frame_vision=True,
# ) if story_id else []
chapter_rag = []  # RAG retrieval disabled
```

**Lý do**: User yêu cầu disable để đơn giản hóa pipeline. Nhưng:
- **frame_vision vẫn được lưu vào RAG** sau Vision phase
- **story_fact vẫn được lưu vào RAG** sau Writer phase
- Chỉ có **retrieval bị tắt** khi gọi Writer

## Cách enable lại RAG

### Option 1: Enable trong code
```python
# story_agent_runtime.py:1343
story_id = story_runtime.get('story_id', '')
chapter_rag = self._retrieve_memory(
    story_id=story_id,
    query_text="",  # Empty query = retrieve recent context
    top_k=50,
    include_frame_vision=True,
) if story_id else []
```

### Option 2: Enable qua project settings
```python
manager.set_story_context({
    "memory_rag": {
        "enabled": True,
        "mode": "story",
        "top_k": 10,
        "prefer_recent_frames": True
    }
})
```

## Lợi ích của RAG

1. **Coherence**: Writer có context từ frames trước đó
2. **Character consistency**: Biết nhân vật đã xuất hiện như thế nào
3. **Plot continuity**: Nhớ các sự kiện đã xảy ra
4. **Setting awareness**: Biết bối cảnh đang ở đâu

## Vấn đề hiện tại

- RAG retrieval bị disable nên Writer không có context
- Dẫn đến text bị thiếu liên kết giữa các frames
- Vision data vẫn được lưu nhưng không được sử dụng

## Đề xuất

Enable lại RAG với top_k nhỏ (5-10 docs) để:
- Writer có context từ frames gần nhất
- Không tốn quá nhiều tokens
- Cải thiện coherence giữa các frames
