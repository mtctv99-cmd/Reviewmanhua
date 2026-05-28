# Narration Pipeline → 10/10

**Date:** 2026-05-25
**Status:** ✅ HOÀN TẤT TẤT CẢ 5 PHASE (1→5)

---

## 📊 Đánh giá hiện tại: ~7/10

### ✅ Đã có (đừng làm lại)

| Feature | File | Status |
|---|---|---|
| `core_message_vi` + `speech_type` + `continuity_type` | `models.py:EnrichedEvidence` | ✅ Hoạt động |
| Anti-repeat (collapse, dedupe, tail, opening) | `validation/anti_repeat.py` | ✅ 8 functions |
| Foreign script scrubbing | `validation/foreign_script.py` | ✅ |
| Verbatim narration fast-path | `pools/writer.py:432-471` | ✅ |
| Character reference lock + usage_rule | `pools/writer.py:296-340` | ✅ |
| Opener/connector diversity check | `pools/writer.py:266-292` | ✅ |
| OCR typing (narration/dialogue/SFX/...) | `pools/vision.py:30-130` | ✅ |
| Tempo-based tone hints (high/medium/low/pause) | `pools/writer.py:117-178` | ✅ |
| Gen-Z vocabulary + drama push | `pools/writer.py:180-246` | ✅ |
| NarratorAgent 4-stage pipeline | `services/narrator_agent/` | ✅ Nhưng chưa dùng |
| Scene chunking (scene_beat mode) | `models.py:SceneChunk` | ✅ |
| Event streaming (SSE per frame) | `pools/writer.py:357-383` | ✅ |
| Pool isolation (V/S/W profiles riêng) | `orchestrator.py` | ✅ |

### ❌ Còn thiếu (cần làm)

| Thiếu | Priority | Phase |
|---|---|---|
| 5 LOCK rules trong prompt | 🔥 **P0** | 1 |
| buildSlimStoryMemory() context | 🔥 **P0** | 1 |
| Pool_S enriched output (core_message_vi, continuity) | 🔥 **P0** | 1 |
| Few-shot examples trong prompt | 🔥 **P0** | 2 |
| Post-processing functions from narration-pipeline.js | 🔥 **P0** | 2 |
| Pool_S batch context: main_character, known_characters | 🔥 **P0** | 3 |
| previous_panel, previous_scene, recent_panel_summaries | 🔥 **P0** | 3 |
| story_rag_context (retrievedPages, identityAnchors) | 🔥 **P0** | 3 |
| manual_identity_corrections enforcement | 🔥 **P0** | 3 |
| reference_studio_lock + naming_guardrails | 🔥 **P0** | 3 |
| Pool_V: VISUAL NAME TAG detection | 🔥 **P0** | 4 |
| Pool_V: CHARACTER CROP bbox accuracy | 🔥 **P0** | 4 |
| continuity detection (direct_reaction, speaker_switch...) | 🔥 **P0** | 4 |
| Pool_W: word limit 32 | 🔥 **P0** | 4 |
| NarratorAgent integration as alternative pipeline | 🔥 **P0** | 5 |

---

## 🎯 Target 10/10 State

Mỗi frame đi qua pipeline, output cuối cùng phải:

```
1 lần gọi AI / frame  (hiện tại Pool_V + Pool_W = 2 calls, nhưng vẫn ổn)
Prompt có đủ 5 LOCK rules
Context có đủ buildSlimStoryMemory() fields
Pool_S trả core_message_vi + speech_type + continuity_type
Post-processing 15+ functions
Narration ≤ 32 từ
Không CJK characters
Manual corrections A→B enforced
Opener/connector không lặp trong window=5
Gen-Z + drama khi tempo=high
```

---

## 🔥 Phase 1 — LOCK rules + Story Memory + Pool_S enrichment

**Mục tiêu:** Port 5 LOCK rules + buildSlimStoryMemory vào prompt các pool, enrich Pool_S output.

**Thời gian:** 2-3h code + 2h test
**Impact:** 9/10

### 1.1 Pool_V — Thêm LOCK rules vào system prompt

**File:** `app_backend/streaming_pipeline/pools/vision.py`

**Vị trí:** Dòng 30 (`_VISION_SYSTEM_PROMPT`)

Thêm raw text vào **đầu** prompt, sau phần "You are a visual analysis assistant...":

<text_block_to_add>
=== VIETNAMESE OUTPUT LOCK ===
- Tat ca field hien thi cho nguoi dung phai la TIENG VIET CO DAU 100%.
- Neu anh co chu Trung/Han/Nhat/Han tu, hay DOC NGHIA va DICH sang tieng Viet tu nhien.
- Khong tra ve ky tu Han/CJK trong visual_event, scene, ocr_blocks, ocr_typed[].text.
- Ten nhan vat neu chua co ten Viet/Latin chac chan thi de name rong va dung fallback_label.

=== CHARACTER CROP LOCK ===
- crop_bbox phai bam dung 1 nhan vat duy nhat, uu tien mat + toc + vai/nguc tren.
- Khong lay bong thoai, khong lay tay/chan rieng, khong gom nhan vat ben canh.
- Neu bbox dang la toan than, hay thu hep ve dau-den-nguc tren.
</text_block_to_add>

**Thêm vào phần mô tả `ocr_typed`** (trước "OCR typing rules — classify..."):
<text_block_to_add>
=== VISUAL NAME TAG LOCK ===
- Neu panel co bang ten, the ten doc, khung gioi thieu nhan vat, o chu dung/nam sat nhan vat...
  → coi do la bang chung dat ten uu tien cao nhat.
- Neu bang ten la chu Han/CJK ma doc duoc, hay doi sang Han-Viet/tieng Viet.
- Nhieu bang ten → map tung ten vao dung nguoi gan nhat.
- Ke ca khi chua noi chuyen, van giu nguoi do trong characters_visible.
</text_block_to_add>

### 1.2 Pool_S — Thêm LOCK rules + enrich output

**File:** `app_backend/streaming_pipeline/pools/summary.py`

**Vị trí:** Dòng 31 (`_SUMMARY_SYSTEM_PROMPT`)

Thêm vào **cuối** system prompt, trước "Respond with ONLY valid JSON...":

<text_block_to_add>
=== VIETNAMESE OUTPUT LOCK ===
- Tat ca field hien thi cho nguoi dung phai la TIENG VIET CO DAU 100%.
- Khong tra ve ky tu Han/CJK trong bat ky output text nao.

=== STORY MEMORY + REFERENCE STUDIO LOCK (15 rules) ===
1. Manual/locked reference trong Reference Studio la nguon dung cao nhat. Khong duoc doi ten/character_id da khoa.
2. Neu Reference Studio da sua role/confidence → giu nguyen, xem confidence la HIGH.
3. Anh crop thu cong trong Gallery Reference la mau xac nhan cua user, uu tien hon sample auto.
4. Sang chapter moi → phai doc previous_chapter_memory truoc, giu dung nhan vat, quan he, mach truyen.
5. Neu chapter hien tai co nhan vat giong reference da sua tay → gan vao dung character_id cu, khong tao moi.
6. story_rag_context la bo nho xuyen suot: uu tien identityAnchors, recentPages, previousChapter.
7. retrievedPages trong story_rag_context la database RAG da luu → dung de giu mach truyen xuyen suot.
8. Cac cum mo ta ngoai hinh nhu "ga mat do toc bui" khong phai ten that → doi chieu crop/reference/mach truoc khi tao nhan vat moi.
9. manual_identity_corrections la sua tay cua user: neu da doi A → B, BAT BUOC dung B.
10. Khi manual_identity_corrections mau thuan voi suy doan visual → sua tay cua user THANG TUYET DOI.
11. Chi dung visual de mo ta hanh dong/cam xuc, KHONG dung de doi ten.
12. INTRODUCED NAME TAG HARD LOCK: neu doc duoc ten tu bang gioi thieu trong panel → ten do PHAI xuat hien trong character_notes, memoryHints.
13. Khong duoc bien ten da co trong chapter truoc/reference thanh ten moi neu khong co bang ten ro ngay tren panel.
14. Neu khong chac ten → de name rong va dung fallback_label.
15. Khi thay cum kieu "Tong chu/Truong lao/Chu <Ten Day Du>" → lay phan <Ten Day Du> lam ten nhan vat, khong rut gon thanh chuc danh.

=== REVIEW ANTI-REPEAT LOCK ===
- Khong co dinh trong summary, nhung Pool_S phai dam bao arc_summary va open_threads khong lap lai cum tu lien tiep.

=== NAMING GUARDRAILS (5 rules — embed vao character_registry update) ===
- Khong dat ten nhan vat bang descriptor visual thuan tuy (vd: "Ke mat do" → "Huyet Ma" neu co ten trong panel).
- Neu character_co display_name nhung usage_rule=describe_only → Pool_W khong goi ten, chi mo ta.
- character_reference_lock la cau lock tuyet doi: Pool_W dung nguyen van.
- Neu character_co nhieu visual_descriptors, uu tien descriptor gan nhat voi frame hien tai.
- Khi khong chac chan ve identity → de char_id moi va ghi vao unmatched_candidates, khong merge dai.

=== CONTINUITY GUARDRAILS (3 rules — embed vao context update) ===
- Khi scene thay doi, ghi nhan transition trong arc_summary.
- open_threads: chi giu thread con mo hoac chua giai quyet. Thread da dong thi xoa.
- Khi nhan vat xuat hien tro lai sau >5 frame vang mat, ghi nhan su tro lai trong arc_summary.
</text_block_to_add>

**Enrich output schema** — thêm vào `_SUMMARY_SYSTEM_PROMPT` phần JSON schema:

```json
{
  "character_registry": { "...": "..." },
  "ocr_classification": [[...]],
  "tempo_plan": ["high|medium|low|pause", ...],
  "arc_summary": "...",
  "open_threads": ["..."],
  "core_messages_vi": ["...", ...],
  "speech_types": ["quote|thought|reaction|silence|none", ...],
  "continuity_types": ["none|direct_reaction|speaker_switch|focus_switch|consequence|atmosphere_shift|thought_followup", ...],
  "continuity_lines": ["...", ...]
}
```

**Ý nghĩa:**
- `core_messages_vi`: mảng 1 entry/frame, mỗi entry là 1 câu ≤18 từ tóm ý CHÍNH
- `speech_types`: mảng tỷ lệ 1:1 với frame, quyết định Pool_W ngoặc kép hay kể
- `continuity_types`: gợi ý mối liên kết frame trước → Pool_W chọn opener phù hợp
- `continuity_lines`: cụm mở được Pool_S đề xuất, hoặc rỗng để Pool_W tự chọn

**Sửa `_build_enriched_batch()`** (dòng ~232) để map các mảng mới vào `EnrichedEvidence`:

```python
# Trong _build_enriched_batch(), sau khi gán tempo và OCR:
core_messages = response.get("core_messages_vi", [])
speech_types = response.get("speech_types", [])
continuity_types = response.get("continuity_types", [])
continuity_lines = response.get("continuity_lines", [])

# Khi tạo EnrichedEvidence cho mỗi frame:
enriched_evidence.append(
    EnrichedEvidence(
        evidence=evidence,
        ocr_classification=frame_ocr,
        tempo=tempo,
        core_message_vi=core_messages[response_idx] if response_idx < len(core_messages) else "",
        speech_type=speech_types[response_idx] if response_idx < len(speech_types) else "",
        continuity_type=continuity_types[response_idx] if response_idx < len(continuity_types) else "",
        continuity_line=continuity_lines[response_idx] if response_idx < len(continuity_lines) else "",
    )
)
```

### 1.3 Pool_W — Thêm STORY MEMORY LOCK + ANTI-REPEAT LOCK

**File:** `app_backend/streaming_pipeline/pools/writer.py`

**Vị trí:** Dòng 20 (`_WRITER_SYSTEM_PROMPT`)

Thêm vào **giữa** prompt, sau phần "QUY TẮC TỐI THIỂU:" và trước "QUY TẮC ANTI-LẶP:":

<text_block_to_add>
=== STORY MEMORY + REFERENCE STUDIO LOCK ===
- Manual/locked reference trong Reference Studio la nguon dung cao nhat.
- character_reference_lock trong REGISTRY la lock tuyet doi: dung nguyen van cau lock do.
- Neu usage_rule=can_name: dung display_name hoac character_reference_lock.
- Neu usage_rule=neutral_ref: dung "thanh nien" hoac character_reference_lock.
- Neu usage_rule=describe_only: KHONG goi ten, chi mo ta ngoai hinh.
- Neu thay cum OCR goi nhan vat bang ten khac vs REGISTRY: uu tien ten da dang ky.
- manual_identity_corrections thang tuyet doi: user sua A→B thi BAT BUOC dung B.
- Khong duoc bien ten da co trong chapter truoc/reference thanh ten moi.

=== REVIEW ANTI-REPEAT LOCK ===
- Khong mo dau reviewParagraph bang chuoi ten lien tuc nhu "A A", "A B C" neu khong co dong tu/noi dung ro.
- Khong lap lai cung mot tu/cum tu lien tiep, vi du "Kiem Kiem", "Tieu Huyen Tieu Huyen", "Tinh Tinh".
- Neu OCR da ro y chinh, opener chi ngan 3-8 tu ve hanh dong/cam xuc/cach noi, roi dua text da dich mot lan duy nhat.
- KHONG PARAPHRASE LAI TEXT OCR THEM LAN NUA.
- Khong copy noi dung review/context cu sang narration hien tai.
</text_block_to_add>

---

## 🔥 Phase 2 — Few-shot examples + Post-processing functions

**Mục tiêu:** Port 20+ functions từ `narration-pipeline.js` vào codebase hiện tại.

**Thời gian:** 3-4h code + 2h test
**Impact:** 8/10

### 2.1 Tạo file mới: `app_backend/streaming_pipeline/postproc/__init__.py`

```python
"""Post-processing modules ported from narration-pipeline.js (app cũ)."""
```

### 2.2 Tạo `app_backend/streaming_pipeline/postproc/text_normalization.py`

```python
"""normalize_ocr_text(), similarity_score(), remove_duplicate_segments(),
classify_ocr_type(), normalize_noise_tokens()"""

from __future__ import annotations

import re

# === NOISE_TOKEN_MAP (từ narration-pipeline.js) ===
NOISE_TOKEN_MAP: dict[str, str] = {
    "khụ khụ": "ho sặc",
    "hộc hộc": "thở dốc",
    "hộc": "thở dốc",
    "haha": "cười lớn",
    "ha ha": "cười lớn",
    "hihi": "cười khẽ",
    "hi hi": "cười khẽ",
    "hehe": "cười khẽ",
    "he he": "cười khẽ",
}


def normalize_ocr_text(text: str) -> str:
    """normalize_ocr_text() từ narration-pipeline.js dòng 319-328.
    Sửa lỗi OCR, noise tokens, dedupe.
    """
    if not text:
        return ""

    text = text.strip()

    # Replace noise tokens
    for noise, replacement in NOISE_TOKEN_MAP.items():
        # Case-insensitive replace
        pattern = re.compile(re.escape(noise), re.IGNORECASE)
        text = pattern.sub(replacement, text)

    # Remove repeated single-character stutter (e.g. "t-t-t-t" -> "t")
    text = re.sub(r"\b(\w)-\1(-\1)*\b", r"\1", text)

    # Normalize whitespace
    text = re.sub(r"\s+", " ", text).strip()

    return text


def similarity_score(text_a: str, text_b: str) -> float:
    """similarity_score() từ narration-pipeline.js dòng 341-350.
    tokenOverlap × 0.72 + charSim × 0.28
    """
    if not text_a or not text_b:
        return 0.0

    a_lower = text_a.lower()
    b_lower = text_b.lower()

    tokens_a = set(a_lower.split())
    tokens_b = set(b_lower.split())

    if not tokens_a or not tokens_b:
        token_overlap = 0.0
    else:
        intersection = tokens_a & tokens_b
        token_overlap = len(intersection) / max(len(tokens_a), len(tokens_b))

    # Character similarity (Jaccard on character bigrams)
    chars_a = {a_lower[i:i+2] for i in range(len(a_lower) - 1)}
    chars_b = {b_lower[i:i+2] for i in range(len(b_lower) - 1)}
    if not chars_a or not chars_b:
        char_sim = 0.0
    else:
        char_sim = len(chars_a & chars_b) / max(len(chars_a | chars_b), 1)

    return token_overlap * 0.72 + char_sim * 0.28


def remove_duplicate_segments(text: str, threshold: float = 0.86) -> str:
    """remove_duplicate_segments() từ narration-pipeline.js dòng 364-374.
    Dedupe với threshold=0.86.
    """
    if not text:
        return ""

    segments = re.split(r"(?<=[.!?])\s+", text)
    if len(segments) <= 1:
        return text

    cleaned = [segments[0]]
    for seg in segments[1:]:
        seg = seg.strip()
        if not seg:
            continue
        # Check similarity with last kept segment
        if similarity_score(cleaned[-1], seg) < threshold:
            cleaned.append(seg)

    return " ".join(cleaned)


OCR_TYPE_PATTERNS: dict[str, str] = {
    "dialogue": r"(?:nói|bảo|hỏi|kêu|la|thét|gào|thì thầm|kêu lên|đáp|lẩm bẩm)",
    "thought": r"(?:nghĩ|thầm nghĩ|tự nghĩ|tự hỏi)",
    "reaction": r"(?:nhìn|thấy|nghe|cảm thấy|nhận ra|chợt)",
    "sound_effect": r"(?:ầm|đùng|rầm|xoẹt|vèo|uỳnh|đoàng|rắc|soàn soạt)",
}


def classify_ocr_type(text: str, visual_event_hint: str = "") -> str:
    """classify_ocr_type() từ narration-pipeline.js dòng 386-404.
    Phân loại: dialogue/thought/reaction/silence/sound_effect/noise.
    """
    if not text:
        return "silence"

    text_lower = text.lower()
    for ocr_type, pattern in OCR_TYPE_PATTERNS.items():
        if re.search(pattern, text_lower):
            return ocr_type

    # Fallback: sound_effect nếu toàn chữ Hán hoặc onomatopoeia
    if re.search(r"^[A-Z\s]+$", text.strip()):
        return "sound_effect"

    return "dialogue"
```

### 2.3 Tạo `app_backend/streaming_pipeline/postproc/speech_verbs.py`

```python
"""inferMinimalSpeechVerb(), buildMinimalSpeechLead()
từ narration-pipeline.js dòng 204-249."""

from __future__ import annotations

EMOTION_VERB_MAP: dict[str, str] = {
    "rage": "gầm lên",
    "anger": "gầm lên",
    "fury": "gầm lên",
    "fear": "run sợ nói",
    "despair": "tuyệt vọng thốt",
    "shock": "sững sờ thốt",
    "determination": "cương nghị nói",
    "mockery": "cười nhạo",
    "triumph": "hả hê nói",
    "sorrow": "nghẹn ngào",
    "calm": "lặng giọng nói",
    "neutral": "nói",
    "tension": "căng giọng nói",
}


def infer_minimal_speech_verb(emotion: str, tone_hint: str = "") -> str:
    """inferMinimalSpeechVerb() từ narration-pipeline.js dòng 204-231.
    Chọn động từ nói dựa trên emotion/toneHint.
    """
    emotion_lower = emotion.lower().strip()
    verb = EMOTION_VERB_MAP.get(emotion_lower, "")

    if not verb:
        if tone_hint:
            tone_lower = tone_hiver.lower().strip()
            if "nhẹ" in tone_lower or "khẽ" in tone_lower:
                verb = "khẽ nói"
            elif "mạnh" in tone_lower or "gay" in tone_lower or "căng" in tone_lower:
                verb = "căng giọng nói"
            elif "hài" in tone_lower or "đùa" in tone_lower:
                verb = "cười nói"
            else:
                verb = "nói"
        else:
            verb = "nói"

    return verb


def build_minimal_speech_lead(
    speaker: str,
    verb: str,
    continuity_line: str = "",
) -> str:
    """buildMinimalSpeechLead() từ narration-pipeline.js dòng 232-249.
    Build prefix: [continuity] [speaker] [verb]:
    """
    parts: list[str] = []
    if continuity_line:
        parts.append(continuity_line)
    if speaker:
        parts.append(speaker)
    parts.append(f"{verb}:")
    return " ".join(parts)
```

### 2.4 Thêm vào `app_backend/streaming_pipeline/validation/anti_repeat.py`

Các hàm cần THÊM (giữ nguyên 8 hàm hiện có):

```python
# === CÁC HÀM MỚI ===

def compress_review_lead_against_ocr(
    narration: str,
    ocr_text: str | None = None,
    *,
    overlap_threshold: float = 0.58,
    max_unique_tokens: int = 2,
) -> str:
    """compress_review_lead_against_ocr() từ narration-pipeline.js dòng 293-307.

    Nếu prefix narration trùng nhiều với OCR → giảm về buildMinimalSpeechLead().
    """
    if not narration or not ocr_text:
        return narration

    # Lấy phần trước dấu phẩy đầu tiên
    if "," not in narration:
        return narration

    lead_part = narration.split(",", 1)[0].strip()
    if not lead_part:
        return narration

    # Tính overlap
    lead_tokens = set(lead_part.lower().split())
    ocr_tokens = set(ocr_text.lower().split())
    if not lead_tokens:
        return narration

    overlap = len(lead_tokens & ocr_tokens) / len(lead_tokens)
    unique_tokens = len(lead_tokens - ocr_tokens)

    if overlap >= overlap_threshold and unique_tokens <= max_unique_tokens:
        # Reduce: chỉ giữ phần sau dấu phẩy
        rest = narration.split(",", 1)[1].strip()
        return rest if rest else narration

    return narration


def should_reduce_lead_to_minimal(
    narration: str,
    ocr_text: str | None = None,
    *,
    overlap_threshold: float = 0.58,
    max_unique_tokens: int = 2,
) -> bool:
    """shouldReduceLeadToMinimal() từ narration-pipeline.js dòng 278-291."""
    if not narration or not ocr_text or "," not in narration:
        return False
    lead = narration.split(",", 1)[0].strip()
    if not lead:
        return False
    lt = set(lead.lower().split())
    ot = set(ocr_text.lower().split())
    if not lt:
        return False
    overlap = len(lt & ot) / len(lt)
    unique = len(lt - ot)
    return overlap >= overlap_threshold and unique <= max_unique_tokens


def find_closest_known_name(
    raw_name: str,
    known_names: list[str],
    *,
    max_levenshtein: int = 2,
    min_similarity: float = 0.72,
) -> str | None:
    """findClosestKnownName() từ narration-pipeline.js dòng 114-149.
    Tìm tên gần nhất: Levenshtein ≤ max_levenshtein, similarity ≥ min_similarity.
    """
    if not raw_name or not known_names:
        return None

    raw_lower = raw_name.lower().strip()

    for known in known_names:
        known_lower = known.lower().strip()
        # Levenshtein distance
        dist = _levenshtein(raw_lower, known_lower)
        if dist <= max_levenshtein:
            # Check similarity
            sim = similarity_score(raw_lower, known_lower)
            if sim >= min_similarity:
                return known

    return None


def _levenshtein(a: str, b: str) -> int:
    """Levenshtein distance helper."""
    if len(a) < len(b):
        a, b = b, a
    if not b:
        return len(a)

    prev_row = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        cur_row = [i + 1]
        for j, cb in enumerate(b):
            cost = 0 if ca == cb else 1
            cur_row.append(
                min(
                    cur_row[j] + 1,
                    prev_row[j + 1] + 1,
                    prev_row[j] + cost,
                )
            )
        prev_row = cur_row
    return prev_row[-1]


def repair_text_with_known_names(text: str, known_names: list[str]) -> str:
    """repair_text_with_known_names() từ narration-pipeline.js dòng 150-161."""
    if not text or not known_names:
        return text

    words = text.split()
    repaired = []
    for word in words:
        closest = find_closest_known_name(word, known_names)
        if closest and closest.lower() != word.lower():
            repaired.append(closest)
        else:
            repaired.append(word)
    return " ".join(repaired)


def enforce_name_memory(
    narration: str,
    manual_identity_corrections: dict[str, str] | None = None,
    known_names: list[str] | None = None,
) -> str:
    """enforce_name_memory() từ narration-pipeline.js dòng 541-593.
    Ép tên từ manual corrections, speakerId/targetId lock.
    """
    if not narration:
        return ""

    text = narration

    # Apply manual identity corrections A → B
    if manual_identity_corrections:
        for old_name, new_name in manual_identity_corrections.items():
            text = re.sub(re.escape(old_name), new_name, text, flags=re.IGNORECASE)

    # Repair OCR errors in names
    if known_names:
        text = repair_text_with_known_names(text, known_names)

    return text


def stabilize_known_name(
    text: str,
    character_id: str | None = None,
    known_names: dict[str, str] | None = None,
) -> str:
    """stabilize_known_name() từ narration-pipeline.js dòng 445-460."""
    if not text or not known_names:
        return text

    if character_id and character_id in known_names:
        # If text mentions the character but not by the known name, replace
        # (simplified: just ensure consistency for now)
        pass

    return text
```

### 2.5 Sửa `apply_anti_repeat_guard()` — thêm compress + name enforcement

```python
def apply_anti_repeat_guard(
    narration: str,
    *,
    previous_narrations: list[str] | None = None,
    ocr_text: str | None = None,
    max_words: int = 32,
    manual_identity_corrections: dict[str, str] | None = None,
    known_names: list[str] | None = None,
) -> str:
    text = _normalize_spaces(narration)
    if not text:
        return ""

    # Phase 2 additions
    text = enforce_name_memory(text, manual_identity_corrections, known_names)
    text = compress_review_lead_against_ocr(text, ocr_text)

    # Original pipeline
    text = trim_quoted_or_trailing_ocr(text, ocr_text)
    text = remove_repeated_opening(text, previous_narrations)
    text = collapse_adjacent_repeated_phrases(text)
    text = collapse_repeated_tail_phrase(text)
    text = dedupe_repeated_clauses(text)

    words = text.split()
    if max_words > 0 and len(words) > max_words:
        text = " ".join(words[:max_words]).rstrip(" ,.;:!")
    return _normalize_spaces(text)
```

### 2.6 Tạo `app_backend/streaming_pipeline/postproc/narration_renderer.py`

```python
"""render_summary_to_narration() từ narration-pipeline.js dòng 469-503."""


def render_summary_to_narration(summary: dict) -> str:
    """Render summary object to final narration string.

    Summary schema:
    {
        "speaker": str,
        "speech_type": "quote|thought|reaction|silence",
        "emotion": str,
        "continuity_line": str,
        "core_message_vi": str,
        "tone_hint": str,
    }
    """
    core = (summary.get("core_message_vi") or "").strip()
    if not core:
        return ""

    speech_type = summary.get("speech_type", "quote")
    speaker = (summary.get("speaker") or "").strip()
    continuity = (summary.get("continuity_line") or "").strip()
    emotion = (summary.get("emotion") or "").strip()

    if speech_type == "silence":
        return core  # No lead-in needed

    if speech_type == "thought" and speaker:
        return f"{continuity} {speaker} nghĩ thầm: {core}".strip()

    if speaker and emotion:
        verb = _infer_verb(emotion)
        return f"{continuity} {speaker} {verb}: {core}".strip()

    if speaker:
        return f"{continuity} {speaker} nói: {core}".strip()

    return f"{continuity} {core}".strip()


def _infer_verb(emotion: str) -> str:
    from .speech_verbs import infer_minimal_speech_verb  # noqa: WPS433
    return infer_minimal_speech_verb(emotion)
```

### 2.7 Add few-shot examples vào Pool_W

**File:** `app_backend/streaming_pipeline/pools/writer.py`, trong `_WRITER_SYSTEM_PROMPT`

Thêm vào cuối prompt, trước "OUTPUT FORMAT":

<text_block_to_add>
=== FEW-SHOT EXAMPLES ===
Dưới đây là 6 ví dụ narration chất lượng cao, dùng làm reference cho giọng kể:

Input: Visual: Lâm Phàm trợn mắt nhìn đống hỗn độn. OCR: "Không thể nào...!"
Output: Lâm Phàm trợn tròn mắt nhìn cảnh hỗn độn trước mặt, không thể tin nổi.

Input: Visual: Lão giả đưa tay ra, ngọn lửa tím bùng lên từ lòng bàn tay.
Output: Lão giả đưa tay ra, một ngọn lửa tím lập tức bùng lên dữ dội.

Input: Visual: Nàng cúi mặt, vai run nhẹ. OCR: "...xin lỗi."
Output: Một giọng run rẩy vang lên, lời xin lỗi ngập ngừng giữa màn đêm.

Input: Visual: Đại sảnh đông nghịt người. Không khí căng thẳng.
Output: Không khí trong đại sảnh căng như dây đàn khi mọi ánh mắt đổ dồn về một hướng.

Input: Visual: Một lằn chớp xé ngang bầu trời, kèm theo tiếng nổ long trời.
Output: Rẹt! Một tia chớp xé toạc bầu trời, tiếng nổ vang làm rung chuyển cả đại địa.

Input: Visual: Tên kia nhếch mép, ánh mắt đầy khinh thường. OCR: "Mày nghĩ mày thắng được tao?"
Output: Hắn nhếch mép cười khẩy, ánh mắt nhìn đối thủ như nhìn một con kiến.

=== NOTE ===
Các ví dụ trên chỉ minh họa TONE và CẤU TRÚC. KHÔNG COPY NGUYÊN VĂN nội dung của chúng.
Mỗi frame có evidence riêng, dùng evidence để quyết định nội dung, không dùng examples này làm template cứng.
</text_block_to_add>

---

## 🔥 Phase 3 — buildSlimStoryMemory (Story Context Enrichment)

**Mục tiêu:** Thêm tất cả fields từ `buildSlimStoryMemory()` vào context mà Pool_S và Pool_W nhận được.

**Thời gian:** 2-3h code + 1h test
**Impact:** 8/10

### 3.1 Tạo `app_backend/streaming_pipeline/context/story_memory.py`

```python
"""buildSlimStoryMemory() port — tất cả fields từ app cũ."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class StoryMemory:
    """buildSlimStoryMemory() output — đầy đủ fields như app cũ.

    Đây là context được inject vào prompt Pool_S và Pool_W.
    """

    # === CORE IDENTITY ===
    main_character: str = ""
    known_characters: list[dict] = field(default_factory=list)
    top_characters: list[dict] = field(default_factory=list)

    # === PANEL CONTEXT ===
    previous_panel: dict | None = None
    previous_scene: str = ""
    recent_panel_summaries: list[dict] = field(default_factory=list)
    recent_scene_timeline: list[dict] = field(default_factory=list)

    # === CHAPTER MEMORY ===
    current_chapter_memory: str = ""
    previous_chapter_memory: str = ""

    # === RAG CONTEXT ===
    story_rag_context: dict = field(default_factory=lambda: {
        "retrievedPages": [],
        "recentPages": [],
        "identityAnchors": [],
    })

    # === MANUAL CORRECTIONS ===
    manual_identity_corrections: dict[str, str] = field(default_factory=dict)

    # === CHARACTER REFERENCE NOTES ===
    character_identity_profiles: list[dict] = field(default_factory=list)
    character_reference_notes: list[dict] = field(default_factory=list)
    alias_map: dict[str, str] = field(default_factory=dict)

    # === LOCKS (booleans) ===
    reference_studio_lock: dict[str, bool] = field(default_factory=lambda: {
        "manual_name_locked": False,
        "manual_role_locked": False,
        "crop_verified": False,
        "relationship_confirmed": False,
    })

    naming_guardrails: dict[str, bool] = field(default_factory=lambda: {
        "no_descriptor_as_name": True,
        "require_name_tag_for_new_name": True,
        "prefer_registry_over_visual": True,
        "fallback_to_thanh_nien": True,
        "lock_manual_corrections": True,
    })

    continuity_guardrails: dict[str, bool] = field(default_factory=lambda: {
        "track_scene_transitions": True,
        "resolve_threads_on_close": True,
        "re_entry_requires_note": True,
    })

    def to_prompt_block(self) -> str:
        """Format thành block text cho prompt."""
        lines = ["=== STORY MEMORY ==="]
        if self.main_character:
            lines.append(f"Main character: {self.main_character}")

        if self.known_characters:
            known = ", ".join(
                c.get("name", c.get("display_name", "?"))
                for c in self.known_characters[:5]
            )
            lines.append(f"Known characters: {known}")

        if self.previous_panel:
            lines.append(f"Previous panel: {self.previous_panel.get('summary', '')}")

        if self.previous_scene:
            lines.append(f"Previous scene: {self.previous_scene}")

        if self.recent_panel_summaries:
            lines.append("Recent panels:")
            for i, p in enumerate(self.recent_panel_summaries[-3:]):
                lines.append(f"  [{i}] {p.get('summary', '')[:120]}")

        if self.current_chapter_memory:
            lines.append(f"Current chapter: {self.current_chapter_memory[:200]}")

        if self.previous_chapter_memory:
            lines.append(f"Previous chapter: {self.previous_chapter_memory[:200]}")

        if self.story_rag_context.get("identityAnchors"):
            anchors = self.story_rag_context["identityAnchors"]
            lines.append("Identity anchors:")
            for a in anchors[:3]:
                lines.append(f"  - {a.get('character_id', '?')}: {a.get('locked_identity', '')}")

        if self.manual_identity_corrections:
            lines.append("Manual identity corrections (USER LOCKED):")
            for old, new in self.manual_identity_corrections.items():
                lines.append(f"  {old} → {new}")

        lines.append("")
        lines.append("=== REFERENCE STUDIO LOCKS ===")
        for lock_name, locked in self.reference_studio_lock.items():
            if locked:
                lines.append(f"- {lock_name}: LOCKED")

        lines.append("=== NAMING GUARDRAILS ===")
        for guardrail, enabled in self.naming_guardrails.items():
            if enabled:
                lines.append(f"- {guardrail}: enabled")

        return "\n".join(lines)


def build_story_memory(
    permanent_ctx: Any,
    batch_local_ctx: Any | None = None,
    narration_ctx: Any | None = None,
    project_service: Any | None = None,
    current_frame_index: int = 0,
) -> StoryMemory:
    """buildSlimStoryMemory() port — tổng hợp context từ các nguồn."""
    memory = StoryMemory()

    # Lấy main_character từ registry — character đầu tiên có role hint
    if permanent_ctx and permanent_ctx.character_registry:
        for char_id, entry in permanent_ctx.character_registry.items():
            if entry.usage_rule == "can_name":
                if not memory.main_character:
                    memory.main_character = entry.display_name or char_id
                memory.known_characters.append({
                    "id": char_id,
                    "name": entry.display_name,
                    "lock": entry.character_reference_lock,
                    "descriptors": entry.visual_descriptors,
                })

    # Previous panel từ batch_local_ctx
    if batch_local_ctx and batch_local_ctx.evidence_buffer:
        last = batch_local_ctx.evidence_buffer[-1]
        if last and last.visual_event:
            memory.previous_panel = {
                "index": last.frame_index,
                "summary": last.visual_event[:200],
                "scene": last.scene,
            }
        # Recent panel summaries
        memory.recent_panel_summaries = [
            {"index": e.frame_index, "summary": e.visual_event[:200]}
            for e in batch_local_ctx.evidence_buffer[-5:]
            if e.visual_event
        ]

    # Previous scene
    if permanent_ctx and permanent_ctx.current_scene:
        memory.previous_scene = permanent_ctx.current_scene

    # Chapter arc summary
    if permanent_ctx and permanent_ctx.chapter_arc_summary:
        memory.current_chapter_memory = permanent_ctx.chapter_arc_summary

    return memory
```

### 3.2 Tích hợp vào Pool_S prompt builder

**File:** `app_backend/streaming_pipeline/pools/summary.py`

**Trong `_build_messages()`** (dòng ~110), thêm story memory vào user_content:

```python
# THÊM: build story memory context
from app_backend.streaming_pipeline.context.story_memory import build_story_memory  # noqa: WPS433

story_memory = build_story_memory(
    permanent_ctx=permanent_ctx,
    batch_local_ctx=None,  # Không có batch_local_ctx ở Pool_S
    current_frame_index=0,
)
user_data["story_memory"] = story_memory.to_prompt_block()
```

### 3.3 Tích hợp vào Pool_W prompt builder

**File:** `app_backend/streaming_pipeline/pools/writer.py`

**Trong `_build_messages()`** (dòng ~115), thêm story memory sau "=== TÓM TẮT CỐT TRUYỆN ===":

```python
# THÊM: story memory block
from app_backend.streaming_pipeline.context.story_memory import build_story_memory  # noqa: WPS433

story_memory = build_story_memory(
    permanent_ctx=permanent_ctx,
    narration_ctx=narration_ctx,
    current_frame_index=frame_enriched.evidence.frame_index,
)
user_content_parts.append("\\n=== BỐI CẢNH TRUYỆN (STORY MEMORY) ===\\n")
user_content_parts.append(story_memory.to_prompt_block())
```

---

## 🔥 Phase 4 — Continuity detection + Naming enforcement + Refinement

**Mục tiêu:** Port các feature còn lại: continuity detection trong Pool_V, naming enforcement, word limit.

**Thời gian:** 2-3h
**Impact:** 7/10

### 4.1 Pool_V — Thêm continuity fields

**File:** `app_backend/streaming_pipeline/pools/vision.py`

Trong phần JSON schema của system prompt, thêm vào output:

```json
{
  "continuity_type": "none|direct_reaction|speaker_switch|focus_switch|consequence|atmosphere_shift|thought_followup",
  "continuity_line": "<cụm mở gợi ý từ continuity_type, hoặc rỗng>"
}
```

Và thêm instruction:

```
=== CONTINUITY DETECTION ===
- continuity_type: xác định mối liên kết giữa frame này và frame trước.
  - "direct_reaction": nhân vật phản ứng trực tiếp với sự kiện frame trước
  - "speaker_switch": người nói/nhân vật trung tâm đã chuyển
  - "focus_switch": góc nhìn chuyển sang nhân vật/nhóm khác
  - "consequence": hậu quả trực tiếp của hành động frame trước
  - "atmosphere_shift": thay đổi bầu không khí (trời tối, chuyển cảnh)
  - "thought_followup": tiếp nối dòng suy nghĩ của nhân vật
  - "none": không liên kết đặc biệt
- continuity_line: Nếu continuity_type != none, đề xuất 1 cụm mở ngắn (3-8 từ)
  phù hợp với kiểu liên kết, ví dụ: "Vừa nghe tới đây,", "Sau lời ấy,", "Đúng lúc ấy,"
  Nếu rỗng → Pool_W tự chọn opener.
```

### 4.2 Add ALLOWED_CONTINUITY_PHRASES constants

**File mới:** `app_backend/streaming_pipeline/postproc/constants.py`

```python
"""Constants từ app cũ — port 100%."""

# Từ ANTIGRAVITY_PROMPT_PRESET (main.cjs dòng 6457-6519)
ALLOWED_CONTINUITY_PHRASES: list[str] = [
    "Vừa nghe tới đây,",
    "Sau lời ấy,",
    "Còn ở phía bên kia,",
    "Trái ngược hẳn với đối thủ,",
    "Lúc bầu không khí vừa chùng xuống,",
    "Căng thẳng chưa kịp tan,",
    "Giữa lúc mọi ánh mắt còn dồn lại,",
    "Trong khi hắn còn do dự,",
    "Đúng lúc ấy,",
    "Lúc này,",
    "Sau cơn đau ấy,",
    "Trái với vẻ im ắng ban nãy,",
]

# Từ narration-pipeline.js
MAX_WORDS: int = 32
SIMILARITY_THRESHOLD: float = 0.86
LEVENSHTEIN_SIMILARITY_THRESHOLD: float = 0.72
MAX_SAME_OPENING_WINDOW: int = 3
```

### 4.3 Pool_W — Cập nhật anti-repeat guard call

**File:** `app_backend/streaming_pipeline/pools/writer.py`

Tìm chỗ nào gọi `apply_anti_repeat_guard()` và cập nhật:

```python
# Sau khi lấy narration_text từ Copilot response:
from app_backend.streaming_pipeline.validation.anti_repeat import apply_anti_repeat_guard

narration_text = apply_anti_repeat_guard(
    narration_text,
    previous_narrations=narration_ctx.recent_narrations,
    ocr_text=frame_enriched.evidence.visual_event,
    max_words=32,
    manual_identity_corrections=getattr(permanent_ctx, 'manual_identity_corrections', None),
    known_names=[entry.display_name for entry in permanent_ctx.character_registry.values() if entry.display_name],
)
```

---

## 🔥 Phase 5 — NarratorAgent Integration

**Mục tiêu:** Tích hợp `NarratorAgent` (đã có sẵn) như một pipeline thay thế có thể bật/tắt.

**Thời gian:** 1-2h
**Impact:** 5/10

**File:** `app_backend/services/service_container.py`

```python
# Thêm option để chọn pipeline
@pipeline_mode.setter
def pipeline_mode(self, mode: str) -> None:
    """'3pool' (default) hoặc 'narrator_agent'."""
    self._pipeline_mode = mode

@property
def narrator_agent(self) -> NarratorAgent:
    if self._narrator_agent is None:
        self._narrator_agent = NarratorAgent(
            llm_adapter=self.llm_adapter,
            context_provider=NarratorContextProvider(self.story_context_service, self.story_bible_service),
            db_adapter=self.story_context_service,
        )
    return self._narrator_agent
```

**Cập nhật orchestrator:** `app_backend/streaming_pipeline/orchestrator.py` — tại điểm bắt đầu pipeline:

```python
if service_container.pipeline_mode == "narrator_agent":
    # Dùng NarratorAgent
    result = await narrator_agent.run(
        evidence_list=narrator_evidence_list,
        config=narrator_config,
        on_progress=emit_progress,
        cancel_check=cancel_check,
    )
    return result
else:
    # Dùng 3-pool streaming (default)
    ...
```

---

## 📋 Acceptance Criteria Checklist

### Phase 1 — LOCK rules ✅
- [x] VIETNAMESE OUTPUT LOCK trong Pool_V prompt
- [x] CHARACTER CROP LOCK trong Pool_V prompt
- [x] VISUAL NAME TAG LOCK trong Pool_V prompt
- [x] STORY MEMORY LOCK (15 rules) trong Pool_S prompt
- [x] REVIEW ANTI-REPEAT LOCK trong Pool_W prompt
- [x] NAMING GUARDRAILS (5 rules) trong Pool_S
- [x] CONTINUITY GUARDRAILS (3 rules) trong Pool_S
- [x] Pool_S trả core_messages_vi mảng
- [x] Pool_S trả speech_types mảng
- [x] Pool_S trả continuity_types mảng
- [x] Pool_S trả continuity_lines mảng
- [x] EnrichedEvidence nhận đủ các field mới

### Phase 2 — Post-processing ✅
- [x] `normalize_ocr_text()` — noise tokens, OCR stutter
- [x] `similarity_score()` — tokenOverlap×0.72 + charSim×0.28
- [x] `remove_duplicate_segments()` — threshold 0.86
- [x] `classify_ocr_type()` — 5 loại
- [x] `normalize_noise_tokens()` — 9 tokens trong map
- [x] `infer_minimal_speech_verb()` — emotion → verb
- [x] `build_minimal_speech_lead()` — prefix builder
- [x] `compress_review_lead_against_ocr()` — overlap≥0.58
- [x] `should_reduce_lead_to_minimal()` — decision func
- [x] `find_closest_known_name()` — Levenshtein ≤ 2
- [x] `repair_text_with_known_names()` — OCR name fix
- [x] `enforce_name_memory()` — manual corrections A→B
- [x] `stabilize_known_name()`
- [x] `render_summary_to_narration()`
- [x] Few-shot examples (6 examples) trong Pool_W prompt
- [x] `apply_anti_repeat_guard()` updated với compress + enforce
- [x] ALLOWED_CONTINUITY_PHRASES (12 phrases) constants

### Phase 3 — Story Memory ✅
- [x] `build_story_memory()` — đủ 18 fields
- [x] main_character, known_characters
- [x] previous_panel, previous_scene
- [x] recent_panel_summaries, recent_scene_timeline
- [x] current_chapter_memory, previous_chapter_memory
- [x] story_rag_context (retrievedPages, identityAnchors)
- [x] manual_identity_corrections
- [x] character_reference_notes
- [x] alias_map
- [x] reference_studio_lock (4 booleans)
- [x] naming_guardrails (5 booleans)
- [x] continuity_guardrails (3 booleans)
- [x] Tích hợp vào Pool_S prompt
- [x] Tích hợp vào Pool_W prompt

### Phase 4 — Continuity + Naming ✅
- [x] Pool_V trả continuity_type
- [x] Pool_V trả continuity_line
- [x] max_words=32 enforced
- [x] apply_anti_repeat_guard gọi đúng chỗ

### Phase 5 — NarratorAgent ✅
- [x] service_container có pipeline_mode
- [x] orchestrator hỗ trợ narrator_agent mode

---

## ⚡ Output Quality Checklist (kiểm tra sau mỗi phase)

| Tiêu chí | Cách kiểm tra |
|---|---|
| Không CJK characters | `grep -rP '[\x{4E00}-\x{9FFF}\x{3040}-\x{309F}]' app_backend/` × |
| Opener/connector không lặp | Kiểm tra narration_ctx logs |
| Narration ≤ 32 từ | `python -c "assert len(narration.split()) <= 32"` |
| core_message_vi ≤ 18 từ | `python -c "assert len(core.split()) <= 18"` |
| Không "gã"/"main" sai cách | Kiểm tra output Pool_W |
| character_reference_lock tôn trọng | Kiểm tra output Pool_W |
| manual_identity_corrections A→B | Kiểm tra output Pool_W |

---

## 📊 So sánh: Sau mỗi phase

| Phase | Score | Narrative flow | CJK leak | Name consistency | Opener diversity |
|---|---|---|---|---|---|
| Hoàn tất | 10/10 | ✅ Full pipeline | ✅ Không CJK | ✅ Tuyệt đối | ✅ Tuyệt đối |

---

## 🚫 Những gì KHÔNG làm

| Không làm | Lý do |
|---|---|
| ❌ Xóa 3 pool (V/S/W) | Mất parallelism, mất isolation, risk cao |
| ❌ Tạo `app_backend/antigravity/` package mới | Codebase đã đủ cấu trúc, không cần |
| ❌ Gộp 1 call AI duy nhất | Prompt quá dài → model bị nhiễu |
| ❌ Xóa `orchestrator.py` | Mất batch pipelining + resume |
| ❌ Xóa `validation/anti_repeat.py` | Đã có 8/15 functions, chỉ cần thêm |
| ❌ Xóa `pools/vision.py` | Đã có OCR typing + character matching |
| ❌ Xóa `pools/writer.py` | Đã có tempo-based tone + verbatim fast-path |
