# Narrative Context Engine Spec

Ngày: 2026-05-14

Trạng thái: thiết kế chi tiết, chưa triển khai

Mục tiêu: thiết kế lại lớp AI tạo lời kể cho video truyện YouTube sao cho text final ngắn, hay, đúng ảnh, giữ mạch giữa các frame, gọi nhân vật chính xác, và đọc TTS không chán.

## 1. Tóm tắt điều hành

Pipeline hiện tại và các app tham khảo thường bị kéo về bài toán "OCR ảnh rồi viết caption". Cách nhìn đó chưa đủ cho video kể chuyện YouTube. Sản phẩm cuối không phải JSON OCR, mà là một chuỗi lời kể liên tục, có nhịp, có chủ đích, và đủ tin cậy để đưa thẳng vào TTS.

Thiết kế này đề xuất thêm một lớp trung tâm tên **Narrative Context Engine** nằm giữa Vision/OCR và Writer. Lớp này không phải UI context chung chung, mà là bộ máy quyết định:

- Frame hiện tại đang đóng vai trò gì trong mạch truyện.
- Nhân vật trong ảnh nên được gọi bằng tên, đại từ, chức danh, hay mô tả tạm.
- Thông tin nào bắt buộc phải nói, thông tin nào nên bỏ.
- Nên nối với frame trước bằng nhịp nào.
- Text nên ngắn, trung bình, hay nhấn mạnh.
- Có rủi ro gọi nhầm nhân vật, bịa sự kiện, hoặc lặp văn không.

Pipeline đích:

```text
Ảnh frame
-> AI OCR + Vision
-> Evidence Packet
-> Narrative Context Engine
-> Writer
-> Final Check
-> Text final
-> Lưu frame.text + pipeline_state
-> UI hiện text từng frame
```

Ý tưởng cốt lõi: **Vision là người làm chứng, Context Engine là đạo diễn mạch truyện, Writer là biên tập viên lời kể, Final Check là người soát lỗi.**

## 2. Vấn đề cần giải quyết

### 2.1 Vấn đề sản phẩm

Video kể chuyện YouTube cần lời kể:

- Bám đúng hình ảnh và thoại.
- Ngắn gọn, không lan man.
- Có nhịp nối giữa các frame.
- Không lặp cấu trúc câu.
- Không gọi nhân vật sai.
- Không biến OCR thành văn đọc khô.
- Không bỏ qua thoại hoặc thông tin quan trọng.
- Nghe tự nhiên khi TTS đọc liên tục.
- Dễ sửa tay trên màn hình từng frame.

Nếu chỉ OCR rồi đưa thẳng cho Writer, Writer sẽ phải tự xử lý quá nhiều việc cùng lúc: hiểu ảnh, hiểu mạch, nhớ nhân vật, chọn trọng tâm, giữ style, tránh bịa. Đây là nguyên nhân chính gây text final thiếu ổn định.

### 2.2 Vấn đề kỹ thuật

Các lỗi thường gặp:

- **Sai nhân vật:** cùng một nhân vật đổi góc nhìn/áo/quầng sáng thì AI gọi thành người khác.
- **Sai mạch:** frame hiện tại là phản ứng của frame trước nhưng AI viết như một cảnh độc lập.
- **Bịa liên kết:** AI thêm kết luận không có trong ảnh để câu nghe hay hơn.
- **Lặp văn:** nhiều frame mở đầu giống nhau: "Ngay lúc đó", "Lúc này", "Trong khi đó".
- **Text quá dài:** TTS kéo nhịp video chậm, người nghe chán.
- **Text quá khô:** đọc như mô tả ảnh hoặc log OCR.
- **OCR quá trung tâm:** app đọc hết chữ trong ảnh dù nhiều chữ là UI/SFX/phụ.
- **Memory nhiễu:** context sai hoặc chưa chắc bị dùng như sự thật.
- **Batch nhầm frame:** nếu gửi nhiều ảnh một lần, AI trả nhầm nội dung ảnh A cho frame B.

### 2.3 Nguyên tắc thiết kế

- Không để một prompt làm tất cả.
- Không để Vision quyết định toàn bộ văn cuối.
- Không để Writer tự đoán context.
- Memory phải có confidence và source.
- Current frame evidence luôn thắng context cũ.
- Context chỉ giải thích ý nghĩa, không được thay thế bằng chứng ảnh.
- Text final là sản phẩm cho TTS, không phải caption mô tả ảnh.
- UI phải cập nhật từng frame ngay khi có text, kể cả khi batch chạy nền.

## 3. Kiến trúc tổng thể

```mermaid
flowchart TD
    A["User chạy Run Frame / Run Batch"] --> B["Frame Resolver"]
    B --> C["Image Preprocessor"]
    C --> D["Vision/OCR Agent"]
    D --> E["Evidence Packet"]
    E --> F["Narrative Context Engine"]
    F --> G["Writer Agent"]
    G --> H["Draft Text Final"]
    H --> I["Final Check"]
    I -->|"OK"| J["Text Final"]
    I -->|"Lỗi nhẹ"| K["Repair Writer"]
    I -->|"Lỗi nặng"| L["Needs Human Review / Failed"]
    K --> H
    J --> M["ProjectManager.update_row_text"]
    M --> N["pipeline_state"]
    N --> O["SSE / Job Progress"]
    O --> P["Frontend patch frames[index].text"]
```

### 3.1 Các lớp chính

| Lớp | Trách nhiệm | Có gọi AI không |
| --- | --- | --- |
| Frame Resolver | Tìm ảnh, frame_id, image_signature, project/story binding | Không |
| Image Preprocessor | Nén ảnh, resize, convert JPEG, retry profile | Không |
| Vision/OCR Agent | Đọc ảnh, OCR, mô tả bằng chứng | Có |
| Evidence Normalizer | Chuẩn hóa JSON vision thành schema nội bộ | Không |
| Narrative Context Engine | Resolve nhân vật, frame role, continuity, must_include | Có thể kết hợp AI + rule |
| Writer Agent | Viết text final TTS-ready | Có |
| Final Check | Soát lỗi, độ dài, tên nhân vật, lặp, CJK | Ưu tiên code; AI khi repair |
| Memory Updater | Cập nhật frame memory, character memory, rolling summary | Có thể gọi AI theo batch/chunk |
| UI Sync | Hiện text lên từng frame | Không |

### 3.2 Biến thể request để tối ưu tốc độ

Thiết kế cân bằng chất lượng/tốc độ:

```text
Request 1: Vision/OCR Agent
Request 2: Context Engine + Writer Agent chung
Code: Final Check
Request 3: Repair Writer chỉ khi text lỗi
```

Sau này có thể nâng:

```text
Request 1: Vision/OCR cho nhiều frame
Request 2: Chunk Context Planner cho 6-10 frame
Request 3: Writer từng frame hoặc writer batch có target_key
```

Mặc định nên dùng safe mode từng frame trước. Fast batch chỉ bật khi đã có validator mạnh.

## 4. Luồng từng frame

```mermaid
sequenceDiagram
    participant UI as Frontend
    participant API as Pipeline API
    participant RT as StoryAgentRuntime
    participant V as Vision/OCR
    participant CE as Context Engine
    participant W as Writer
    participant FC as Final Check
    participant PM as ProjectManager
    participant SSE as Event Stream

    UI->>API: POST /pipeline/run-frame
    API->>RT: run_frame(frame_index)
    RT->>PM: get frame image + story context
    RT->>V: analyze(image, project context hints)
    V-->>RT: Evidence Packet
    RT->>CE: build narrative context
    CE-->>RT: Context Packet
    RT->>W: write text_tts
    W-->>RT: Draft Text
    RT->>FC: validate draft
    alt OK
        FC-->>RT: Text Final
    else repairable
        RT->>W: repair with strict constraints
        W-->>RT: repaired text
        RT->>FC: validate again
    else failed
        FC-->>RT: needs_human_review / failed
    end
    RT->>PM: update row text + pipeline_state
    RT->>SSE: pipeline.frame.updated
    SSE-->>UI: frame result patch
    UI->>UI: update textarea text
```

### 4.1 Output cuối của frame

Mỗi frame hoàn thành phải ghi đủ:

```json
{
  "status": "completed",
  "caption": "text final",
  "narration_text": "text final",
  "text_final": "text final",
  "text_tts": "text final",
  "visual_summary": "...",
  "ocr_blocks": [],
  "context_packet": {},
  "writer_packet": {},
  "final_check": {},
  "needs_review": false,
  "flags": [],
  "updated_at": "..."
}
```

`frame.text` trong project data vẫn là nguồn hiển thị chính cho UI.

## 5. Story Context khi tạo project

Hiện app đã có chọn story context lúc tạo project:

```text
StartScreenPage
-> /story/stories
-> user chọn story_id
-> POST /projects/create { name, path, story_id }
-> ProjectService.create_project
-> ProjectManager.set_story_context({ story_id, story_name, locked, migration_version })
-> StoryContextService.bind_project_to_story(project_uid, story_id)
```

Thiết kế mới giữ luồng này, nhưng nâng ý nghĩa của story context từ "ghi chú chung" thành **Story Bible + Memory Namespace**.

### 5.1 Story context là gì

Story context phải là một vùng nhớ riêng cho một truyện/series:

```text
Story Context
├── Story Profile
├── Character Registry
├── Lore Docs
├── Manual Notes
├── Style Profile
├── Project Bindings
├── Chapter Memory
├── Frame Memory
└── Uncertain Facts
```

Một story context có thể gắn với nhiều project/chapter khác nhau nếu cùng truyện. Điều này giúp app nhớ nhân vật xuyên project.

### 5.2 Chế độ chọn context khi tạo project

UI tạo project nên có 3 lựa chọn rõ:

| Chế độ | Khi nào dùng | Hành vi |
| --- | --- | --- |
| Tạo story context mới | Bắt đầu truyện mới | Tạo story record mới, binding project vào story |
| Dùng story context có sẵn | Làm chap mới của truyện cũ | Binding project vào story cũ, dùng character/memory đã có |
| Không dùng context tạm thời | Test nhanh | Tạo project không khóa story; khi chạy AI sẽ nhắc user chọn/tạo context |

Khuyến nghị UX: mặc định chọn "Tạo story context mới" nếu không có context nào; nếu có context gần đây thì gợi ý "Dùng context có sẵn".

### 5.3 Dữ liệu cần nhập khi tạo context mới

Tạo context mới không nên chỉ có tên. Nên có wizard ngắn:

```json
{
  "story_name": "Tên truyện",
  "genre": "tu tiên / hành động / học đường / fantasy / khác",
  "narration_style": "review nhanh / kể điện ảnh / hài nhẹ / nghiêm túc",
  "main_character_hint": "nếu biết",
  "name_policy": "giữ tên gốc / Hán Việt / theo bản dịch",
  "pronoun_policy": "hắn/cô/main nhà ta/nhân vật theo tên",
  "tts_target": {
    "sentence_length": "short",
    "tone": "cuốn, gọn, không lố"
  }
}
```

Có thể cho nhập tối thiểu `story_name`, các trường còn lại để sửa trong Story Memory Modal.

### 5.4 Story context trong file `.mk`

Trong `project_settings.story`, nên lưu phần binding nhẹ:

```json
{
  "story_id": "story_xxx",
  "story_name": "Tên truyện",
  "locked": true,
  "migration_version": 3,
  "context_mode": "bound",
  "chapter_index": 1,
  "created_from_project": "project_uid",
  "style_profile_snapshot": {
    "narration_style": "review_fast",
    "writing_language": "vi"
  }
}
```

Không nên nhét toàn bộ memory vào file `.mk`. Memory dài nên ở `data/story_context/story_context.db`.

### 5.5 Khi đổi context trong project đang mở

Đổi story context là hành động rủi ro vì có thể làm AI gọi nhân vật khác. UI nên cảnh báo:

```text
Đổi context sẽ khiến các lần chạy AI sau dùng memory/nhân vật của story mới.
Text đã sinh trong frame không bị xóa, nhưng memory mới sẽ khác.
```

Nên có tùy chọn:

- Chỉ đổi context từ frame tiếp theo.
- Rebuild lại memory từ các frame đã có text.
- Giữ text cũ nhưng clear pipeline_state AI.

Phase đầu chỉ cần: đổi context không xóa text, lưu binding mới, cảnh báo rõ.

## 6. Memory model chuẩn

### 6.1 Bốn tầng memory

```mermaid
flowchart TD
    A["Story Context"] --> B["Hard Memory"]
    A --> C["Working Memory"]
    A --> D["Uncertain Memory"]
    A --> E["Style Memory"]

    B --> B1["Character registry"]
    B --> B2["Confirmed story facts"]
    B --> B3["World rules"]

    C --> C1["5-10 frame gần nhất"]
    C --> C2["Current chapter rolling summary"]
    C --> C3["Current scene state"]

    D --> D1["Tên/quan hệ chưa chắc"]
    D --> D2["Nhận diện visual chưa chắc"]
    D --> D3["Giả thuyết chưa được dùng như thật"]

    E --> E1["Cách xưng hô"]
    E --> E2["Độ dài câu"]
    E --> E3["Từ/cấu trúc nên tránh"]
```

### 6.2 Hard Memory

Hard Memory là dữ kiện được phép dùng như sự thật:

- Tên nhân vật đã xác nhận.
- Alias.
- Quan hệ chắc chắn.
- Vai trò nhân vật.
- Quy tắc thế giới.
- Cách gọi chính thức.

Schema:

```json
{
  "type": "hard_fact",
  "fact_id": "fact_001",
  "story_id": "story_xxx",
  "content": "Lâm Phong là nhân vật trung tâm của arc hiện tại.",
  "entities": ["char_lam_phong"],
  "source": {
    "kind": "manual|ocr|confirmed_by_user|repeated_evidence",
    "frame_index": 12,
    "project_uid": "..."
  },
  "confidence": 0.95,
  "status": "confirmed",
  "updated_at": "..."
}
```

Rule: Writer được dùng hard fact trực tiếp.

### 6.3 Working Memory

Working Memory là trí nhớ ngắn hạn để nối frame:

```json
{
  "current_scene": "Lâm Phong đang đối đầu nhóm trưởng lão trong đại điện.",
  "last_event": "Trưởng lão vừa nghi ngờ thân phận của hắn.",
  "active_characters": ["char_lam_phong", "char_hac_viem"],
  "emotional_state": {
    "char_lam_phong": "bị dồn ép nhưng bình tĩnh",
    "char_hac_viem": "đe dọa"
  },
  "last_text_final": "Tên trưởng lão lạnh giọng ép hắn khai ra thân phận thật.",
  "open_threads": [
    "thân phận Lâm Phong chưa lộ",
    "đám trưởng lão đang gây áp lực"
  ]
}
```

Rule: dùng mạnh cho continuity, nhưng nếu ảnh hiện tại mâu thuẫn thì ảnh hiện tại thắng.

### 6.4 Uncertain Memory

Uncertain Memory là dữ kiện chưa chắc. Đây là tầng rất quan trọng để giảm bịa.

```json
{
  "type": "uncertain_fact",
  "content": "Người áo đen có thể là trưởng lão Hắc Viêm.",
  "entities": ["visual_person_black_robe"],
  "confidence": 0.62,
  "status": "hypothesis",
  "allowed_usage": "do_not_state_as_fact",
  "source_frames": [18, 19]
}
```

Rule:

- Writer không được nói "Hắc Viêm" nếu chỉ có uncertain fact.
- Context Engine có thể nói "người áo đen" hoặc "kẻ kia".
- Khi cùng bằng chứng lặp lại đủ nhiều hoặc user xác nhận, nâng lên hard memory.

### 6.5 Style Memory

Style Memory quyết định văn:

```json
{
  "narration_style": "review_youtube_fast",
  "sentence_target": "1-2 câu",
  "max_chars_soft": 120,
  "tone": "gọn, căng, tự nhiên",
  "allowed_refs": ["main nhà ta", "hắn", "cô ta"],
  "forbidden_openers": [
    "Trong ảnh",
    "Khung hình này",
    "Nhân vật đang",
    "Lúc này"
  ],
  "avoid_repetition_window": 8,
  "tts_notes": "Không dùng câu quá dài, hạn chế nhiều mệnh đề nối bằng dấu phẩy."
}
```

Rule: Writer phải dùng style memory trong mọi frame.

## 7. Evidence Packet

Vision/OCR Agent trả về Evidence Packet. Đây là bằng chứng thô đã normalize.

```json
{
  "schema_version": "1.0",
  "target_key": "frame-12",
  "frame_index": 12,
  "image_signature": "sha256...",
  "visual_event": "Lâm Phong bị một người đàn ông áo đen chặn trước cửa điện.",
  "scene": {
    "setting": "đại điện",
    "mood": "căng thẳng",
    "camera_focus": "nhân vật trung tâm đối diện kẻ áo đen"
  },
  "characters_visible": [
    {
      "visual_id": "v1",
      "matched_character_id": "char_lam_phong",
      "display_hint": "Lâm Phong",
      "appearance": "nam trẻ, tóc đen, áo trắng",
      "action": "khựng lại, nhìn đối phương",
      "emotion": "cảnh giác",
      "match_confidence": 0.86,
      "evidence": "ngoại hình giống registry + xuất hiện liên tục từ frame trước"
    }
  ],
  "ocr_blocks": [
    {
      "block_id": "b1",
      "raw_text": "你到底是谁？",
      "translated_text": "Rốt cuộc ngươi là ai?",
      "type": "dialogue",
      "speaker_visual_id": "v2",
      "speaker_character_id": "",
      "tone": "nghi ngờ",
      "importance": "high",
      "confidence": 0.82,
      "order": 1
    }
  ],
  "visual_only_actions": [],
  "uncertainties": [
    "Chưa xác định chắc người áo đen là ai."
  ],
  "flags": ["OCR_OK"]
}
```

### 7.1 Vision rules

Vision/OCR Agent phải tuân thủ:

- Chỉ mô tả thứ nhìn thấy hoặc OCR đọc được.
- Không viết text final.
- Không suy luận quan hệ nếu ảnh không đủ.
- Nếu đọc chữ mờ, đánh confidence thấp.
- Chỉ dùng context để match tên, không dùng context để thay đổi nội dung ảnh.
- Không gọi quái/vật thể là main nếu ảnh không thấy main.

## 8. Narrative Context Engine

### 8.1 Trách nhiệm

Narrative Context Engine là phần khó nhất và quan trọng nhất.

Input:

- Evidence Packet của frame hiện tại.
- Working memory 5-10 frame gần nhất.
- Hard memory từ story context.
- Uncertain memory liên quan.
- Style memory.
- Retrieved docs từ story DB.
- Optional chunk plan nếu chạy batch/chunk.

Output:

```json
{
  "schema_version": "1.0",
  "frame_index": 12,
  "target_key": "frame-12",
  "frame_role": "reveal|reaction|action|dialogue|bridge|silence|system|transition",
  "story_beat": "thân phận nhân vật bị truy vấn",
  "main_event": "Người áo đen chất vấn thân phận của Lâm Phong.",
  "continuity_line": "Sau khi bị chặn lại, áp lực lập tức dồn vào thân phận của hắn.",
  "resolved_characters": [
    {
      "visual_id": "v1",
      "character_id": "char_lam_phong",
      "display_name": "Lâm Phong",
      "narrator_ref": "Lâm Phong",
      "pronoun": "hắn",
      "confidence": 0.86,
      "usage_rule": "can_name"
    },
    {
      "visual_id": "v2",
      "character_id": "",
      "display_name": "người áo đen",
      "narrator_ref": "kẻ áo đen",
      "pronoun": "hắn",
      "confidence": 0.48,
      "usage_rule": "describe_only"
    }
  ],
  "must_include": [
    "Câu hỏi: Rốt cuộc ngươi là ai?"
  ],
  "may_include": [
    "không khí chất vấn căng thẳng"
  ],
  "must_avoid": [
    "không khẳng định người áo đen là Hắc Viêm",
    "không nói Lâm Phong đã lộ thân phận"
  ],
  "tempo": "short|medium|emphasis",
  "composition_mode": "narration_plus_quote",
  "target_text_shape": {
    "sentences": "1-2",
    "max_chars_soft": 130,
    "quote_policy": "include_high_importance_dialogue"
  },
  "continuity_state_update": {
    "last_event": "Lâm Phong bị chất vấn thân phận.",
    "active_characters": ["char_lam_phong"],
    "open_threads": ["thân phận của Lâm Phong đang bị nghi ngờ"]
  },
  "risk_flags": []
}
```

### 8.2 Frame Role Taxonomy

| Role | Khi nào dùng | Độ dài khuyến nghị | Ví dụ text |
| --- | --- | --- | --- |
| `action` | Hành động rõ, ít thoại | 1 câu ngắn | "Lâm Phong lập tức lùi lại, tránh khỏi đòn đánh áp sát." |
| `dialogue` | Thoại là trọng tâm | 1 câu có quote | "Kẻ kia lạnh giọng hỏi thẳng: 'Rốt cuộc ngươi là ai?'" |
| `reaction` | Cảm xúc/biểu cảm nối từ frame trước | 1 câu ngắn | "Câu hỏi đó khiến ánh mắt Lâm Phong thoáng khựng lại." |
| `reveal` | Có thông tin mới quan trọng | 1-2 câu, nhấn ý | "Chỉ một câu hỏi, thân phận hắn đã bị kéo thẳng ra ánh sáng." |
| `bridge` | Frame nối cảnh, ít nội dung mới | Rất ngắn | "Không khí trong điện lập tức chùng xuống." |
| `silence` | Không thoại, ít hành động | Rất ngắn hoặc bỏ | "Hắn chỉ im lặng, nhưng ánh mắt đã đủ nói lên tất cả." |
| `system` | Bảng hệ thống/chỉ số/kỹ năng | 1 câu đọc như thông báo | "Một dòng cảnh báo hiện lên, báo hiệu nhiệm vụ mới đã kích hoạt." |
| `transition` | Chuyển địa điểm/thời gian | 1 câu | "Cùng lúc đó, bên ngoài đại điện, biến cố khác cũng bắt đầu." |

### 8.3 Quy tắc chọn thông tin

Context Engine phải xếp hạng thông tin theo thứ tự:

1. Hành động/sự kiện làm đổi trạng thái truyện.
2. Thoại high importance.
3. Cảm xúc làm rõ mạch.
4. Bối cảnh nếu cần hiểu cảnh.
5. SFX/UI/sign nếu không quan trọng thì bỏ.

Mỗi frame chỉ nên có **một ý chính**. Nếu có quá nhiều thông tin, giữ ý ảnh hưởng đến frame sau.

### 8.4 Quy tắc gọi nhân vật

```mermaid
flowchart TD
    A["Nhân vật trong evidence"] --> B{"Match hard memory >= 0.75?"}
    B -->|"Có"| C["Dùng tên/cách gọi đã xác nhận"]
    B -->|"Không"| D{"Có alias OCR rõ?"}
    D -->|"Có"| E["Dùng tên OCR nhưng đánh pending confirmation"]
    D -->|"Không"| F{"Có cùng visual với frame trước?"}
    F -->|"Có"| G["Dùng ref liên tục: hắn/cô ta/kẻ kia"]
    F -->|"Không"| H["Dùng mô tả an toàn: người áo đen/cô gái/kẻ lạ mặt"]
```

Rule cụ thể:

- Nếu `confidence >= 0.75` và character_id đã confirmed: được gọi tên.
- Nếu `0.55 <= confidence < 0.75`: dùng cách gọi trung tính, có thể lưu uncertain.
- Nếu `< 0.55`: không gọi tên, chỉ mô tả.
- Không dùng tên mới do AI tự đặt.
- Không dùng "main nhà ta" nếu story context chưa xác định main hoặc ảnh không cho thấy nhân vật trung tâm.
- Nếu trong 5 frame gần nhất đã dùng tên chắc, frame hiện tại có visual match tốt thì tiếp tục dùng tên để giữ mạch.
- Nếu ảnh hiện tại không thấy nhân vật đó, không kéo tên từ context vào mô tả chính.

### 8.5 Continuity rules

Context Engine phải tạo `continuity_line`, nhưng Writer chỉ dùng khi cần. Không frame nào cũng phải có từ nối.

Quy tắc:

- Nếu frame_role là `reaction`, `dialogue`, `reveal`: nên nối với frame trước.
- Nếu frame_role là `transition`: phải báo chuyển cảnh.
- Nếu frame_role là `action`: ưu tiên động từ mạnh, không cần nối dài.
- Nếu frame trước đã có câu mở "Ngay sau đó", frame hiện tại không được lặp.
- Nếu 3 frame liên tiếp cùng một cảnh, giữ chủ ngữ ổn định.

### 8.6 Style and tempo rules

Tempo:

| Tempo | Khi nào | Target |
| --- | --- | --- |
| `short` | frame phụ, reaction nhỏ, bridge | 50-90 ký tự |
| `medium` | frame có thông tin/thoại chính | 90-150 ký tự |
| `emphasis` | reveal/cao trào | 120-190 ký tự, tối đa 2 câu |

Không nên dùng mọi frame `emphasis`, vì video sẽ mệt. Một chuỗi tốt thường có nhịp:

```text
short -> medium -> short -> emphasis -> short -> medium
```

### 8.7 Context packet không được chứa văn final

Context Engine có thể gợi ý `continuity_line`, nhưng không nên viết text final hoàn chỉnh. Nếu nó viết quá hoàn chỉnh, Writer dễ bị khóa văn và lặp phong cách.

## 9. Writer Agent

### 9.1 Input

Writer nhận:

```json
{
  "evidence_packet": {},
  "context_packet": {},
  "recent_text_finals": [
    "Tên trưởng lão vừa chặn đường, ép Lâm Phong phải khai rõ thân phận."
  ],
  "style_memory": {},
  "requirements": []
}
```

### 9.2 Output

```json
{
  "text_tts": "Lâm Phong vừa khựng lại, kẻ áo đen đã lạnh giọng ép hỏi: \"Rốt cuộc ngươi là ai?\"",
  "used_evidence": [
    "ocr:b1",
    "visual_event"
  ],
  "used_character_refs": [
    {
      "character_id": "char_lam_phong",
      "ref": "Lâm Phong"
    }
  ],
  "composition_mode": "narration_plus_quote",
  "writer_confidence": "high",
  "reasoning_short": "Dùng thoại high importance và giữ cách gọi kẻ áo đen vì danh tính chưa chắc.",
  "flags": []
}
```

### 9.3 Writer prompt contract

Writer phải được chỉ dẫn:

```text
Bạn là biên tập viên lời kể video truyện YouTube tiếng Việt cho TTS.
Bạn không nhìn ảnh trực tiếp; bạn chỉ được dùng Evidence Packet và Context Packet.
Nhiệm vụ: viết text_tts cuối cùng cho đúng frame.

Luật:
- Không bịa dữ kiện ngoài evidence/context.
- Current frame evidence thắng memory.
- Không dùng nhãn kỹ thuật: OCR, frame, khung hình, trong ảnh.
- Không mở đầu lặp với các recent_text_finals.
- Nếu context_packet.must_include có thoại high importance, phải đưa vào hoặc diễn đạt sát nghĩa.
- Nếu context_packet.must_avoid cấm một khẳng định, tuyệt đối không viết khẳng định đó.
- Nếu nhân vật chưa chắc tên, dùng narrator_ref an toàn.
- Text đọc TTS phải mượt, gọn, có nhịp.
- Ưu tiên 1 câu; tối đa 2 câu khi frame_role là reveal/emphasis.
- Trả JSON nghiêm ngặt.
```

### 9.4 Mẫu văn tốt

Dữ liệu:

```text
visual_event: Lâm Phong bị chặn lại
ocr: "Rốt cuộc ngươi là ai?"
character: Lâm Phong confirmed, người áo đen unknown
role: dialogue/reveal
```

Không tốt:

```text
Trong ảnh, Lâm Phong đang bị một người áo đen hỏi rằng rốt cuộc ngươi là ai.
```

Tốt:

```text
Lâm Phong vừa khựng lại, kẻ áo đen đã lạnh giọng ép hỏi: "Rốt cuộc ngươi là ai?"
```

Ngắn hơn:

```text
Kẻ áo đen chặn Lâm Phong lại, lạnh giọng hỏi thẳng: "Rốt cuộc ngươi là ai?"
```

Reveal hơn:

```text
Chỉ một câu hỏi của kẻ áo đen, thân phận Lâm Phong đã bắt đầu bị kéo ra ánh sáng.
```

## 10. Final Check

### 10.1 Code validator

Final Check nên ưu tiên code trước AI.

Check bắt buộc:

- `text_tts` không rỗng.
- Không chứa token kỹ thuật: `OCR`, `Frame`, `[F`, `khung hình`, `trong ảnh`, `text`.
- Không còn CJK/Hangul nếu output yêu cầu tiếng Việt.
- Không dài quá hard limit.
- Không lặp gần y hệt 5-8 frame trước.
- Không dùng tên nhân vật nằm trong `must_avoid`.
- Nếu có `must_include` high importance, phải có match tương đối.
- Nếu có quote, dấu quote hợp lệ, không bị cắt lửng.
- Không kết bằng `...` hoặc `…` trừ khi OCR gốc như vậy.
- Không có nhiều hơn 2 câu nếu tempo không phải `emphasis`.

Kết quả:

```json
{
  "valid": true,
  "errors": [],
  "warnings": ["long_sentence"],
  "repairable": false,
  "quality_score": 0.88
}
```

### 10.2 AI repair

Chỉ gọi AI repair khi:

- Text hơi dài.
- Lặp mở đầu.
- Còn nhãn kỹ thuật.
- Chưa đưa thoại quan trọng.
- Văn khô nhưng evidence đủ.

Prompt repair:

```text
Giữ nguyên sự kiện và tên nhân vật.
Không thêm dữ kiện mới.
Viết lại ngắn hơn, mượt hơn cho TTS.
Phải thỏa các lỗi sau: ...
Trả JSON { "text_tts": "...", "changes": [] }.
```

Không repair nếu:

- Vision JSON hỏng.
- Không có ảnh.
- OCR mâu thuẫn nặng.
- Context identity mơ hồ nhưng text đang khẳng định tên.

Khi đó đánh `needs_human_review`.

## 11. Batch và chunk planning

### 11.1 Safe mode

Safe mode:

```text
Mỗi frame:
Vision -> Context -> Writer -> Check -> Save
```

Ưu điểm:

- Ít nhầm frame.
- UI cập nhật liên tục.
- Dễ resume.
- Dễ debug.

Nên là mặc định.

### 11.2 Fast batch mode

Fast batch:

```text
Gom 4 frame
-> Vision batch với target_key
-> validate result đúng từng frame
-> Context/Writer từng frame hoặc chunk
```

Không nên gửi quá nhiều ảnh khi chưa có validator tốt. Batch size khởi đầu: `4`.

Guard bắt buộc:

- Mỗi result phải có `target_key`.
- `frame_index` phải đúng.
- Không thiếu frame.
- Không duplicate `target_key`.
- Không text giống nhau bất thường.
- Context frame không được có result output.

### 11.3 Chunk Planner

Sau khi Vision đã có evidence cho nhiều frame, có thể thêm Chunk Planner:

```mermaid
flowchart TD
    A["Evidence frames 20-29"] --> B["Chunk Planner"]
    B --> C["Beat map"]
    C --> D["Frame 20 role: bridge"]
    C --> E["Frame 21 role: dialogue"]
    C --> F["Frame 22 role: reaction"]
    C --> G["Frame 23 role: reveal"]
    C --> H["Writer từng frame"]
```

Output:

```json
{
  "chunk_id": "chapter1_020_029",
  "scene_summary": "Lâm Phong bị chất vấn thân phận trong đại điện.",
  "beats": [
    {
      "frame_index": 20,
      "frame_role": "bridge",
      "tempo": "short",
      "purpose": "nối từ cảnh đối đầu"
    },
    {
      "frame_index": 21,
      "frame_role": "dialogue",
      "tempo": "medium",
      "purpose": "đưa câu chất vấn"
    }
  ],
  "avoid_repetition": [
    "Không mở đầu quá 2 frame bằng 'Lúc này'",
    "Không frame nào cũng gọi đầy đủ tên Lâm Phong"
  ]
}
```

Chunk Planner giúp video nghe có biên tập hơn, nhưng nên làm phase sau.

## 12. Data contracts trong pipeline_state

### 12.1 Frame pipeline_state đề xuất

```json
{
  "status": "completed",
  "stage": "completed",
  "caption": "text final",
  "narration_text": "text final",
  "text_final": "text final",
  "text_tts": "text final",
  "pipeline_version": "narrative_context_v1",
  "evidence_packet": {},
  "context_packet": {},
  "writer_packet": {},
  "final_check": {},
  "memory_updates": {},
  "visual_summary": "...",
  "ocr_blocks": [],
  "ocr_quotes": [],
  "composition_mode": "narration_plus_quote",
  "writer_confidence": "high",
  "needs_review": false,
  "flags": ["OCR_OK"],
  "word_count": 18,
  "char_count": 112,
  "updated_at": "..."
}
```

### 12.2 Vì sao lưu packet

Lưu packet giúp:

- Debug vì sao AI viết câu đó.
- Re-run Writer mà không cần gửi ảnh lại.
- So sánh output trước/sau prompt.
- Cho UI hiển thị "vì sao needs review".
- Cho memory updater tái tạo context nếu đổi story binding.

## 13. UI/UX đề xuất

### 13.1 Tạo project

Màn tạo project nên có khu vực "Ngữ cảnh truyện":

```text
Ngữ cảnh truyện
(*) Tạo context mới từ tên project
( ) Dùng context có sẵn
( ) Chưa dùng context

Tên truyện: [ ... ]
Phong cách kể: [Review nhanh YouTube]
Chính sách tên: [Ưu tiên Hán Việt nếu có]
```

Nếu chọn context có sẵn:

```text
Dropdown story context
Hiển thị: tên story, số hồ sơ nhân vật, project đang dùng, updated_at
```

### 13.2 Editor

Frame row nên hiển thị:

- Text final trong textarea như hiện tại.
- Badge nhỏ: `OK`, `Cần xem`, `OCR yếu`, `Tên chưa chắc`.
- Tooltip từ `final_check.errors`.
- Nếu click debug: mở panel evidence/context/writer.

Không cần làm UI debug lớn ở phase đầu. Có thể để JSON trong dev panel hoặc log.

### 13.3 Story Memory Modal

Nên tách rõ tab:

- Story Profile.
- Characters.
- Manual Notes.
- Style.
- Recent Memory.
- Uncertain Facts.

Các hành động quan trọng:

- Xác nhận tên nhân vật.
- Gộp alias.
- Chuyển uncertain fact thành confirmed.
- Thêm forbidden opener/style note.
- Chỉnh session window.

## 14. Prompt strategy

### 14.1 Vision prompt summary

```text
Bạn là Vision/OCR agent.
Chỉ trả bằng chứng từ ảnh.
Không viết lời kể cuối.
Context chỉ dùng để match tên đã biết, không được bịa.
Trả JSON Evidence Packet.
Nếu không chắc, confidence thấp và ghi uncertainty.
```

### 14.2 Context prompt summary

```text
Bạn là Narrative Director.
Bạn nhận evidence frame hiện tại, hard memory, working memory, style memory.
Nhiệm vụ: quyết định frame_role, main_event, continuity, nhân vật nên gọi thế nào,
must_include, must_avoid, tempo, composition_mode.
Không viết text final hoàn chỉnh.
Current evidence thắng context cũ.
Trả JSON Context Packet.
```

### 14.3 Writer prompt summary

```text
Bạn là biên tập viên lời kể TTS.
Bạn nhận Evidence Packet + Context Packet.
Viết 1-2 câu tiếng Việt tự nhiên, ngắn, cuốn, đúng mạch.
Không bịa, không nhãn kỹ thuật, không lặp mở đầu.
Trả JSON Writer Packet.
```

### 14.4 Repair prompt summary

```text
Bạn là editor sửa câu.
Giữ nguyên sự kiện, tên, ý chính.
Sửa theo lỗi validator.
Không thêm dữ kiện.
Trả JSON.
```

## 15. Chất lượng văn kể YouTube

### 15.1 Công thức câu tốt

Một câu tốt thường có:

```text
chủ thể ổn định + hành động/cảm xúc chính + thông tin/thoại quan trọng
```

Ví dụ:

```text
Lâm Phong vừa khựng lại, kẻ áo đen đã lạnh giọng ép hỏi: "Rốt cuộc ngươi là ai?"
```

### 15.2 Tránh văn chán

Tránh:

- "Trong ảnh có..."
- "Nhân vật đang..."
- "Khung hình này cho thấy..."
- "Có vẻ như..."
- "Một người đàn ông tóc đen mặc áo trắng..."
- Lặp "Ngay sau đó" quá nhiều.
- Câu dài nhiều dấu phẩy.
- Mỗi frame đều đọc hết OCR.

### 15.3 Nhịp kể theo chuỗi

Một chuỗi 6 frame không nên có 6 câu cùng độ căng. Nên phân nhịp:

```text
Frame 1 bridge: câu ngắn
Frame 2 dialogue: câu có thoại
Frame 3 reaction: câu cảm xúc
Frame 4 action: câu mạnh
Frame 5 reveal: câu nhấn
Frame 6 silence/transition: câu hạ nhịp
```

### 15.4 Chính sách độ dài

Khuyến nghị:

- Frame phụ: 50-90 ký tự.
- Frame chính: 90-150 ký tự.
- Reveal/cao trào: 120-190 ký tự.
- Hard max phase đầu: 240 ký tự.
- Không quá 2 câu/frame trừ khi user chọn style dài.

## 16. Memory update strategy

### 16.1 Sau mỗi frame

Sau khi text final OK, lưu:

- Frame caption/text final.
- Evidence summary.
- Active characters.
- Open threads.
- Uncertain identity hints.

Doc type đề xuất:

```text
frame_caption
frame_evidence
story_fact
uncertain_fact
character_observation
```

### 16.2 Sau mỗi chunk

Sau 6-10 frame hoặc khi scene đổi:

- Update rolling summary.
- Cập nhật current scene.
- Rút gọn working memory.
- Đẩy thông tin cũ vào long-term memory nếu cần.

### 16.3 Cập nhật character registry

Khi thấy cùng nhân vật nhiều lần:

```json
{
  "character_id": "char_lam_phong",
  "canonical_name": "Lâm Phong",
  "aliases": ["main", "hắn"],
  "appearance_summary": "nam trẻ tóc đen, thường mặc áo trắng",
  "speech_style": "bình tĩnh, sắc lạnh khi bị dồn ép",
  "confidence": 0.93,
  "source_frames": [3, 4, 12]
}
```

Không tự tạo canonical_name nếu chỉ dựa ngoại hình. Nếu chưa có tên, dùng temporary visual identity:

```text
visual_person_white_robes_001
```

và narrator_ref:

```text
thanh niên áo trắng
```

## 17. Error handling

### 17.1 Vision lỗi

Nếu Vision lỗi:

- Retry với ảnh profile nhỏ hơn/chất lượng khác.
- Nếu vẫn lỗi, frame `failed`.
- Không gọi Writer khi không có evidence.

### 17.2 Context lỗi

Nếu Context Engine lỗi:

- Fallback rule-based context:
  - frame_role từ OCR/action.
  - resolved characters từ registry match nếu có.
  - tempo medium.
  - must_include từ OCR high importance.
- Gắn flag `CONTEXT_FALLBACK`.

### 17.3 Writer lỗi

Nếu Writer lỗi:

- Retry JSON repair.
- Fallback compose từ visual_summary + OCR quote.
- Nếu fallback vẫn có token cấm hoặc rỗng, `needs_human_review`.

### 17.4 Memory lỗi

Memory update lỗi không được làm fail frame. Gắn flag:

```text
MEMORY_UPDATE_FAILED
```

và vẫn lưu text final.

## 18. Metrics đánh giá

### 18.1 Metrics kỹ thuật

- Tỉ lệ frame completed.
- Tỉ lệ needs_human_review.
- Tỉ lệ retry/repair.
- Thời gian trung bình mỗi frame.
- Số request AI mỗi frame.
- Tỉ lệ OCR_LOW_CONF.
- Tỉ lệ identity_uncertain.

### 18.2 Metrics chất lượng văn

Có thể đo tự động:

- Độ dài trung bình.
- Tỉ lệ câu lặp opener.
- Tỉ lệ text có quote khi OCR high.
- Tỉ lệ text còn token cấm.
- Tỉ lệ text giống frame trước.

Đánh giá thủ công:

- Nghe TTS có mượt không.
- Có chán do câu đều đều không.
- Có gọi đúng nhân vật không.
- Mạch giữa frame có liền không.
- Có bịa sự kiện không.

## 19. Kế hoạch triển khai đề xuất

### Phase 1: Spec-aligned Writer

Mục tiêu: cải thiện ngay chất lượng text mà ít rủi ro.

- Giữ Vision/OCR hiện tại.
- Thêm `ContextPacket` rule-based đơn giản.
- Sửa Writer prompt dùng Evidence + Context.
- Thêm validator code.
- Lưu `context_packet`, `writer_packet`, `final_check` vào pipeline_state.

Kết quả: text gọn hơn, ít nhãn kỹ thuật hơn, UI vẫn như cũ.

### Phase 2: Narrative Context Engine AI

Mục tiêu: giải quyết continuity và nhân vật.

- Thêm AI Context Engine.
- Tách hard/working/uncertain/style memory.
- Resolve character với confidence.
- Dùng frame_role/tempo/composition_mode cho Writer.

Kết quả: giữ mạch tốt hơn, gọi nhân vật ổn định hơn.

### Phase 3: Story Context UX nâng cấp

Mục tiêu: context khi tạo project đúng nghĩa Story Bible.

- Nâng wizard tạo project.
- Cho nhập style/name policy.
- Story Memory Modal có tab Characters/Style/Uncertain.
- Cho user xác nhận/gộp nhân vật.

Kết quả: user kiểm soát memory và style tốt hơn.

### Phase 4: Chunk Planner

Mục tiêu: video nghe có nhịp biên tập.

- Vision trước cho 6-10 frame.
- Chunk Planner tạo beat map.
- Writer từng frame theo beat.
- Cập nhật rolling summary theo chunk.

Kết quả: lời kể bớt đều đều, chuyển frame mượt hơn.

### Phase 5: Fast Batch guarded

Mục tiêu: tăng tốc.

- Batch Vision 4 frame/lần với target_key.
- Validate result mapping.
- Fallback safe nếu sai.
- Sau khi ổn tăng batch size.

Kết quả: nhanh hơn nhưng vẫn kiểm soát lỗi nhầm frame.

## 20. Acceptance criteria

Một implementation đạt yêu cầu khi:

- Chạy từng frame xong thì textarea hiển thị text final ngay.
- Text final không chứa nhãn kỹ thuật.
- Frame có thoại quan trọng thì text final dùng hoặc diễn đạt sát thoại đó.
- Các frame liền nhau không lặp opener quá rõ.
- Nhân vật confirmed được gọi nhất quán.
- Nhân vật chưa chắc không bị gán tên bừa.
- Context khi tạo project được lưu/binding rõ ràng.
- Đổi context không làm mất text cũ.
- Có `pipeline_state.context_packet`, `writer_packet`, `final_check` để debug.
- Validator có thể đánh `needs_human_review` thay vì lưu text sai.
- Memory update lỗi không làm fail frame đã có text final hợp lệ.

## 21. Rủi ro và giảm thiểu

| Rủi ro | Tác động | Giảm thiểu |
| --- | --- | --- |
| AI Context Engine bịa thêm | Sai mạch | Current evidence thắng context, must_avoid, final check |
| Gọi sai nhân vật | Mất tin cậy | Confidence threshold, uncertain memory, user confirm |
| Text quá dài | TTS chán | tempo + max_chars + validator |
| Request tăng nhiều | Chậm/tốn chi phí | Gom Context+Writer, AI repair only on demand |
| Memory nhiễu | Sai dài hạn | status confirmed/hypothesis, source_frame, user controls |
| UI quá phức tạp | Khó dùng | Phase đầu chỉ hiển thị badge/debug tối thiểu |
| Batch trả nhầm frame | Text sai hàng loạt | target_key guard + fallback safe |

## 22. Quyết định thiết kế

1. **Không để Vision viết final text.** Vision chỉ tạo evidence.
2. **Narrative Context Engine là lớp bắt buộc.** Đây là nơi giữ mạch, nhân vật, tempo.
3. **Writer chỉ viết từ evidence + context packet.** Writer không tự đoán lại.
4. **Memory có confidence/status.** Không dùng hypothesis như fact.
5. **Story context khi tạo project là binding chính thức.** Nó là namespace cho memory.
6. **UI vẫn lấy `frame.text` làm text hiển thị.** Không phá luồng hiện tại.
7. **Safe mode là mặc định.** Fast batch làm sau với guard.
8. **Final Check ưu tiên code.** AI repair chỉ chạy khi cần.

## 23. Phụ lục: sơ đồ dữ liệu context

```mermaid
erDiagram
    STORIES ||--o{ PROJECT_BINDINGS : binds
    STORIES ||--o{ CHARACTERS : owns
    STORIES ||--o{ MEMORY_DOCS : stores
    STORIES ||--o{ LORE_DOCS : stores
    STORIES ||--o{ CHAPTERS : contains
    CHAPTERS ||--o{ FRAMES : contains
    MEMORY_DOCS ||--o{ VECTOR_CHUNKS : embeds

    STORIES {
        string story_id
        string story_name
        json style_profile
        datetime created_at
        datetime updated_at
    }

    PROJECT_BINDINGS {
        string project_uid
        string project_name
        string story_id
        string project_path
    }

    CHARACTERS {
        string character_id
        string story_id
        string canonical_name
        json aliases
        string gender_hint
        string role
        string appearance_summary
        string speech_style
        float confidence
    }

    MEMORY_DOCS {
        int doc_id
        string story_id
        string doc_type
        text content_text
        json metadata
        string frame_id
        datetime created_at
    }

    CHAPTERS {
        string chapter_id
        string project_uid
        string story_id
        int chapter_index
        text rolling_summary
    }

    FRAMES {
        string frame_id
        string chapter_id
        string story_id
        int frame_index
        string image_hash
        json vision_json
        text output_text
        int needs_human_review
    }
```

## 24. Phụ lục: prompt skeleton

### 24.1 Context Engine skeleton

```text
SYSTEM:
Bạn là Narrative Director cho video kể chuyện truyện tranh YouTube tiếng Việt.
Bạn không viết lời kể cuối. Bạn chỉ tạo Context Packet để Writer dùng.
Current frame evidence là nguồn thật cao nhất. Memory chỉ dùng để giải thích và giữ continuity.
Không biến uncertain fact thành confirmed fact.

USER JSON:
{
  "evidence_packet": ...,
  "hard_memory": ...,
  "working_memory": ...,
  "uncertain_memory": ...,
  "style_memory": ...,
  "recent_text_finals": ...
}

OUTPUT JSON:
{
  "frame_role": "...",
  "main_event": "...",
  "continuity_line": "...",
  "resolved_characters": [],
  "must_include": [],
  "must_avoid": [],
  "tempo": "...",
  "composition_mode": "...",
  "target_text_shape": {},
  "continuity_state_update": {},
  "risk_flags": []
}
```

### 24.2 Writer skeleton

```text
SYSTEM:
Bạn là biên tập viên lời kể TTS cho video truyện YouTube.
Viết tiếng Việt tự nhiên, ngắn, có nhịp, bám sát Evidence Packet và Context Packet.
Không bịa. Không dùng nhãn kỹ thuật. Không lặp opener với recent_text_finals.

USER JSON:
{
  "evidence_packet": ...,
  "context_packet": ...,
  "recent_text_finals": ...,
  "style_memory": ...
}

OUTPUT JSON:
{
  "text_tts": "...",
  "used_evidence": [],
  "used_character_refs": [],
  "composition_mode": "...",
  "writer_confidence": "high|medium|low",
  "reasoning_short": "...",
  "flags": []
}
```

## 25. Ghi chú tương thích code hiện tại

Các điểm có thể tận dụng:

- Project đã có story context binding khi tạo project.
- `StoryContextService` đã có stories, project_bindings, chapters, frames, memory_docs, vector_chunks, characters, lore_docs.
- `ProjectManager.get_story_context()` và `set_story_context()` đã có.
- `pipeline_state` đã lưu được `caption`, `narration_text`, `text_final`, `ocr_blocks`, flags.
- Frontend đã cập nhật `frame.text` từ progress/frame patch.
- Story Memory Modal đã có quản lý context và session window.

Các điểm cần thêm:

- `ContextPacket` chính thức.
- Memory status `confirmed/hypothesis` trong metadata.
- Validator text final.
- Context Engine stage trong runtime.
- UI gợi ý context creation nâng cao.
- Debug packet trong pipeline_state.

Thiết kế này chủ ý không phá luồng hiện tại. Phase đầu có thể dùng như lớp mới bao quanh `comic_ocr_vision` và `comic_text_final_writer`, sau đó mới tách sâu hơn.
