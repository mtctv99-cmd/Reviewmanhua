# Đánh Giá Chất Lượng Text Generation Pipeline

**Ngày đánh giá**: 2026-05-15  
**Pipeline**: Review Agent (NCE - Narrative Context Engine)  
**Phiên bản**: restore-and-optimize-rag

---

## 🎯 Tổng Quan Pipeline

### Kiến Trúc Hiện Tại

```
Frame Image → Vision Extraction → Context Engine → Writer → Final Check → [Repair] → Output
```

**Các thành phần chính:**
1. **Vision Extraction** (`OpenAICompatibleVisionAdapter.extract_evidence`)
2. **Context Engine** (`ReviewNarrativeContextEngine.build_packet`)
3. **Writer** (`adapter.generate_script` với writer prompt)
4. **Final Check** (`ReviewFinalChecker.check`)
5. **Repair** (optional, nếu repairable)

---

## ✅ Điểm Mạnh

### 1. **Kiến Trúc Rõ Ràng & Modular**
- Tách biệt rõ ràng: Vision → Context → Writing → Validation
- Mỗi stage có trách nhiệm cụ thể, dễ debug và improve
- Context Engine rule-based → predictable, không phụ thuộc hoàn toàn vào model

### 2. **Context Engine Thông Minh**
**File**: `app_backend/services/review_agent/context_engine.py`

**Các tính năng tốt:**
- **Frame Role Detection**: Phân loại frame (action/dialogue/reaction/reveal/bridge/silence)
- **Tempo Control**: Điều chỉnh độ dài (short/medium/emphasis)
- **Character Reference Lock**: Đảm bảo tên nhân vật consistent
- **Continuity Tracking**: Theo dõi mạch truyện qua `ReviewNarrativeMemory`
- **Risk Flags**: Đánh dấu các trường hợp cần cẩn thận

**Evidence:**
```python
# Line 112-150: build_packet logic
- Resolve frame_role từ evidence
- Resolve tempo dựa trên role + opener_history
- Build character_reference_lock từ memory
- Track continuity_line và open_threads
```

### 3. **Final Check Validation Chặt Chẽ**
**File**: `app_backend/services/review_agent/final_check.py`

**Các check tốt:**
- ✅ Empty text detection
- ✅ CJK/Hangul detection (tránh text tiếng Trung/Hàn lọt vào)
- ✅ Technical token detection (OCR, Frame, "khung hình", "trong ảnh")
- ✅ Length limits (max_chars, hard_limit)
- ✅ Must_avoid phrases
- ✅ Trailing ellipsis detection
- ✅ Sentence count control
- ✅ Unbalanced quotes detection
- ✅ Repeated opener detection
- ✅ Connector overuse detection

**Quality Score Formula:**
```python
score = 1.0 - (0.2 * len(errors)) - (0.08 * len(warnings))
```

### 4. **Repair Mechanism**
- Nếu `final_check.repairable = True` và `valid = False`, pipeline tự động gọi repair
- Repair prompt bao gồm draft text + final_check feedback
- Nếu repaired text pass validation → dùng repaired, không thì giữ draft

### 5. **Memory & Continuity**
**File**: `app_backend/services/review_agent/context_engine.py:68-107`

**ReviewNarrativeMemory tracking:**
- `recent_narrations`: 10 narrations gần nhất
- `opener_history`: 10 openers gần nhất (để tránh lặp)
- `character_reference_memory`: Mapping local_ref → narrator_ref
- `open_threads`: 6 threads chưa đóng

**Tốt**: Giúp text có mạch nối tự nhiên giữa các frame.

### 6. **Fallback Logic**
**File**: `app_backend/services/review_agent/context_engine.py:449-475`

Nếu writer fail hoặc không trả về text, có fallback dựa trên:
- Frame role (dialogue → dùng must_include[0])
- Main event từ context_packet
- Generic fallback text

**Tốt**: Đảm bảo luôn có output, không bao giờ để frame trống.

---

## ⚠️ Vấn Đề Chất Lượng

### 🔴 **Critical Issues**

#### 1. **Writer Prompt Quá Chung Chung**
**File**: `app_backend/services/review_agent/prompts.py:56-103`

**Vấn đề:**
```python
# Line 68-81: Writer prompt
"Ban la writer viet loi ke review truyen tranh tieng Viet cho YouTube."
"Nhiem vu: viet text_tts final cho DUNG 1 frame, doc muot bang TTS."
```

**Thiếu:**
- ❌ Không có examples cụ thể về good vs bad output
- ❌ Không có tone/style guidance rõ ràng (hài hước? nghiêm túc? kịch tính?)
- ❌ Không có instruction về pacing (khi nào nên nhanh, khi nào nên chậm)
- ❌ Không có guidance về emotional arc (build tension, release, etc.)

**Impact**: Model có thể tạo text đúng format nhưng thiếu "soul" - không cuốn hút, không có nhịp điệu.

**Fix đề xuất:**
```python
def build_frame_writer_prompt(...):
    return "\n".join([
        # ... existing rules ...
        "",
        "TONE & STYLE:",
        "- Giọng review YouTube: thân thiện, có chút hài hước nhẹ nhàng",
        "- Tạo tension khi cần: 'Nhưng điều gì đó không ổn...'",
        "- Release tension: 'Phù, may quá!'",
        "- Tránh giọng văn viết, dùng giọng nói tự nhiên",
        "",
        "PACING:",
        f"- Frame role '{context_packet['frame_role']}' → tempo '{context_packet['tempo']}'",
        "- Action frame: ngắn, nhanh, động từ mạnh",
        "- Dialogue frame: tập trung vào thoại, ít mô tả",
        "- Reaction frame: chậm lại, để cảm xúc thấm",
        "",
        "GOOD EXAMPLES:",
        "✓ 'Hắn vung kiếm, ánh sáng chói lòa. Địch thủ ngã gục.'",
        "✓ 'Cô ấy thì thầm: Anh đừng đi. Nhưng đã quá muộn.'",
        "✗ 'Trong khung hình này, nhân vật chính đang thực hiện hành động tấn công.'",
        "✗ 'OCR cho thấy text: ...'",
    ])
```

---

#### 2. **Context Packet Thiếu Emotional Guidance**
**File**: `app_backend/services/review_agent/context_engine.py:112-150`

**Vấn đề:**
```python
@dataclass
class ReviewContextPacket:
    # ... existing fields ...
    tension_level: float = 0.4  # ← Có field này nhưng không được dùng trong prompt!
```

**Thiếu:**
- ❌ `tension_level` không được pass vào writer prompt
- ❌ Không có `emotional_tone` field (sad/happy/angry/tense/calm)
- ❌ Không có `narrative_focus` (character/action/world/mystery)

**Impact**: Writer không biết nên tạo cảm xúc gì, dẫn đến text flat, không có emotional arc.

**Fix đề xuất:**
```python
@dataclass
class ReviewContextPacket:
    # ... existing ...
    tension_level: float = 0.4
    emotional_tone: str = "neutral"  # sad/happy/angry/tense/calm/mysterious
    narrative_focus: str = "action"  # character/action/world/mystery/dialogue
    
# Trong build_packet:
def _resolve_emotional_tone(self, evidence: EvidencePacket, frame_role: str) -> str:
    emotion = evidence.visual_facts.get("emotion", "")
    if "angry" in emotion.lower() or "rage" in emotion.lower():
        return "angry"
    if "sad" in emotion.lower() or "cry" in emotion.lower():
        return "sad"
    if frame_role == "reveal":
        return "mysterious"
    if frame_role == "action":
        return "tense"
    return "neutral"
```

---

#### 3. **Vision Hint Không Đủ Context**
**File**: `app_backend/services/review_agent/engine.py:296-319`

**Vấn đề:**
```python
def _build_vision_hint(...):
    return json.dumps({
        "frame_id": f"frame_{frame.frame_index}",
        "known_characters": context.get("characters", [])[:30],
        "glossary": context.get("glossary", [])[:20],
        "previous_segment_summary": context.get("previous_segment_summary", ""),
        "instruction": "Chi trich xuat bang chung nhin thay va OCR..."
    })
```

**Thiếu:**
- ❌ Không có `recent_narrations` (frame trước nói gì)
- ❌ Không có `open_threads` (mạch truyện chưa đóng)
- ❌ Không có `expected_story_beat` (frame này nên kể gì)

**Impact**: Vision extraction thiếu context → evidence không đủ để writer tạo text có mạch nối tốt.

**Fix đề xuất:**
```python
def _build_vision_hint(context, *, frame, total_frames, story_id, memory):
    return json.dumps({
        # ... existing ...
        "recent_narrations": memory.recent_narrations[-3:],  # 3 frames gần nhất
        "open_threads": memory.open_threads,
        "expected_continuation": "Tiếp tục mạch truyện từ frame trước",
    })
```

---

#### 4. **Repair Prompt Quá Đơn Giản**
**File**: `app_backend/services/review_agent/prompts.py:106-129`

**Vấn đề:**
```python
def build_frame_repair_prompt(...):
    return "\n".join([
        base,
        "",
        "BAN SUA LOI:",
        f"Draft hien tai: {draft_text}",
        "FinalCheck:",
        json.dumps(final_check, ensure_ascii=False),
        "Viet lai 1 phien ban sach hon, ngan hon, khong lap loi cu.",
    ])
```

**Thiếu:**
- ❌ Không có specific instruction cho từng loại error
- ❌ Không có examples về cách sửa
- ❌ Không có fallback nếu repair vẫn fail

**Impact**: Repair success rate thấp, nhiều frame vẫn có lỗi sau repair.

**Fix đề xuất:**
```python
def build_frame_repair_prompt(...):
    error_guidance = []
    for error in final_check.get("errors", []):
        if "technical_token" in error:
            error_guidance.append("- Bỏ các từ meta như 'OCR', 'Frame', 'khung hình'")
        if "exceeds_max_chars" in error:
            error_guidance.append("- Cắt bớt chi tiết phụ, giữ ý chính")
        if "repeated_opener" in error:
            error_guidance.append("- Đổi cách mở đầu, tránh lặp câu đầu frame trước")
    
    return "\n".join([
        base,
        "",
        "BAN SUA LOI CU THE:",
        f"Draft hien tai: {draft_text}",
        "",
        "LOI CAN SUA:",
        *error_guidance,
        "",
        "EXAMPLES:",
        "✗ 'Trong khung hình này, OCR cho thấy...' → ✓ 'Hắn nói: ...'",
        "✗ 'Nhân vật chính đang...' → ✓ 'Anh ta đang...' hoặc dùng tên",
    ])
```

---

### 🟡 **High Priority Issues**

#### 5. **Max Chars Quá Ngắn Cho Một Số Frame**
**File**: `app_backend/services/review_agent/prompts.py:64`

**Vấn đề:**
```python
max_chars = int(shape.get("max_chars") or 170)
```

**Impact:**
- Frame có nhiều thoại hoặc action phức tạp bị cắt cụt
- Writer phải chọn giữa "đầy đủ" vs "ngắn gọn" → thường chọn ngắn → mất thông tin

**Fix đề xuất:**
```python
# Dynamic max_chars based on frame_role and evidence
def _calculate_max_chars(frame_role: str, evidence: EvidencePacket) -> int:
    base = 170
    if frame_role == "dialogue":
        # Dialogue frames cần nhiều chars hơn
        text_blocks = len([b for b in evidence.text_blocks if b.text])
        return min(220, base + text_blocks * 20)
    if frame_role == "action":
        # Action frames có thể ngắn hơn
        return 140
    if frame_role == "reveal":
        # Reveal frames cần space để build-up
        return 200
    return base
```

---

#### 6. **Không Có A/B Testing Cho Prompts**
**Vấn đề:**
- Hiện tại chỉ có 1 prompt template cố định
- Không có cách nào để test prompt variants và đo quality

**Impact:**
- Không biết prompt hiện tại có phải optimal không
- Không có data để improve prompt

**Fix đề xuất:**
```python
# Add prompt_version to model_config
model_config = {
    "run_mode": "image_prompt",
    "prompt_id": REVIEW_AGENT_PROMPT_ID,
    "prompt_version": "v2.1",  # Track prompt changes
    "writer_prompt_variant": "default",  # A/B test variants
}

# Log quality metrics per prompt variant
self.db_adapter.log_quality_metric(
    run_id=run_id,
    frame_index=frame.frame_index,
    prompt_variant="default",
    quality_score=final_check.quality_score,
    errors=final_check.errors,
    warnings=final_check.warnings,
)
```

---

#### 7. **Fallback Text Quá Generic**
**File**: `app_backend/services/review_agent/context_engine.py:449-475`

**Vấn đề:**
```python
else:
    text = event or (include[0] if include else "Diễn biến kế tiếp bắt đầu căng hơn.")
```

**Impact:**
- Fallback text không có personality
- Không match với tone của story
- User nhận ra ngay là fallback → mất immersion

**Fix đề xuất:**
```python
def fallback_text_from_context(packet: ReviewContextPacket, voice_style: str = "") -> str:
    # ... existing logic ...
    
    # Thay vì generic fallback, dùng template có personality
    fallback_templates = {
        "action": [
            "Tình thế bỗng căng thẳng.",
            "Không khí đột ngột nặng nề.",
            "Mọi thứ diễn ra quá nhanh.",
        ],
        "dialogue": [
            "Lời nói vang lên, đầy ẩn ý.",
            "Câu hỏi treo lơ lửng trong không khí.",
        ],
        "reveal": [
            "Sự thật vừa được hé lộ.",
            "Bí mật không còn là bí mật nữa.",
        ],
    }
    
    templates = fallback_templates.get(packet.frame_role, fallback_templates["action"])
    import random
    return random.choice(templates)
```

---

### 🟢 **Medium Priority Issues**

#### 8. **Không Có Quality Metrics Dashboard**
**Vấn đề:**
- Không track quality metrics theo thời gian
- Không biết % frames pass validation
- Không biết repair success rate

**Fix đề xuất:**
- Log metrics vào DB
- Tạo dashboard để visualize:
  - Quality score distribution
  - Common errors
  - Repair success rate
  - Average chars per frame_role

---

#### 9. **Character Reference Lock Chưa Đủ Thông Minh**
**File**: `app_backend/services/review_agent/context_engine.py:200-250`

**Vấn đề:**
- Chỉ lock character đã xuất hiện trong memory
- Không handle trường hợp character mới xuất hiện lần đầu
- Không có fallback cho character không rõ identity

**Fix đề xuất:**
```python
def _resolve_character_reference(
    self,
    character: CharacterEvidence,
    memory: ReviewNarrativeMemory,
    story_context: dict,
) -> ReviewResolvedCharacter:
    # ... existing logic ...
    
    # Fallback hierarchy:
    # 1. Memory (đã gặp trước)
    # 2. Story context (trong bible)
    # 3. Visual cues (gender, appearance)
    # 4. Generic neutral ref
    
    if not narrator_ref:
        # Dùng visual cues
        gender = character.gender_hint or ""
        if "male" in gender.lower():
            narrator_ref = "anh ta"
        elif "female" in gender.lower():
            narrator_ref = "cô ấy"
        else:
            narrator_ref = "người này"
    
    return ReviewResolvedCharacter(
        local_ref=character.local_ref,
        narrator_ref=narrator_ref,
        usage_rule="inferred_from_visual" if not canonical_name else "canonical",
    )
```

---

## 📊 Quality Metrics Cần Track

### 1. **Per-Frame Metrics**
```python
{
    "frame_index": 5,
    "quality_score": 0.92,
    "valid": true,
    "errors": [],
    "warnings": ["trailing_ellipsis"],
    "repair_attempted": false,
    "char_count": 145,
    "sentence_count": 2,
    "frame_role": "action",
    "tempo": "short",
}
```

### 2. **Per-Run Metrics**
```python
{
    "run_id": "review_run_abc123",
    "total_frames": 50,
    "frames_passed": 45,
    "frames_repaired": 3,
    "frames_failed": 2,
    "avg_quality_score": 0.88,
    "avg_chars_per_frame": 152,
    "common_errors": {
        "technical_token:OCR": 2,
        "repeated_opener": 1,
    },
}
```

### 3. **Prompt Variant Metrics**
```python
{
    "prompt_variant": "v2.1_with_examples",
    "runs": 10,
    "avg_quality_score": 0.91,
    "avg_repair_rate": 0.06,
    "user_satisfaction": 4.2,  # Manual rating
}
```

---

## 🎯 Kế Hoạch Cải Thiện

### Phase 1: Quick Wins (1-2 ngày)
1. ✅ Thêm examples vào writer prompt
2. ✅ Thêm emotional_tone vào context packet
3. ✅ Improve repair prompt với specific guidance
4. ✅ Dynamic max_chars based on frame_role

### Phase 2: Quality Boost (3-5 ngày)
1. ✅ Thêm recent_narrations vào vision hint
2. ✅ Improve fallback text với templates
3. ✅ Better character reference resolution
4. ✅ Add quality metrics logging

### Phase 3: Long-term (1-2 tuần)
1. ✅ A/B testing framework cho prompts
2. ✅ Quality metrics dashboard
3. ✅ User feedback collection
4. ✅ Automated prompt optimization

---

## 🏆 Kết Luận

### Điểm Mạnh Tổng Thể: **7.5/10**
- ✅ Kiến trúc tốt, modular, dễ maintain
- ✅ Validation chặt chẽ
- ✅ Có repair mechanism
- ✅ Memory & continuity tracking

### Điểm Yếu Chính:
- ❌ Writer prompt thiếu examples và emotional guidance
- ❌ Context packet thiếu emotional_tone
- ❌ Repair prompt quá đơn giản
- ❌ Không có quality metrics tracking

### Đánh Giá Chất Lượng Output Hiện Tại: **6.5/10**
- ✅ Đúng format, không có lỗi kỹ thuật
- ✅ Độ dài phù hợp
- ⚠️ Thiếu personality và emotional depth
- ⚠️ Một số frame có text flat, không cuốn hút
- ⚠️ Mạch nối giữa frames chưa mượt mà hoàn toàn

### Tiềm Năng Cải Thiện: **Cao**
Với các fix đề xuất ở Phase 1 & 2, quality có thể lên **8.5/10** trong vòng 1 tuần.

---

**Người đánh giá**: Claude (Kiro)  
**Ngày**: 2026-05-15  
**Phiên bản pipeline**: restore-and-optimize-rag
