# Antigravity Narration Pipeline — Port từ app cũ (nn1) sang MK Studio

**Date:** 2026-05-25
**Status:** Draft
**Reference App:** `C:\Users\MaiThanhChu\Downloads\nn1` (CHICH 1)
**Phân tích trực tiếp từ:** `dist-electron/main.cjs` dòng 7792-7841 (`buildPromptPrefix`), `narration-pipeline.js`

---

## LƯU Ý QUAN TRỌNG: Logic thực tế của app cũ

**KHÔNG PHẢI 3 lần gọi AI riêng biệt (V→S→W).**

App cũ thực tế **1 lần gọi AI duy nhất / frame**, với 1 prompt GỘP TẤT CẢ:

```
[OPTIMIZED_VISION_PROMPT]

[VIETNAMESE OUTPUT LOCK]

[CHARACTER CROP LOCK]

[VISUAL NAME TAG LOCK]

[STORY MEMORY + REFERENCE STUDIO LOCK]  ← 15 rules, QUAN TRỌNG NHẤT

[REVIEW ANTI-REPEAT LOCK]

[OPTIMIZED_SUMMARY_PROMPT]

[NARRATION SYSTEM PROMPT]  ← chỉ khi promptExtrasEnabled=true
[FEW-SHOT EXAMPLES]        ← chỉ khi promptExtrasEnabled=true

Context truyện hiện tại:
[JSON.stringify(compactMemory)]

Character Reference Notes đang lưu:
[referenceSummaries]
```

---

## So sánh: Hiện tại (MK Studio) vs App cũ (CHICH 1)

| Yếu tố | MK Studio (hiện tại - kém) | CHICH 1 (app cũ - tốt) |
|---|---|---|
| **Số lần gọi AI/frame** | 2 lần (Pool_S + Pool_W) | **1 lần duy nhất** |
| **LOCK rules** | ❌ Không có | ✅ **5 lớp LOCK** |
| **Few-shot examples** | ❌ Không có | ✅ 6 ví dụ (khi bật) |
| **Core output** | ❌ Không có `core_message_vi` | ✅ `core_message_vi` + `continuity` |
| **Story Memory context** | Ít | ✅ Rất đầy đủ |
| **Manual Identity Corrections** | Có nhưng khác | ✅ Lớp khóa tuyệt đối A→B |
| **Post-processing** | Chỉ check opener/connector | ✅ 6 hàm trong `narration-pipeline.js` |

---

## 5 Lớp LOCK (QUAN TRỌNG NHẤT - Thiết kế của tôi BỎ QUA)

Từ `main.cjs` dòng 7795-7833:

### 1. VIETNAMESE OUTPUT LOCK (dòng 7795-7800)
```
- Tat ca field hien thi cho nguoi dung phai la TIENG VIET CO DAU 100%.
- Neu anh co chu Trung/Han/Nhat/Han tu, hay DOC NGHIA va DICH sang tieng Viet tu nhien.
- Khong tra ve ky tu Han/CJK trong reviewParagraph, summary, segments.text, speaker, target...
- Ten nhan vat neu chua co ten Viet/Latin chac chan thi de name rong va dung fallback_label.
```

### 2. CHARACTER CROP LOCK (dòng 7802-7805)
```
- crop_bbox phai bam dung 1 nhan vat duy nhat, uu tien mat + toc + vai/nguc tren.
- Khong lay bong thoai, khong lay tay/chan rieng, khong gom nhan vat ben canh.
- Neu bbox dang la toan than, hay thu hep ve dau-den-nguc tren.
```

### 3. VISUAL NAME TAG LOCK (dòng 7807-7811)
```
- Neu panel co bang ten, the ten doc, khung gioi thieu nhan vat, o chu dung/nam sat nhan vat...
  → coi do la bang chung dat ten uu tien cao nhat.
- Neu bang ten la chu Han/CJK ma doc duoc, hay doi sang Han-Viet/tieng Viet.
- Nhieu bang ten → map tung ten vao dung nguoi gan nhat.
- Ke ca khi chua noi chuyen, van giu nguoi do trong character_notes.
```

### 4. STORY MEMORY + REFERENCE STUDIO LOCK (dòng 7813-7827)
**QUAN TRỌNG NHẤT - 15 rules:**

| # | Rule |
|---|---|
| 1 | Manual/locked reference trong Reference Studio là **nguồn đúng cao nhất**. Không được đổi tên/character_id đã khóa. |
| 2 | Nếu Reference Studio đã sửa role/confidence → giữ nguyên, xem confidence là HIGH. |
| 3 | Ảnh crop thủ công trong Gallery Reference là **mẫu xác nhận của user**, ưu tiên hơn sample auto. |
| 4 | Sang chapter mới → **phải đọc previous_chapter_memory trước**, giữ đúng nhân vật, quan hệ, mạch truyện. |
| 5 | Nếu chapter hiện tại có nhân vật giống reference đã sửa tay → **gán vào đúng character_id cũ**, không tạo mới. |
| 6 | `story_rag_context` là bộ nhớ xuyên suốt: ưu tiên `identityAnchors`, `recentPages`, `previousChapter`. |
| 7 | `retrievedPages` trong story_rag_context là database RAG đã lưu → dùng để giữ mạch truyện xuyên suốt. |
| 8 | Các cụm mô tả ngoại hình như "gã mắt đỏ tóc bùi" **không phải tên thật** → đối chiếu crop/reference/mạch trước khi tạo nhân vật mới. |
| 9 | `manual_identity_corrections` là sửa tay của user: **nếu đã đổi A → B, BẮT BUỘC dùng B**. |
| 10 | Khi manual_identity_corrections mâu thuẫn với suy đoán visual → **sửa tay của user THẮNG TUYỆT ĐỐI**. |
| 11 | Chỉ dùng visual để mô tả hành động/cảm xúc, **KHÔNG dùng để đổi tên**. |
| 12 | INTRODUCED NAME TAG HARD LOCK: nếu đọc được tên từ bảng giới thiệu trong panel → tên đó **PHẢI** xuất hiện trong character_notes, memoryHints, reviewParagraph, segments. |
| 13 | **Không được biến tên đã có trong chapter trước/reference thành tên mới** nếu không có bảng tên rõ ngay trên panel. |
| 14 | Nếu không chắc tên → **để name rỗng và dùng fallback_label**. |
| 15 | Khi thấy cụm kiểu "Tổng chủ/Trưởng lão/Chủ <Tên Đầy Đủ>" → **lấy phần <Tên Đầy Đủ> làm tên nhân vật**, không rút gọn thành chức danh. |

### 5. REVIEW ANTI-REPEAT LOCK (dòng 7828-7832)
```
- Khong mo dau reviewParagraph bang chuoi ten lien tuc nhu "A A", "A B C" neu khong co dong tu/noi dung ro.
- Khong lap lai cung mot tu/cum tu lien tiep, vi du "Kiem Kiem", "Tieu Huyen Tieu Huyen", "Tinh Tinh".
- Neu OCR da ro y chinh, opener chi ngan 3-8 tu ve hanh dong/cam xuc/cach noi, roi dua text da dich mot lan duy nhat.
- KHONG PARAPHRASE LAI TEXT OCR THEM LAN NUA.
- Khong copy noi dung review/context cu sang reviewParagraph hien tai.
```

---

## Logic chuẩn của app cũ (từ code thật)

### Flow mỗi frame:

```
1. buildSlimStoryMemory(memory, currentPageIndex, chapterId)
   ├── main_character
   ├── known_characters / top_characters
   ├── previous_panel (pageIndex + summary)
   ├── previous_scene
   ├── recent_panel_summaries (limit = recentPageLimit)
   ├── recent_scene_timeline
   ├── current_chapter_memory
   ├── previous_chapter_memory
   ├── story_rag_context:
   │   ├── retrievedPages (từ RAG retrieval)
   │   ├── recentPages
   │   └── identityAnchors (từ Character Reference Notes)
   ├── manual_identity_corrections
   ├── character_identity_profiles
   ├── character_reference_notes
   ├── alias_map
   ├── reference_studio_lock (4 boolean rules)
   ├── naming_guardrails (5 boolean rules)
   └── continuity_guardrails (3 boolean rules)

2. buildPromptPrefix(options)
   ├── visionPrompt (OPTIMIZED_VISION_PROMPT)
   ├── VIETNAMESE OUTPUT LOCK
   ├── CHARACTER CROP LOCK
   ├── VISUAL NAME TAG LOCK
   ├── STORY MEMORY + REFERENCE STUDIO LOCK (15 rules)
   ├── REVIEW ANTI-REPEAT LOCK
   ├── summaryPrompt (OPTIMIZED_SUMMARY_PROMPT)
   ├── [narrationsSystemPrompt] (nếu promptExtrasEnabled)
   ├── [fewShotExamples] (nếu promptExtrasEnabled)
   ├── "Context truyện hiện tại:" + JSON.stringify(compactMemory)
   └── "Character Reference Notes đang lưu:" + referenceSummaries

3. Gửi 1 request duy nhất đến AI:
   ├── Prompt: kết quả buildPromptPrefix()
   ├── Attachments:
   │   ├── ảnh frame hiện tại
   │   ├── ảnh context trước đó (nếu batch)
   │   └── reference images (nếu có)
   ├── response_format: json_object
   └── model: visionModel

4. Parse JSON response
   ├── speaker
   ├── speech_type: quote | thought | reaction | silence
   ├── emotion
   ├── continuity_type: none | direct_reaction | speaker_switch | focus_switch | consequence | atmosphere_shift | thought_followup
   ├── continuity_line
   ├── core_message_vi  ← LÕI NGHĨA
   ├── tone_hint
   ├── carry_name_next
   ├── character_notes[] (character_id, name, fallback_label, role, appearance, crop_bbox...)
   └── memoryHints (mainCharacterName, carryNameNext, namedCharacters[])

5. Post-processing với narration-pipeline.js:
   ├── normalize_ocr_text() - sửa lỗi OCR, noise tokens
   ├── remove_repeated_opening() - bỏ mở đầu lặp
   ├── compress_review_lead_against_ocr() - rút gọn prefix nếu trùng OCR
   ├── apply_final_anti_repeat_guard() - dedupe clauses, maxWords=32
   ├── enforce_name_memory() - ép tên từ manual corrections
   └── render_summary_to_narration() - build câu cuối cùng
```

### Prompt flags:

| Flag | Mặc định | Vai trò |
|---|---|---|
| `promptExtrasEnabled` | `false` | Khi bật → thêm `ANTIGRAVITY_NARRATION_SYSTEM_PROMPT` + `ANTIGRAVITY_FEW_SHOT_EXAMPLES` |

---

## Output JSON chuẩn (từ OPTIMIZED_SUMMARY_PROMPT)

```json
{
  "speaker": "",
  "speech_type": "quote | thought | reaction | silence",
  "emotion": "",
  "continuity_type": "none | direct_reaction | speaker_switch | focus_switch | consequence | atmosphere_shift | thought_followup",
  "continuity_line": "",
  "core_message_vi": "",
  "tone_hint": "",
  "carry_name_next": ""
}
```

**QUAN TRỌNG:**
- `core_message_vi`: tối đa **18 từ**, chỉ **1 ý**
- `continuity_line`: không được paraphrase lại `core_message_vi`
- `speech_type=thought` → dùng "nghĩ thầm:" thay vì "nói:"

---

## Post-processing Logic (narration-pipeline.js)

Các hàm **PHẢI** port 100%:

| Hàm | Dòng | Mô tả |
|---|---|---|
| `normalize_ocr_text()` | 319-328 | Sửa lỗi OCR, noise tokens, dedupe |
| `similarity_score()` | 341-350 | Tính similarity: tokenOverlap×0.72 + charSim×0.28 |
| `remove_duplicate_segments()` | 364-374 | Dedupe với threshold=0.86 |
| `classify_ocr_type()` | 386-404 | Phân loại: dialogue/thought/reaction/silence/sound_effect/noise |
| `detect_opening_phrase()` | 421-427 | Lấy phần đầu trước dấu phẩy |
| `remove_repeated_opening()` | 428-443 | Nếu mở đầu lặp với 3 câu trước → bỏ phần mở đầu |
| `inferMinimalSpeechVerb()` | 204-231 | Chọn động từ nói dựa trên emotion/toneHint: "khẽ hỏi", "lạnh giọng nói", "gắt giọng quát"... |
| `buildMinimalSpeechLead()` | 232-249 | Build prefix: `[continuity] [speaker] [verb]:` |
| `compress_review_lead_against_ocr()` | 293-307 | Nếu prefix trùng nhiều với OCR → giảm về `buildMinimalSpeechLead()` |
| `shouldReduceLeadToMinimal()` | 278-291 | Decision: overlap>=0.58 && uniqueTokens<=2 → reduce |
| `trimQuotedOrTrailingOcrContent()` | 250-277 | Trim phần trùng với OCR text |
| `render_summary_to_narration()` | 469-503 | Build câu cuối cùng từ summary object |
| `apply_final_anti_repeat_guard()` | 505-529 | Final guard: dedupe clauses, phrase dedup (3 lần), collapse tail, maxWords=32 |
| `collapseRepeatedTailPhrase()` | 162-173 | Nếu 2 nửa cuối giống nhau → cắt 1 nửa |
| `dedupeRepeatedClauses()` | 406-419 | Dedupe các clause phân cách bởi dấu phẩy/chấm phẩy |
| `enforce_name_memory()` | 541-593 | Ép tên từ manual corrections, speakerId/targetId lock |
| `stabilize_known_name()` | 445-460 | Ổn định tên nhân vật dựa trên knownNames |
| `repair_text_with_known_names()` | 150-161 | Sửa lỗi OCR tên nhân vật bằng Levenshtein distance |
| `findClosestKnownName()` | 114-149 | Tìm tên gần nhất: Levenshtein ≤ (1 hoặc 2), similarity ≥ 0.72 |
| `normalize_noise_tokens()` | 308-317 | Map noise tokens: hihi→cười khẽ, haha→cười lớn, hộc→thở dốc... |

### Noise Token Map (mặc định):
```javascript
{
  'khụ khụ': 'ho sặc',
  'hộc hộc': 'thở dốc',
  hộc: 'thở dốc',
  haha: 'cười lớn',
  'ha ha': 'cười lớn',
  hihi: 'cười khẽ',
  'hi hi': 'cười khẽ',
  hehe: 'cười khẽ',
  'he he': 'cười khẽ',
}
```

### Allowed Continuity Phrases (từ ANTIGRAVITY_PROMPT_PRESET):
```javascript
[
  'Vừa nghe tới đây,',
  'Sau lời ấy,',
  'Còn ở phía bên kia,',
  'Trái ngược hẳn với đối thủ,',
  'Lúc bầu không khí vừa chùng xuống,',
  'Căng thẳng chưa kịp tan,',
  'Giữa lúc mọi ánh mắt còn dồn lại,',
  'Trong khi hắn còn do dự,',
  'Đúng lúc ấy,',
  'Lúc này,',
  'Sau cơn đau ấy,',
  'Trái với vẻ im ắng ban nãy,',
]
```

---

## Migration Plan (Sửa lại cho chính xác)

### Giai đoạn 1: Port prompt templates + LOCK rules (QUAN TRỌNG)

- [ ] Tạo `app_backend/antigravity/`
- [ ] Port `OPTIMIZED_VISION_PROMPT` → `prompts.py`
- [ ] Port `OPTIMIZED_SUMMARY_PROMPT` → `prompts.py`
- [ ] Port `ANTIGRAVITY_NARRATION_SYSTEM_PROMPT` → `prompts.py`
- [ ] Port `ANTIGRAVITY_FEW_SHOT_EXAMPLES` → `prompts.py`
- [ ] Port **5 lớp LOCK rules** (VIETNAMESE OUTPUT, CHARACTER CROP, VISUAL NAME TAG, STORY MEMORY, REVIEW ANTI-REPEAT) → `locks.py`

### Giai đoạn 2: Port buildSlimStoryMemory

- [ ] Port `buildSlimStoryMemory()` → `story_memory.py`
- [ ] Port tất cả fields:
  - `main_character`, `known_characters`
  - `previous_panel`, `previous_scene`
  - `recent_panel_summaries`, `recent_scene_timeline`
  - `current_chapter_memory`, `previous_chapter_memory`
  - `story_rag_context.retrievedPages`
  - `story_rag_context.identityAnchors`
  - `manual_identity_corrections`
  - `character_reference_notes`
  - `alias_map`
  - `reference_studio_lock` (4 booleans)
  - `naming_guardrails` (5 booleans)
  - `continuity_guardrails` (3 booleans)

### Giai đoạn 3: Port buildPromptPrefix

- [ ] Port `buildPromptPrefix()` → `prompt_builder.py`
- [ ] Correct order:
  1. `visionPrompt`
  2. `VIETNAMESE OUTPUT LOCK`
  3. `CHARACTER CROP LOCK`
  4. `VISUAL NAME TAG LOCK`
  5. `STORY MEMORY + REFERENCE STUDIO LOCK` (15 rules)
  6. `REVIEW ANTI-REPEAT LOCK`
  7. `summaryPrompt`
  8. `[narrationSystemPrompt]` (nếu promptExtrasEnabled)
  9. `[fewShotExamples]` (nếu promptExtrasEnabled)
  10. `JSON.stringify(compactMemory)`
  11. `referenceSummaries`

### Giai đoạn 4: Port post-processing (narration-pipeline.js)

- [ ] Port `normalize_ocr_text()` → `text_normalization.py`
- [ ] Port `similarity_score()` → `text_normalization.py`
- [ ] Port `remove_duplicate_segments()` → `text_normalization.py`
- [ ] Port `classify_ocr_type()` → `text_normalization.py`
- [ ] Port `remove_repeated_opening()` → `anti_repeat.py`
- [ ] Port `inferMinimalSpeechVerb()` → `speech_verbs.py`
- [ ] Port `buildMinimalSpeechLead()` → `speech_verbs.py`
- [ ] Port `compress_review_lead_against_ocr()` → `anti_repeat.py`
- [ ] Port `render_summary_to_narration()` → `narration_renderer.py`
- [ ] Port `apply_final_anti_repeat_guard()` → `anti_repeat.py`
- [ ] Port `enforce_name_memory()` → `name_enforcement.py`
- [ ] Port `stabilize_known_name()` → `name_enforcement.py`
- [ ] Port `repair_text_with_known_names()` → `name_enforcement.py`
- [ ] Port `findClosestKnownName()` → `name_enforcement.py`
- [ ] Port `normalize_noise_tokens()` → `text_normalization.py`

### Giai đoạn 5: Tạo service mới

- [ ] Tạo `AntigravityPipelineService` → `service.py`
- [ ] Flow mỗi frame:
  1. `buildSlimStoryMemory()`
  2. `buildPromptPrefix()`
  3. Gọi AI **1 lần** (Copilot.chat_completion)
  4. Parse JSON response
  5. Post-processing chain
  6. Lưu vào project
  7. Emit SSE event

### Giai đoạn 6: Wire & Test

- [ ] Update `service_container.py`
- [ ] Test với 1 project
- [ ] So sánh output với app cũ

---

## Files Changed

### Thêm mới:

```
app_backend/antigravity/
  ├── __init__.py
  ├── prompts.py              # OPTIMIZED_VISION, OPTIMIZED_SUMMARY, NARRATION_SYSTEM, FEW-SHOT
  ├── locks.py                 # 5 lớp LOCK rules (VIETNAMESE OUTPUT, CHARACTER CROP, VISUAL NAME TAG, STORY MEMORY, REVIEW ANTI-REPEAT)
  ├── story_memory.py          # buildSlimStoryMemory() - tất cả fields
  ├── prompt_builder.py        # buildPromptPrefix() - đúng order
  ├── text_normalization.py    # normalize_ocr_text(), similarity_score(), remove_duplicate_segments(), classify_ocr_type(), normalize_noise_tokens()
  ├── speech_verbs.py          # inferMinimalSpeechVerb(), buildMinimalSpeechLead()
  ├── anti_repeat.py           # remove_repeated_opening(), compress_review_lead_against_ocr(), apply_final_anti_repeat_guard()
  ├── name_enforcement.py      # enforce_name_memory(), stabilize_known_name(), repair_text_with_known_names(), findClosestKnownName()
  ├── narration_renderer.py    # render_summary_to_narration()
  └── service.py               # AntigravityPipelineService (1 lần gọi AI/frame)
```

### Thay đổi:

| File | Thay đổi |
|---|---|
| `app_backend/services/service_container.py` | Wire `AntigravityPipelineService` |

### Xóa (sau khi test xong):

| File | Lý do |
|---|---|
| `app_backend/streaming_pipeline/pools/vision.py` | Logic cũ - 3 workers riêng |
| `app_backend/streaming_pipeline/pools/summary.py` | Logic cũ - không tạo core_message_vi |
| `app_backend/streaming_pipeline/pools/writer.py` | Logic cũ - không few-shot, không LOCK rules |
| `app_backend/streaming_pipeline/service.py` | Logic cũ - 3 pipeline riêng |

---

## Acceptance Criteria (Chính xác 100% app cũ)

1. **Số lần gọi AI:**
   - [ ] 1 lần gọi AI duy nhất mỗi frame (không phải 2 hay 3)

2. **Prompt structure:**
   - [ ] Đúng order: vision → 5 LOCKs → summary → [narrationSystem → fewShot] → compactMemory JSON → referenceSummaries
   - [ ] `VIETNAMESE OUTPUT LOCK` đầy đủ
   - [ ] `CHARACTER CROP LOCK` đầy đủ
   - [ ] `VISUAL NAME TAG LOCK` đầy đủ
   - [ ] `STORY MEMORY + REFERENCE STUDIO LOCK` đủ 15 rules
   - [ ] `REVIEW ANTI-REPEAT LOCK` đầy đủ

3. **Story Memory fields:**
   - [ ] `main_character`, `known_characters`
   - [ ] `previous_panel`, `previous_scene`
   - [ ] `recent_panel_summaries`, `recent_scene_timeline`
   - [ ] `current_chapter_memory`, `previous_chapter_memory`
   - [ ] `story_rag_context.retrievedPages`
   - [ ] `story_rag_context.identityAnchors`
   - [ ] `manual_identity_corrections`
   - [ ] `character_reference_notes`
   - [ ] `alias_map`
   - [ ] `reference_studio_lock` (4 booleans)
   - [ ] `naming_guardrails` (5 booleans)
   - [ ] `continuity_guardrails` (3 booleans)

4. **Post-processing (tất cả 15 hàm):**
   - [ ] `normalize_ocr_text()`
   - [ ] `similarity_score()` (tokenOverlap×0.72 + charSim×0.28)
   - [ ] `remove_duplicate_segments()` (threshold=0.86)
   - [ ] `classify_ocr_type()`
   - [ ] `remove_repeated_opening()` (window=3)
   - [ ] `inferMinimalSpeechVerb()`
   - [ ] `buildMinimalSpeechLead()`
   - [ ] `compress_review_lead_against_ocr()`
   - [ ] `shouldReduceLeadToMinimal()` (overlap>=0.58 && uniqueTokens<=2)
   - [ ] `trimQuotedOrTrailingOcrContent()`
   - [ ] `render_summary_to_narration()`
   - [ ] `apply_final_anti_repeat_guard()` (maxWords=32)
   - [ ] `enforce_name_memory()`
   - [ ] `stabilize_known_name()`
   - [ ] `repair_text_with_known_names()`
   - [ ] `findClosestKnownName()` (Levenshtein ≤ 2, similarity ≥ 0.72)
   - [ ] `normalize_noise_tokens()` (map đầy đủ)
   - [ ] `collapseRepeatedTailPhrase()`
   - [ ] `dedupeRepeatedClauses()`

5. **Output:**
   - [ ] Có `core_message_vi`
   - [ ] Có `continuity_type` + `continuity_line`
   - [ ] Có `speech_type` (quote/thought/reaction/silence)
   - [ ] Narration dưới 32 từ
   - [ ] Không có CJK characters
   - [ ] Manual corrections A→B được áp dụng

6. **Constants từ app cũ:**
   - [ ] `NOISE_TOKEN_MAP` đầy đủ
   - [ ] `ALLOWED_CONTINUITY_PHRASES` đầy đủ
   - [ ] `MAX_WORDS = 32`
   - [ ] `SIMILARITY_THRESHOLD = 0.86`
   - [ ] `LEVENSHTEIN_SIMILARITY_THRESHOLD = 0.72`
   - [ ] `MAX_SAME_OPENING_WINDOW = 3`

---

## Reference: Code positions trong app cũ

| Logic | File | Dòng |
|---|---|---|
| `buildSlimStoryMemory()` | `main.cjs` | 6034-6213 |
| `OPTIMIZED_VISION_PROMPT` | `main.cjs` | 6214-6248 |
| `OPTIMIZED_SUMMARY_PROMPT` | `main.cjs` | 6249-6284 |
| `ANTIGRAVITY_NARRATION_SYSTEM_PROMPT` | `main.cjs` | 6347-6384 |
| `ANTIGRAVITY_FEW_SHOT_EXAMPLES` | `main.cjs` | 6385-6456 |
| `ANTIGRAVITY_PROMPT_PRESET` | `main.cjs` | 6457-6519 |
| `buildPromptPrefix()` | `main.cjs` | 7792-7841 |
| `requestStructuredVision()` | `main.cjs` | 8046-8254 |
| Toàn bộ post-processing | `narration-pipeline.js` | 1-594 |
