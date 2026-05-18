# Gap Analysis: NCE Design vs Current Implementation

**Ngày phân tích**: 2026-05-15  
**So sánh**: NCE Design Spec vs Review Agent Implementation

---

## 🎯 Tổng Quan

### NCE Design (Trong .kiro/specs/)
- **Pipeline**: Vision → Evidence → **Context Engine** → Writer → Final Check → Repair
- **Memory**: 4 tầng (Hard/Working/Uncertain/Style)
- **Context Engine**: Rule-based, resolve frame_role/tempo/characters/must_include/must_avoid
- **Mục tiêu**: Tách biệt rõ ràng giữa "evidence" và "context", Writer nhận context đã được resolve

### Current Implementation (Review Agent)
- **Pipeline**: Vision → Context Engine → Writer → Final Check → Repair
- **Memory**: Đơn giản hơn (ReviewNarrativeMemory)
- **Context Engine**: Có implement nhưng đơn giản hơn design
- **Thực tế**: Đã implement phần lớn NCE nhưng thiếu một số tính năng nâng cao

---

## ✅ Đã Implement (Matching NCE Design)

### 1. **Pipeline Structure** ✅
**NCE Design**: Vision → Evidence → Context Engine → Writer → Final Check → Repair

**Current**: 
```python
# engine.py:467-605
Vision/OCR → Evidence Normalization → Context Engine → Writer → Final Check → Repair
```
✅ **Match**: Pipeline structure đúng như design

---

### 2. **Context Engine Core** ✅
**NCE Design**: Rule-based context engine với frame_role, tempo, character resolution

**Current**:
```python
# context_engine.py:109-450
class ReviewNarrativeContextEngine:
    def build_packet(self, evidence, frame_index, total_frames, story_context, memory):
        # Resolve frame_role, tempo, characters, must_include, must_avoid
```
✅ **Match**: Core logic đã implement

---

### 3. **Frame Role Detection** ✅
**NCE Design**: 8 roles (action/dialogue/reaction/reveal/bridge/silence/system/transition)

**Current**:
```python
# context_engine.py:151-200
def _resolve_frame_role(self, evidence, story_text):
    # Returns one of FRAME_ROLES
```
✅ **Match**: Có implement frame role detection

---

### 4. **Tempo Control** ✅
**NCE Design**: short/medium/emphasis với length constraints

**Current**:
```python
# context_engine.py:202-250
def _resolve_tempo(self, frame_role, evidence, opener_history, ...):
    # Returns one of TEMPOS
```
✅ **Match**: Có tempo control

---

### 5. **Character Resolution** ✅
**NCE Design**: Confidence-based usage_rule (can_name/neutral_ref/describe_only)

**Current**:
```python
# context_engine.py:252-350
def _resolve_characters(self, evidence, story_context, memory):
    # Returns resolved_characters with usage_rule
```
✅ **Match**: Character resolution với confidence thresholds

---

### 6. **Final Check Validation** ✅
**NCE Design**: 12+ validation checks bằng code

**Current**:
```python
# final_check.py:40-157
class ReviewFinalChecker:
    def check(self, text_tts, context_packet, recent_narrations, opener_history):
        # 12 checks: empty, CJK, technical tokens, length, quotes, repetition, etc.
```
✅ **Match**: Final check comprehensive

---

### 7. **Repair Mechanism** ✅
**NCE Design**: AI repair khi repairable=true

**Current**:
```python
# engine.py:560-604
if adapter and image_b64 and final_check.repairable and not final_check.valid:
    repair_prompt = build_frame_repair_prompt(...)
    repaired = adapter.generate_script([repair_input], repair_prompt)
```
✅ **Match**: Có repair mechanism

---

### 8. **Memory Tracking** ✅
**NCE Design**: Recent narrations, opener history, character reference memory

**Current**:
```python
# context_engine.py:68-107
class ReviewNarrativeMemory:
    recent_narrations: list[str]
    opener_history: list[str]
    character_reference_memory: dict[str, str]
    open_threads: list[str]
```
✅ **Match**: Memory tracking đầy đủ

---

## ⚠️ Implement Một Phần (Partial Match)

### 9. **Vision Context** ⚠️
**NCE Design**: Vision nhận story_name, genre, known_characters, recent_scene

**Current**:
```python
# engine.py:296-319
def _build_vision_hint(context, frame, total_frames, story_id):
    return json.dumps({
        "known_characters": context.get("characters", [])[:30],
        "glossary": context.get("glossary", [])[:20],
        "previous_segment_summary": context.get("previous_segment_summary", ""),
    })
```
⚠️ **Partial**: Có characters và summary, nhưng thiếu:
- ❌ `story_name` và `genre` không được pass rõ ràng
- ❌ `recent_scene` (current_scene, last_event) không có
- ❌ `frame_index/total_frames` có nhưng không có trong hint

---

### 10. **Must Include/Avoid** ⚠️
**NCE Design**: must_include từ salience ≥6, must_avoid từ uncertain memory

**Current**:
```python
# context_engine.py:352-400
def _build_must_include(self, evidence, story_text):
    # Lấy story_text (OCR high importance)
    
def _build_must_avoid(self, evidence, resolved_characters):
    # Lấy từ do_not_assume + describe_only characters
```
⚠️ **Partial**: Logic đúng nhưng thiếu:
- ❌ Không có `salience_score` system (NCE Req 27)
- ❌ Không có Uncertain Memory tier để populate must_avoid

---

### 11. **Writer Prompt Context** ⚠️
**NCE Design**: Writer nhận recent_narrations, opener_history, character_reference_lock, frame_role, tempo, must_include, must_avoid, max_chars, open_threads

**Current**:
```python
# prompts.py:56-103
def build_frame_writer_prompt(context, context_packet, evidence_packet):
    # Có context_packet và evidence_packet
    # Nhưng không có explicit recent_narrations, opener_history trong prompt text
```
⚠️ **Partial**: Context packet có đủ data nhưng prompt text không explicit mention:
- ❌ `recent_narrations` không được list ra trong prompt
- ❌ `opener_history` không được mention
- ❌ `open_threads` không được pass vào prompt text

---

## ❌ Chưa Implement (Missing from NCE Design)

### 12. **Memory 4 Tầng** ❌
**NCE Design**: Hard/Working/Uncertain/Style Memory

**Current**: Chỉ có `ReviewNarrativeMemory` (in-memory, không persist)

❌ **Missing**:
- Hard Memory (confidence ≥0.75, status="confirmed")
- Uncertain Memory (confidence <0.75, status="hypothesis")
- Style Memory (forbidden_openers, pronoun_policy)
- Memory promotion logic (uncertain → hard sau 3+ frames)

---

### 13. **RAG Integration** ❌
**NCE Design**: RAG retrieve trước Writer call (Safe Mode)

**Current**: Không có RAG retrieve trong flow chính

❌ **Missing**: Toàn bộ RAG integration (NCE Req 6)

---

### 14. **Vision Cache** ❌
**NCE Design**: Cache Vision results bằng image_signature (SHA256)

**Current**: Không có vision cache

❌ **Missing**: 
- Image signature computation
- Cache check trước Vision call
- Cache storage trong pipeline_state

---

### 15. **Batch Resume** ❌
**NCE Design**: Skip completed frames, restore working_state

**Current**: Không có batch resume logic

❌ **Missing**:
- Skip frames với status="completed"
- Restore working_state từ saved state
- Provider blocking error handling

---

### 16. **Pronoun Memory Persistence** ❌
**NCE Design**: character_reference_memory persist qua batch runs

**Current**: `character_reference_memory` chỉ trong ReviewNarrativeMemory (in-memory)

❌ **Missing**: Persistence vào working_state

---

### 17. **Open Threads Tracking** ❌
**NCE Design**: Track unresolved story threads, cap at 6

**Current**: Có `open_threads` field nhưng không được populate

❌ **Missing**: Logic để detect và update open_threads

---

### 18. **Salience System** ❌
**NCE Design**: Salience score 1-10 cho mọi information

**Current**: Không có salience scoring

❌ **Missing**: Toàn bộ salience system (NCE Req 27)

---

### 19. **Narrative Energy Model** ❌
**NCE Design**: tension_level, tension_curve, energy_target

**Current**: Có `tension_level` field nhưng không được dùng

❌ **Missing**:
- tension_level update logic
- tension_curve tracking
- energy_target signal
- Forced variation khi curve flat

---

### 20. **Context Distillation** ❌
**NCE Design**: Token budget enforcement, priority-based truncation

**Current**: Không có token budget control

❌ **Missing**: Toàn bộ context distillation (NCE Req 28)

---

### 21. **Self-Evaluation Memory** ❌
**NCE Design**: Track failure_patterns, adaptive must_avoid

**Current**: Không có failure tracking

❌ **Missing**: Toàn bộ self-evaluation (NCE Req 29)

---

### 22. **Temporal Memory Layers** ❌
**NCE Design**: scene_memory, arc_memory, theme_memory

**Current**: Chỉ có frame-level memory

❌ **Missing**: Scene/Arc/Theme abstraction layers (NCE Req 26)

---

### 23. **Narrative Director Bias** ❌
**NCE Design**: narrative_pressure, focus_subject, reveal_priority

**Current**: Không có soft guidance signals

❌ **Missing**: Soft guidance system (NCE Req 25)

---

## 📊 Implementation Coverage

### Core Pipeline: **90%** ✅
- Vision → Context → Writer → Check → Repair: ✅
- Frame role, tempo, character resolution: ✅
- Final check validation: ✅

### Context Quality: **60%** ⚠️
- Basic context packet: ✅
- Must include/avoid: ⚠️ (thiếu salience)
- Writer prompt: ⚠️ (thiếu explicit context)
- Vision hint: ⚠️ (thiếu story context)

### Memory System: **30%** ❌
- In-memory tracking: ✅
- 4-tier memory: ❌
- RAG integration: ❌
- Persistence: ❌

### Advanced Features: **10%** ❌
- Vision cache: ❌
- Batch resume: ❌
- Salience system: ❌
- Energy model: ❌
- Context distillation: ❌
- Self-evaluation: ❌
- Temporal layers: ❌

---

## 🎯 Kết Luận

### Điểm Mạnh Hiện Tại
1. ✅ **Core pipeline đã đúng design** - structure tốt, modular
2. ✅ **Context Engine foundation solid** - frame role, tempo, character resolution
3. ✅ **Final Check comprehensive** - validation chặt chẽ
4. ✅ **Repair mechanism working** - có thể tự sửa lỗi

### Điểm Yếu So Với NCE Design
1. ❌ **Memory system quá đơn giản** - thiếu 4 tiers, không persist, không có RAG
2. ❌ **Thiếu advanced features** - cache, resume, salience, energy model
3. ⚠️ **Context quality chưa optimal** - prompt thiếu explicit context, vision hint thiếu story context
4. ❌ **Không có adaptive learning** - không track failures, không có self-evaluation

### Tại Sao Chất Lượng Output Chỉ 6.5/10?

**Root Causes:**
1. **Writer prompt thiếu context** - không có explicit recent_narrations, opener_history, open_threads
2. **Không có emotional guidance** - tension_level có nhưng không dùng, không có narrative_pressure
3. **Không có salience filtering** - tất cả info đều được treat equally
4. **Không có memory depth** - không có Hard/Uncertain separation, không có scene/arc memory
5. **Prompt examples thiếu** - writer không có good/bad examples để học

### So Sánh Với Assessment Trước

**Assessment trước (docs/text-generation-quality-assessment.md) đã chỉ ra:**
- ❌ Writer prompt quá chung chung → **Đúng**, thiếu examples và explicit context
- ❌ Context packet thiếu emotional guidance → **Đúng**, tension_level không được dùng
- ❌ Vision hint thiếu context → **Đúng**, thiếu story_name, genre, recent_scene
- ❌ Repair prompt quá đơn giản → **Đúng**, không có specific guidance

**NCE Design đã giải quyết:**
- ✅ Memory 4 tầng → giải quyết uncertain facts
- ✅ Salience system → giải quyết info overload
- ✅ Narrative energy model → giải quyết flat text
- ✅ Context distillation → giải quyết prompt bloat

**Nhưng chưa implement:**
- ❌ 70% advanced features chưa có
- ❌ Memory system chỉ 30% design
- ⚠️ Context quality chỉ 60% design

---

## 🚀 Roadmap Để Đạt 8.5/10

### Phase 1: Quick Wins (Từ Assessment) - 1-2 ngày
1. ✅ Thêm examples vào writer prompt
2. ✅ Thêm explicit context vào prompt (recent_narrations, opener_history, open_threads)
3. ✅ Use tension_level trong prompt
4. ✅ Improve vision hint với story_name, genre
5. ✅ Dynamic max_chars based on frame_role

**Expected**: 6.5 → 7.5/10

---

### Phase 2: NCE Core Features - 3-5 ngày
1. ✅ Implement Memory 4 tầng (Hard/Working/Uncertain/Style)
2. ✅ Salience system (score 1-10)
3. ✅ RAG integration vào flow chính
4. ✅ Vision cache với image_signature
5. ✅ Pronoun memory persistence

**Expected**: 7.5 → 8.5/10

---

### Phase 3: Advanced NCE - 1-2 tuần
1. ✅ Narrative energy model (tension_curve, energy_target)
2. ✅ Context distillation (token budget)
3. ✅ Batch resume
4. ✅ Self-evaluation memory
5. ✅ Temporal memory layers (scene/arc/theme)

**Expected**: 8.5 → 9.0/10

---

## 💡 Khuyến Nghị

### Ưu Tiên Cao (Làm Ngay)
1. **Phase 1 fixes** - ROI cao nhất, effort thấp
2. **Memory 4 tầng** - foundation cho quality improvement
3. **Salience system** - giải quyết info overload

### Ưu Tiên Trung (Sau Phase 1)
4. **RAG integration** - cần memory 4 tầng trước
5. **Vision cache** - performance improvement
6. **Narrative energy** - quality boost lớn

### Ưu Tiên Thấp (Long-term)
7. **Context distillation** - chỉ cần khi project >100 frames
8. **Self-evaluation** - nice-to-have
9. **Temporal layers** - advanced feature

---

**Kết luận**: Current implementation đã có **foundation tốt** (90% core pipeline), nhưng thiếu **advanced features** (70% missing) và **context quality** chưa optimal (60%). Để đạt 8.5/10, cần focus vào **Phase 1 + Phase 2** (Memory 4 tầng + Salience).
