# Phân tích chất lượng Narration hiện tại và đề xuất cải thiện

## Vấn đề hiện tại

### 1. Gọi tên nhân vật không nhất quán

**Ví dụ thực tế:**
```
Frame 1: "Anh ta đứng im..."
Frame 2: "Người đàn ông nhìn về phía cô..."
Frame 3: "Hắn ta cười lạnh..."
Frame 4: "Thanh niên bước tới..."
```

**Nguyên nhân:**
- `character_reference_lock` chỉ lưu trong 1 frame
- Không có memory xuyên suốt chapter về cách gọi
- Model tự chọn đại từ khác nhau mỗi frame
- `focus_reference.required_label` không được enforce đủ mạnh

**Hậu quả:**
- Người nghe không biết "anh ta", "hắn ta", "thanh niên" là cùng 1 người
- Mất mạch truyện
- Khó theo dõi

---

### 2. Không mượt giữa các frame

**Ví dụ thực tế:**
```
Frame 5: "Cô gái hét lên: Đừng!"
Frame 6: "Trong phòng tối, ánh đèn le lói."  ← Nhảy cảnh đột ngột
Frame 7: "Anh ta quay đầu lại."  ← Ai? Đang ở đâu?
```

**Nguyên nhân:**
- Mỗi frame chỉ nhìn 5 frames gần nhất (`recent_narrations[-5:]`)
- Không có chapter-level context
- Không có transition cues giữa các scene
- Writer không biết frame tiếp theo là gì

**Hậu quả:**
- Nhảy cảnh đột ngột
- Mất logic thời gian/không gian
- Người nghe bối rối

---

### 3. Dài dòng

**Ví dụ thực tế:**
```
Frame 8: "Trong bóng tối của căn phòng lạnh lẽo, người đàn ông trung niên 
         mặc áo đen đứng im lặng, ánh mắt sắc lạnh nhìn về phía cô gái 
         đang run rẩy ở góc phòng."
```

**Nguyên nhân:**
- Model cố nhồi nhét tất cả detail vào 1 câu
- `reviewer_max_chars` chỉ là gợi ý, không enforce
- Không có penalty cho câu dài
- Prompt khuyến khích "mô tả chi tiết"

**Hậu quả:**
- Câu quá dài, khó đọc TTS
- Mất nhịp điệu
- Người nghe mệt

---

## Cải thiện trong Batch Architecture

### 1. Character Reference Consistency

#### 1.1. Chapter-level Character Reference Lock

**Thay vì:** Lock trong 1 frame  
**Làm:** Lock xuyên suốt chapter

```python
# app_backend/services/story_agent/_state.py

def _default_working_state() -> dict[str, Any]:
    return {
        ...
        "character_reference_memory": {},  # ← ĐÃ CÓ
        "character_reference_lock": {},    # ← THÊM MỚI: Lock xuyên chapter
        ...
    }

# Format:
# {
#   "char_1": {
#     "first_reference": "người đàn ông áo đen",  # Lần đầu giới thiệu
#     "short_reference": "anh ta",                 # Dùng từ frame 2 trở đi
#     "forbidden_refs": ["hắn ta", "lão ta"],      # Không được dùng
#     "locked_at_frame": 0,
#   }
# }
```

#### 1.2. Writer Prompt Enhancement

```python
# app_backend/services/story_agent/_narration.py

payload = {
    ...
    "character_reference_lock": chapter_reference_lock,  # ← Chapter-level lock
    "reference_rules": [
        "QUAN TRỌNG: Dùng ĐÚNG cách gọi đã khóa trong character_reference_lock.",
        "Lần đầu xuất hiện: Dùng first_reference (ví dụ: 'người đàn ông áo đen').",
        "Từ lần 2 trở đi: Dùng short_reference (ví dụ: 'anh ta').",
        "TUYỆT ĐỐI KHÔNG đổi sang forbidden_refs.",
        "Nếu biết tên chắc chắn: Gọi tên trực tiếp.",
    ],
    ...
}
```

#### 1.3. Validation Enhancement

```python
# app_backend/services/story_agent/_narration.py

def _validate_character_reference_consistency(
    narration_text: str,
    character_reference_lock: dict,
    frame_index: int,
) -> list[str]:
    """Validate character references theo lock."""
    errors = []
    
    for char_id, lock_data in character_reference_lock.items():
        locked_at = lock_data.get("locked_at_frame", 0)
        
        # Nếu frame này sau khi lock
        if frame_index > locked_at:
            short_ref = lock_data.get("short_reference", "")
            forbidden = lock_data.get("forbidden_refs", [])
            
            # Check forbidden refs
            for forbidden_ref in forbidden:
                if forbidden_ref.lower() in narration_text.lower():
                    errors.append(f"used_forbidden_ref:{char_id}:{forbidden_ref}")
            
            # Check có dùng short_ref không (nếu char xuất hiện)
            first_ref = lock_data.get("first_reference", "")
            if first_ref.lower() in narration_text.lower():
                # Lần đầu OK, nhưng nếu đã lock thì phải dùng short
                if frame_index > locked_at + 1:
                    errors.append(f"should_use_short_ref:{char_id}")
    
    return errors
```

---

### 2. Frame Coherence Enhancement

#### 2.1. Chapter Context Window

**Thay vì:** Chỉ nhìn 5 frames gần  
**Làm:** Nhìn toàn bộ chapter qua RAG

```python
# app_backend/services/story_agent_runtime.py

async def _run_writer_phase_batch(self, ...):
    # Query RAG cho toàn bộ chapter context
    chapter_rag = self._retrieve_memory(
        story_id=story_runtime["story_id"],
        query_text=" ".join([
            v.get("page_visual_reading", {}).get("visual_summary", "")
            for v in vision_results
        ]),
        stage="batch_narrator",
        include_frame_vision=True,  # ← Lấy cả frame_vision
        top_k=20,  # ← Tăng lên 20 docs
    )
    
    # Thêm chapter outline
    chapter_outline = self._build_chapter_outline(vision_results)
    
    payload = {
        ...
        "chapter_rag": chapter_rag,
        "chapter_outline": chapter_outline,  # ← NEW
        ...
    }
```

#### 2.2. Chapter Outline

```python
def _build_chapter_outline(
    self,
    vision_results: list[dict],
) -> dict:
    """Build chapter outline từ vision results."""
    
    # Phân tích scene changes
    scenes = []
    current_scene = {
        "start_frame": 0,
        "setting": "",
        "characters": [],
        "key_events": [],
    }
    
    for i, vision in enumerate(vision_results):
        visual_reading = vision.get("page_visual_reading", {})
        setting = visual_reading.get("setting", "")
        characters = visual_reading.get("characters_visible", [])
        
        # Detect scene change
        if setting != current_scene["setting"] and setting:
            # Save current scene
            if current_scene["key_events"]:
                current_scene["end_frame"] = i - 1
                scenes.append(current_scene)
            
            # Start new scene
            current_scene = {
                "start_frame": i,
                "setting": setting,
                "characters": characters,
                "key_events": [],
            }
        
        # Add key events
        visual_action = visual_reading.get("visual_only_action", "")
        if visual_action:
            current_scene["key_events"].append({
                "frame": i,
                "action": visual_action,
            })
    
    # Save last scene
    if current_scene["key_events"]:
        current_scene["end_frame"] = len(vision_results) - 1
        scenes.append(current_scene)
    
    return {
        "total_frames": len(vision_results),
        "total_scenes": len(scenes),
        "scenes": scenes,
    }
```

#### 2.3. Transition Cues

```python
# Trong writer prompt

payload = {
    ...
    "transition_rules": [
        "Khi chuyển scene (setting thay đổi): Thêm cue chuyển cảnh ngắn.",
        "Ví dụ: 'Lúc này, trong phòng bên cạnh...'",
        "Ví dụ: 'Cùng lúc đó, ngoài hành lang...'",
        "Khi tiếp tục scene: Dùng móc nối tự nhiên.",
        "Ví dụ: 'Thấy vậy...', 'Chưa dừng lại...', 'Ngay sau đó...'",
    ],
    "chapter_outline": chapter_outline,  # ← Biết đang ở scene nào
    ...
}
```

---

### 3. Verbosity Control

#### 3.1. Hard Length Limit

**Thay vì:** `reviewer_max_chars` chỉ là gợi ý  
**Làm:** Enforce hard limit + penalty

```python
# app_backend/services/story_agent/_narration.py

def _validate_narration_length(
    narration_text: str,
    max_chars: int,
    required_texts: list[str],
) -> list[str]:
    """Validate độ dài narration."""
    errors = []
    
    # Tính độ dài không kể required texts
    remainder = narration_text
    for required in required_texts:
        remainder = remainder.replace(required, "")
    
    # Remove quotes
    remainder = re.sub(r'["\'""]', "", remainder)
    remainder = remainder.strip()
    
    actual_length = len(remainder)
    
    # Hard limit: max_chars + 20% buffer
    hard_limit = int(max_chars * 1.2)
    
    if actual_length > hard_limit:
        errors.append(f"too_long:{actual_length}/{hard_limit}")
    
    # Soft warning: > max_chars
    elif actual_length > max_chars:
        errors.append(f"slightly_long:{actual_length}/{max_chars}")
    
    return errors
```

#### 3.2. Sentence Structure Guidance

```python
# Trong writer prompt

payload = {
    ...
    "length_policy": {
        "max_chars": reviewer_max_chars,
        "hard_limit": int(reviewer_max_chars * 1.2),
        "rules": [
            "Mỗi frame = 1 câu ngắn hoặc 2 câu rất ngắn.",
            "Ưu tiên: Chủ ngữ + Động từ + (Tân ngữ/Bổ ngữ ngắn).",
            "Tránh: Mệnh đề phụ dài, liệt kê nhiều chi tiết.",
            "Nếu có nhiều detail: Chọn 1-2 detail quan trọng nhất.",
            "Bỏ: Tính từ trang trí không cần thiết.",
        ],
        "examples": {
            "good": [
                "Anh ta đứng im.",
                "Cô gái hét lên: Đừng!",
                "Ánh mắt anh ta lạnh lẽo.",
            ],
            "bad": [
                "Trong bóng tối của căn phòng lạnh lẽo, người đàn ông...",
                "Anh ta đứng im lặng, ánh mắt sắc lạnh nhìn về phía...",
            ],
        },
    },
    ...
}
```

#### 3.3. Retry with Shorter Prompt

```python
# app_backend/services/story_agent/_narration.py

for attempt in range(1, max_attempts + 1):
    # Nếu attempt > 1 và lỗi too_long
    if attempt > 1 and any("too_long" in e for e in last_errors):
        # Thêm instruction ngắn gọn hơn
        attempt_payload["force_concise"] = True
        attempt_payload["max_words"] = int(reviewer_max_chars / 5)  # ~1 word = 5 chars
    
    raw = self._chat_json(
        tool_name="story_narration_writer",
        system=system + (
            "\n\nQUAN TRỌNG: Lần trước quá dài. Lần này PHẢI viết ngắn gọn hơn."
            if attempt > 1 and any("too_long" in e for e in last_errors)
            else ""
        ),
        user_payload=attempt_payload,
        temperature=0.35 if attempt == 1 else 0.15,
        max_tokens=520,
        allow_fallback=True,
    )
    ...
```

---

## Batch Writer với Quality Enhancements

### Prompt cho Batch Writer

```python
# app_backend/services/story_agent/_narration.py

def _run_batch_narration_writer(
    self,
    *,
    frames_data: list[dict],
    chapter_rag: list[dict],
    chapter_outline: dict,
    chapter_reference_lock: dict,  # ← NEW
    batch_size: int,
    ...
) -> dict:
    
    payload = {
        "stage": "batch_story_narrator",
        "batch_size": batch_size,
        "chapter_outline": chapter_outline,  # ← NEW
        "chapter_rag": chapter_rag[:20],
        "character_reference_lock": chapter_reference_lock,  # ← NEW
        
        "frames": [
            {
                "frame_index": f["frame_index"],
                "scene_index": self._get_scene_index(f["frame_index"], chapter_outline),
                "is_scene_start": self._is_scene_start(f["frame_index"], chapter_outline),
                "frame_card": f["frame_card"],
                "text_route": f["text_route"],
                "evidence_packet": f["evidence_packet"],
            }
            for f in frames_data
        ],
        
        "quality_rules": {
            "character_naming": [
                "TUYỆT ĐỐI tuân thủ character_reference_lock.",
                "Lần đầu: Dùng first_reference.",
                "Từ lần 2: Dùng short_reference.",
                "KHÔNG đổi sang forbidden_refs.",
            ],
            "coherence": [
                "Dùng chapter_outline để biết đang ở scene nào.",
                "Khi chuyển scene: Thêm transition cue ngắn.",
                "Khi tiếp tục scene: Móc nối tự nhiên.",
                "Đảm bảo logic thời gian/không gian.",
            ],
            "length": [
                "Mỗi frame = 1 câu ngắn hoặc 2 câu rất ngắn.",
                "Tránh mệnh đề phụ dài.",
                "Chọn 1-2 detail quan trọng nhất.",
                "Bỏ tính từ trang trí không cần.",
            ],
        },
        
        "schema_output": {
            "results": [
                {
                    "frame_index": 0,
                    "narration_text": "...",
                    "chapter_line": "...",
                    "used_character_refs": {"char_1": "anh ta"},
                    "scene_transition": False,  # ← NEW
                }
            ]
        }
    }
    
    system = (
        "Bạn là agent kể truyện manhwa/comic cho video ngắn.\n\n"
        "NHIỆM VỤ: Viết narration cho TOÀN BỘ frames trong batch.\n\n"
        "QUY TẮC CHẤT LƯỢNG:\n"
        "1. NHẤT QUÁN: Gọi nhân vật theo character_reference_lock.\n"
        "2. MƯỢT MÀ: Dùng chapter_outline để nối scene tự nhiên.\n"
        "3. NGẮN GỌN: Mỗi frame = 1 câu ngắn, tối đa 2 câu.\n\n"
        "QUAN TRỌNG: Phải trả về đủ results cho TẤT CẢ frames."
    )
    
    data = self._chat_json(
        tool_name="batch_story_narrator",
        system=system,
        user_payload=payload,
        temperature=0.35,
        max_tokens=batch_size * 150,  # 150 tokens/frame
        allow_fallback=True,
    )
    
    # Validate
    results = data.get("results", [])
    
    for result in results:
        # Validate character references
        char_errors = self._validate_character_reference_consistency(
            result.get("narration_text", ""),
            chapter_reference_lock,
            result.get("frame_index", 0),
        )
        
        # Validate length
        length_errors = self._validate_narration_length(
            result.get("narration_text", ""),
            max_chars=reviewer_max_chars,
            required_texts=result.get("selected_text_extracts", []),
        )
        
        result["validation_errors"] = char_errors + length_errors
    
    return {
        "results": results,
        "missing_frames": [...],
    }
```

---

## Tóm tắt cải thiện

### 1. Character Naming Consistency
✅ Chapter-level reference lock  
✅ Validation cho forbidden refs  
✅ Retry nếu vi phạm  

### 2. Frame Coherence
✅ Chapter outline (scene structure)  
✅ RAG với frame_vision (full context)  
✅ Transition cues giữa scenes  
✅ Móc nối tự nhiên trong scene  

### 3. Verbosity Control
✅ Hard length limit (max_chars × 1.2)  
✅ Sentence structure guidance  
✅ Retry với prompt ngắn gọn hơn  
✅ Penalty cho câu dài  

### 4. Batch Writer Benefits
✅ Nhìn toàn bộ chapter → coherence tốt hơn  
✅ Lock character refs xuyên suốt  
✅ Biết scene structure → transition tốt hơn  
✅ Validate toàn bộ batch → quality đồng đều  

---

## Kết quả mong đợi

### Trước:
```
Frame 1: "Anh ta đứng im..."
Frame 2: "Người đàn ông nhìn về phía cô..."
Frame 3: "Hắn ta cười lạnh..."
Frame 4: "Trong phòng tối, ánh đèn le lói, người đàn ông trung niên..."
```

### Sau:
```
Frame 1: "Người đàn ông áo đen đứng im."  ← First reference
Frame 2: "Anh ta nhìn về phía cô."  ← Short reference
Frame 3: "Anh ta cười lạnh."  ← Consistent
Frame 4: "Lúc này, trong phòng bên cạnh..."  ← Transition cue + ngắn gọn
```

Chất lượng tốt hơn, mượt hơn, ngắn gọn hơn! 🎯
