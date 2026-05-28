# Final Text Narration Flow Spec

> Detailed spec. Ke hoach nay mo ta nang cap sau Story Context Injection v1 de sinh text cuoi cung co mach truyen, dung OCR, nhan vat nhat quan, va doc TTS muot. Chua phai implementation log.

## 1. Problem Statement

Luồng Run hiện đã seed Story arc vào streaming pipeline, nhưng text cuối vẫn cần một tầng quyết định rõ hơn trước Writer:

- Frame liên tiếp là mạch truyện, không phải các caption rời.
- OCR trong khung có thể là thoại, suy nghĩ, lời dẫn truyện, hệ thống, âm thanh, hoặc chữ rác.
- OCR quan trọng phải được đưa vào text cuối hoặc giữ ý chính.
- OCR dẫn truyện ngắn như `Vài phút sau`, `Sân đấu`, `Đại sảnh`, `Thiên Sát Tông` không nên đọc cụt; phải mở rộng thành câu chuyển cảnh.
- OCR dẫn truyện dài thường đã là ý kể của tác giả; nên rewrite nhẹ cho mượt TTS, không bịa thêm quá xa.
- Writer phải viết dựa trên quyết định có cấu trúc, không tự cảm tính chọn gọi tên/OCR/thứ tự câu.

## 2. Goals

- Sinh text cuối đúng nhân vật, đúng OCR, đúng mạch frame.
- Cho phép tự chọn `OCR trước` hoặc `lời kể trước` tùy loại OCR và nhịp cảnh.
- Tạo schema trung gian để debug được tại sao frame viết như vậy.
- Giữ render video đơn giản: render chỉ tiêu thụ text đã lưu.
- Có thể dùng cùng một Story arc cho nhiều project/chapter.

## 3. Non-Goals

- Không đổi TTS/render trong phase đầu.
- Không làm UI chỉnh tay phức tạp ngay.
- Không yêu cầu AI viết nhiều câu dài cho mọi frame.
- Không thay thế toàn bộ streaming pipeline hiện tại.
- Không dùng chat session của Copilot làm bộ nhớ chính; bộ nhớ chính là Story Context DB + project context.

## 4. Target Pipeline

```mermaid
flowchart TD
    A["Story arc memory"] --> B["Story Context Bridge"]
    B --> C["PermanentContext"]
    C --> D["Vision Evidence"]
    D --> E["Character Resolver"]
    D --> F["OCR Route Resolver"]
    E --> G["Frame Context Packet"]
    F --> G
    C --> G
    G --> H["Writer"]
    H --> I["Critic / Repair"]
    I --> J["Save pipeline_state.narration_text"]
    J --> K["TTS / Render"]
```

## 5. Core Concepts

### 5.1. Story Arc Memory

Story arc là bộ nhớ reusable của cả bộ truyện:

- `StoryProfile`: summary, tone, style guide, world rules, narration notes.
- `CharacterRecord`: canonical name, alias, appearance, role, relationship, speech style, confidence.
- `LoreDoc`: world/faction/location/system rules.
- `manual_note`: ghi chú người dùng thêm thủ công.

### 5.2. Frame Evidence

Vision chỉ tạo evidence:

- `visual_event`;
- `scene`;
- `ocr_typed`;
- `characters_visible`;
- `unmatched_candidates`;
- `emotion`;
- `camera_focus`;
- `transition_type`;
- `importance_score`.

Vision không viết narration cuối.

### 5.3. Character Decision

Character Resolver quyết định frame được gọi ai bằng tên nào.

Kết quả phải trả lời:

- người nào match chắc vào Story arc/runtime registry;
- người nào chưa chắc;
- tên nào được phép xuất hiện;
- tên nào bị cấm;
- nên dùng canonical name, neutral ref, hay mô tả ngoại hình.

### 5.4. OCR Route Decision

OCR Route Resolver quyết định cách dùng chữ OCR trong text cuối.

Kết quả phải trả lời:

- OCR nào phải đưa vào;
- OCR nào chỉ lấy ý;
- OCR nào bỏ;
- OCR đặt trước hay sau lời kể;
- OCR dẫn truyện ngắn cần mở rộng hay OCR dài cần rewrite.

## 6. Data Contracts

### 6.1. Character Decision Packet

```json
{
  "frame_index": 12,
  "matched_characters": [
    {
      "visual_ref": "person_1",
      "character_id": "char_main",
      "canonical_name": "Lâm Phong",
      "reference_lock": "Lâm Phong",
      "usage_rule": "can_name",
      "confidence": 0.91,
      "evidence": ["toc den", "ao choang xam", "OCR alias main"]
    }
  ],
  "uncertain_characters": [
    {
      "visual_ref": "person_2",
      "usage_rule": "describe_only",
      "safe_reference": "người áo đen",
      "reason": "không đủ bằng chứng match vào Story arc"
    }
  ],
  "allowed_names": ["Lâm Phong"],
  "forbidden_names": ["Trưởng lão Hắc"],
  "relationship_hints": ["Lâm Phong đối đầu Trưởng lão Hắc"]
}
```

### 6.2. OCR Route Packet

```json
{
  "frame_index": 12,
  "route": "dialogue_contextual",
  "ocr_placement": "after_setup",
  "must_include_ocr": ["Đừng hòng chạy thoát."],
  "rewrite_ocr": [],
  "drop_ocr": [],
  "narration_kind": "",
  "writer_instruction": "Setup người nói trước rồi đưa câu thoại vào sau dấu hai chấm."
}
```

Allowed `route` values:

- `dialogue_punchline`
- `dialogue_contextual`
- `inner_thought`
- `narration_short_transition`
- `narration_author_text`
- `system_popup`
- `sound_effect_impact`
- `irrelevant_text`
- `no_ocr`

Allowed `ocr_placement` values:

- `before_narration`
- `after_setup`
- `inline`
- `expand_as_transition`
- `rewrite_keep_meaning`
- `drop`
- `none`

Allowed `narration_kind` values:

- `time_skip`
- `location_label`
- `faction_label`
- `scene_label`
- `author_narration`
- `fragment`
- empty string.

### 6.3. Frame Context Packet

Writer nhận một packet hợp nhất:

```json
{
  "frame_index": 12,
  "story_memory_slice": {
    "story_name": "Tên bộ truyện",
    "tone": "dramatic",
    "manual_notes": ["Không gọi nhân vật chưa match là main."],
    "lore": ["Thiên Sát Tông là tông môn phản diện chính."]
  },
  "frame_evidence": {
    "visual_event": "Lâm Phong bước vào sân đấu.",
    "scene": "sân đấu",
    "ocr_typed": []
  },
  "character_decision": {},
  "ocr_route": {},
  "recent_context": {
    "previous_narrations": [],
    "previous_visual_events": [],
    "current_scene": "sân đấu"
  },
  "writer_constraints": {
    "max_chars": 180,
    "sentence_count": 1,
    "tts_friendly": true
  }
}
```

## 7. OCR Routing Rules

### 7.1. Dialogue

Use `dialogue_punchline` when the dialogue itself is the dramatic beat.

Output pattern:

```text
"Ngươi còn dám quay lại?" Câu nói vừa vang lên, cả sân đấu lập tức im phăng phắc.
```

Use `dialogue_contextual` when the listener needs setup first.

Output pattern:

```text
Đối thủ áp sát ngay sau lưng Lâm Phong rồi gằn giọng: "Đừng hòng chạy thoát."
```

### 7.2. Inner Thought

Usually use `after_setup`.

```text
Nhìn vết thương trên tay, Lâm Phong chỉ âm thầm nghĩ: "Mình không được gục ở đây."
```

### 7.3. Narration Box Short

If OCR is a short time/location/faction/scene label, use `narration_short_transition`.

Examples:

- `Vài phút sau`
- `Ba ngày sau`
- `Sân đấu`
- `Đại sảnh`
- `Thiên Sát Tông`
- `Ngoại thành`

Do not output:

```text
Sân đấu.
```

Expected output:

```text
Câu chuyện chuyển thẳng đến sân đấu, nơi bầu không khí đã căng như dây đàn.
```

```text
Vài phút sau, Lâm Phong đã đứng trước đại sảnh, kéo theo ánh nhìn nghi hoặc của cả đám đông.
```

### 7.4. Narration Box Long

If OCR is author narration with enough meaning, use `narration_author_text`.

Rule:

- preserve meaning;
- rewrite lightly for TTS;
- do not add unsupported spoiler;
- may combine with visual_event if needed.

Example:

```text
OCR: Sau ba năm bị lưu đày, Lâm Phong cuối cùng cũng quay lại nơi từng khiến hắn mất tất cả.
Output: Ba năm sau ngày bị lưu đày, Lâm Phong cuối cùng trở lại nơi từng cướp đi mọi thứ của hắn.
```

### 7.5. System Popup

Usually OCR first.

```text
"Hệ thống thức tỉnh." Dòng thông báo lạnh lẽo hiện ra, khiến cục diện lập tức đổi hướng.
```

### 7.6. Sound Effect

Use inline or OCR first depending on impact.

```text
"Ầm!" Cú va chạm xé tung mặt đất dưới chân cả hai.
```

```text
Cú đấm giáng xuống mặt đất, kéo theo một tiếng "Ầm!" rung chuyển cả sân đấu.
```

### 7.7. Irrelevant Text

Drop signs, posters, background labels if they do not drive the story.

## 8. Character Rules

- If `usage_rule=can_name`, Writer may use `reference_lock` or canonical name.
- If `usage_rule=neutral_ref`, Writer should use safe reference like `người áo đen`, `thanh niên`, `cô gái tóc ngắn`.
- If `usage_rule=describe_only`, Writer must not use canonical name.
- If evidence conflicts with Story arc, Story arc wins unless user later confirms a change.
- Unknown character must not become `main`, `nam chính`, `nữ chính`, or a named character by guess.

## 9. Writer Rules

Writer output should usually be one sentence, 60-180 characters.

Writer must:

- include or rewrite OCR according to `ocr_route`;
- keep current frame grounded;
- connect to previous frame when route indicates continuity;
- obey character allow-list and forbidden names;
- avoid repeated opener/connector;
- avoid CJK/Hangul/Kana in final Vietnamese text;
- keep text TTS-friendly.

Writer must not:

- invent names;
- use raw OCR if it is a short location/time label and sounds cut;
- read irrelevant OCR;
- spoil future frame events;
- over-explain UI/system metadata like `OCR`, `Frame`, `ảnh`.

## 10. Critic Rules

Critic runs before saving final text.

Required checks:

- `final_text` is non-empty.
- length within limit.
- no forbidden token.
- no unallowed character name.
- OCR must-include is present or its meaning is preserved.
- short narration OCR was expanded, not read cut.
- irrelevant OCR not included.
- no repeated opener in recent window.
- no CJK/Hangul/Kana.
- text does not contradict Story arc hard memory.

Repair policy:

- If style/length/repetition issue: repair once.
- If character identity violation: repair once, then mark `needs_review` if still bad.
- If OCR missing: repair once.
- If still invalid: keep best safe fallback and mark `needs_review=true`.

## 11. Pipeline State Debug Fields

Add per-frame fields under `pipeline_state`:

```json
{
  "character_decision": {},
  "ocr_route": {},
  "story_memory_used": {
    "manual_note_ids": [],
    "lore_doc_ids": [],
    "character_ids": []
  },
  "critic_report": {
    "passed": true,
    "errors": [],
    "repaired": false
  },
  "draft_narration_text": "",
  "narration_text": ""
}
```

These fields make bad output debuggable without guessing prompt behavior.

## 12. Implementation Phases

### Phase A: OCR Route Resolver v1

Scope:

- create route dataclass/schema;
- derive route from `ocr_typed`, OCR length, punctuation, type, scene transition, previous context;
- inject route into Writer prompt;
- save route to `pipeline_state`.

Acceptance:

- short narration labels expand into transition text;
- long narration boxes preserve/rewrite meaning;
- dialogue can appear before or after setup depending route.

### Phase B: Character Resolver v1

Scope:

- create character decision packet;
- use Story arc seeded registry and Vision candidates;
- enforce allow/deny names in Writer;
- save decision to `pipeline_state`.

Acceptance:

- known character keeps canonical name/reference lock;
- unknown does not get guessed name;
- relationship hints appear in Writer context.

### Phase C: Frame Memory Retrieval v1

Scope:

- query StoryContextService per frame using OCR + visual_event + active character ids;
- include only relevant manual/lore/story facts;
- save ids used.

Acceptance:

- memory relevant to current frame appears in prompt;
- unrelated lore does not bloat prompt.

### Phase D: Critic/Repair v1

Scope:

- rule-based validation;
- optional one repair call;
- save critic report.

Acceptance:

- missing OCR and wrong character names are caught;
- failed repair marks `needs_review`.

### Phase E: Style Polish v1

Scope:

- improve Writer prompt after identity/OCR are stable;
- tune tone by Story profile;
- reduce robotic transitions.

Acceptance:

- text reads as connected story narration;
- no regression on identity/OCR tests.

## 13. Test Plan

### Unit Tests

- `narration_short_transition` for labels:
  - `Sân đấu`
  - `Vài phút sau`
  - `Thiên Sát Tông`
- `narration_author_text` for long prose.
- `dialogue_punchline` vs `dialogue_contextual`.
- `inner_thought` route.
- `irrelevant_text` drop.
- character allow-list/deny-list.
- critic catches missing OCR.
- critic catches forbidden character name.

### Integration Tests

Use a 10-20 frame synthetic project:

- same Story arc across two projects/chapters;
- one known protagonist;
- one unknown enemy;
- narration label frame;
- dialogue frame;
- system popup frame;
- no-OCR action frame.

Expected:

- known protagonist name stable;
- unknown enemy not named;
- OCR labels expanded;
- dialogue included naturally;
- render uses saved text unchanged.

### Manual QA

Run a real 30-80 frame chapter:

- read output aloud or through TTS;
- check name consistency;
- check OCR coverage;
- check continuity across frame boundaries;
- check whether text sounds like recap narration, not raw captions.

## 14. Open Questions

- Should long narration OCR be kept nearly verbatim or always polished lightly?
- Should dialogue OCR be quoted exactly, or can it be paraphrased for TTS?
- What is the max text length per frame for the target video style?
- Should Story arc memory get updated automatically after a chapter finishes, or only by user confirmation?
- Should `Run Frame` use previous/next frame context or only current frame + Story arc?

## 15. Recommended Next Step

Implement Phase A first: OCR Route Resolver v1.

Reason:

- It directly addresses current issue: OCR + lời kể phải mượt và liên kết.
- It is smaller than full Character Resolver.
- It creates the schema Writer needs before prompt polish.
- It can be tested with deterministic OCR examples before touching real AI behavior.
