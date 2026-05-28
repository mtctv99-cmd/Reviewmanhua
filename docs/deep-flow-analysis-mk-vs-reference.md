# Phân Tích Sâu: Luồng Hoạt Động MK Studio vs Reference App

**Ngày phân tích**: 2026-05-15  
**Mục đích**: So sánh chi tiết từng stage của pipeline text generation cho TTS video

---

## 📊 Tổng Quan Kiến Trúc

### Reference App (CHICH-1-PC) - "Post-Processing Heavy"

```
Input Image
    ↓
Vision Call (semantic fingerprint)
    ↓
Character Reference System (fuzzy matching)
    ↓
Writer Call (minimal, generic prompt)
    ↓
Post-Processing Pipeline (90% logic)
    ├─ Noise Token Normalization
    ├─ OCR Compression
    ├─ Speech Verb Inference
    ├─ Character Name Stabilization
    ├─ Anti-Repetition Guards (3 layers)
    └─ Final Composition
    ↓
TTS-Ready Text
```

**Triết lý**: Code > AI. AI chỉ làm phần khó (vision + raw text), code xử lý quality.

---

### MK Studio - "AI-First with Context Engine"

```
Input Image
    ↓
Vision Call (evidence extraction)
    ↓
Context Engine (NCE)
    ├─ Frame Role Classification
    ├─ Tempo Detection
    ├─ Memory Integration (4 tiers)
    ├─ Salience Scoring
    └─ Context Packet Building
    ↓
Writer Call (rich prompt with context)
    ↓
Final Check (validation)
    ↓
Repair Call (if needed)
    ↓
TTS-Ready Text
```

**Triết lý**: AI > Code. Context Engine chuẩn bị context phong phú, AI tự sinh text chất lượng.

---

## 🔍 So Sánh Chi Tiết Từng Stage

### Stage 1: Vision Analysis

#### Reference App
```javascript
// vision-semantic.js:17-65
const VISION_SEMANTIC_SYSTEM_PROMPT = `Bạn là hệ thống phân tích ảnh truyện tranh/manhua.
Nhiệm vụ là tạo semantic fingerprint dùng để so khớp nhân vật và cảnh.
Không được nhận diện người thật, không được suy đoán danh tính ngoài đời.
Chỉ mô tả đặc điểm thị giác trong ảnh.
Phải trả về JSON hợp lệ, không markdown, không giải thích thêm.`;

// Output: Semantic fingerprint
{
  "characters": [
    {
      "slot": "character_1",
      "gender_presentation": "male",
      "hair_color": "đen",
      "clothing": "áo trắng",
      "expression": "tức giận",
      "role_guess": "main_male",
      "confidence": 0.85
    }
  ],
  "scene": {
    "location_type": "phòng kín",
    "mood": "căng thẳng"
  },
  "match_keys": {
    "character_key": "male_black_hair_white_shirt",
    "scene_key": "indoor_tense"
  }
}
```

**Đặc điểm:**
- ✅ Lightweight - chỉ extract visual features
- ✅ Semantic fingerprint cho character matching
- ✅ Confidence score
- ❌ Không extract OCR text
- ❌ Không có narrative context

---

#### MK Studio
```python
# engine.py:486-514
vision_input = VisionInput(
    image_b64=image_b64,
    mime_type=mime_type,
    hint_text=self._build_vision_hint(
        context,
        frame=frame,
        total_frames=total_frames,
        story_id=story_id,
    ),
)
evidence, _meta = adapter.extract_evidence(vision_input)

# Output: Evidence Packet
{
  "panel_id": "frame_42",
  "visual_facts": {
    "actions": ["nhân vật đấm vào tường"],
    "scene": "phòng kín, ánh sáng mờ",
    "emotion": "tức giận",
    "objects": ["bàn gỗ", "cửa sổ"],
    "detailed_scene_events": "Nhân vật nam tóc đen..."
  },
  "characters_visible": [
    {
      "id": "char_1",
      "name": "Lâm Phong",
      "appearance": "nam, tóc đen, áo trắng",
      "emotion": "tức giận",
      "confidence": 0.9
    }
  ],
  "text_blocks": [
    {
      "text": "Ta sẽ không bỏ qua ngươi!",
      "type": "dialogue",
      "speaker_hint": "char_1"
    }
  ],
  "hard_flags": {},
  "metadata": {
    "confidence": 0.85,
    "needs_human_review": false
  }
}
```

**Đặc điểm:**
- ✅ Comprehensive - extract cả visual + OCR + emotion
- ✅ Character identification với name
- ✅ Text blocks với speaker hint
- ✅ Context hint từ story bible
- ❌ Heavy - nhiều thông tin có thể không dùng
- ❌ Không có semantic fingerprint cho matching

---

### Stage 2: Context Building

#### Reference App
```javascript
// character-reference.js:114-149
function findClosestKnownName(rawValue, knownNames, options) {
    const compactCandidate = compactForNameCompare(candidate);
    
    for (const knownName of knownNames) {
        const compactKnown = compactForNameCompare(knownName);
        const distance = levenshteinDistance(compactCandidate, compactKnown);
        const maxDistance = compactKnown.length >= 8 ? 2 : 1;
        
        if (distance > maxDistance) continue;
        
        const similarity = 1 - distance / Math.max(compactKnown.length, compactCandidate.length);
        if (similarity < 0.72) continue;
        
        // Track best match
    }
    return bestMatch;
}

// narration-pipeline.js:445-460
function stabilize_known_name(speaker, options) {
    const known = (options?.knownNames || []).map(...).filter(Boolean);
    const cleanSpeaker = repair_text_with_known_names(speaker, known);
    
    if (preferred && GENERIC_SPEAKER_PATTERN.test(cleanSpeaker)) {
        return preferred;  // Dùng tên đã biết thay vì "người này"
    }
    
    return findClosestKnownName(cleanSpeaker, known) || cleanSpeaker;
}
```

**Đặc điểm:**
- ✅ Fuzzy matching với Levenshtein distance
- ✅ Character name stability qua frames
- ✅ Generic name detection và replacement
- ✅ Lightweight - chỉ xử lý names
- ❌ Không có memory system
- ❌ Không có narrative context

---

#### MK Studio
```python
# context_engine.py:515-522
context_packet = self._context_engine.build_packet(
    evidence=evidence,
    frame_index=frame.frame_index,
    total_frames=total_frames,
    story_context=context,
    memory=memory,
)

# Context Packet Structure
{
  "frame_role": "action_peak",  # setup/buildup/action_peak/resolution/transition
  "tempo": "fast",  # slow/medium/fast
  "focus_mode": "action",  # dialogue/action/emotion/exposition
  "main_event": "Lâm Phong tức giận đấm vào tường",
  "evidence_summary": "Visual: tức giận, đấm tường. OCR: 'Ta sẽ không bỏ qua ngươi!'",
  "characters_in_frame": [
    {
      "id": "char_1",
      "name": "Lâm Phong",
      "role": "speaker",
      "emotion": "tức giận"
    }
  ],
  "memory_context": {
    "hard_facts": ["Lâm Phong là đệ tử Thiên Kiếm Tông"],
    "working_memory": ["Vừa bị phản bội bởi sư huynh"],
    "uncertain_hints": ["Có thể đang ở Huyền Thiên Cốc"],
    "style_notes": ["Lâm Phong nói ít, hành động nhiều"]
  },
  "previous_narrations": [
    "Lâm Phong lạnh giọng: Ngươi dám phản bội ta?",
    "Sư huynh cười khẽ: Ta chỉ làm điều đúng đắn."
  ],
  "risk_flags": [],
  "salience_scores": {
    "emotion": 0.9,
    "action": 0.85,
    "dialogue": 0.7
  }
}
```

**Đặc điểm:**
- ✅ Rich context - frame role, tempo, focus mode
- ✅ Memory integration (4 tiers)
- ✅ Salience scoring
- ✅ Previous narrations for continuity
- ❌ Không có fuzzy name matching
- ❌ Phức tạp - nhiều fields có thể không cần

---

### Stage 3: Writer Call

#### Reference App
```javascript
// Prompt rất đơn giản, generic
const WRITER_PROMPT = `Dựa vào ảnh và thông tin, viết câu narration ngắn gọn.
Không quá 32 từ.
Không thêm markdown.`;

// AI output (raw, chưa clean):
"Trong khung hình này, Lâm Phong với vẻ mặt tức giận nói rằng: Lâm Phong sẽ không bỏ qua ngươi!"
```

**Đặc điểm:**
- ✅ Simple prompt - ít token, nhanh
- ✅ Dễ debug - ít moving parts
- ❌ Output quality thấp - cần post-processing nhiều
- ❌ Không có emotional guidance
- ❌ Không có context về previous frames

---

#### MK Studio
```python
# prompts.py:build_frame_writer_prompt()
writer_prompt = f"""
Bạn là writer chuyên nghiệp viết narration cho video kể chuyện từ comic/manhwa.

## CONTEXT PACKET
{json.dumps(context_packet, ensure_ascii=False, indent=2)}

## EVIDENCE PACKET
{json.dumps(evidence_packet, ensure_ascii=False, indent=2)}

## STORY CONTEXT
- Characters: {context['characters']}
- Glossary: {context['glossary']}
- Voice style: {context['voice_style']}
- Previous segment: {context['previous_segment_summary']}

## REQUIREMENTS
1. Frame role: {context_packet['frame_role']} → adjust narration style
2. Tempo: {context_packet['tempo']} → adjust pacing
3. Focus: {context_packet['focus_mode']} → emphasize this aspect
4. TTS-ready: mượt, không meta text, không markdown
5. Length: 8-32 words
6. Emotion: match {evidence_packet['visual_facts']['emotion']}

## OUTPUT
Viết 1 câu narration duy nhất, TTS-ready.
"""

# AI output (better quality):
"Lâm Phong gắt giọng: Ta sẽ không bỏ qua ngươi!"
```

**Đặc điểm:**
- ✅ Rich prompt - nhiều context
- ✅ Explicit requirements - frame role, tempo, focus
- ✅ Emotional guidance
- ✅ Previous segment context
- ❌ Heavy prompt - nhiều tokens
- ❌ Phức tạp - khó debug khi sai

---

### Stage 4: Post-Processing

#### Reference App
```javascript
// narration-pipeline.js:505-529
function apply_final_anti_repeat_guard(text, options) {
    // 1. Dedupe repeated clauses
    const reduced = dedupeRepeatedClauses(text);
    
    // 2. Remove repeated opening
    const withOpeningGuard = remove_repeated_opening(firstSentence, [previousSentence]);
    
    // 3. Collapse repeated phrases
    phraseDeduped = collapseRepeatedTailPhrase(phraseDeduped);
    
    // 4. Clip to maxWords
    const clipped = words.length > maxWords ? words.slice(0, maxWords) : phraseDeduped;
    
    return normalizePunctuation(clipped);
}

// narration-pipeline.js:250-277
function trimQuotedOrTrailingOcrContent(review, cleanOcrText) {
    // Detect overlap và trim
    for (let size = maxOverlap; size >= 5; size -= 1) {
        const reviewSuffix = reviewWords.slice(-size).join(' ');
        const ocrPrefix = ocrWords.slice(0, size).join(' ');
        if (reviewSuffix === ocrPrefix) {
            return reviewWords.slice(0, -size).join(' ');
        }
    }
}

// narration-pipeline.js:278-292
function shouldReduceLeadToMinimal(lead, cleanOcrText) {
    const overlap = tokenOverlap(leadNormalized, ocrNormalized);
    const uniqueLeadTokens = leadTokens.filter((token) => !ocrTokens.has(token));
    
    // Nếu lead overlap >58% với OCR và chỉ có ≤2 unique tokens
    if (overlap >= 0.58 && uniqueLeadTokens.length <= 2) return true;
    
    // Hoặc overlap >45% và lead dài nhưng chỉ có ≤3 unique tokens
    if (overlap >= 0.45 && leadTokens.length >= 5 && uniqueLeadTokens.length <= 3) return true;
    
    return false;
}

// narration-pipeline.js:204-231
function inferMinimalSpeechVerb(options) {
    const emotion = normalizeForCompare(options.emotion);
    const looksQuestion = /[?？]$/.test(coreMessage);
    
    if (options.speechType === 'thought') return 'nghĩ thầm';
    
    if (looksQuestion) {
        if (/tuc|gian|no|phan|gat|quat/.test(emotion)) return 'gằn giọng hỏi';
        if (/lanh|diem|binh than/.test(emotion)) return 'lạnh giọng hỏi';
        return 'khẽ hỏi';
    }
    
    if (/tuc|gian|no|phan|gat|quat/.test(emotion)) return 'gắt giọng nói';
    if (/lanh|diem|binh than/.test(emotion)) return 'lạnh giọng nói';
    if (/kinh ngac|bat ngo|so hai/.test(emotion)) return 'thốt lên';
    if (/cuoi|vui|hung/.test(emotion)) return 'cười nhẹ nói';
    
    return 'nói';
}

// narration-pipeline.js:308-318
function normalize_noise_tokens(text, context) {
    const map = { ...DEFAULT_NOISE_TOKEN_MAP, ...(context?.noiseTokenMap || {}) };
    const lowered = cleanText(text).toLowerCase();
    
    if (map[lowered]) return map[lowered];
    
    return cleanText(text.replace(NOISE_TOKEN_PATTERN, ' '));
}
```

**Pipeline:**
1. ✅ Noise token normalization: "haha" → "cười lớn"
2. ✅ OCR compression: detect overlap và trim
3. ✅ Speech verb inference: emotion → verb
4. ✅ Character name fuzzy matching
5. ✅ Anti-repetition guards (3 layers):
   - Opening phrase deduplication
   - Clause deduplication
   - Phrase deduplication
6. ✅ Word count enforcement

**Kết quả:**
```
Input:  "Trong khung hình này, Lâm Phong với vẻ mặt tức giận nói rằng: Lâm Phong sẽ không bỏ qua ngươi!"
Output: "Lâm Phong gắt giọng: Ta sẽ không bỏ qua ngươi!"
```

---

#### MK Studio
```python
# final_check.py:554-599
final_check = self._final_checker.check(
    text_tts=text,
    context_packet=context_packet_dict,
    recent_narrations=memory.recent_narrations,
    opener_history=memory.opener_history,
)

# Final Check validation
{
  "valid": false,
  "repairable": true,
  "issues": [
    {
      "type": "meta_text",
      "severity": "high",
      "problem": "Contains 'Trong khung hình này'",
      "fix_instruction": "Remove meta text"
    },
    {
      "type": "duplicate_speaker",
      "severity": "medium",
      "problem": "Speaker name appears twice",
      "fix_instruction": "Use pronoun in quote"
    }
  ]
}

# Repair call
if not final_check.valid and final_check.repairable:
    repair_prompt = build_frame_repair_prompt(
        context,
        context_packet=context_packet_dict,
        evidence_packet=evidence_dict,
        draft_text=text,
        final_check=final_check.to_dict(),
    )
    repaired = adapter.generate_script([repair_input], repair_prompt)
```

**Pipeline:**
1. ✅ Final check validation
2. ✅ Repair call nếu có issues
3. ❌ Không có noise token normalization
4. ❌ Không có OCR compression
5. ❌ Không có speech verb inference
6. ❌ Không có fuzzy name matching
7. ❌ Không có anti-repetition guards

**Kết quả:**
```
Input:  "Trong khung hình này, Lâm Phong với vẻ mặt tức giận nói rằng: Lâm Phong sẽ không bỏ qua ngươi!"
Repair: "Lâm Phong nói: Ta sẽ không bỏ qua ngươi!"
```

**Vấn đề:**
- ❌ Vẫn còn "nói" generic, không có "gắt giọng"
- ❌ Không detect được duplicate speaker name trong quote
- ❌ Phụ thuộc AI repair - không deterministic

---

## 📈 Điểm Mạnh / Yếu

### Reference App

**Điểm Mạnh:**
1. ✅ **Deterministic** - 90% logic là code, output predictable
2. ✅ **Fast** - simple prompt, lightweight vision
3. ✅ **Robust** - post-processing catch mọi edge cases
4. ✅ **Debuggable** - dễ trace lỗi, dễ fix
5. ✅ **Cost-effective** - ít tokens, ít AI calls

**Điểm Yếu:**
1. ❌ **Không có context engine** - không biết frame role, tempo
2. ❌ **Không có memory system** - không track story facts
3. ❌ **Không có RAG** - không retrieve past knowledge
4. ❌ **Không có narrative energy** - không track tension curve
5. ❌ **Generic writer prompt** - AI không có guidance

---

### MK Studio

**Điểm Mạnh:**
1. ✅ **Rich context** - frame role, tempo, focus mode
2. ✅ **Memory system** - 4 tiers (Hard/Working/Uncertain/Style)
3. ✅ **Story bible integration** - characters, glossary, voice style
4. ✅ **Salience scoring** - prioritize important info
5. ✅ **Narrative energy** - track tension curve (planned)

**Điểm Yếu:**
1. ❌ **Non-deterministic** - phụ thuộc AI repair
2. ❌ **Slow** - heavy prompt, nhiều AI calls
3. ❌ **Fragile** - AI có thể fail, repair không đảm bảo
4. ❌ **Hard to debug** - nhiều moving parts
5. ❌ **Expensive** - nhiều tokens, nhiều AI calls
6. ❌ **Thiếu post-processing** - không có noise normalization, OCR compression, speech verb inference, fuzzy matching, anti-repetition guards

---

## 🎯 Gap Analysis

### Gaps Trong MK Studio

#### Gap 1: Post-Processing Layer
**Thiếu:**
- Noise token normalization
- OCR compression logic
- Speech verb inference
- Character name fuzzy matching
- Anti-repetition guards (3 layers)

**Impact:** Output quality không ổn định, phụ thuộc AI repair

---

#### Gap 2: Deterministic Quality Control
**Thiếu:**
- Code-based quality gates
- Overlap detection
- Token deduplication
- Word count enforcement

**Impact:** Không đảm bảo output luôn pass quality bar

---

#### Gap 3: Character Name Stability
**Thiếu:**
- Fuzzy matching với Levenshtein distance
- Generic name detection
- Name memory across frames

**Impact:** Character names không consistent

---

#### Gap 4: Speech Verb Variety
**Thiếu:**
- Emotion → verb mapping
- Question detection → verb adjustment
- Verb variety enforcement

**Impact:** Output monotonous, lặp "nói" nhiều lần

---

## 🚀 Đề Xuất Nâng Cấp

### Approach 1: "Hybrid Best of Both Worlds"

**Ý tưởng:** Giữ Context Engine của MK Studio + thêm Post-Processing của Reference App

```
Input Image
    ↓
Vision Call (evidence extraction) [MK Studio]
    ↓
Context Engine (NCE) [MK Studio]
    ├─ Frame Role Classification
    ├─ Tempo Detection
    ├─ Memory Integration
    ├─ Salience Scoring
    └─ Context Packet Building
    ↓
Writer Call (rich prompt) [MK Studio]
    ↓
Post-Processing Pipeline [Reference App]
    ├─ Noise Token Normalization
    ├─ OCR Compression
    ├─ Speech Verb Inference
    ├─ Character Name Fuzzy Matching
    ├─ Anti-Repetition Guards
    └─ Final Composition
    ↓
Final Check (validation) [MK Studio]
    ↓
Repair Call (if needed) [MK Studio]
    ↓
TTS-Ready Text
```

**Ưu điểm:**
- ✅ Giữ được rich context của MK Studio
- ✅ Thêm deterministic quality control
- ✅ Best of both worlds

**Nhược điểm:**
- ⚠️ Phức tạp - nhiều layers
- ⚠️ Cần maintain 2 codebases

---

### Approach 2: "Post-Processing First"

**Ý tưởng:** Đơn giản hóa Context Engine, tăng cường Post-Processing

```
Input Image
    ↓
Vision Call (lightweight) [Reference App style]
    ↓
Simple Context Building
    ├─ Character fuzzy matching
    ├─ Previous texts (3 frames)
    └─ Basic story context
    ↓
Writer Call (simple prompt)
    ↓
Heavy Post-Processing Pipeline
    ├─ Noise Token Normalization
    ├─ OCR Compression
    ├─ Speech Verb Inference
    ├─ Character Name Stabilization
    ├─ Anti-Repetition Guards (3 layers)
    ├─ Emotion-based verb selection
    └─ Final Composition
    ↓
TTS-Ready Text
```

**Ưu điểm:**
- ✅ Deterministic - 90% code
- ✅ Fast - simple prompt
- ✅ Robust - post-processing catch all
- ✅ Debuggable

**Nhược điểm:**
- ❌ Mất rich context của NCE
- ❌ Mất memory system
- ❌ Mất narrative energy

---

### Approach 3: "Smart Prompt + Minimal Post-Processing"

**Ý tưởng:** Cải thiện Writer Prompt để AI tự sinh text chất lượng, chỉ cần minimal post-processing

```
Input Image
    ↓
Vision Call (evidence extraction)
    ↓
Context Engine (NCE)
    ↓
Enhanced Writer Prompt
    ├─ Explicit TTS requirements
    ├─ Speech verb examples
    ├─ Anti-repetition instructions
    ├─ OCR compression guidance
    └─ Emotional verb mapping
    ↓
Writer Call
    ↓
Minimal Post-Processing
    ├─ Character name fuzzy matching
    ├─ Word count enforcement
    └─ Basic validation
    ↓
Final Check
    ↓
Repair (if needed)
    ↓
TTS-Ready Text
```

**Ưu điểm:**
- ✅ Giữ được rich context
- ✅ Ít code maintenance
- ✅ Leverage AI capabilities

**Nhược điểm:**
- ❌ Non-deterministic
- ❌ Phụ thuộc AI quality
- ❌ Expensive (nhiều tokens)

---

## 🤔 Recommendation: Dùng Agents Để Đánh Giá

Để có góc nhìn khách quan hơn, tôi sẽ:

1. **Spawn Architecture Agent** - đánh giá từ góc độ kiến trúc
2. **Spawn Code Review Agent** - đánh giá code quality
3. **Spawn Codex** - deep analysis và đề xuất implementation

Bạn muốn tôi tiếp tục với approach nào?
