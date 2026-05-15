# Design Document: Narrative Context Engine

## Overview

Narrative Context Engine (NCE) là lớp trung tâm mới trong pipeline tạo text TTS cho video kể chuyện truyện tranh YouTube của MK Studio. Pipeline hiện tại (`_frame.py`) chỉ có 2 AI calls/frame — Vision/OCR và Writer — với context rất thiếu: Vision không biết story context hay character registry, Writer không có recent_narrations, opener_history, character_reference_lock, frame_role hay must_include. Memory 1 tầng không phân biệt confidence, RAG được build nhưng không được retrieve trong flow chính, và text final được ghép cơ học.

Feature này thiết kế lại pipeline thành 5 bước rõ ràng:

```
Vision/OCR (AI Call 1)
  → Evidence Normalization (code)
  → Narrative Context Engine (rule-based + optional AI)
  → Writer (AI Call 2)
  → Final Check (code)
  → AI Repair (AI Call 3, chỉ khi cần)
  → Save
```

**Triết lý thiết kế:**
- **Vision là người làm chứng** — chỉ mô tả những gì nhìn thấy, không viết lời kể.
- **Context Engine là đạo diễn mạch truyện** — quyết định frame_role, tempo, character resolution, must_include/must_avoid, continuity.
- **Writer là biên tập viên lời kể** — nhận Context Packet đầy đủ, viết text TTS-ready.
- **Final Check là người soát lỗi** — ưu tiên code, AI chỉ khi repair.

Memory được nâng lên 4 tầng (Hard/Working/Uncertain/Style). Repetition check được mở rộng. Continuity resolver chuyển sang rule-based. Toàn bộ packets được lưu vào pipeline_state để debug.

---

## Architecture

### Sơ đồ tổng thể

```mermaid
flowchart TD
    A["User: Run Frame / Run Batch"] --> B["FrameProcessor.process_single_frame"]
    B --> C["Image Preprocessor\n(compute image_signature SHA256)"]
    C --> D{"Vision Cache Hit?\n(image_signature match)"}
    D -->|"Cache HIT\n(force=False)"| F
    D -->|"Cache MISS\nor force=True"| E["VisionMixin._run_comic_ocr_vision\n(AI Call 1)"]
    E --> F["EvidenceMixin._normalize_frame_evidence_packet\n(code)"]
    F --> G["NarrativeContextEngine.build_context_packet\n(rule-based + optional AI)"]
    G --> H["MemoryMixin._retrieve_memory\n(RAG, Safe Mode only)"]
    H --> I["NarrationMixin._run_story_narration_writer\n(AI Call 2)"]
    I --> J["FinalCheck.validate\n(code)"]
    J -->|"valid=true"| L["Save: update_row_text + pipeline_state"]
    J -->|"repairable=true"| K["AI Repair Writer\n(AI Call 3, max 1 lần)"]
    K --> J
    J -->|"valid=false, repairable=false"| M["needs_human_review=true\nSave with status=needs_review"]
    L --> N["SSE: pipeline.frame.updated"]
    N --> O["Frontend patch frames[index].text"]
```

### Các lớp chính và trách nhiệm

| Lớp | File | Trách nhiệm | Gọi AI |
|-----|------|-------------|--------|
| `FrameProcessor` | `_frame.py` | Điều phối toàn bộ pipeline từng frame | Không |
| `VisionMixin` | `_vision.py` | OCR + mô tả bằng chứng từ ảnh | Có (Call 1) |
| `EvidenceMixin` | `_evidence.py` | Chuẩn hóa JSON vision → EvidencePacket | Không |
| `NarrativeContextEngine` | `_context_engine.py` (mới) | Resolve nhân vật, frame_role, continuity, must_include | Rule-based (optional AI) |
| `NarrationMixin` | `_narration.py` | Viết text final TTS-ready | Có (Call 2) |
| `FinalCheck` | `_context_engine.py` (mới) | Soát lỗi, độ dài, tên nhân vật, lặp, CJK | Code (AI khi repair = Call 3) |
| `MemoryMixin` | `_memory.py` | RAG retrieve + save episodic facts | Không (embedding only) |
| `WorkingStateMixin` | `_state.py` | Working state, chapter script, open_threads | Không |
| `CharacterRegistryMixin` | `_registry.py` | Build + normalize character registry | Có (batch only) |
| `TtsGuardMixin` | `_tts_guard.py` | Làm sạch text cho TTS | Không (AI optional) |

### Biến thể request theo mode

**Safe Mode (mặc định):**
```
Request 1: Vision/OCR Agent (có thể skip nếu cache hit)
Request 2: Writer Agent (nhận Context Packet đầy đủ)
Code: Final Check
Request 3: Repair Writer (chỉ khi repairable=true)
```

**Fast Preset:**
```
Request 1: Vision/OCR Agent (có thể skip nếu cache hit)
Request 2: Writer Agent (không có RAG docs)
Code: Final Check (không có AI repair)
```

### Tích hợp vào StoryAgentRuntime

`NarrativeContextEngine` được implement như một Mixin mới `ContextEngineMixin` trong `_context_engine.py`, được thêm vào class `StoryAgentRuntime`:

```python
class StoryAgentRuntime(
    WorkingStateMixin,
    CharacterRegistryMixin,
    MemoryMixin,
    VisionMixin,
    EvidenceMixin,
    NarrationMixin,
    TtsGuardMixin,
    ContextEngineMixin,  # MỚI
    CacheMixin,
):
    ...
```

`FrameProcessor` được cập nhật để gọi `_build_context_packet()` và `_run_final_check()` trong `process_single_frame`.

---

## Components and Interfaces

### 1. NarrativeContextEngine (ContextEngineMixin)

**File:** `app_backend/services/story_agent/_context_engine.py`

**Phương thức chính:**

```python
class ContextEngineMixin:
    def _build_context_packet(
        self,
        *,
        evidence_packet: dict[str, Any],
        working_memory: dict[str, Any],
        hard_memory: list[dict[str, Any]],
        uncertain_memory: list[dict[str, Any]],
        style_memory: dict[str, Any],
        retrieved_docs: list[dict[str, Any]],
        character_registry: dict[str, Any],
        frame_index: int,
        total_frames: int,
    ) -> dict[str, Any]:
        """
        Xây dựng Context Packet từ Evidence Packet và các tầng memory.
        Không gọi AI — hoàn toàn rule-based.
        Returns: ContextPacket
        """

    def _resolve_frame_role(
        self,
        evidence_packet: dict[str, Any],
        working_memory: dict[str, Any],
    ) -> str:
        """
        Xác định frame_role dựa trên evidence và working memory.
        Returns: one of {action, dialogue, reaction, reveal, bridge, silence, system, transition}
        """

    def _resolve_tempo(
        self,
        frame_role: str,
        tension_level: int,
        tension_curve: list[int],
        consecutive_emphasis_count: int,
    ) -> str:
        """
        Xác định tempo dựa trên frame_role, tension_level và lịch sử tempo.
        Returns: one of {short, medium, emphasis}
        Đảm bảo không có 3 frame liên tiếp cùng emphasis.
        """

    def _resolve_characters(
        self,
        evidence_packet: dict[str, Any],
        hard_memory: list[dict[str, Any]],
        uncertain_memory: list[dict[str, Any]],
        character_registry: dict[str, Any],
        character_reference_memory: dict[str, str],
    ) -> list[dict[str, Any]]:
        """
        Resolve nhân vật từ evidence, áp dụng confidence thresholds.
        Returns: list of ResolvedCharacter dicts với usage_rule
        """

    def _build_must_include(
        self,
        evidence_packet: dict[str, Any],
        salience_threshold: int = 6,
    ) -> list[str]:
        """
        Xây dựng danh sách must_include từ evidence (salience >= threshold).
        Returns: list of strings
        """

    def _build_must_avoid(
        self,
        evidence_packet: dict[str, Any],
        uncertain_memory: list[dict[str, Any]],
        resolved_characters: list[dict[str, Any]],
    ) -> list[str]:
        """
        Xây dựng danh sách must_avoid từ do_not_assume, uncertain memory,
        và characters với usage_rule=describe_only/neutral_ref.
        Returns: list of strings
        """

    def _resolve_continuity_line(
        self,
        frame_role: str,
        working_memory: dict[str, Any],
        evidence_packet: dict[str, Any],
    ) -> str:
        """
        Rule-based continuity resolver — KHÔNG gọi AI.
        Hoàn thành trong < 50ms.
        Returns: continuity_line string (partial suggestion, not complete sentence)
        """

    def _update_open_threads(
        self,
        current_threads: list[str],
        evidence_packet: dict[str, Any],
        frame_role: str,
    ) -> list[str]:
        """
        Cập nhật open_threads: thêm thread mới, xóa thread đã resolved.
        Cap tại 6 entries.
        Returns: updated open_threads list
        """

    def _assign_salience_scores(
        self,
        evidence_packet: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Gán salience_score (1-10) cho từng piece of information trong evidence.
        Returns: evidence_packet với salience_score fields
        """

    def _run_final_check(
        self,
        *,
        text_tts: str,
        context_packet: dict[str, Any],
        opener_history: list[str],
        recent_narrations: list[str],
        repetition_window: int = 8,
    ) -> dict[str, Any]:
        """
        Validate text_tts theo tất cả rules.
        Returns: FinalCheckResult dict
        """
```

### 2. FinalCheck

**Tích hợp trong:** `_context_engine.py` (class `FinalCheckMixin` hoặc standalone functions)

**Các check bắt buộc (code, không AI):**
1. `text_tts` không rỗng
2. Không chứa CJK/Hangul
3. Không chứa token kỹ thuật: `OCR`, `Frame`, `[F`, `khung hình`, `trong ảnh`, `text`, `nhân vật chính`, `nam chính`, `nữ chính`
4. Không vượt quá 240 ký tự (hard limit)
5. Không quá 2 câu (trừ khi tempo=emphasis)
6. Quote hợp lệ (có mở và đóng, không bị cắt lửng)
7. Không kết bằng `...` hoặc `…` trừ khi OCR gốc như vậy
8. Opener không trùng với opener_history 8 frame gần nhất
9. Không lặp cấu trúc câu trong 8 frame gần nhất
10. Connector words không xuất hiện > 2 lần trong 8 frame gần nhất
11. must_avoid không bị vi phạm
12. Characters với usage_rule=describe_only không được gọi bằng canonical_name

### 3. Vision Cache (image_signature)

**Tích hợp trong:** `FrameProcessor.process_single_frame` và `CacheMixin`

**Luồng:**
```python
image_signature = _image_signature(image_path)  # SHA256
cached = self._get_vision_cache(image_signature)
if cached and not force:
    evidence_packet = cached
    flags.append("VISION_CACHE_HIT")
else:
    evidence_packet = self._run_comic_ocr_vision(...)
    self._set_vision_cache(image_signature, evidence_packet)
```

Cache được lưu trong `pipeline_state` keyed by `image_signature`.

### 4. Role-Aware Composition Function

**Thay thế:** `_compose_comic_text_tts` trong `NarrationMixin`

**Phương thức mới:** `_compose_text_by_role`

```python
def _compose_text_by_role(
    self,
    *,
    frame_role: str,
    evidence_packet: dict[str, Any],
    context_packet: dict[str, Any],
    recent_narrations: list[str],
    opener_history: list[str],
) -> str:
    """
    Fallback composition khi Writer trả về empty/invalid text_tts.
    Chọn strategy dựa trên frame_role.
    Tránh lặp "Một giọng nói vang lên" trong 8-frame window.
    """
```

**Mapping frame_role → strategy:**
- `dialogue`: `[action cue ngắn] + [direct quote từ must_include]`
- `action`: `[main action description]` (không cần quote)
- `bridge`: `[one short connecting sentence]`
- `reveal`: `[1-2 câu nhấn thông tin mới]`
- `silence`: `[< 60 ký tự hoặc empty string]`
- `system`: `[system announcement format]`
- `transition`: `[one sentence signaling location/time change]`
- `reaction`: `[emotion/expression sentence]`

### 5. Batch Resume Logic

**Tích hợp trong:** `StoryAgentRuntime` batch runner

**Luồng resume:**
```python
for row_index, row in enumerate(rows):
    frame_state = project_manager.get_frame_pipeline_state_by_row(row_index)
    if not force and frame_state.get("status") == "completed":
        continue  # Skip completed frames
    if frame_state.get("status") in {"pending", "failed", "needs_review"} or force:
        process_frame(row_index)
```

**Working state restore:**
- Khi resume, load `working_state` từ `pipeline_settings.agent_runtime_state`
- Không reset về default — tiếp tục từ state đã lưu
- `character_reference_memory` được preserve qua batch runs

---

## Data Models

### EvidencePacket

Output của Vision/OCR Agent sau khi normalize qua `EvidenceMixin`.

```python
@dataclass
class EvidencePacket:
    schema_version: str          # "1.0"
    target_key: str              # "frame-{index}"
    frame_index: int
    image_signature: str         # SHA256 hash của ảnh
    visual_event: str            # Mô tả hành động/sự kiện chính
    scene: SceneContext          # setting, mood, camera_focus
    characters_visible: list[CharacterEvidence]
    ocr_blocks: list[OcrBlock]
    visual_only_actions: list[str]
    uncertainties: list[str]     # Những gì chưa chắc
    do_not_assume: list[str]     # Những gì không được khẳng định
    confidence: float            # 0.0 - 1.0
    flags: list[str]             # OCR_OK, OCR_LOW_CONF, etc.
    salience_scores: dict[str, int]  # key → salience 1-10 (MỚI)
    frame_weight: str            # critical|normal|bridge|skip
    inference_level: str         # none|weak|moderate
```

**CharacterEvidence:**
```python
@dataclass
class CharacterEvidence:
    visual_id: str               # "v1", "v2"
    matched_character_id: str    # char_id từ registry, có thể rỗng
    display_hint: str            # Tên gợi ý nếu có
    appearance: str              # Mô tả ngoại hình
    action: str
    emotion: str
    match_confidence: float      # 0.0 - 1.0
    evidence: str                # Lý do match
```

**OcrBlock:**
```python
@dataclass
class OcrBlock:
    block_id: str                # "b1", "b2"
    raw_text: str                # Text gốc
    translated_text: str         # Bản dịch tiếng Việt
    type: str                    # dialogue|thought|narration_box|system|sfx|skill_name|sign_ui|other
    speaker_visual_id: str       # visual_id của người nói
    speaker_character_id: str    # char_id nếu đã match
    tone: str                    # đe dọa|hoảng hốt|lạnh lùng|...
    importance: str              # high|medium|low
    confidence: float
    order: int
    salience_score: int          # 1-10 (MỚI)
```

### ContextPacket

Output của NarrativeContextEngine.

```python
@dataclass
class ContextPacket:
    schema_version: str          # "1.0"
    frame_index: int
    target_key: str
    # --- Frame classification ---
    frame_role: str              # action|dialogue|reaction|reveal|bridge|silence|system|transition
    tempo: str                   # short|medium|emphasis
    story_beat: str              # Mô tả ngắn về beat trong mạch truyện
    main_event: str              # Sự kiện chính của frame
    # --- Continuity ---
    continuity_line: str         # Gợi ý nối mạch (partial, không phải câu hoàn chỉnh)
    # --- Character resolution ---
    resolved_characters: list[ResolvedCharacter]
    character_reference_lock: dict[str, CharacterRefLock]
    # --- Constraints ---
    must_include: list[str]      # Bắt buộc Writer phải đưa vào (salience >= 6)
    may_include: list[str]       # Tùy chọn
    must_avoid: list[str]        # Tuyệt đối không được viết
    # --- Composition ---
    composition_mode: str        # narration_only|narration_plus_quote|dialogue|bridge|reveal
    target_text_shape: TargetTextShape
    # --- Narrative guidance (soft) ---
    narrative_pressure: str      # low|medium|high|peak (MỚI - Req 25)
    focus_subject: str           # Entity narration nên center vào (MỚI - Req 25)
    reveal_priority: bool        # Có nên foreground thông tin mới không (MỚI - Req 25)
    avoid_absolute_claims: bool  # Dùng hedged language cho uncertain entities (MỚI - Req 25)
    energy_target: str           # spike|rise|hold|fall|release (MỚI - Req 30)
    # --- State update ---
    continuity_state_update: ContinuityStateUpdate
    open_threads: list[str]      # Unresolved story threads
    tension_level: int           # 1-10
    # --- Debug ---
    risk_flags: list[str]
```

**ResolvedCharacter:**
```python
@dataclass
class ResolvedCharacter:
    visual_id: str
    character_id: str            # char_id từ registry, có thể rỗng
    display_name: str            # Tên hiển thị
    narrator_ref: str            # Cách gọi trong narration
    pronoun: str                 # Đại từ
    confidence: float
    usage_rule: str              # can_name|neutral_ref|describe_only
    first_label: str             # Cách gọi lần đầu
    short_label: str             # Cách gọi ngắn sau lần đầu
    forbidden_refs: list[str]    # Không được dùng
```

**TargetTextShape:**
```python
@dataclass
class TargetTextShape:
    sentences: str               # "1" hoặc "1-2"
    max_chars_soft: int          # 90|150|190
    max_chars_hard: int          # 240
    quote_policy: str            # include_high_importance_dialogue|no_quote|optional
```

**ContinuityStateUpdate:**
```python
@dataclass
class ContinuityStateUpdate:
    last_event: str
    active_characters: list[str]
    open_threads: list[str]
    current_scene: str
    tension_level: int
    tension_delta: int
```

### WriterPacket

Output của Writer Agent.

```python
@dataclass
class WriterPacket:
    text_tts: str                # Text final TTS-ready
    used_evidence: list[str]     # ["ocr:b1", "visual_event"]
    used_character_refs: dict[str, str]  # {char_id: ref_used}
    composition_mode: str
    writer_confidence: str       # high|medium|low
    reasoning_short: str         # Lý do ngắn gọn
    flags: list[str]
```

### FinalCheckResult

```python
@dataclass
class FinalCheckResult:
    schema_version: str          # "1.0"
    valid: bool
    errors: list[str]            # Lỗi nghiêm trọng
    warnings: list[str]          # Cảnh báo nhẹ
    repairable: bool             # Có thể AI repair không
    quality_score: float         # 0.0 - 1.0
    needs_human_review: bool
    checks_passed: list[str]     # Các check đã pass
    checks_failed: list[str]     # Các check đã fail
```

### Memory Model 4 tầng

#### Hard Memory

```python
@dataclass
class HardMemoryFact:
    type: str                    # "hard_fact"
    fact_id: str
    story_id: str
    content: str
    entities: list[str]          # char_ids liên quan
    source: MemorySource         # kind, frame_index, project_uid
    confidence: float            # >= 0.75
    status: str                  # "confirmed"
    updated_at: str
```

#### Working Memory

Lưu trong `working_state` dict (đã có trong `WorkingStateMixin`), mở rộng thêm:

```python
# Các field mới thêm vào working_state:
{
    "open_threads": [],          # list[str], max 6 entries
    "tension_level": 4,          # int 1-10
    "tension_curve": [],         # list[int], last 10 values
    "consecutive_emphasis_count": 0,  # int
    "failure_patterns": {},      # dict[str, int] (Req 29)
    "scene_memory_summary": "",  # str (Req 26)
    "arc_memory_threads": [],    # list[str] (Req 26)
}
```

#### Uncertain Memory

```python
@dataclass
class UncertainMemoryFact:
    type: str                    # "uncertain_fact"
    content: str
    entities: list[str]
    confidence: float            # < 0.75
    status: str                  # "hypothesis"
    allowed_usage: str           # "do_not_state_as_fact"
    source_frames: list[int]
    confirmation_count: int      # Số lần evidence lặp lại
```

Khi `confirmation_count >= 3`, promote lên Hard Memory.

#### Style Memory

```python
@dataclass
class StyleMemory:
    narration_style: str         # "review_youtube_fast"
    sentence_target: str         # "1-2 câu"
    max_chars_soft: int          # 120
    tone: str                    # "gọn, căng, tự nhiên"
    allowed_refs: list[str]      # ["main nhà ta", "hắn", "cô ta"]
    forbidden_openers: list[str] # ["Trong ảnh", "Khung hình này", ...]
    avoid_repetition_window: int # 8
    tts_notes: str
```

### Pipeline State Schema

```python
# pipeline_state sau mỗi frame hoàn thành:
{
    "status": "completed",
    "stage": "completed",
    "caption": "text final",
    "narration_text": "text final",
    "text_final": "text final",
    "text_tts": "text final",
    "pipeline_version": "narrative_context_v1",
    # --- Debug packets ---
    "evidence_packet": {},       # EvidencePacket serialized
    "context_packet": {},        # ContextPacket serialized
    "writer_packet": {},         # WriterPacket serialized
    "final_check": {},           # FinalCheckResult serialized
    "memory_updates": {},        # Các memory updates đã thực hiện
    # --- Vision ---
    "visual_summary": "...",
    "ocr_blocks": [],
    "image_signature": "sha256...",  # KHÔNG lưu raw image bytes
    # --- Metadata ---
    "composition_mode": "narration_plus_quote",
    "needs_review": False,
    "flags": ["OCR_OK"],
    "word_count": 18,
    "char_count": 112,
    "context_distilled": False,  # Req 28
    "dropped_context_keys": [],  # Req 28
    "updated_at": "..."
}
```

---

## Correctness Properties

*Một property là đặc tính hoặc hành vi phải đúng trong mọi lần thực thi hợp lệ của hệ thống — về cơ bản là một phát biểu hình thức về những gì hệ thống phải làm. Properties là cầu nối giữa đặc tả dạng ngôn ngữ tự nhiên và đảm bảo tính đúng đắn có thể kiểm chứng tự động bằng máy.*

**Phản ánh về redundancy trước khi viết properties:**

Sau khi phân tích prework, các properties sau được hợp nhất:
- Req 16.4 và Req 24.6 đều là round-trip cho EvidencePacket → gộp thành Property 1.
- Req 16.5 và Req 24.7 đều là round-trip cho ContextPacket → gộp thành Property 2.
- Req 5.1, 5.2, 5.3 đều là character confidence thresholds → gộp thành Property 5 (một property bao quát toàn bộ mapping confidence → usage_rule).
- Req 18.4 và Req 24.14 đều là size invariant cho open_threads → gộp thành Property 9.
- Req 3.1 và Req 3.2 đều là enum invariant → gộp thành Property 3.

---

### Property 1: EvidencePacket serialization round-trip

*Với bất kỳ* EvidencePacket hợp lệ nào, serialize sang JSON rồi deserialize lại phải tạo ra một object bằng với object gốc — tất cả các field phải được bảo toàn với đúng kiểu dữ liệu.

**Validates: Requirements 16.4, 24.6**

---

### Property 2: ContextPacket serialization round-trip

*Với bất kỳ* ContextPacket hợp lệ nào, serialize sang JSON rồi deserialize lại phải tạo ra một object bằng với object gốc — tất cả các field phải được bảo toàn với đúng kiểu dữ liệu.

**Validates: Requirements 16.5, 24.7**

---

### Property 3: Frame role và tempo luôn thuộc tập hợp hợp lệ

*Với bất kỳ* EvidencePacket hợp lệ nào được đưa vào NarrativeContextEngine, Context Packet output phải có `frame_role` thuộc `{action, dialogue, reaction, reveal, bridge, silence, system, transition}` và `tempo` thuộc `{short, medium, emphasis}`.

**Validates: Requirements 3.1, 3.2, 24.1**

---

### Property 4: Tempo constraint về độ dài text

*Với bất kỳ* Context Packet nào có `tempo="short"`, text_tts sau khi qua Final Check phải có `len(text_tts) <= 90` ký tự. *Với bất kỳ* Context Packet nào có `tempo="emphasis"`, text_tts phải có tối đa 2 câu. *Với bất kỳ* frame nào có `frame_role="bridge"`, text_tts phải có `len(text_tts) <= 90` ký tự.

**Validates: Requirements 3.3, 3.5, 24.3, 24.4, 24.9**

---

### Property 5: Character confidence → usage_rule mapping

*Với bất kỳ* character entry nào trong Evidence Packet, NarrativeContextEngine phải áp dụng đúng mapping:
- `match_confidence >= 0.75` và `status="confirmed"` → `usage_rule="can_name"`
- `0.55 <= match_confidence < 0.75` → `usage_rule="neutral_ref"`
- `match_confidence < 0.55` → `usage_rule="describe_only"`

Mapping này phải nhất quán với mọi giá trị confidence trong khoảng [0.0, 1.0].

**Validates: Requirements 5.1, 5.2, 5.3**

---

### Property 6: must_avoid enforcement — FinalCheck phát hiện vi phạm

*Với bất kỳ* Context Packet nào có `must_avoid` được populate, và bất kỳ text_tts nào chứa một item từ `must_avoid`, FinalCheck phải trả về `valid=false` và thêm vi phạm vào `errors`. Đặc biệt, *với bất kỳ* character nào có `usage_rule="describe_only"`, FinalCheck phải trả về `valid=false` khi text_tts chứa `canonical_name` của character đó.

**Validates: Requirements 10.2, 10.3, 24.2, 24.5**

---

### Property 7: Repetition detection — opener và connector words

*Với bất kỳ* `opener_history` nào có độ dài >= 6, FinalCheck phải phát hiện repetition violation khi text_tts bắt đầu bằng bất kỳ opener nào trong 6 opener gần nhất. *Với bất kỳ* cửa sổ 8 frame nào có một connector word xuất hiện > 2 lần, FinalCheck phải thêm warning vào kết quả.

**Validates: Requirements 9.1, 9.3, 24.10**

---

### Property 8: TTS Guard idempotence

*Với bất kỳ* text_tts nào đã qua Final Check, áp dụng `_run_tts_guard` hai lần phải cho kết quả giống với áp dụng một lần — không có CJK/Hangul, không có digit sequences. Tức là: `guard(guard(text)) == guard(text)`.

**Validates: Requirements 24.8**

---

### Property 9: Open threads size invariant

*Với bất kỳ* trạng thái `open_threads` nào và bất kỳ Evidence Packet nào, sau khi NarrativeContextEngine cập nhật `open_threads`, độ dài của list phải luôn `<= 6`.

**Validates: Requirements 18.4, 24.14**

---

### Property 10: Vision cache invariant

*Với bất kỳ* frame nào có `image_signature` khớp với cached Evidence Packet và `force=False`, FrameProcessor không được thực hiện Vision/OCR AI call. Khi cache được dùng, `pipeline_state.flags` phải chứa `"VISION_CACHE_HIT"`.

**Validates: Requirements 20.2, 20.7, 24.11**

---

### Property 11: Character reference memory consistency

*Với bất kỳ* `character_reference_memory` nào có entry cho một `char_id`, khi cùng `char_id` xuất hiện trong frame tiếp theo với `usage_rule` không thay đổi, Writer Agent phải dùng reference label đã lưu trong `character_reference_memory` — không tự đổi cách gọi.

**Validates: Requirements 19.4, 19.5, 24.12**

---

### Property 12: Fallback compose không lặp cụm cố định

*Với bất kỳ* cửa sổ 8 frame nào, cụm "Một giọng nói vang lên" chỉ được xuất hiện tối đa 1 lần trong tất cả các lần gọi fallback `_compose_text_by_role`.

**Validates: Requirements 21.1, 24.13**

---

### Property 13: Confidence cap cho visual_inference characters

*Với bất kỳ* character entry nào có `name_source="visual_inference"` và `confidence > 0.85`, sau khi qua `_normalize_registry_character`, `confidence` phải được cap tại `0.75`. Tức là: `normalize(char).confidence <= 0.75` khi `char.name_source == "visual_inference"`.

**Validates: Requirements 17.1**

---

### Property 14: Packet deserializer graceful fallback

*Với bất kỳ* packet nào có field chứa giá trị ngoài allowed set (ví dụ: `frame_role="invalid_role"`), deserializer phải thay thế bằng default value và không raise exception. Tức là: `deserialize(packet_with_invalid_field)` không raise và trả về packet với field được set về default.

**Validates: Requirements 16.6**

---

### Property 15: Tension curve energy variation

*Với bất kỳ* chuỗi 10 frame nào sau khi forced variation rule được áp dụng, `tension_curve` phải chứa ít nhất một giá trị `<= 4` và ít nhất một giá trị `>= 7`.

**Validates: Requirements 30.8**

---

### Property 16: Context Packet schema completeness

*Với bất kỳ* EvidencePacket hợp lệ nào được đưa vào NarrativeContextEngine, Context Packet output phải chứa đầy đủ tất cả các field bắt buộc: `frame_role`, `tempo`, `story_beat`, `main_event`, `continuity_line`, `resolved_characters`, `must_include`, `must_avoid`, `composition_mode`, `target_text_shape`, `risk_flags`.

**Validates: Requirements 1.3**

---

## Error Handling

### Nguyên tắc chung

1. **Không để lỗi memory block frame completion** — nếu save memory thất bại, log warning và tiếp tục.
2. **Không để lỗi Final Check block save** — nếu text_tts đã có nhưng Final Check fail, save với `needs_review=true`.
3. **AI repair tối đa 1 lần/frame** — nếu repair fail, save best available text.
4. **Provider blocking error** — pause batch, emit SSE `pipeline.provider_blocked`, wait retry interval.
5. **Image not found** — skip frame với `status="skipped_no_image"`, không fail batch.

### Bảng xử lý lỗi theo stage

| Stage | Lỗi | Hành động | Status |
|-------|-----|-----------|--------|
| Image Preprocessor | File không tồn tại | Skip frame | `skipped_no_image` |
| Image Preprocessor | SHA256 fail | Dùng path làm signature | Continue |
| Vision/OCR (AI Call 1) | Provider error (retryable) | Retry theo policy | `retrying` |
| Vision/OCR (AI Call 1) | Provider blocking | Pause batch, emit SSE | `failed` |
| Vision/OCR (AI Call 1) | JSON parse error | Retry với temperature thấp hơn | `retrying` |
| Evidence Normalization | Missing required fields | Dùng fallback values | Continue |
| Context Engine | Exception | Log + dùng default ContextPacket | Continue |
| RAG Retrieve | embedding_model=None | Skip RAG, return [] | Continue |
| RAG Retrieve | DB error | Log warning, return [] | Continue |
| Writer (AI Call 2) | Provider error (retryable) | Retry theo policy | `retrying` |
| Writer (AI Call 2) | Empty text_tts | Dùng fallback compose | Continue |
| Writer (AI Call 2) | Validation errors | Retry với repair_errors | Continue |
| Final Check | Violations found, repairable=true | Trigger AI Repair (Call 3) | Continue |
| AI Repair (AI Call 3) | Fail hoặc violation persist | Save với `needs_human_review=true` | `needs_review` |
| Memory Save | Exception | Log warning, continue | Continue |
| Working State Save | Exception | Log warning, continue | Continue |

### Lỗi Provider Blocking

```python
# Khi phát hiện provider blocking error:
if self._is_provider_blocking_error(error):
    self._emit_sse("pipeline.provider_blocked", {
        "error": error,
        "frame_index": row_index,
        "retry_after": wait_seconds,
    })
    self._sleep_for_provider_retry(wait_seconds)
    # Tiếp tục retry sau khi wait
```

### Batch Resume sau Crash

### Batch Resume sau Crash

Khi app crash hoặc bị force-close:
- `pipeline_state` của các frame đã complete được preserve trong project file
- Khi restart và chạy lại batch (không có `force=True`), các frame `status="completed"` được skip
- `working_state` được restore từ `pipeline_settings.agent_runtime_state`
- `character_reference_memory` được preserve — không reset

### Fallback Hierarchy cho text_tts

```
1. Writer Agent output (AI Call 2)
2. AI Repair output (AI Call 3, nếu repairable=true)
3. Fallback compose _compose_text_by_role (code, không AI)
4. visual_summary từ Evidence Packet (last resort)
5. Empty string + needs_human_review=true
```

### Xử lý lỗi trong NarrativeContextEngine

Context Engine là rule-based, không gọi AI, nên lỗi chủ yếu là:
- **Missing evidence fields**: Dùng safe defaults (frame_role="bridge", tempo="short")
- **Invalid confidence values**: Clamp về [0.0, 1.0]
- **Empty character list**: resolved_characters=[], must_include=[]
- **Circular open_threads**: Dedup trước khi add

```python
def _build_context_packet(self, *, evidence_packet, ...):
    try:
        frame_role = self._resolve_frame_role(evidence_packet, working_memory)
    except Exception as exc:
        self.logger.warning("context_engine:frame_role_failed error=%s", exc)
        frame_role = "bridge"  # safe default
    # ... tương tự cho các bước khác
```

---

## Testing Strategy

### Tổng quan

Feature này sử dụng **dual testing approach**:
- **Unit tests**: Kiểm tra các ví dụ cụ thể, edge cases, và error conditions
- **Property-based tests**: Kiểm tra các universal properties trên nhiều inputs ngẫu nhiên

**Property-based testing library:** `hypothesis` (Python) — đã có trong `requirements-dev.txt` hoặc cần thêm.

Mỗi property test chạy tối thiểu **100 iterations** (Hypothesis default). Mỗi test được tag với comment referencing design property.

### Property-Based Tests

Mỗi property trong section "Correctness Properties" được implement bằng một property-based test duy nhất.

**Tag format:** `# Feature: narrative-context-engine, Property {N}: {property_text}`

```python
# tests/test_narrative_context_engine_properties.py

from hypothesis import given, settings
from hypothesis import strategies as st

# Feature: narrative-context-engine, Property 1: EvidencePacket serialization round-trip
@given(st.from_type(EvidencePacket))
@settings(max_examples=100)
def test_evidence_packet_round_trip(packet):
    serialized = packet.to_dict()
    deserialized = EvidencePacket.from_dict(serialized)
    assert deserialized == packet

# Feature: narrative-context-engine, Property 2: ContextPacket serialization round-trip
@given(st.from_type(ContextPacket))
@settings(max_examples=100)
def test_context_packet_round_trip(packet):
    serialized = packet.to_dict()
    deserialized = ContextPacket.from_dict(serialized)
    assert deserialized == packet

# Feature: narrative-context-engine, Property 3: Frame role và tempo luôn thuộc tập hợp hợp lệ
@given(valid_evidence_packet_strategy())
@settings(max_examples=100)
def test_frame_role_and_tempo_valid_enum(evidence_packet):
    context_packet = build_context_packet(evidence_packet, ...)
    assert context_packet.frame_role in VALID_FRAME_ROLES
    assert context_packet.tempo in VALID_TEMPOS

# Feature: narrative-context-engine, Property 4: Tempo constraint về độ dài text
@given(context_packet_with_tempo_strategy())
@settings(max_examples=100)
def test_tempo_length_constraint(context_packet, text_tts):
    if context_packet.tempo == "short":
        assert len(text_tts) <= 90
    if context_packet.tempo == "emphasis":
        assert count_sentences(text_tts) <= 2
    if context_packet.frame_role == "bridge":
        assert len(text_tts) <= 90

# Feature: narrative-context-engine, Property 5: Character confidence → usage_rule mapping
@given(character_evidence_strategy())
@settings(max_examples=100)
def test_character_confidence_usage_rule_mapping(character):
    resolved = resolve_character(character, ...)
    if character.match_confidence >= 0.75:
        assert resolved.usage_rule == "can_name"
    elif 0.55 <= character.match_confidence < 0.75:
        assert resolved.usage_rule == "neutral_ref"
    else:
        assert resolved.usage_rule == "describe_only"

# Feature: narrative-context-engine, Property 6: must_avoid enforcement
@given(context_packet_with_must_avoid_strategy(), text_tts_violating_must_avoid_strategy())
@settings(max_examples=100)
def test_must_avoid_enforcement(context_packet, text_tts):
    result = run_final_check(text_tts, context_packet, ...)
    assert result.valid == False
    assert len(result.errors) > 0

# Feature: narrative-context-engine, Property 7: Repetition detection
@given(opener_history_strategy(min_size=6), text_tts_with_repeated_opener_strategy())
@settings(max_examples=100)
def test_repetition_detection_opener(opener_history, text_tts):
    result = run_final_check(text_tts, ..., opener_history=opener_history)
    assert any("repetition" in e for e in result.errors + result.warnings)

# Feature: narrative-context-engine, Property 8: TTS Guard idempotence
@given(st.text(min_size=1, max_size=300))
@settings(max_examples=100)
def test_tts_guard_idempotence(text):
    once = run_tts_guard(text)
    twice = run_tts_guard(once["text"])
    assert once["text"] == twice["text"]

# Feature: narrative-context-engine, Property 9: Open threads size invariant
@given(open_threads_strategy(), evidence_packet_strategy())
@settings(max_examples=100)
def test_open_threads_size_invariant(current_threads, evidence_packet):
    updated = update_open_threads(current_threads, evidence_packet, ...)
    assert len(updated) <= 6

# Feature: narrative-context-engine, Property 10: Vision cache invariant
@given(valid_frame_strategy())
@settings(max_examples=100)
def test_vision_cache_invariant(frame):
    # First run — cache miss
    result1 = process_frame(frame, force=False)
    vision_calls_1 = count_vision_ai_calls()
    # Second run — cache hit
    result2 = process_frame(frame, force=False)
    vision_calls_2 = count_vision_ai_calls()
    assert vision_calls_2 == vision_calls_1  # No new Vision AI call
    assert "VISION_CACHE_HIT" in result2["pipeline_state"]["flags"]

# Feature: narrative-context-engine, Property 11: Character reference memory consistency
@given(character_reference_memory_strategy(), frame_sequence_strategy(min_size=2))
@settings(max_examples=100)
def test_character_reference_memory_consistency(ref_memory, frames):
    # Process frames sequentially
    for frame in frames:
        result = process_frame_with_memory(frame, ref_memory)
        # Verify same char_id uses same reference
        for char_id, ref in result["used_character_refs"].items():
            if char_id in ref_memory:
                assert ref == ref_memory[char_id]

# Feature: narrative-context-engine, Property 12: Fallback compose không lặp cụm cố định
@given(frame_sequence_strategy(min_size=8, max_size=8))
@settings(max_examples=100)
def test_fallback_compose_no_repeated_fixed_phrase(frames):
    composed_texts = [compose_text_by_role(frame, ...) for frame in frames]
    count = sum(1 for t in composed_texts if "Một giọng nói vang lên" in t)
    assert count <= 1

# Feature: narrative-context-engine, Property 13: Confidence cap cho visual_inference
@given(character_with_visual_inference_strategy())
@settings(max_examples=100)
def test_visual_inference_confidence_cap(character):
    normalized = normalize_registry_character(character)
    if character.get("name_source") == "visual_inference":
        assert normalized["confidence"] <= 0.75

# Feature: narrative-context-engine, Property 14: Packet deserializer graceful fallback
@given(packet_with_invalid_fields_strategy())
@settings(max_examples=100)
def test_deserializer_graceful_fallback(packet_dict):
    # Should not raise
    result = EvidencePacket.from_dict(packet_dict)
    assert result is not None
    # Invalid frame_role should be replaced with default
    assert result.frame_role in VALID_FRAME_ROLES or result.frame_role == DEFAULT_FRAME_ROLE

# Feature: narrative-context-engine, Property 15: Tension curve energy variation
@given(frame_sequence_strategy(min_size=10, max_size=10))
@settings(max_examples=100)
def test_tension_curve_energy_variation(frames):
    tension_curve = compute_tension_curve(frames)
    assert any(v <= 4 for v in tension_curve)
    assert any(v >= 7 for v in tension_curve)

# Feature: narrative-context-engine, Property 16: Context Packet schema completeness
@given(valid_evidence_packet_strategy())
@settings(max_examples=100)
def test_context_packet_schema_completeness(evidence_packet):
    context_packet = build_context_packet(evidence_packet, ...)
    required_fields = [
        "frame_role", "tempo", "story_beat", "main_event", "continuity_line",
        "resolved_characters", "must_include", "must_avoid", "composition_mode",
        "target_text_shape", "risk_flags"
    ]
    for field in required_fields:
        assert field in context_packet or hasattr(context_packet, field)
```

### Unit Tests

Unit tests tập trung vào các ví dụ cụ thể và edge cases:

**`tests/test_context_engine.py`:**
- Test `_resolve_frame_role` với từng loại evidence (dialogue-heavy, action-only, system panel, etc.)
- Test `_resolve_continuity_line` hoàn thành trong < 50ms
- Test `_build_must_avoid` với do_not_assume từ Evidence Packet
- Test `_update_open_threads` với thread resolution
- Test `_assign_salience_scores` với từng loại event

**`tests/test_final_check.py`:**
- Test từng validation rule với ví dụ vi phạm cụ thể
- Test CJK detection
- Test technical token detection
- Test quote validation
- Test character limit (240 chars)

**`tests/test_vision_cache.py`:**
- Test cache hit/miss với cùng/khác image_signature
- Test force=True bypass cache
- Test cache invalidation khi image thay đổi

**`tests/test_memory_model.py`:**
- Test promote uncertain → hard memory sau 3 confirmations
- Test style memory forbidden_openers
- Test working memory open_threads cap

**`tests/test_batch_resume.py`:**
- Test skip completed frames khi resume
- Test working_state restore
- Test character_reference_memory persistence

### Integration Tests

**`tests/test_pipeline_integration.py`:**
- Test full pipeline với mock AI responses
- Test SSE events emitted correctly
- Test pipeline_state schema completeness
- Test batch run với mixed frame statuses (completed, failed, pending)

### Cấu hình Hypothesis

```python
# conftest.py hoặc settings.py
from hypothesis import settings, HealthCheck

settings.register_profile("ci", max_examples=100, suppress_health_check=[HealthCheck.too_slow])
settings.register_profile("dev", max_examples=50)
settings.load_profile("ci")
```

### Lưu ý về test isolation

- Các property tests cho AI-dependent behavior (Writer output length) sử dụng **mock AI responses** để kiểm tra logic, không gọi AI thật.
- Vision cache tests sử dụng mock image files với SHA256 cố định.
- Memory tests sử dụng in-memory SQLite (`:memory:`) thay vì file DB thật.
